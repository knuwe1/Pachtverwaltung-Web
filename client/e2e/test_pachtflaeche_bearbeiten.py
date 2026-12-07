"""
Oberflächentest Pachtfläche bearbeiten (#335) auf dem Wegwerf-Mandanten „e2e-schreiben“ (make web-e2e legt ihn an und
entfernt ihn wieder): Los 1b neu abschneiden (Linie zeichnen, Teil in der Liste wählen), Folgen, Grund ist Pflicht,
Speichern; danach Losangaben ändern, während „im Plugin“ geändert wird → Konfliktansicht; axe-core. Am Ende wird
Los 1b wiederhergestellt.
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
    anmelden(seite, "m.muster", f"/{M}/vertraege/PV-2024-001/pachtflaechen")
    seite.get_by_role("button", name="Los 1b - Mittelacker Süd (Teilfläche Flst. 102) bearbeiten").click(timeout=20000)
    expect(seite.get_by_role("heading", name="Pachtfläche bearbeiten")).to_be_visible(timeout=10000)
    assert seite.url.endswith(f"/{M}/vertraege/PV-2024-001/pachtflaeche/2"), seite.url
    expect(seite.get_by_text("Noch keine Bearbeitung des Umrisses.")).to_be_visible()
    axe(seite, "Bearbeiten")

    # Neu abschneiden: senkrechte Linie bei x = 405300 von außen nach außen
    seite.get_by_role("button", name="Neu abschneiden").click()
    warten(seite, "() => window.__pachtKarte && window.__pachtKarte.getSize()")
    seite.evaluate("() => window.__pachtKarte.getView().fit([405150, 5754960, 405450, 5755220])")
    seite.wait_for_timeout(1500)
    x, y = pixel(seite, 405300, 5754985)
    seite.mouse.click(x, y)
    seite.wait_for_timeout(300)
    # Ende außerhalb von Los 1b, in Los 2a (das zählt als „außen“: andere Pachtfläche)
    x2, y2 = pixel(seite, 405300, 5755160)
    seite.mouse.dblclick(x2, y2)
    teile = seite.get_by_role("group", name="Teile – welche gehören zur Pachtfläche?")
    expect(teile.get_by_role("checkbox")).to_have_count(2, timeout=10000)
    teile.get_by_role("checkbox").first.check()
    # Mausklicks liegen auf ganzen Pixeln: die Linie ist nicht ganz senkrecht, die Hälften etwa 12.000 m²
    expect(seite.get_by_text("Neue Fläche:", exact=False)).to_be_visible(timeout=10000)
    folgen = seite.locator(".vorschau-folgen")
    expect(folgen.get_by_role("table", name="Folgen beim Speichern")).to_be_visible(timeout=10000)
    expect(folgen).to_contain_text("Pachtzins des Loses")
    axe(seite, "Abschneiden mit Folgen")

    # Grund ist Pflicht
    seite.get_by_role("button", name="Speichern (1)").click()
    expect(seite.get_by_role("alert")).to_contain_text("Grund der Änderung")
    expect(seite.get_by_label("Grund der Änderung *")).to_be_focused()
    seite.get_by_label("Grund der Änderung *").fill("Grenze an Feldweg angepasst (E2E)")
    seite.get_by_role("button", name="Speichern (1)").click()
    expect(seite).to_have_url(f"{BASIS}/{M}/vertraege/PV-2024-001/pachtflaechen", timeout=10000)
    r = sql("SELECT flaeche_gis_m2, pachtzins_berechnet_eur FROM pacht.pacht_flaeche WHERE id = 2;")[0]
    assert 11900 < float(r[0]) < 12100 and float(r[1]) == round(float(r[0]) / 10000 * 380, 2), r
    expect(seite.locator(".lose")).to_contain_text(f"{round(float(r[0])):,} m²".replace(",", "."))

    # Losangaben ändern, während „im Plugin“ geändert wird → Konflikt
    seite.get_by_role("button", name="Los 1b - Mittelacker Süd (Teilfläche Flst. 102) bearbeiten").click()
    expect(seite.locator("table").filter(has_text="Grenze an Feldweg angepasst (E2E)")).to_be_visible(timeout=10000)
    seite.get_by_label("Auflagen").fill("5 m Randstreifen")
    sql("UPDATE pacht.pacht_flaeche SET auflagen = 'Kein Umbruch' WHERE id = 2;")
    seite.get_by_label("Grund der Änderung *").fill("Auflage ergänzt (E2E)")
    seite.get_by_role("button", name="Speichern (1)").click()
    konflikt = seite.get_by_role("alertdialog", name="Inzwischen geändert")
    expect(konflikt).to_be_visible(timeout=10000)
    axe(seite, "Konflikt")
    konflikt.get_by_role("button", name="Meine Änderung trotzdem speichern").click()
    expect(seite).to_have_url(f"{BASIS}/{M}/vertraege/PV-2024-001/pachtflaechen", timeout=10000)
    assert sql("SELECT auflagen FROM pacht.pacht_flaeche WHERE id = 2;")[0][0] == "5 m Randstreifen"


try:
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        ablauf(browser.new_context(viewport={"width": 1440, "height": 900}, locale="de-DE").new_page())
        browser.close()
finally:
    sql("""UPDATE pacht.pacht_flaeche SET auflagen = NULL, geom = ST_Multi(ST_GeomFromText(
             'POLYGON((405200 5755000,405400 5755000,405400 5755120,405200 5755120,405200 5755000))', 25832))
           WHERE id = 2;""")
assert sql("SELECT count(*) FROM pacht.fn_vorgang_pruefen();")[0][0] == 0
print("Pachtfläche bearbeiten im Browser: ok")
