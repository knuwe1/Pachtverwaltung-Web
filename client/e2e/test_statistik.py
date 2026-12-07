"""
Oberflächentest Statistik (#374) auf dem Wegwerf-Mandanten „e2e-schreiben“:

- Fachadministration (v.verwaltung): eigene Auswertung im Baukasten (Titel Pflicht, Fehler am Feld), Vorschau,
  speichern, im Katalog öffnen; SQL mit Schreibversuch wird abgelehnt; Stichtag speichern; Kartenthema mit Legende
- Sachbearbeitung (m.muster): Export als Excel, Statistikbericht als PDF (Worker), keine Pflege
axe-core ohne Befund.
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
TITEL = "E2E Verträge je Status"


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


def fachadministration(seite):
    anmelden(seite, "v.verwaltung", "auswertungen/eigene")
    expect(seite.get_by_role("heading", name="Eigene Auswertungen")).to_be_visible(timeout=20000)
    axe(seite, "Eigene Auswertungen")
    seite.get_by_role("button", name="Neue Auswertung").click()
    expect(seite.get_by_role("heading", name="Neue Auswertung")).to_be_visible()
    seite.get_by_label("Gruppieren nach").select_option(label="Status")
    seite.get_by_role("button", name="Vorschau").click()
    vorschau = seite.locator(".auswertung-ergebnis").last
    expect(vorschau.get_by_role("table")).to_be_visible(timeout=15000)
    expect(vorschau.get_by_role("table")).to_contain_text("Aktiv")
    axe(seite, "Auswertung bearbeiten mit Vorschau")
    seite.get_by_role("button", name="Speichern").click()
    expect(seite.locator(".fehleruebersicht")).to_contain_text("Titel")
    expect(seite.locator("#feld-titel")).to_have_attribute("aria-invalid", "true")
    seite.locator("#feld-titel").fill(TITEL)
    seite.get_by_role("button", name="Speichern").click()
    expect(seite.locator("p.erfolg[role=status]")).to_contain_text("gespeichert", timeout=15000)
    liste = seite.get_by_role("table", name="Eigene Auswertungen")
    expect(liste).to_contain_text("gruppiert nach Status")
    # SQL mit Schreibversuch
    seite.get_by_role("button", name="Neue Auswertung").click()
    seite.get_by_label("SQL-Abfrage (nur lesend)").check()
    seite.locator("#feld-sql_text").fill("DELETE FROM pacht.einstellung")
    seite.get_by_role("button", name="Vorschau").click()
    expect(seite.get_by_role("alert")).to_contain_text("SELECT", timeout=10000)
    seite.get_by_role("button", name="Abbrechen").click()
    # im Katalog öffnen
    liste.get_by_role("button", name=TITEL, exact=True).click()
    expect(seite.get_by_role("heading", name=TITEL)).to_be_visible(timeout=15000)
    expect(seite.get_by_role("table", name=TITEL)).to_contain_text("Summe")

    # Stichtag
    seite.get_by_role("tab", name="Kennzahlen").click()
    seite.get_by_role("button", name="Kennzahlen von heute als Stichtag speichern").click()
    expect(seite.locator("p.erfolg[role=status]")).to_contain_text("Stichtag", timeout=10000)
    expect(seite.get_by_role("table", name="Gespeicherte Stichtage")).to_contain_text("(v.verwaltung)")
    axe(seite, "Kennzahlen mit Stichtagen")

    # Kartenthema
    seite.get_by_role("tab", name="Kartenthemen").click()
    seite.get_by_role("radio", name="Pachtflächen nach Pachtpreis").check()
    legende = seite.get_by_role("table", name="Legende: Pachtflächen nach Pachtpreis")
    expect(legende).to_contain_text("ohne Pachtangabe", timeout=15000)
    expect(legende.locator("tfoot")).to_contain_text("Summe")
    expect(seite.locator(".themen-karte canvas").first).to_be_visible(timeout=15000)
    axe(seite, "Kartenthemen")


def sachbearbeitung(seite):
    anmelden(seite, "m.muster", "auswertungen/auswertung/flaeche_nutzungsart")
    expect(seite.get_by_role("tab", name="Eigene Auswertungen")).to_have_count(0, timeout=20000)
    expect(seite.get_by_role("table", name="Fläche nach Nutzungsart")).to_be_visible(timeout=20000)
    with seite.expect_download() as d:
        seite.get_by_role("button", name="Excel (XLSX)").click()
    assert d.value.suggested_filename.startswith("Statistik_") and d.value.suggested_filename.endswith(".xlsx")
    seite.get_by_role("button", name="Statistikbericht (PDF) …").click()
    expect(seite.get_by_role("heading", name="Statistikbericht (PDF)")).to_be_visible(timeout=15000)
    expect(seite.get_by_label(TITEL)).to_be_visible()
    seite.get_by_label(TITEL).check()
    axe(seite, "Statistikbericht")
    seite.get_by_role("button", name="Bericht erstellen").click()
    knopf = seite.get_by_role("button", name="PDF herunterladen")
    expect(knopf).to_be_visible(timeout=90000)
    with seite.expect_download() as d:
        knopf.click()
    assert d.value.suggested_filename.startswith("Statistikbericht_") and d.value.suggested_filename.endswith(".pdf")
    with open(d.value.path(), "rb") as f:
        assert f.read(5) == b"%PDF-"


with sync_playwright() as pw:
    browser = pw.chromium.launch()
    fachadministration(browser.new_context(viewport={"width": 1440, "height": 900}, locale="de-DE").new_page())
    sachbearbeitung(browser.new_context(viewport={"width": 1440, "height": 900}, locale="de-DE",
                                        accept_downloads=True).new_page())
    browser.close()
assert sql("SELECT count(*) FROM pacht.statistik_auswertung WHERE titel = %s;", TITEL)[0][0] == 1
print("Statistik im Browser: ok")
