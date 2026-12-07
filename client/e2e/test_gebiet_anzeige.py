"""
Oberflächentest Gebiet in der Karte (#389) auf dem Wegwerf-Mandanten „e2e-schreiben“:

- Räumliche Abfrage: GeoJSON ohne Angabe zum Koordinatensystem (gilt als WGS 84) → Vorschau verlangt, das
  Koordinatensystem zu prüfen; Koordinatensystem EPSG:25832 wählen → Vorschau mit Karte („Passt die Lage?“); übernehmen → Karte und
  Teileliste (Fläche, Linie), Teil hervorheben; auswerten → Ergebniskarte mit Gebiet und Legende
- Ansichten: Lage-Regel mit GeoJSON-Gebiet → „Gebiet in der Karte zeigen“
axe-core ohne Befund.
"""
import json
import os
import sys
import tempfile
import urllib.request

from playwright.sync_api import expect, sync_playwright

BASIS = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8090"
M = "e2e-schreiben"
AXE = urllib.request.urlopen("https://cdn.jsdelivr.net/npm/axe-core@4.10.2/axe.min.js", timeout=30).read().decode()
REGELN = {"runOnly": {"type": "tag", "values": ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]}}

ZONEN = {"type": "FeatureCollection", "features": [
    {"type": "Feature", "properties": {"name": "Zone West"},
     "geometry": {"type": "Polygon", "coordinates": [[[404980, 5754980], [405210, 5754980], [405210, 5755170],
                                                      [404980, 5755170], [404980, 5754980]]]}},
    {"type": "Feature", "properties": {"name": "Zone Ost"},
     "geometry": {"type": "Polygon", "coordinates": [[[405250, 5754980], [405450, 5754980], [405450, 5755100],
                                                      [405250, 5755100], [405250, 5754980]]]}},
    {"type": "Feature", "properties": {"name": "Mühlbach"},
     "geometry": {"type": "LineString", "coordinates": [[404950, 5755250], [405500, 5755250]]}}]}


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


def abfrage(seite, ordner):
    ohne_kbs = os.path.join(ordner, "Zonen.geojson")
    with open(ohne_kbs, "w", encoding="utf-8") as f:
        json.dump(ZONEN, f)
    anmelden(seite, "m.muster", "flurstuecke/abfrage")
    expect(seite.get_by_role("heading", name="Räumliche Abfrage", exact=True)).to_be_visible(timeout=20000)
    seite.get_by_label("Gebietsdatei").set_input_files(ohne_kbs)
    vorschau = seite.locator(".raum-vorschau")
    expect(vorschau).to_contain_text("Koordinatensystem prüfen", timeout=15000)
    expect(vorschau.locator("canvas")).to_have_count(0)
    seite.get_by_label("Koordinatensystem").select_option("25832")
    expect(vorschau).to_contain_text("3 Objekt(e) in EPSG:25832", timeout=15000)
    expect(vorschau).to_contain_text("Passt die Lage?")
    expect(vorschau.locator("canvas").first).to_be_visible(timeout=15000)
    axe(seite, "Vorschau der Gebietsdatei")

    seite.get_by_role("button", name="Gebiet übernehmen").click()
    expect(seite.locator("p.erfolg[role=status]")).to_contain_text("übernommen", timeout=10000)
    expect(vorschau).to_have_count(0)
    teile = seite.get_by_role("table", name="Teile des Gebiets")
    expect(teile.locator("tbody tr")).to_have_count(3)
    expect(teile).to_contain_text("Mühlbach")
    expect(teile).to_contain_text("Linie")
    expect(teile).to_contain_text("4,37 ha")  # Zone West 230 × 190 m
    expect(seite.locator(".raum-gebiet-karte canvas").first).to_be_visible(timeout=15000)
    knopf = seite.get_by_role("button", name="Zone Ost in der Karte hervorheben")
    knopf.click()
    expect(knopf).to_have_attribute("aria-pressed", "true")
    axe(seite, "Gebiet mit Teilen")

    seite.get_by_role("button", name="Auswerten").click()
    expect(seite.get_by_role("table", name="Pachtlose im Ergebnis")).to_be_visible(timeout=15000)
    legende = seite.locator(".raum-legende")
    expect(legende).to_contain_text("Gebiet")
    expect(legende).to_contain_text("gefundene Lose")
    expect(legende).to_contain_text("hervorgehobener Teil")
    axe(seite, "Ergebniskarte mit Gebiet")


def ansicht(seite, ordner):
    mit_kbs = os.path.join(ordner, "Zonen25832.geojson")
    with open(mit_kbs, "w", encoding="utf-8") as f:
        json.dump({**ZONEN, "features": ZONEN["features"][:2],
                   "crs": {"type": "name", "properties": {"name": "EPSG:25832"}}}, f)
    anmelden(seite, "v.verwaltung", "verwaltung/ansichten/neu")
    expect(seite.get_by_role("heading", name="Neue Ansicht")).to_be_visible(timeout=20000)
    seite.get_by_label("Regel 1: Art").select_option("raum")
    seite.get_by_label("Regel 1: GeoJSON-Datei").set_input_files(mit_kbs)
    expect(seite.locator(".regel-gebiet").first).to_contain_text("Zonen25832", timeout=10000)
    seite.get_by_role("button", name="Gebiet in der Karte zeigen").click()
    expect(seite.locator(".regel-karte canvas").first).to_be_visible(timeout=15000)
    axe(seite, "Ansicht mit Gebiet in der Karte")


with tempfile.TemporaryDirectory() as ordner, sync_playwright() as pw:
    browser = pw.chromium.launch()
    abfrage(browser.new_context(viewport={"width": 1440, "height": 900}, locale="de-DE").new_page(), ordner)
    ansicht(browser.new_context(viewport={"width": 1440, "height": 900}, locale="de-DE").new_page(), ordner)
    browser.close()
print("Gebiet in der Karte im Browser: ok")
