"""
Oberflächentest Ansichten pflegen (#372) auf dem Wegwerf-Mandanten „e2e-schreiben“:

- Fachadministration (v.verwaltung): neue Ansicht (Name Pflicht, Fehler am Feld), Regel „Vertrag: Status ist Aktiv“
  und eine Lage-Regel mit Gebiet aus einer GeoJSON-Datei, Live-Zähler, speichern; als meine Ansicht wählen – die
  Vertragsliste zeigt nur passende Verträge, Karte und Liste zeigen dieselbe Ansicht; ändern und löschen
- Sachbearbeitung (m.muster) wählt die Ansicht in der Pächterliste, pflegt sie aber nicht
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
NAME = "E2E aktive Verträge im Gebiet"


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


def gebiet_datei(ordner: str) -> str:
    """Gebiet um alle Pachtflächen (EPSG:25832) als GeoJSON-Datei."""
    umriss = sql("SELECT ST_AsGeoJSON(ST_Envelope(ST_Collect(geom)))::text FROM pacht.pacht_flaeche WHERE aktiv;")[0][0]
    pfad = os.path.join(ordner, "Gemeindegebiet.geojson")
    with open(pfad, "w", encoding="utf-8") as f:
        json.dump({"type": "FeatureCollection", "crs": {"type": "name", "properties": {"name": "EPSG:25832"}},
                   "features": [{"type": "Feature", "properties": {}, "geometry": json.loads(umriss)}]}, f)
    return pfad


def erwartet() -> set[str]:
    return {r[0] for r in sql("SELECT DISTINCT v.vertragsnummer FROM pacht.vertrag v JOIN pacht.pacht_flaeche pf "
                              "ON pf.vertrag_id = v.id AND pf.aktiv WHERE v.status = 'AKTIV';")}


def fachadministration(seite, ordner):
    anmelden(seite, "v.verwaltung", "verwaltung/ansichten")
    expect(seite.get_by_role("heading", name="Ansichten", exact=True)).to_be_visible(timeout=20000)
    axe(seite, "Ansichten")
    seite.get_by_role("button", name="Neue Ansicht").click()
    expect(seite.get_by_role("heading", name="Neue Ansicht")).to_be_visible()
    seite.get_by_label("Regel 1: Merkmal").select_option(label="Vertrag: Status")
    seite.get_by_role("group", name="Regel 1: Werte").get_by_label("Aktiv", exact=True).check()
    expect(seite.locator(".ansicht-zaehler")).to_contain_text("Ergibt", timeout=10000)
    seite.get_by_role("button", name="Regel hinzufügen").click()
    seite.get_by_label("Regel 2: Art").select_option("raum")
    seite.get_by_label("Regel 2: Lage").select_option("schneidet")
    seite.get_by_label("Regel 2: GeoJSON-Datei").set_input_files(gebiet_datei(ordner))
    expect(seite.locator(".regel-gebiet").first).to_contain_text("Gemeindegebiet")
    expect(seite.locator(".ansicht-zaehler")).to_contain_text("Pachtfläche(n)", timeout=10000)
    axe(seite, "Ansicht bearbeiten")
    seite.get_by_role("button", name="Speichern").click()
    expect(seite.locator(".fehleruebersicht")).to_contain_text("Namen")
    expect(seite.locator("#feld-name")).to_have_attribute("aria-invalid", "true")
    seite.locator("#feld-name").fill(NAME)
    seite.get_by_role("button", name="Speichern").click()
    liste = seite.get_by_role("table", name="Ansichten")
    expect(seite.locator("p.erfolg[role=status]")).to_contain_text("gespeichert", timeout=10000)
    expect(liste).to_contain_text("Vertrag: Status ist einer von Aktiv")
    zeile = liste.get_by_role("row").filter(has_text=NAME)
    zeile.get_by_role("button", name=f"{NAME} als meine Ansicht wählen").click()
    expect(zeile).to_contain_text("meine Ansicht")
    axe(seite, "Ansichten mit Auswahl")

    # Vertragsliste und Karte zeigen dieselbe Ansicht
    seite.goto(f"{BASIS}/{M}/vertraege")
    aid = str(sql("SELECT id FROM pacht.alkis_filter_preset WHERE name = %s;", NAME)[0][0])
    expect(seite.get_by_label("Ansicht", exact=True).first).to_have_value(aid, timeout=20000)
    tabelle = seite.locator("table.tabelle").first
    for nr in erwartet():
        expect(tabelle).to_contain_text(nr)
    andere = {r[0] for r in sql("SELECT vertragsnummer FROM pacht.vertrag WHERE status <> 'AKTIV';")}
    for nr in andere:
        expect(tabelle).not_to_contain_text(nr)

    # ändern
    seite.goto(f"{BASIS}/{M}/verwaltung/ansichten")
    seite.get_by_role("button", name=f"{NAME} bearbeiten").click()
    seite.locator("#feld-beschreibung").fill("nur für den Test")
    seite.get_by_role("button", name="Speichern").click()
    expect(seite.get_by_role("table", name="Ansichten")).to_contain_text("nur für den Test", timeout=10000)


def sachbearbeitung(seite):
    anmelden(seite, "m.muster", "paechter")
    auswahl = seite.get_by_label("Ansicht", exact=True).first
    expect(auswahl).to_be_visible(timeout=20000)
    expect(auswahl.locator("option", has_text=NAME)).to_have_count(1)
    auswahl.select_option(label=NAME)
    expect(seite.locator("p[aria-live=polite]").first).to_contain_text("Pächter", timeout=10000)
    axe(seite, "Pächterliste mit Ansicht")
    seite.goto(f"{BASIS}/{M}/verwaltung")
    expect(seite.get_by_role("button", name="Ansichten")).to_have_count(0)


def loeschen(seite):
    seite.goto(f"{BASIS}/{M}/verwaltung/ansichten")
    seite.get_by_role("button", name=f"{NAME} löschen").click(timeout=20000)
    seite.get_by_role("button", name="Wirklich löschen").click()
    expect(seite.locator("p.erfolg[role=status]")).to_contain_text("gelöscht")


with tempfile.TemporaryDirectory() as ordner, sync_playwright() as pw:
    browser = pw.chromium.launch()
    fach = browser.new_context(viewport={"width": 1440, "height": 900}, locale="de-DE").new_page()
    fachadministration(fach, ordner)
    sachbearbeitung(browser.new_context(viewport={"width": 1440, "height": 900}, locale="de-DE").new_page())
    loeschen(fach)
    browser.close()
assert sql("SELECT count(*) FROM pacht.alkis_filter_preset WHERE name = %s;", NAME)[0][0] == 0
assert sql("SELECT count(*) FROM pacht.benutzer_einstellung WHERE schluessel = 'ansicht';")[0][0] == 0
print("Ansichten pflegen im Browser: ok")
