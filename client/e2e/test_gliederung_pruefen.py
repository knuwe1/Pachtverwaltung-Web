"""
Oberflächentest Gliederung prüfen und reparieren, Doppelverpachtung (#338) auf dem Wegwerf-Mandanten „e2e-schreiben“
(make web-e2e legt ihn an und entfernt ihn wieder; der Worker der Compose-Umgebung führt den Prüflauf aus).
Ausgangslage per SQL: Flst. 102 verliert eine Teilfläche (Befund „nur eine Teilfläche“), ein zweites Los in
PV-2023-003 überdeckt die Westhälfte von Flst. 101 (Doppelverpachtung). Prüflauf, Reparatur, Bericht, Sprung zum
Vertrag und von dessen Hinweis zum Flurstück; axe-core. Am Ende ist alles wie vorher.
"""
import os
import re
import sys
import urllib.request

import psycopg2
from playwright.sync_api import expect, sync_playwright

BASIS = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8090"
M = "e2e-schreiben"
F101, F102 = "DEALKS0000000101", "DEALKS0000000102"
LOS = "Los 3x - Doppel (E2E)"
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


def ablauf(seite):
    anmelden(seite, "m.muster", f"/{M}/flurstuecke")
    seite.get_by_role("button", name="Gliederung prüfen, Doppelverpachtung …").click(timeout=20000)
    expect(seite.get_by_role("heading", name="Gliederung prüfen")).to_be_visible(timeout=10000)
    assert seite.url.endswith(f"/{M}/flurstuecke/pruefen"), seite.url

    # Doppelverpachtung ist sofort da (ohne Prüflauf)
    doppelt = seite.get_by_role("table", name="Doppelt verpachtete Flurstücke")
    zeile = doppelt.locator("tbody tr").filter(has_text="PV-2023-003")
    expect(zeile).to_have_count(1, timeout=10000)
    expect(zeile).to_contain_text("15.000")
    expect(zeile).to_contain_text("PV-2024-001")
    # Regression: auch bei vielen Verträgen in einer Zeile bleibt „Aufteilen …“ ohne waagerechtes Scrollen sichtbar
    seite.set_viewport_size({"width": 1155, "height": 900})
    zeile.locator("td.vertraege-zelle").evaluate(
        "z => { for (let i = 0; i < 6; i++) z.insertAdjacentHTML('beforeend', ', <span>PV-2099-0' + i + '0</span>'); }")
    rahmen = seite.locator(".tabelle-rahmen").filter(has=doppelt)
    passt = rahmen.evaluate("r => r.scrollWidth <= r.clientWidth + 1")
    knopf = zeile.get_by_role("button", name=re.compile("aufteilen", re.I)).bounding_box()
    box = rahmen.bounding_box()
    assert passt and knopf["x"] + knopf["width"] <= box["x"] + box["width"] + 1, (knopf, box)
    seite.set_viewport_size({"width": 1440, "height": 900})
    seite.reload()
    expect(zeile).to_have_count(1, timeout=10000)

    # Prüflauf im Hintergrund
    seite.get_by_role("button", name="Prüflauf starten").click()
    befunde = seite.get_by_role("table", name="Befunde der Gliederung")
    z102 = befunde.locator("tbody tr").filter(has=seite.get_by_role("button", name="102", exact=True))
    expect(z102).to_contain_text("nur eine Teilfläche", timeout=30000)
    expect(z102).to_contain_text("neu abgleichen")
    expect(seite.get_by_text("Prüflauf vom")).to_be_visible()
    axe(seite, "Gliederung prüfen")

    # nur Flst. 102 reparieren
    for box in befunde.get_by_role("checkbox").all():
        if box.get_attribute("aria-label") != "Flurstück 102 reparieren":
            box.uncheck()
    expect(seite.get_by_label("Flurstück 102 reparieren")).to_be_checked()
    seite.get_by_role("button", name="Markierte reparieren …").click()
    tafel = seite.get_by_role("form", name="Gliederungen reparieren")
    expect(tafel).to_contain_text("1 Gliederung(en) reparieren?")
    tafel.get_by_role("button", name="Reparieren", exact=True).click()
    expect(seite.get_by_role("status").filter(has_text="1 Gliederung(en) repariert")).to_be_visible(timeout=10000)
    expect(z102).to_have_count(0, timeout=10000)
    seite.get_by_text("Bericht der Reparaturen (1)").click()
    expect(seite.get_by_text("Flst. 102: neu abgleichen – danach 2 Teilfläche(n)")).to_be_visible()
    assert sql("SELECT count(*) FROM pacht.teilflaeche WHERE alkis_gml_id = %s AND aktiv;", F102)[0][0] == 2

    # Sprung zum Vertrag, dessen Hinweis führt zum Flurstück
    zeile.get_by_role("button", name="PV-2023-003").click()
    expect(seite).to_have_url(f"{BASIS}/{M}/vertraege/PV-2023-003", timeout=10000)
    hinweis = seite.locator(".hinweise li").filter(has_text="doppelt verpachtet")
    expect(hinweis).to_contain_text("Flurstück 101: 15.000 m² doppelt verpachtet (auch PV-2024-001)", timeout=10000)
    axe(seite, "Vertrag mit Hinweis")
    hinweis.get_by_role("button", name="Flurstück öffnen").click()
    expect(seite).to_have_url(f"{BASIS}/{M}/flurstuecke/{F101}", timeout=10000)
    expect(seite.get_by_text("doppelt verpachtet")).to_be_visible(timeout=10000)


TF = [i for (i,) in sql("SELECT id FROM pacht.teilflaeche WHERE alkis_gml_id = %s AND aktiv AND pacht_flaeche_id = 3;", F102)]
assert TF, "Demobestand: Flst. 102 ist gegliedert"
sql("UPDATE pacht.teilflaeche SET aktiv = FALSE WHERE id = ANY(%s);", TF)
sql(f"""INSERT INTO pacht.pacht_flaeche (vertrag_id, los_bezeichnung, nutzungsart_code, geom)
        VALUES (3, '{LOS}', 'ACKER', ST_GeomFromText('POLYGON((405000 5755000,405000 5755150,405100 5755150,
                405100 5755000,405000 5755000))', 25832));""")
try:
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        ablauf(browser.new_context(viewport={"width": 1440, "height": 900}, locale="de-DE").new_page())
        browser.close()
finally:
    sql("DELETE FROM pacht.pacht_flaeche WHERE los_bezeichnung = %s;", LOS)
    sql("DELETE FROM pacht.teilflaeche WHERE alkis_gml_id = %s;", F101)
    sql("SELECT pacht.fn_gliederung_abgleichen(%s);", F102)
assert sql("SELECT count(*) FROM pacht.teilflaeche WHERE alkis_gml_id = %s AND aktiv;", F102)[0][0] == 2
assert sql("SELECT count(*) FROM pacht.fn_vorgang_pruefen();")[0][0] == 0
print("Gliederung prüfen im Browser: ok")
