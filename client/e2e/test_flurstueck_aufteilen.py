"""
Oberflächentest Flurstück aufteilen und Gliederung pflegen (#337) auf dem Wegwerf-Mandanten „e2e-schreiben“
(make web-e2e legt ihn an und entfernt ihn wieder): Flst. 104 (frei) mit einer Schnittlinie in zwei Teile zerlegen,
Teil 1 als neues Pachtlos in PV-2023-003, Teil 2 unverpachtet; Folgen; Aufteilen. Danach im Detail die Gliederung
pflegen: Teil umbenennen, beide zusammenlegen (das Los wächst → Grund ist Pflicht); axe-core. Am Ende ist Flst. 104
wieder frei und ungegliedert. Lose anderer Tests auf Flst. 104 (z. B. aus dem Vertragsscan) ruhen solange.
"""
import os
import sys
import urllib.request

import psycopg2
from playwright.sync_api import expect, sync_playwright

from warten import warten

BASIS = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8090"
M = "e2e-schreiben"
F104 = "DEALKS0000000104"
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
    anmelden(seite, "m.muster", f"/{M}/flurstuecke/{F104}")
    seite.get_by_role("button", name="Flurstück aufteilen …").click(timeout=20000)
    expect(seite.get_by_role("heading", name="Flurstück 104 aufteilen")).to_be_visible(timeout=10000)
    assert seite.url.endswith(f"/{M}/flurstuecke/aufteilen/{F104}"), seite.url
    expect(seite.get_by_text("0 Linie(n) · 1 Teil(e)")).to_be_visible(timeout=10000)

    # eine senkrechte Schnittlinie bei x = 405075 von Süd nach Nord über den Rand hinaus
    warten(seite, "() => window.__pachtKarte && window.__pachtKarte.getSize()")
    seite.evaluate("() => window.__pachtKarte.getView().fit([404950, 5755120, 405200, 5755330])")
    seite.wait_for_timeout(1500)
    seite.mouse.click(*pixel(seite, 405075, 5755135))
    seite.wait_for_timeout(300)
    seite.mouse.dblclick(*pixel(seite, 405075, 5755315))
    expect(seite.get_by_text("1 Linie(n) · 2 Teil(e)")).to_be_visible(timeout=10000)
    teile = seite.get_by_role("table", name="Teile")
    expect(teile.locator("tbody tr")).to_have_count(2)
    axe(seite, "Aufteilen")

    # Teil 1: neues Pachtlos in einem anderen Vertrag, Teil 2: unverpachtet
    seite.get_by_label("Zuordnung Teil 1").select_option(label="neues Pachtlos in anderem Vertrag …")
    seite.get_by_label("Vertrag für Teil 1").fill("PV-2023-003")
    seite.get_by_label("Bezeichnung Teil 1").fill("Los 3b - Westwiese (E2E)")
    seite.get_by_label("Zuordnung Teil 2").select_option(label="unverpachtet")
    folgen = seite.locator(".vorschau-folgen")
    expect(folgen).to_contain_text("Vertrag PV-2023-003", timeout=10000)
    expect(folgen).to_contain_text("Los 3b - Westwiese (E2E): neu")
    expect(folgen).to_contain_text("unverpachtet:")
    expect(seite.get_by_label("Nutzungsart")).to_be_visible()
    axe(seite, "Aufteilen mit Folgen")
    seite.get_by_role("button", name="Aufteilen", exact=True).click()

    # zurück im Detail: Gliederung mit zwei Teilflächen
    try:
        expect(seite).to_have_url(f"{BASIS}/{M}/flurstuecke/{F104}", timeout=10000)
    except AssertionError:
        print("Meldungen:", seite.get_by_role("alert").all_inner_texts())
        raise
    gliederung = seite.get_by_role("table", name="Gliederung des Flurstücks")
    expect(gliederung.locator("tbody tr")).to_have_count(2, timeout=10000)
    expect(gliederung).to_contain_text("PV-2023-003")
    neu = sql("SELECT id, flaeche_gis_m2 FROM pacht.pacht_flaeche WHERE los_bezeichnung = 'Los 3b - Westwiese (E2E)';")
    assert len(neu) == 1 and 11000 < float(neu[0][1]) < 11500, neu

    # unverpachtete Teilfläche umbenennen
    frei = gliederung.locator("tbody tr").filter(has_text="frei")
    frei.get_by_role("checkbox").check()
    seite.get_by_role("button", name="Umbenennen …").click()
    seite.get_by_label("Bezeichnung *").fill("Ackerrand")
    seite.get_by_role("button", name="Umbenennen", exact=True).click()
    expect(seite.get_by_role("status").filter(has_text="Ackerrand")).to_be_visible(timeout=10000)
    expect(gliederung).to_contain_text("Ackerrand")
    axe(seite, "Gliederung")

    # beide zusammenlegen: das Los wächst → Grund ist Pflicht
    for box in gliederung.get_by_role("checkbox").all():
        box.check()
    seite.get_by_role("button", name="Zusammenlegen …").click()
    tafel = seite.get_by_role("form", name="2 Teilflächen zusammenlegen")
    expect(tafel).to_contain_text("wächst von", timeout=10000)
    tafel.get_by_role("button", name="Zusammenlegen", exact=True).click()
    expect(tafel.get_by_role("alert")).to_contain_text("Grund")
    tafel.get_by_label("Grund *").fill("ganze Wiese verpachtet (E2E)")
    tafel.get_by_role("button", name="Zusammenlegen", exact=True).click()
    # eine Teilfläche über das ganze Flurstück: die Datenbank hebt die Gliederung auf
    expect(gliederung).to_have_count(0, timeout=10000)
    expect(seite.get_by_role("button", name="Flurstück aufteilen …")).to_be_visible()
    assert float(sql("SELECT flaeche_gis_m2 FROM pacht.pacht_flaeche WHERE id = %s;", neu[0][0])[0][0]) == 22500


# eigener Ausgangszustand: Flst. 104 frei – aktive Lose darauf vorübergehend inaktiv
RUHEN = [i for (i,) in sql("""SELECT pf.id FROM pacht.pacht_flaeche pf JOIN public.ax_flurstueck f ON f.gml_id = %s
                              WHERE pf.aktiv AND ST_Area(ST_Intersection(pf.geom, f.wkb_geometry)) >= 1;""", F104)]
if RUHEN:
    sql("UPDATE pacht.pacht_flaeche SET aktiv = FALSE WHERE id = ANY(%s);", RUHEN)
    sql("DELETE FROM pacht.teilflaeche WHERE alkis_gml_id = %s;", F104)
try:
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        ablauf(browser.new_context(viewport={"width": 1440, "height": 900}, locale="de-DE").new_page())
        browser.close()
finally:
    sql("DELETE FROM pacht.pacht_flaeche WHERE los_bezeichnung = 'Los 3b - Westwiese (E2E)';")
    sql("DELETE FROM pacht.teilflaeche WHERE alkis_gml_id = %s;", F104)
    if RUHEN:
        sql("UPDATE pacht.pacht_flaeche SET aktiv = TRUE WHERE id = ANY(%s);", RUHEN)
assert sql("SELECT count(*) FROM pacht.fn_vorgang_pruefen();")[0][0] == 0
print("Flurstück aufteilen im Browser: ok")
