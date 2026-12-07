"""
Oberflächentest ALKIS-Import (#369) auf dem Wegwerf-Mandanten „e2e-schreiben“ (make web-e2e legt ihn an und entfernt
ihn wieder; die Testdaten aus server/tests/daten sind unter /daten eingehängt): Die Mandantenadministration
(v.verwaltung) lädt die erfundene NAS-Datei mit einer Fortführung hoch (Flst. 102 geteilt, 104 mit Kreisbogen),
sieht den Prüflauf, bestätigt und spielt ein. Sachbearbeitung sieht den Import nicht. axe-core ohne Befund.
"""
import os
import sys
import urllib.request

import psycopg2
from playwright.sync_api import expect, sync_playwright

BASIS = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8090"
M = "e2e-schreiben"
NAS = "/daten/alkis_musterstadt_fortfuehrung.xml"
DB = dict(host="localhost", port=int(os.environ.get("PACHT_DEMO_DB_PORT", "55436")), dbname="pacht_wegwerf_e2e_schreiben",
          user="pacht_admin", password=os.environ.get("PACHT_DEMO_DB_PASSWORT", "pacht_geheim"))
AXE = urllib.request.urlopen("https://cdn.jsdelivr.net/npm/axe-core@4.10.2/axe.min.js", timeout=30).read().decode()
REGELN = {"runOnly": {"type": "tag", "values": ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]}}


def sql(text: str, *werte):
    conn = psycopg2.connect(**DB)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute(text, werte)
        erg = cur.fetchall() if cur.description else None
    conn.close()
    return erg


def anmelden(seite, benutzer, ziel):
    seite.goto(f"{BASIS}/{M}/{ziel}")
    seite.wait_for_selector("#username", timeout=20000)
    seite.fill("#username", benutzer)
    seite.fill("#password", "demo")
    seite.click("#kc-login")


def axe(seite, name):
    seite.evaluate(AXE)  # über das Debug-Protokoll: nicht von der CSP blockiert (#15)
    v = seite.evaluate("async (r) => (await axe.run(document, r)).violations", REGELN)
    assert not v, f"{name}: " + "; ".join(f"{x['id']} ({len(x['nodes'])}×: {[n['target'] for n in x['nodes'][:3]]})" for x in v)


def sachbearbeitung(seite):
    anmelden(seite, "m.muster", "verwaltung/alkis-import")
    expect(seite.get_by_role("navigation", name="Stammdaten")).to_be_visible(timeout=20000)
    expect(seite.get_by_role("button", name="ALKIS-Import")).to_have_count(0)


def mandantenadministration(seite):
    anmelden(seite, "v.verwaltung", "verwaltung/alkis-import")
    expect(seite.get_by_role("heading", name="ALKIS-Import", exact=True)).to_be_visible(timeout=20000)
    axe(seite, "ALKIS-Import")
    seite.get_by_label("Bestandsdatenauszug (.xml, .nas)").set_input_files(NAS)
    pruefung = seite.locator("section[aria-labelledby=alkis-pruefung]")
    expect(pruefung).to_contain_text("2 neu, 1 entfallen, 1 fortgeführt", timeout=60000)
    expect(pruefung.get_by_role("table", name="Objekte in der Datei")).to_contain_text("Flurstücke")
    seite.get_by_text("Entfallene Flurstücke: 1").click()
    expect(pruefung).to_contain_text("102")
    axe(seite, "Prüflauf")
    seite.get_by_role("button", name="ALKIS-Bestand aktualisieren").click()
    expect(seite.locator(".fehleruebersicht")).to_contain_text("Bitte bestätigen")
    seite.get_by_label("Ich habe verstanden", exact=False).check()
    seite.get_by_role("button", name="ALKIS-Bestand aktualisieren").click()
    ergebnis = seite.locator("section[aria-labelledby=alkis-ergebnis]")
    expect(ergebnis).to_contain_text("6 Flurstücke eingespielt", timeout=120000)
    axe(seite, "Ergebnis")


with sync_playwright() as pw:
    browser = pw.chromium.launch()
    sachbearbeitung(browser.new_context(viewport={"width": 1440, "height": 900}, locale="de-DE").new_page())
    mandantenadministration(browser.new_context(viewport={"width": 1440, "height": 900}, locale="de-DE").new_page())
    browser.close()
assert sql("SELECT count(*) FROM public.ax_flurstueck WHERE zaehler = 102 AND endet IS NULL;")[0][0] == 2
assert sql("SELECT count(*) FROM pacht.fn_vorgang_pruefen();")[0][0] == 0
print("ALKIS-Import im Browser: ok")
