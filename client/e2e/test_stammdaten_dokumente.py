"""
Oberflächentest Stammdaten, Teil 2 (#311) auf dem Wegwerf-Mandanten „e2e-schreiben“ (Fachadministration):
Dokumentablage (Hinweis ohne Pfadzuordnung), Sonstige Dokumente, Texterkennung, Namenserkennung mit Probe,
Verträge (Sortierung), Vorgänge (Aktionskatalog); axe-core.
"""
import os
import sys
import urllib.request

import psycopg2
from playwright.sync_api import expect, sync_playwright

BASIS = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8090"
M = "e2e-schreiben"
DB = dict(host="localhost", port=int(os.environ.get("PACHT_DEMO_DB_PORT", "55436")), dbname="pacht_wegwerf_e2e_schreiben",
          user="pacht_admin", password=os.environ.get("PACHT_DEMO_DB_PASSWORT", "pacht_geheim"))
AXE = urllib.request.urlopen("https://cdn.jsdelivr.net/npm/axe-core@4.10.2/axe.min.js", timeout=30).read().decode()
REGELN = {"runOnly": {"type": "tag", "values": ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]}}


def sql(text, *werte):
    conn = psycopg2.connect(**DB)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute(text, werte)
        erg = cur.fetchall() if cur.description else None
    conn.close()
    return erg


def axe(seite, wo):
    seite.evaluate(AXE)  # über das Debug-Protokoll: nicht von der CSP blockiert (#15)
    v = seite.evaluate("async (r) => (await axe.run(document, r)).violations", REGELN)
    assert not v, wo + ": " + "; ".join(f"{x['id']} ({len(x['nodes'])}×: {x['nodes'][0]['target']})" for x in v)


with sync_playwright() as pw:
    browser = pw.chromium.launch()
    seite = browser.new_page(viewport={"width": 1440, "height": 900}, locale="de-DE")
    seite.goto(f"{BASIS}/{M}/verwaltung/dokumentablage")
    seite.wait_for_selector("#username", timeout=20000)
    seite.fill("#username", "v.verwaltung")
    seite.fill("#password", "demo")
    seite.click("#kc-login")
    nav = seite.get_by_role("navigation", name="Stammdaten")

    # Dokumentablage: ohne Pfadzuordnung lässt sich keine Dateisystem-Ablage speichern (#6)
    seite.get_by_label("Im Dateisystem", exact=False).check(timeout=20000)
    seite.get_by_label("Basisverzeichnis", exact=False).fill("Z:\\Pacht")
    seite.get_by_role("button", name="Speichern").click()
    expect(seite.get_by_text("Die Ablage im Dateisystem richtet der Betrieb ein", exact=False)).to_be_visible(
        timeout=10000)
    assert sql("SELECT wert FROM pacht.einstellung WHERE schluessel = 'dokument.ablage';") != [("DATEISYSTEM",)]
    axe(seite, "Dokumentablage")
    seite.get_by_label("In der Datenbank (empfohlen", exact=False).check()
    seite.get_by_role("button", name="Speichern").click()
    expect(seite.locator(".erfolg")).to_have_text("Gespeichert.", timeout=10000)
    assert sql("SELECT wert FROM pacht.einstellung WHERE schluessel = 'dokument.ablage';") == [("DB",)]

    # Sonstige Dokumente
    nav.get_by_role("button", name="Sonstige Dokumente").click()
    seite.get_by_label("Höchstgröße (MB) *").fill("30")
    seite.get_by_label("Vorschläge für Bezeichnungen: neuer Eintrag").fill("Bescheid Wasserbehörde")
    seite.keyboard.press("Enter")
    seite.get_by_role("button", name="Speichern").click()
    expect(seite.locator(".erfolg")).to_have_text("Gespeichert.", timeout=10000)
    axe(seite, "Sonstige Dokumente")

    # Texterkennung (im Server-Image vorhanden)
    nav.get_by_role("button", name="Texterkennung").click()
    expect(seite.get_by_text("Eingescannte Verträge werden gelesen und ausgewertet.")).to_be_visible(timeout=10000)
    axe(seite, "Texterkennung")

    # Namenserkennung: Probe reagiert
    nav.get_by_role("button", name="Namenserkennung").click()
    ergebnis = seite.locator(".probe-ergebnis")
    expect(ergebnis).to_contain_text("Angelverein Petri Heil", timeout=10000)
    expect(ergebnis).to_contain_text("Ansprechpartner")
    seite.get_by_label("Eigene Einträge: Vereine, Einrichtungen und Betriebe: neuer Eintrag").fill("Petri Heil")
    seite.keyboard.press("Enter")
    seite.get_by_role("button", name="Speichern").click()
    expect(seite.locator(".erfolg")).to_have_text("Gespeichert.", timeout=10000)
    axe(seite, "Namenserkennung")
    assert "Petri Heil" in sql("SELECT wert FROM pacht.einstellung WHERE schluessel = 'namenserkennung.regeln';")[0][0]

    # Verträge
    nav.get_by_role("button", name="Verträge").click()
    seite.get_by_label("nach Vertragsnummer").check()
    seite.get_by_role("button", name="Speichern").click()
    expect(seite.locator(".erfolg")).to_have_text("Gespeichert.", timeout=10000)
    axe(seite, "Verträge")

    # Vorgänge: Begründungsregel einer Aktion ändern
    nav.get_by_role("button", name="Vorgänge").click()
    code = sql("SELECT code FROM pacht.vorgang_aktionsart WHERE ebene = 'FACHLICH' AND begruendung <> 'PFLICHT' "
               "ORDER BY sortierung, code LIMIT 1;")[0][0]
    seite.get_by_label(f"Begründung {code}").select_option("PFLICHT")
    seite.get_by_role("button", name="1 Änderung(en) speichern").click()
    expect(seite.locator(".erfolg")).to_have_text("1 Änderung(en) gespeichert.", timeout=10000)
    axe(seite, "Vorgänge")
    assert sql("SELECT begruendung FROM pacht.vorgang_aktionsart WHERE code = %s;", code) == [("PFLICHT",)]
    browser.close()
print("Stammdaten Dokumente und Abläufe im Browser: ok")
