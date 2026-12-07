"""
Oberflächentest Pachtlos über mehrere angrenzende Flurstücke (#390) auf dem Wegwerf-Mandanten „e2e-schreiben“
(make web-e2e legt ihn an und entfernt ihn wieder). Flst. 101 und 104 (aneinandergrenzend) sind dafür frei – aktive
Lose darauf ruhen solange.

1. Vertrag PV-2025-002 → „Pachtfläche anlegen“: 104 und 103/3 (nicht angrenzend) werden mit Nennung abgelehnt; 101 und
   104 → „Teil davon als Pachtlos (aufteilen) …“ → „Flurstück aufteilen“ mit dem Vertrag als Vorgabe; eine Linie über
   beide Flurstücke, der Weststreifen (über die Flurstücksgrenze) wird ein neues Los des Vertrags → zurück zum Vertrag.
2. Das neue Los liegt auf zwei Flurstücken → „Gebiet aufteilen …“ öffnet den Assistenten für beide.
3. Flurstücke & Karte: Mehrfachauswahl per Häkchen (Tastatur), Strg+Klick in der Karte und „Mit Nachbarflurstücken aufteilen …“; fester Einstieg „Gebiet aufteilen …“ mit einfachem Klick (#419)
   im Detail; nicht angrenzendes 103/3 wird abgelehnt; „Ausgewählte gemeinsam aufteilen …“.
axe-core ohne Befund.
"""
import os
import re
import sys
import urllib.request

import psycopg2
from playwright.sync_api import expect, sync_playwright

from warten import warten

BASIS = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8090"
M = "e2e-schreiben"
F101, F104 = "DEALKS0000000101", "DEALKS0000000104"
VERTRAG = "PV-2025-002"
LOS = "Los 2x - Weststreifen (E2E)"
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
    assert not v, f"{name}: " + "; ".join(f"{x['id']} ({len(x['nodes'])}×: {[n['target'] for n in x['nodes'][:3]]})" for x in v)


def pixel(seite, x, y):
    px = seite.evaluate("([x, y]) => window.__pachtKarte.getPixelFromCoordinate([x, y])", [x, y])
    box = seite.locator(".karte-flaeche").bounding_box()
    return box["x"] + px[0], box["y"] + px[1]


def karte_auf(seite, ausschnitt):
    warten(seite, "() => window.__pachtKarte && window.__pachtKarte.getSize()")
    seite.evaluate("(a) => window.__pachtKarte.getView().fit(a)", ausschnitt)
    seite.wait_for_timeout(1500)


def flurstueck_waehlen(seite, nr):
    seite.get_by_label("Flurstücke suchen").fill(nr)
    muster = re.escape(nr).replace("/", "\\/")  # Playwright begrenzt reguläre Ausdrücke mit „/“
    box = seite.get_by_role("checkbox", name=re.compile(rf"^Flurstück {muster}\b.* wählen$"))
    expect(box).to_be_visible(timeout=10000)
    box.check()


def aus_dem_vertrag(seite):
    anmelden(seite, "m.muster", f"/{M}/vertraege/{VERTRAG}/pachtflaechen")
    seite.get_by_role("button", name="Pachtfläche anlegen …").click(timeout=20000)
    expect(seite.get_by_role("heading", name="Pachtfläche anlegen")).to_be_visible(timeout=10000)
    seite.get_by_label("nur Eigentum der Gemeinde").uncheck()
    # nicht angrenzend: 104 und 103/3 (beide überstehen die ALKIS-Fortführung früherer Tests, 102 nicht)
    flurstueck_waehlen(seite, "104")
    flurstueck_waehlen(seite, "103/3")
    expect(seite.get_by_text("2 gewählt · grenzen nicht alle aneinander")).to_be_visible(timeout=10000)
    seite.get_by_role("button", name="Teil davon als Pachtlos (aufteilen) …").click()
    expect(seite.get_by_role("alert")).to_contain_text("103/3 grenzt nicht an 104", timeout=10000)
    seite.get_by_role("checkbox", name=re.compile(r"^Flurstück 103\/3\b")).uncheck()
    flurstueck_waehlen(seite, "101")
    expect(seite.get_by_text("2 gewählt · grenzen aneinander")).to_be_visible(timeout=10000)
    axe(seite, "Pachtfläche anlegen mit zwei Flurstücken")
    seite.get_by_role("button", name="Teil davon als Pachtlos (aufteilen) …").click()

    # „Flurstück aufteilen“ für das Gebiet, Vertrag als Vorgabe
    expect(seite.get_by_role("heading", name=re.compile(r"^Flurstücke 10[14], 10[14] aufteilen$"))).to_be_visible(timeout=10000)
    assert re.search(rf"/{M}/vertraege/{VERTRAG}/aufteilen/DEALKS00000001\d\d(,|%2C)DEALKS00000001\d\d$", seite.url), seite.url
    expect(seite.get_by_role("note")).to_contain_text(f"Für Vertrag {VERTRAG}")
    expect(seite.get_by_text("0 Linie(n) · 1 Teil(e)")).to_be_visible(timeout=10000)
    # senkrechte Linie x = 405050 über beide Flurstücke, deutlich über die Ränder hinaus (104 reicht nach der
    # ALKIS-Fortführung früherer Tests etwas weiter nach Norden)
    karte_auf(seite, [404950, 5754940, 405250, 5755370])
    seite.mouse.click(*pixel(seite, 405050, 5754960))
    seite.wait_for_timeout(300)
    seite.mouse.dblclick(*pixel(seite, 405050, 5755350))
    expect(seite.get_by_text("1 Linie(n) · 2 Teil(e)")).to_be_visible(timeout=10000)
    teile = seite.get_by_role("table", name="Teile")
    # der Weststreifen (etwa 50 × 300 m) ist das kleinere Teil
    flaechen = {}
    for zeile in teile.locator("tbody tr").all():
        ha = float(re.search(r"([\d.,]+) ha", zeile.locator("td").first.inner_text()).group(1).replace(".", "").replace(",", "."))
        flaechen[zeile.locator("th").inner_text().replace("Teil ", "")] = ha
    nr = min(flaechen, key=flaechen.get)
    assert 1.45 < flaechen[nr] < 1.55, flaechen
    andere = "1" if nr == "2" else "2"
    auswahl = seite.get_by_label(f"Zuordnung Teil {nr}")
    expect(auswahl.locator("option").nth(1)).to_have_text(f"neues Pachtlos in Vertrag {VERTRAG} (dieser Vertrag)")
    seite.get_by_label(f"Zuordnung Teil {andere}").select_option(label="unverpachtet")
    folgen = seite.locator(".vorschau-folgen")
    expect(folgen).to_contain_text(f"Noch kein Teil ist Vertrag {VERTRAG} zugeordnet", timeout=10000)
    auswahl.select_option(label=f"neues Pachtlos in Vertrag {VERTRAG} (dieser Vertrag)")
    seite.get_by_label(f"Bezeichnung Teil {nr}").fill(LOS)
    expect(folgen).to_contain_text(re.compile(rf"{re.escape(LOS)}: neu, 1,[45]\d{{3}} ha"), timeout=10000)
    expect(folgen).not_to_contain_text("Noch kein Teil")
    axe(seite, "Gebiet aufteilen mit Vertragsvorgabe")
    seite.get_by_role("button", name="Aufteilen", exact=True).click()

    # zurück im Vertrag, Reiter Pachtflächen: das neue Los liegt auf beiden Flurstücken
    try:
        expect(seite).to_have_url(f"{BASIS}/{M}/vertraege/{VERTRAG}/pachtflaechen", timeout=10000)
    except AssertionError:
        print("Meldungen:", seite.get_by_role("alert").all_inner_texts())
        raise
    neu = sql("""SELECT trim(r.alkis_gml_id), round(r.flaeche_schnitt_gis_m2::numeric) FROM pacht.pacht_flurstueck_ref r
                 JOIN pacht.pacht_flaeche pf ON pf.id = r.pacht_flaeche_id JOIN pacht.vertrag v ON v.id = pf.vertrag_id
                 WHERE pf.los_bezeichnung = %s AND v.vertragsnummer = %s AND r.status_zuordnung = 'AKTIV'
                 ORDER BY 1;""", LOS, VERTRAG)
    assert [g for g, _ in neu] == [F101, F104] and all(abs(int(f) - 7500) < 150 for _, f in neu), neu

    # 2 aus dem Los: „Gebiet aufteilen …“ mit beiden Flurstücken
    knopf = seite.get_by_role("button", name=f"{LOS}: Gebiet aufteilen (2 Flurstücke)")
    expect(knopf).to_be_visible(timeout=10000)
    knopf.focus()
    seite.keyboard.press("Enter")
    expect(seite.get_by_role("heading", name=re.compile(r"^Flurstücke .* aufteilen$"))).to_be_visible(timeout=10000)
    expect(seite.get_by_role("table", name="Pachtlose im Gebiet")).to_contain_text(LOS)
    seite.get_by_role("button", name="Abbrechen", exact=True).click()
    expect(seite).to_have_url(f"{BASIS}/{M}/vertraege/{VERTRAG}/pachtflaechen", timeout=10000)


def flurstuecke_und_karte(seite):
    anmelden(seite, "m.muster", f"/{M}/flurstuecke")
    seite.get_by_label("Flurstück suchen").fill("101; 104", timeout=20000)
    seite.get_by_role("button", name="Suchen").click()
    treffer = seite.get_by_role("table", name="Treffer")
    expect(treffer.locator("tbody tr")).to_have_count(2, timeout=10000)
    # Häkchen mit der Tastatur
    for nr in ("101", "104"):
        box = seite.get_by_role("checkbox", name=f"Flurstück {nr} zum gemeinsamen Aufteilen auswählen")
        box.focus()
        seite.keyboard.press("Space")
        expect(box).to_be_checked()
    panel = seite.locator(".aufteil-auswahl")
    expect(panel.get_by_role("heading")).to_have_text("Gebiet aufteilen – Auswahl (2)")
    expect(panel).to_contain_text("Die Flurstücke grenzen aneinander.", timeout=10000)
    axe(seite, "Auswahl zum Aufteilen")

    # Strg+Klick in der Karte: 103/3 (nicht angrenzend) kommt dazu, die URL bleibt
    karte_auf(seite, [404950, 5754950, 405650, 5755350])
    seite.keyboard.down("Control")
    seite.mouse.click(*pixel(seite, 405560, 5755075))
    seite.keyboard.up("Control")
    expect(panel.get_by_role("heading")).to_have_text("Gebiet aufteilen – Auswahl (3)", timeout=10000)
    assert seite.url.endswith(f"/{M}/flurstuecke"), seite.url
    expect(panel).to_contain_text("103/3 grenzt nicht an 101 und 104", timeout=10000)
    panel.get_by_role("button", name="Ausgewählte gemeinsam aufteilen …").click()
    expect(panel.get_by_role("alert")).to_contain_text("103/3 grenzt nicht an 101 und 104")
    panel.get_by_role("button", name="Flurstück 103/3 aus der Auswahl nehmen").click()
    expect(panel).to_contain_text("Die Flurstücke grenzen aneinander.", timeout=10000)

    # ohne Zeiger: im Detail aus der Auswahl nehmen und wieder hinzufügen
    treffer.get_by_role("link", name="104").click()
    expect(seite.get_by_role("heading", name="Flurstück 104")).to_be_visible(timeout=10000)
    raus = seite.get_by_role("button", name="Aus der Auswahl zum Aufteilen nehmen")
    raus.focus()
    seite.keyboard.press("Enter")
    expect(panel.get_by_role("heading")).to_have_text("Gebiet aufteilen – Auswahl (1)")
    seite.get_by_role("button", name="Mit Nachbarflurstücken aufteilen …").click()
    expect(panel.get_by_role("heading")).to_have_text("Gebiet aufteilen – Auswahl (2)")
    axe(seite, "Detail mit Auswahl")

    panel.get_by_role("button", name="Ausgewählte gemeinsam aufteilen …").click()
    expect(seite.get_by_role("heading", name="Flurstücke 101, 104 aufteilen")).to_be_visible(timeout=10000)
    assert seite.url.replace("%2C", ",").endswith(f"/{M}/flurstuecke/aufteilen/{F101},{F104}"), seite.url
    # Abbrechen: die Auswahl bleibt erhalten
    seite.get_by_role("button", name="Abbrechen", exact=True).click()
    expect(panel.get_by_role("heading")).to_have_text("Gebiet aufteilen – Auswahl (2)", timeout=10000)
    panel.get_by_role("button", name="Abbrechen").click()
    expect(panel).to_have_count(0)

    # fester Einstieg (#419): „Gebiet aufteilen …“ startet die Auswahl; ein einfacher Klick in der Karte wählt aus
    seite.get_by_role("button", name="Gebiet aufteilen …").click()
    expect(panel).to_contain_text("Flurstücke in der Karte antippen")
    expect(panel.get_by_role("heading")).to_have_text("Gebiet aufteilen – Auswahl (0)")
    karte_auf(seite, [404950, 5754950, 405650, 5755350])  # die Karte ist nach dem Assistenten neu aufgebaut
    seite.mouse.click(*pixel(seite, 405560, 5755075))
    expect(panel.get_by_role("heading")).to_have_text("Gebiet aufteilen – Auswahl (1)", timeout=10000)
    assert seite.url.endswith(f"/{M}/flurstuecke"), seite.url
    axe(seite, "Gebiet aufteilen – Auswahl")
    panel.get_by_role("button", name="Abbrechen").click()
    expect(panel).to_have_count(0)


# eigener Ausgangszustand: Flst. 101 und 104 frei – aktive Lose darauf vorübergehend inaktiv
assert sql("SELECT count(*) FROM pacht.vertrag WHERE vertragsnummer = %s;", VERTRAG)[0][0] == 1
RUHEN = [i for (i,) in sql("""SELECT DISTINCT pf.id FROM pacht.pacht_flaeche pf JOIN public.ax_flurstueck f
                              ON f.gml_id = ANY(%s) AND f.endet IS NULL
                              WHERE pf.aktiv AND ST_Area(ST_Intersection(pf.geom, f.wkb_geometry)) >= 1;""", [F101, F104])]
if RUHEN:
    sql("UPDATE pacht.pacht_flaeche SET aktiv = FALSE WHERE id = ANY(%s);", RUHEN)
    sql("DELETE FROM pacht.teilflaeche WHERE alkis_gml_id = ANY(%s);", [F101, F104])
try:
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        aus_dem_vertrag(browser.new_context(viewport={"width": 1440, "height": 1200}, locale="de-DE").new_page())
        flurstuecke_und_karte(browser.new_context(viewport={"width": 1440, "height": 900}, locale="de-DE").new_page())
        browser.close()
finally:
    sql("DELETE FROM pacht.pacht_flaeche WHERE los_bezeichnung = %s;", LOS)
    sql("DELETE FROM pacht.teilflaeche WHERE alkis_gml_id = ANY(%s);", [F101, F104])
    if RUHEN:
        sql("UPDATE pacht.pacht_flaeche SET aktiv = TRUE WHERE id = ANY(%s);", RUHEN)
assert sql("SELECT count(*) FROM pacht.fn_vorgang_pruefen();")[0][0] == 0
print("Pachtlos über mehrere Flurstücke im Browser: ok")
