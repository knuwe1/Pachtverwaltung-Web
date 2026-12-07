"""
Oberflächentest räumliche Abfrage (#373) auf dem Wegwerf-Mandanten „e2e-schreiben“:

- Sachbearbeitung (m.muster): Gebiet aus einer GeoJSON-Datei (Namensfeld vorbelegt), Bedingung „höchstens … m entfernt“
  (Fehler am Feld bei leerem Abstand), Ergebnis = Auswertung in PostGIS, Export als XLSX, Aufgabe für die Verträge,
  „In der Vertragsliste zeigen“ (nur diese Verträge, Hinweis mit „Abfrage aufheben“)
- Fachadministration (v.verwaltung): Gebiet für alle speichern (Name Pflicht), als Lage in einer Ansicht wählbar, löschen
axe-core ohne Befund.
"""
import json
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
NAME = "E2E Schutzgebiet"
ABSTAND = 100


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


def gebiet_datei(ordner: str) -> tuple[str, str]:
    """Hülle der ersten Pachtfläche als GeoJSON (EPSG:25832) mit Namensfeld; dazu die Hülle als WKT."""
    umriss, wkt = sql("SELECT ST_AsGeoJSON(ST_Envelope(geom))::text, ST_AsText(ST_Envelope(geom)) "
                      "FROM pacht.pacht_flaeche WHERE aktiv AND geom IS NOT NULL ORDER BY id LIMIT 1;")[0]
    pfad = os.path.join(ordner, "Schutzgebiet.geojson")
    with open(pfad, "w", encoding="utf-8") as f:
        json.dump({"type": "FeatureCollection", "crs": {"type": "name", "properties": {"name": "EPSG:25832"}},
                   "features": [{"type": "Feature", "properties": {"name": "Zone II", "nr": 2},
                                 "geometry": json.loads(umriss)}]}, f)
    return pfad, wkt


def erwartet(wkt: str) -> tuple[int, set[str]]:
    r = sql("SELECT pf.id, v.vertragsnummer FROM pacht.pacht_flaeche pf JOIN pacht.vertrag v ON v.id = pf.vertrag_id "
            "WHERE pf.aktiv AND pf.geom IS NOT NULL AND ST_DWithin(pf.geom, ST_GeomFromText(%s, 25832), %s);",
            wkt, ABSTAND)
    return len(r), {x[1] for x in r}


def gebiet_laden(seite, datei):
    seite.get_by_label("Gebietsdatei").set_input_files(datei)
    expect(seite.get_by_label("Namensfeld")).to_have_value("name", timeout=10000)
    seite.get_by_role("button", name="Gebiet übernehmen").click()
    expect(seite.locator("p.erfolg[role=status]")).to_contain_text("übernommen", timeout=10000)


def sachbearbeitung(seite, datei, wkt):
    anmelden(seite, "m.muster", "flurstuecke")
    seite.get_by_role("button", name="Räumliche Abfrage …").click(timeout=20000)
    expect(seite.get_by_role("heading", name="Räumliche Abfrage", exact=True)).to_be_visible()
    axe(seite, "Räumliche Abfrage")
    expect(seite.get_by_role("button", name="Auswerten")).to_be_disabled()
    gebiet_laden(seite, datei)
    expect(seite.locator(".raum-gebiet")).to_contain_text("Gebiet: Schutzgebiet")
    expect(seite.get_by_role("button", name="Für alle speichern …")).to_have_count(0)  # nur Fachadministration

    seite.get_by_label("höchstens … m vom Gebiet entfernt liegen").check()
    seite.locator("#feld-abstand_m").fill("")
    seite.get_by_role("button", name="Auswerten").click()
    expect(seite.locator(".fehleruebersicht")).to_contain_text("Abstand")
    expect(seite.locator("#feld-abstand_m")).to_have_attribute("aria-invalid", "true")
    seite.locator("#feld-abstand_m").fill(str(ABSTAND))
    seite.get_by_role("button", name="Auswerten").click()

    anzahl, nummern = erwartet(wkt)
    assert anzahl > 0
    ergebnis = seite.locator(".raum-ergebnis")
    expect(ergebnis.locator("p[role=status]")).to_contain_text(f"bis {ABSTAND} m an „Schutzgebiet“", timeout=15000)
    tabelle = seite.get_by_role("table", name="Pachtlose im Ergebnis")
    expect(tabelle.locator("tbody tr")).to_have_count(anzahl)
    for nr in nummern:
        expect(tabelle).to_contain_text(nr)
    expect(tabelle).to_contain_text("Zone II")
    axe(seite, "Räumliche Abfrage mit Ergebnis")

    with seite.expect_download() as d:
        seite.get_by_role("button", name="Excel (XLSX)").click()
    assert d.value.suggested_filename == "Abfrage_Schutzgebiet.xlsx"

    # Aufgabe für die Verträge: „Neue Aufgabe“ mit der Auswahl (nicht speichern)
    seite.get_by_role("button", name="Aufgabe für die Verträge …").click()
    expect(seite.get_by_role("heading", name="Neue Aufgabe")).to_be_visible(timeout=10000)
    expect(seite.get_by_text(f"mit Pachtlosen bis {ABSTAND} m an „Schutzgebiet“")).to_be_visible()

    # Vertragsliste nach der Abfrage
    seite.goto(f"{BASIS}/{M}/flurstuecke/abfrage")
    gebiet_laden(seite, datei)
    seite.get_by_label("höchstens … m vom Gebiet entfernt liegen").check()
    seite.locator("#feld-abstand_m").fill(str(ABSTAND))
    seite.get_by_role("button", name="Auswerten").click()
    seite.get_by_role("button", name="In der Vertragsliste zeigen").click(timeout=15000)
    expect(seite.locator(".raum-filter")).to_contain_text("Räumliche Abfrage", timeout=15000)
    liste = seite.locator("table.tabelle").first
    for nr in nummern:
        expect(liste).to_contain_text(nr)
    andere = {r[0] for r in sql("SELECT vertragsnummer FROM pacht.vertrag WHERE vertragsnummer <> ALL(%s);", list(nummern))}
    for nr in andere:
        expect(liste).not_to_contain_text(nr)
    axe(seite, "Vertragsliste nach räumlicher Abfrage")
    seite.get_by_role("button", name="Abfrage aufheben").click()
    expect(seite.locator(".raum-filter")).to_have_count(0)
    if andere:
        expect(liste).to_contain_text(sorted(andere)[0], timeout=10000)


def fachadministration(browser, datei):
    seite = browser.new_context(viewport={"width": 1440, "height": 900}, locale="de-DE").new_page()
    anmelden(seite, "v.verwaltung", "flurstuecke/abfrage")
    expect(seite.get_by_role("heading", name="Räumliche Abfrage", exact=True)).to_be_visible(timeout=20000)
    gebiet_laden(seite, datei)
    seite.get_by_role("button", name="Für alle speichern …").click()
    seite.get_by_role("form", name="Gebiet speichern").get_by_role("button", name="Speichern").click()
    expect(seite.locator(".fehleruebersicht")).to_contain_text("Namen")
    expect(seite.locator("#feld-name")).to_have_attribute("aria-invalid", "true")
    seite.locator("#feld-name").fill(NAME)
    seite.get_by_role("form", name="Gebiet speichern").get_by_role("button", name="Speichern").click()
    expect(seite.locator("p.erfolg[role=status]")).to_contain_text("gespeichert", timeout=10000)
    expect(seite.locator(".raum-gebiet")).to_contain_text(f"Gebiet: {NAME}")
    axe(seite, "Gebiet gespeichert")

    # als Lage in einer Ansicht (in einem zweiten Fenster, ohne zu speichern)
    ansicht = seite.context.new_page()
    ansicht.goto(f"{BASIS}/{M}/verwaltung/ansichten")
    ansicht.get_by_role("button", name="Neue Ansicht").click(timeout=20000)
    ansicht.get_by_label("Regel 1: Art").select_option("raum")
    ansicht.get_by_label("Regel 1: Gespeichertes Gebiet").select_option(label=NAME)
    expect(ansicht.locator(".regel-gebiet").first).to_contain_text(NAME, timeout=10000)
    expect(ansicht.locator(".ansicht-zaehler")).to_contain_text("Pachtfläche(n)", timeout=10000)
    ansicht.close()

    # gespeichertes Gebiet wählen und löschen
    seite.goto(f"{BASIS}/{M}/flurstuecke/abfrage")
    seite.get_by_role("radio", name="Gespeichertes Gebiet").check(timeout=20000)
    seite.locator("#raum-gespeichert").select_option(index=1)
    expect(seite.locator(".raum-gebiet")).to_contain_text(NAME, timeout=10000)
    seite.get_by_role("button", name="Gespeichertes Gebiet löschen").click()
    expect(seite.locator("p.erfolg[role=status]")).to_contain_text("gelöscht", timeout=10000)


with tempfile.TemporaryDirectory() as ordner, sync_playwright() as pw:
    datei, umriss = gebiet_datei(ordner)
    browser = pw.chromium.launch()
    sachbearbeitung(browser.new_context(viewport={"width": 1440, "height": 900}, locale="de-DE",
                                        accept_downloads=True).new_page(), datei, umriss)
    fachadministration(browser, datei)
    browser.close()
assert sql("SELECT count(*) FROM pacht.gebiet WHERE gespeichert;")[0][0] == 0
print("Räumliche Abfrage im Browser: ok")
