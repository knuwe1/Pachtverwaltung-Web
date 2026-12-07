"""
Oberflächentest gemeinsame Grenze (#347) auf dem Wegwerf-Mandanten „e2e-schreiben“: im Bearbeiten von Los 1b unter
„Erweitert“ die Grenze zu Los 2a verschieben (Eckpunkt nach Norden ziehen), Folgen für beide Flächen und Verträge,
Grund ist Pflicht, Speichern beider Flächen; axe-core. Am Ende sind beide Lose wiederhergestellt.
"""
import os
import sys
import urllib.request

import psycopg2
from playwright.sync_api import expect, sync_playwright

from warten import warten

BASIS = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8090"
M = "e2e-schreiben"
DB = dict(host="localhost", port=int(os.environ.get("PACHT_DEMO_DB_PORT", "55436")), dbname="pacht_wegwerf_e2e_schreiben",
          user="pacht_admin", password=os.environ.get("PACHT_DEMO_DB_PASSWORT", "pacht_geheim"))
AXE = urllib.request.urlopen("https://cdn.jsdelivr.net/npm/axe-core@4.10.2/axe.min.js", timeout=30).read().decode()
REGELN = {"runOnly": {"type": "tag", "values": ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]}}


def sql(text: str, *werte):
    conn = psycopg2.connect(**DB)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute("SELECT set_config('pacht.quelle', 'QGIS (Test)', false), set_config('pacht.aenderungsgrund', 'Test', false);")
        cur.execute(text, werte)
        erg = cur.fetchall() if cur.description else None
    conn.close()
    return erg


def anmelden(seite, benutzer, ziel):
    seite.goto(f"{BASIS}{ziel}")
    seite.wait_for_selector("#username", timeout=20000)
    seite.fill("#username", benutzer)
    seite.fill("#password", "demo")
    seite.click("#kc-login")


def axe(seite, name):
    seite.evaluate(AXE)  # über das Debug-Protokoll: nicht von der CSP blockiert (#15)
    v = seite.evaluate("async (r) => (await axe.run(document, r)).violations", REGELN)
    assert not v, f"{name}: " + "; ".join(f"{x['id']} ({len(x['nodes'])}×)" for x in v)


def pixel(seite, x, y):
    px = seite.evaluate("([x, y]) => window.__pachtKarte.getPixelFromCoordinate([x, y])", [x, y])
    box = seite.locator(".karte-flaeche").bounding_box()
    return box["x"] + px[0], box["y"] + px[1]


def ablauf(seite):
    anmelden(seite, "m.muster", f"/{M}/vertraege/PV-2024-001/pachtflaeche/2")
    expect(seite.get_by_role("heading", name="Pachtfläche bearbeiten")).to_be_visible(timeout=20000)
    seite.get_by_text("Erweitert", exact=True).click()
    seite.get_by_role("button", name="Gemeinsame Grenze mit einer Nachbarfläche verschieben …").click()
    expect(seite.get_by_role("heading", name="Gemeinsame Grenze verschieben")).to_be_visible(timeout=10000)
    assert seite.url.endswith(f"/{M}/vertraege/PV-2024-001/pachtflaeche/2/grenze"), seite.url
    nachbarn = seite.get_by_role("group", name="Nachbarfläche")
    expect(nachbarn.get_by_label("Los 2a", exact=False)).to_be_visible(timeout=10000)
    assert nachbarn.get_by_role("radio").count() >= 3  # Los 1a, 2a, 3a (andere Tests können weitere hinterlassen)
    nachbarn.get_by_label("Los 2a", exact=False).check()
    axe(seite, "Gemeinsame Grenze")

    # Eckpunkt oben rechts von Los 1b 20 m nach Norden ziehen (in Los 2a hinein)
    warten(seite, "() => window.__pachtKarte && window.__pachtKarte.getSize()")
    seite.evaluate("() => window.__pachtKarte.getView().fit([405150, 5754960, 405450, 5755220])")
    seite.wait_for_timeout(1500)
    x, y = pixel(seite, 405400, 5755120)
    x2, y2 = pixel(seite, 405400, 5755140)
    seite.mouse.move(x, y)
    seite.mouse.down()
    seite.mouse.move(x2, (y + y2) / 2, steps=5)
    seite.mouse.move(x2, y2, steps=5)
    seite.mouse.up()
    folgen = seite.locator(".vorschau-folgen")
    expect(folgen).to_contain_text("Los 1b", timeout=15000)
    expect(folgen).to_contain_text("Los 2a")
    expect(folgen).to_contain_text("Vertrag PV-2025-002")
    zeilen = folgen.locator("tbody tr")
    assert zeilen.nth(0).inner_text().split("\t")[2].startswith("+") and zeilen.nth(1).inner_text().split("\t")[2].startswith("-"), \
        [zeilen.nth(i).inner_text() for i in range(2)]
    axe(seite, "Gemeinsame Grenze mit Folgen")

    # Grund ist Pflicht, dann beide speichern
    seite.get_by_role("button", name="Beide Flächen speichern").click()
    expect(seite.get_by_role("alert")).to_contain_text("Grund der Änderung")
    seite.get_by_label("Grund der Änderung *").fill("Grenze nach Vermessung (E2E)")
    seite.get_by_role("button", name="Beide Flächen speichern").click()
    expect(seite).to_have_url(f"{BASIS}/{M}/vertraege/PV-2024-001/pachtflaechen", timeout=15000)
    a, b = (float(sql("SELECT flaeche_gis_m2 FROM pacht.pacht_flaeche WHERE id = %s;", i)[0][0]) for i in (2, 3))
    assert 25500 < a < 26500 and abs(a + b - 40000) < 1, (a, b)  # Dreieck ≈ 2.000 m², zusammen unverändert
    assert sql("""SELECT count(*) FROM pacht.fortfuehrung_historie WHERE pacht_flaeche_id IN (2, 3)
                  AND bemerkung = 'Grenze nach Vermessung (E2E)';""")[0][0] == 2


try:
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        ablauf(browser.new_context(viewport={"width": 1440, "height": 900}, locale="de-DE").new_page())
        browser.close()
finally:
    for pid, wkt in ((2, "POLYGON((405200 5755000,405400 5755000,405400 5755120,405200 5755120,405200 5755000))"),
                     (3, "POLYGON((405200 5755120,405400 5755120,405400 5755200,405200 5755200,405200 5755120))")):
        sql("UPDATE pacht.pacht_flaeche SET geom = ST_Multi(ST_GeomFromText(%s, 25832)) WHERE id = %s;", wkt, pid)
    sql("DELETE FROM pacht.fortfuehrung_historie WHERE pacht_flaeche_id IN (2, 3) AND bemerkung = 'Test';")
    sql("DELETE FROM pacht.fortfuehrung_historie WHERE bemerkung = 'Grenze nach Vermessung (E2E)';")
assert sql("SELECT count(*) FROM pacht.fn_vorgang_pruefen();")[0][0] == 0
print("Gemeinsame Grenze im Browser: ok")
