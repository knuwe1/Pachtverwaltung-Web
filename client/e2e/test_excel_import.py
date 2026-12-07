"""
Oberflächentest Excel-Import (#368) auf dem Wegwerf-Mandanten „e2e-schreiben“ (make web-e2e legt ihn an und entfernt
ihn wieder): Fachadministration (v.verwaltung) lädt die Demo-Tabelle hoch (erfundene Namen, Flurstücke von
Musterstadt – dieselbe wie server/tests/daten/excel_musterstadt.csv), prüft Bereich und Spalten, startet den Prüflauf
(2 grün, 3 gelb, 2 rot), filtert, ergänzt den Bestand und lädt die Nacharbeitsliste. Sachbearbeitung sieht den Import
nicht. axe-core ohne Befund.
"""
import os
import sys
import tempfile
import urllib.request

import psycopg2
from playwright.sync_api import expect, sync_playwright

BASIS = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8090"
M = "e2e-schreiben"
DB = dict(host="localhost", port=int(os.environ.get("PACHT_DEMO_DB_PORT", "55436")), dbname="pacht_wegwerf_e2e_schreiben",
          user="pacht_admin", password=os.environ.get("PACHT_DEMO_DB_PASSWORT", "pacht_geheim"))
AXE = urllib.request.urlopen("https://cdn.jsdelivr.net/npm/axe-core@4.10.2/axe.min.js", timeout=30).read().decode()
REGELN = {"runOnly": {"type": "tag", "values": ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]}}
TABELLE = """Pachtliste Musterstadt (Demodaten, erfunden);;;;;;;;;
Stand 01.11.2026;;;;;;;;;
;;;;;;;;;
Name;Buchungszeichen;Bezeichnung;Nutzung;Flurst.-Nr.;Größe (Ar);Pacht/Ar;Pachtzins;Pacht ab;Bemerkung
Grüner Hof GbR;1001;Westacker;Acker;101;300;0,70;210,00;01.10.2024;
Bauer Anna;1002;Mittelfeld Süd;Grünland;102;240;0,50;120,00;01.01.2025;
Bauer Anna;1002;Mittelfeld Nord;Grünland;102;160;0,50;80,00;01.01.2025;
Musterverein e.V.;1003;Ostwiese;Wiese;103/2 + 103/3;300;0,40;120,00;2023;
???;;Nordacker;Acker;104;100;;;;Pächter unklar
Schmidt Paul;1005;Am Bach;Acker;999;10;1,00;10,00;01.01.2024;
Lehmann Eva;1006;Nordacker;Acker;104;125;0,60;;01.04.2025;ab 01.04.2025
"""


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
    assert not v, f"{name}: " + "; ".join(f"{x['id']} ({len(x['nodes'])}×: "
                                          + ", ".join(str(n["target"]) + " " + (n.get("failureSummary") or "")[:160]
                                                      for n in x["nodes"][:3]) + ")" for x in v)


def sachbearbeitung(seite):
    anmelden(seite, "m.muster", "verwaltung/excel-import")
    expect(seite.get_by_role("navigation", name="Stammdaten")).to_be_visible(timeout=20000)
    expect(seite.get_by_role("button", name="Excel-Import")).to_have_count(0)
    expect(seite.get_by_role("heading", name="Excel-Import")).to_have_count(0)


def fachadministration(seite, pfad):
    anmelden(seite, "v.verwaltung", "verwaltung/excel-import")
    expect(seite.get_by_role("heading", name="Excel-Import", exact=True)).to_be_visible(timeout=20000)
    axe(seite, "Excel-Import")
    seite.get_by_label("Tabelle (.xlsx, .ods, .csv)").set_input_files(pfad)
    expect(seite.get_by_label("Erste Datenzeile")).to_have_value("5", timeout=20000)
    expect(seite.get_by_label("Letzte Datenzeile")).to_have_value("11")
    expect(seite.get_by_label("Flurstück", exact=True)).to_have_value("4")
    expect(seite.get_by_label("ALKIS-Präfix")).to_have_value("051245-003-")
    seite.get_by_label("Präfix der Vertragsnummern").fill("E2E-IMP")
    axe(seite, "Bereich und Spalten")
    seite.get_by_role("button", name="Prüflauf starten").click()
    ergebnis = seite.locator("section[aria-labelledby=excel-pruefung]")
    expect(ergebnis).to_contain_text("2 direkt übernehmbar", timeout=60000)
    expect(ergebnis).to_contain_text("3 mit Nacharbeit")
    expect(ergebnis).to_contain_text("2 nicht übernehmbar")
    seite.get_by_role("group", name="Zeilen filtern").get_by_role("button", name="rot").click()
    expect(ergebnis.get_by_role("table", name="Zeilen der Tabelle").locator("tbody tr")).to_have_count(2)
    expect(ergebnis).to_contain_text("Pächter unbekannt")
    axe(seite, "Prüflauf")
    with seite.expect_download(timeout=30000) as dl:
        seite.get_by_role("button", name="Nacharbeitsliste (CSV)").click()
    assert dl.value.suggested_filename.endswith(".csv")
    seite.get_by_label("Präfix neuer Pächternummern").fill("E2E-P-")
    seite.get_by_role("button", name="5 Zeilen übernehmen").click()
    fertig = seite.locator("section[aria-labelledby=excel-ergebnis]")
    expect(fertig).to_contain_text("5 Verträge", timeout=120000)
    expect(fertig).to_contain_text("Die Prüfkette der Vorgänge ist in Ordnung.")
    expect(fertig.get_by_role("link", name="E2E-IMP-Z006")).to_have_attribute("href", f"/{M}/vertraege/E2E-IMP-Z006")
    axe(seite, "Import fertig")


with tempfile.TemporaryDirectory() as ordner:
    pfad = os.path.join(ordner, "Pachtliste_Musterstadt.csv")
    with open(pfad, "w", encoding="utf-8") as f:
        f.write(TABELLE)
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        sachbearbeitung(browser.new_context(viewport={"width": 1440, "height": 900}, locale="de-DE").new_page())
        fachadministration(browser.new_context(viewport={"width": 1440, "height": 900}, locale="de-DE",
                                               accept_downloads=True).new_page(), pfad)
        browser.close()
assert sql("SELECT count(*) FROM pacht.vertrag WHERE vertragsnummer LIKE 'E2E-IMP-%%';")[0][0] == 5
assert sql("SELECT count(*) FROM pacht.partei WHERE partei_nr LIKE 'E2E-P-%%';")[0][0] == 4
assert sql("SELECT count(*) FROM pacht.fn_vorgang_pruefen();")[0][0] == 0
print("Excel-Import im Browser: ok")
