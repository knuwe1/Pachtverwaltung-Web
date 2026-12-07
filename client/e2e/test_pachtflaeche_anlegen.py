"""
Oberflächentest Pachtfläche anlegen (#334) auf dem Wegwerf-Mandanten „e2e-schreiben“ (make web-e2e legt ihn an und
entfernt ihn wieder): Flurstück in der Karte anklicken, Vorschlag aus ALKIS, Hinweis auf Verpachtung, Folgen vor dem
Speichern, Anlegen mit Vorgang, axe-core. Die angelegte Pachtfläche wird am Ende wieder gelöscht.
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
        cur.execute("SELECT set_config('pacht.aenderungsgrund', 'Test', false);")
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
    anmelden(seite, "m.muster", f"/{M}/vertraege/PV-2024-001/pachtflaechen")
    seite.get_by_role("button", name="Pachtfläche anlegen …").click(timeout=20000)
    assert seite.url.endswith(f"/{M}/vertraege/PV-2024-001/pachtflaeche-neu"), seite.url
    expect(seite.get_by_role("heading", name="Pachtfläche anlegen")).to_be_visible()
    los = seite.get_by_label("Los-Bezeichnung *")
    expect(los).to_be_focused()
    expect(los).to_have_value("Los - ")
    # schon verpachtetes Flst. 101 ist gekennzeichnet
    zeile101 = seite.locator("tbody tr", has=seite.get_by_label("Flurstück 101 (Musterstadt-Nord) wählen"))
    expect(zeile101).to_contain_text("ganz")
    expect(seite.get_by_text("Flurstücke wählen – dann erscheinen hier Fläche und Pachtzins.")).to_be_visible()
    axe(seite, "Formular leer")

    # Flst. 104 in der Karte anklicken
    warten(seite, "() => window.__pachtKarte && window.__pachtKarte.getSize()")
    seite.evaluate("() => window.__pachtKarte.getView().fit([404980, 5754980, 405620, 5755320])")
    seite.wait_for_timeout(1500)  # Kacheln laden
    px = seite.evaluate("() => window.__pachtKarte.getPixelFromCoordinate([405075, 5755260])")
    box = seite.locator(".karte-flaeche").bounding_box()
    seite.mouse.click(box["x"] + px[0], box["y"] + px[1])
    haken = seite.get_by_label("Flurstück 104 (Musterstadt-Nord) wählen")
    expect(haken).to_be_checked(timeout=10000)
    expect(los).to_have_value("Los Flst. 104")
    expect(seite.get_by_text("1 gewählt")).to_be_visible()
    folgen = seite.locator(".vorschau-folgen")
    expect(folgen).to_contain_text("22.500,00 m²", timeout=10000)
    expect(folgen).to_contain_text("104: ganz")
    expect(folgen.get_by_role("table", name="Folgen beim Speichern")).to_be_visible()
    axe(seite, "Formular mit Folgen")

    # Nutzungsart von Hand, Bezeichnung, anlegen
    seite.get_by_label("Nutzungsart *").select_option("GRUENLAND")
    los.fill("Los 1c - Nordwiese (E2E)")
    seite.get_by_role("button", name="Anlegen", exact=True).click()
    assert seite.get_by_role("tab", name="Pachtflächen").get_attribute("aria-selected", timeout=10000) == "true"
    expect(seite.locator(".lose")).to_contain_text("Los 1c - Nordwiese (E2E)", timeout=10000)
    expect(seite).to_have_url(f"{BASIS}/{M}/vertraege/PV-2024-001/pachtflaechen")
    zeile = sql("""SELECT id, flaeche_gis_m2, nutzungsart_code, ist_teilflaeche FROM pacht.pacht_flaeche
                   WHERE los_bezeichnung = 'Los 1c - Nordwiese (E2E)';""")
    assert len(zeile) == 1 and float(zeile[0][1]) == 22500 and zeile[0][2] == "GRUENLAND" and zeile[0][3] is False, zeile
    return zeile[0][0]


neu = None
try:
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        neu = ablauf(browser.new_context(viewport={"width": 1440, "height": 900}, locale="de-DE").new_page())
        browser.close()
finally:
    sql("DELETE FROM pacht.pacht_flaeche WHERE los_bezeichnung = 'Los 1c - Nordwiese (E2E)';")
assert sql("SELECT count(*) FROM pacht.fn_vorgang_pruefen();")[0][0] == 0
print("Pachtfläche anlegen im Browser: ok")
