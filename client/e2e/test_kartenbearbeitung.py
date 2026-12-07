"""
Oberflächentest Kartenbearbeitung (#333) auf dem Wegwerf-Mandanten „e2e-schreiben“ (make web-e2e legt ihn an und
entfernt ihn wieder): Fläche messen und prüfen mit Fangen – jede Ecke 3 px neben dem Ziel muss exakt treffen, auch an
einem Kantenschnittpunkt, der kein Stützpunkt ist (dafür legt der Test eine kleine Pachtfläche über die Grenze von
Flst. 101 und 104 und entfernt sie am Ende); Rückgängig/Wiederholen per Knopf und Tastatur, Esc, Prüfung, axe-core.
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
        cur.execute("SELECT set_config('pacht.quelle', 'QGIS (Test)', false);")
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


def pixel(seite, x, y):
    """Bildschirmposition einer Koordinate (Seite)."""
    px = seite.evaluate("([x, y]) => window.__pachtKarte.getPixelFromCoordinate([x, y])", [x, y])
    box = seite.locator(".karte-flaeche").bounding_box()
    return box["x"] + px[0], box["y"] + px[1]


def klick(seite, x, y, versatz=(3, -3)):
    px, py = pixel(seite, x, y)
    seite.mouse.click(px + versatz[0], py + versatz[1])
    seite.wait_for_timeout(250)


def entwurf(seite):
    return seite.evaluate("""() => {
        const l = window.__pachtKarte.getLayers().getArray().find((x) => x.getZIndex() === 50);
        const f = l && l.getSource().getFeatures()[0];
        return f ? f.getGeometry().getCoordinates() : null; }""")


def axe(seite, name):
    seite.evaluate(AXE)  # über das Debug-Protokoll: nicht von der CSP blockiert (#15)
    v = seite.evaluate("async (r) => (await axe.run(document, r)).violations", REGELN)
    assert not v, f"{name}: " + "; ".join(f"{x['id']} ({len(x['nodes'])}×)" for x in v)


# Flst. 104 (frei), Ecken in EPSG:25832
ECKEN = [(405000, 5755150), (405150, 5755150), (405150, 5755300), (405000, 5755300)]
# Hilfsfläche über der Grenze Flst. 101/104 (y = 5755150): ihre senkrechten Kanten schneiden die Flurstücksgrenze bei
# x = 405100 und x = 405130 – dort hat weder das Flurstück noch die Pachtfläche einen Stützpunkt
HILFSFLAECHE = "POLYGON((405100 5755140,405130 5755140,405130 5755160,405100 5755160,405100 5755140))"


def ablauf(seite):
    anmelden(seite, "m.muster", f"/{M}/flurstuecke")
    seite.get_by_role("button", name="Fläche messen und prüfen …").click(timeout=20000)
    assert seite.url.endswith(f"/{M}/flurstuecke/messen"), seite.url
    expect(seite.get_by_role("heading", name="Fläche messen und prüfen")).to_be_visible()
    leiste = seite.get_by_role("toolbar", name="Zeichnen")
    expect(leiste).to_contain_text("Fläche Punkt für Punkt zeichnen.")
    warten(seite, "() => window.__pachtKarte && window.__pachtKarte.getSize()")
    seite.evaluate("() => window.__pachtKarte.getView().fit([404980, 5754980, 405620, 5755320])")
    seite.wait_for_timeout(1500)  # Ausschnitt laden (Fangen)
    axe(seite, "Messen")

    # Esc bricht ab
    klick(seite, *ECKEN[0])
    klick(seite, *ECKEN[1])
    expect(leiste).to_contain_text("Esc bricht ab")
    seite.keyboard.press("Escape")
    expect(leiste).to_contain_text("Fläche Punkt für Punkt zeichnen.")
    assert entwurf(seite) is None

    # Flst. 104 nachzeichnen, jede Ecke 3 px daneben; Klick auf den ersten Punkt schließt die Fläche
    for x, y in ECKEN:
        klick(seite, x, y)
    klick(seite, *ECKEN[0])
    ring = entwurf(seite)[0]
    assert [tuple(p) for p in ring[:4]] == ECKEN, ring  # exakt gefangen
    pruefung = seite.locator(".pruefung")
    expect(pruefung).to_contain_text("22.500,00 m²", timeout=10000)
    expect(pruefung).to_contain_text("104: ganz")
    expect(pruefung).to_contain_text("E2E Fangen")  # überlappt die Hilfsfläche
    axe(seite, "Prüfung")

    # Rückgängig (Knopf) entfernt die Fläche, Wiederholen (Strg+Y) holt sie zurück
    leiste.get_by_role("button", name="Rückgängig").click()
    assert entwurf(seite) is None
    expect(seite.get_by_text("Noch keine Fläche gezeichnet.")).to_be_visible()
    seite.locator("h1").click()  # Fokus aus der Leiste
    seite.keyboard.press("Control+y")
    assert [tuple(p) for p in entwurf(seite)[0][:4]] == ECKEN
    expect(pruefung).to_contain_text("22.500,00 m²", timeout=10000)

    # Neu beginnen; obere Hälfte der Hilfsfläche – zwei Ecken an Kantenschnittpunkten (kein Stützpunkt, nur aus dem
    # räumlichen Index), zwei an Stützpunkten der Hilfsfläche
    leiste.get_by_role("button", name="Neu beginnen").click()
    assert entwurf(seite) is None
    # weiter hineinzoomen: die Ecken liegen nur 10 m auseinander (sonst schließt der Klick nahe am Start die Fläche)
    seite.evaluate("() => window.__pachtKarte.getView().fit([405060, 5755110, 405170, 5755200])")
    seite.wait_for_timeout(800)
    punkte = [(405100, 5755150), (405130, 5755150), (405130, 5755160), (405100, 5755160)]
    for x, y in punkte:
        klick(seite, x, y, versatz=(2, 3))
    klick(seite, *punkte[0], versatz=(2, 3))
    ring = entwurf(seite)[0]
    assert [tuple(p) for p in ring[:4]] == punkte, ring
    expect(pruefung).to_contain_text("300,00 m²", timeout=10000)
    # Strg+Z zweimal: Fläche weg, dann „Neu beginnen“ zurückgenommen → wieder Flst. 104
    seite.locator("h1").click()
    seite.keyboard.press("Control+z")
    seite.keyboard.press("Control+z")
    assert [tuple(p) for p in entwurf(seite)[0][:4]] == ECKEN

    # Messen beenden
    seite.get_by_role("button", name="Messen beenden").click()
    assert seite.url.endswith(f"/{M}/flurstuecke"), seite.url
    expect(seite.get_by_role("toolbar", name="Zeichnen")).to_have_count(0)


hilfe_id = sql("""INSERT INTO pacht.pacht_flaeche (vertrag_id, los_bezeichnung, geom)
                  VALUES (1, 'E2E Fangen', ST_Multi(ST_GeomFromText(%s, 25832))) RETURNING id;""", HILFSFLAECHE)[0][0]
try:
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        ablauf(browser.new_context(viewport={"width": 1440, "height": 900}, locale="de-DE").new_page())
        browser.close()
finally:
    sql("DELETE FROM pacht.pacht_flaeche WHERE id = %s;", hilfe_id)
assert sql("SELECT count(*) FROM pacht.fn_vorgang_pruefen();")[0][0] == 0
print("Kartenbearbeitung im Browser: ok")
