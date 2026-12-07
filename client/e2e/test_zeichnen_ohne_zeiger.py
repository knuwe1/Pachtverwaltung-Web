"""
Oberflächentest Zeichnen ohne Zeiger (#388) auf dem Wegwerf-Mandanten „e2e-schreiben“ – ohne einen einzigen Mausklick
in die Karte:

- Fläche messen: Quadrat aus eingegebenen Koordinaten (10.000 m²), über die Stützpunktliste halbiert (5.000 m²),
  Punkt einfügen und löschen, ungültige Eingabe gemeldet (gespeichert wird beim Messen nichts – so ist der Test
  unabhängig vom Datenstand der übrigen Oberflächentests; Speichern nutzt denselben Weg wie das Ziehen)
- Räumliche Abfrage: Gebiet nur über eingegebene Koordinaten zeichnen, abschließen, übernehmen, auswerten
- Fadenkreuz: Kartenfläche per Tastatur fokussieren, Enter setzt einen Punkt in der Kartenmitte (Statusmeldung),
  Umschalt+Enter mit zu wenigen Punkten meldet es und schließt mit drei Punkten ab
axe-core ohne Befund.
"""
import os
import re
import sys
import urllib.request

import psycopg2
from playwright.sync_api import expect, sync_playwright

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
        cur.execute(text, werte)
        erg = cur.fetchall() if cur.description else None
    conn.close()
    return erg


def anmelden(seite, ziel):
    seite.goto(f"{BASIS}/{M}/{ziel}")
    seite.wait_for_selector("#username", timeout=20000)
    seite.fill("#username", "m.muster")
    seite.fill("#password", "demo")
    seite.click("#kc-login")


def axe(seite, name):
    seite.evaluate(AXE)  # über das Debug-Protokoll: nicht von der CSP blockiert (#15)
    v = seite.evaluate("async (r) => (await axe.run(document, r)).violations", REGELN)
    assert not v, f"{name}: " + "; ".join(f"{x['id']} ({len(x['nodes'])}×: {[n['target'] for n in x['nodes'][:3]]})" for x in v)


def messen_ueber_stuetzpunkte(seite):
    """Fläche messen (speichert nichts, daher unabhängig vom Datenstand der übrigen Tests): Quadrat aus Koordinaten,
    dann über die Stützpunktliste halbieren."""
    anmelden(seite, "flurstuecke/messen")
    expect(seite.get_by_role("heading", name="Fläche messen und prüfen")).to_be_visible(timeout=20000)
    seite.get_by_text("Ohne Maus zeichnen (Tastatur, Koordinaten)").click()
    for r, h in (("405000", "5754000"), ("405100", "5754000"), ("405100", "5754100"), ("405000", "5754100")):
        seite.get_by_label("Rechtswert", exact=True).fill(r)
        seite.get_by_label("Hochwert", exact=True).fill(h)
        seite.get_by_role("button", name="Punkt setzen", exact=True).click()
    seite.get_by_role("button", name="Fläche abschließen").click()
    ergebnis = seite.locator("section.detail")
    expect(ergebnis).to_contain_text("10.000,00 m²", timeout=15000)
    tabelle = seite.get_by_role("table", name="Stützpunkte")
    expect(tabelle.locator("tbody tr")).to_have_count(4, timeout=10000)
    for i in range(1, 5):  # die beiden nördlichen Punkte auf 5754050 setzen
        if seite.get_by_label(f"Punkt {i}: Hochwert").input_value().startswith("5754100"):
            seite.get_by_label(f"Punkt {i}: Hochwert").fill("5754050,00")
    axe(seite, "Stützpunktliste")
    seite.get_by_role("button", name="Stützpunkte übernehmen").click()
    expect(seite.locator(".ohne-zeiger-meldung")).to_contain_text("Stützpunkte übernommen (4 Punkte)")
    expect(ergebnis).to_contain_text("5.000,00 m²", timeout=15000)
    # Punkt einfügen und löschen
    seite.get_by_role("button", name="Nach Punkt 1 einfügen").click()
    expect(tabelle.locator("tbody tr")).to_have_count(5)
    seite.get_by_role("button", name="Punkt 2 löschen").click()
    expect(tabelle.locator("tbody tr")).to_have_count(4)
    # ungültige Eingabe wird gemeldet
    seite.get_by_label("Punkt 1: Rechtswert").fill("abc")
    seite.get_by_role("button", name="Stützpunkte übernehmen").click()
    expect(seite.get_by_role("alert")).to_contain_text("Punkt 1")


def gebiet_ueber_koordinaten(seite):
    seite.goto(f"{BASIS}/{M}/flurstuecke/abfrage")
    expect(seite.get_by_role("heading", name="Räumliche Abfrage", exact=True)).to_be_visible(timeout=20000)
    seite.get_by_role("radio", name="Zeichnen").check()
    seite.get_by_text("Ohne Maus zeichnen (Tastatur, Koordinaten)").click()
    for r, h in (("404990", "5754990"), ("405210", "5754990"), ("405210", "5755160"), ("404990", "5755160")):
        seite.get_by_label("Rechtswert", exact=True).fill(r)
        seite.get_by_label("Hochwert", exact=True).fill(h)
        seite.get_by_role("button", name="Punkt setzen", exact=True).click()
    expect(seite.locator(".ohne-zeiger-meldung")).to_contain_text("Punkt 4 gesetzt")
    seite.get_by_role("button", name="Fläche abschließen").click()
    expect(seite.locator(".ohne-zeiger-meldung")).to_contain_text("Fläche abgeschlossen")
    seite.get_by_role("button", name="Gebiet übernehmen").click()
    expect(seite.locator("p.erfolg[role=status]")).to_contain_text("übernommen", timeout=10000)
    seite.get_by_label("ganz im Gebiet liegen").check()
    seite.get_by_role("button", name="Auswerten").click()
    expect(seite.get_by_role("table", name="Pachtlose im Ergebnis")).to_contain_text("Los 1a", timeout=15000)
    # nach dem Abschließen keine weiteren Punkte; falsche Koordinate wird gemeldet
    expect(seite.get_by_role("button", name="Punkt setzen", exact=True)).to_be_disabled()
    seite.get_by_label("Rechtswert", exact=True).fill("12")
    seite.get_by_label("Hochwert", exact=True).fill("34")
    seite.get_by_role("button", name="Karte dorthin").click()
    expect(seite.locator("#koordinate-fehler")).to_contain_text("nicht in Deutschland")


def fadenkreuz(seite):
    seite.goto(f"{BASIS}/{M}/flurstuecke/abfrage")
    expect(seite.get_by_role("heading", name="Räumliche Abfrage", exact=True)).to_be_visible(timeout=20000)
    seite.get_by_role("radio", name="Zeichnen").check()
    # erst wenn die Karte geladen und die Zeichenebene bereit ist
    expect(seite.get_by_role("button", name="Punkt im Fadenkreuz setzen", include_hidden=True)).to_be_enabled(timeout=20000)
    flaeche = seite.get_by_role("region", name="Kartenausschnitt zum Zeichnen")
    flaeche.focus()
    expect(seite.locator(".fadenkreuz")).to_be_visible(timeout=10000)
    seite.keyboard.press("ArrowRight")
    seite.keyboard.press("Enter")
    expect(seite.locator(".ohne-zeiger-meldung")).to_contain_text("Punkt 1 gesetzt bei", timeout=10000)
    seite.keyboard.press("ArrowUp")
    seite.keyboard.press("Enter")
    seite.keyboard.press("Shift+Enter")
    expect(seite.locator(".ohne-zeiger-meldung")).to_contain_text("mindestens 3 Punkte")
    seite.keyboard.press("ArrowLeft")
    seite.keyboard.press("Enter")
    seite.keyboard.press("Shift+Enter")
    expect(seite.locator(".ohne-zeiger-meldung")).to_contain_text("Fläche abgeschlossen")
    expect(seite.get_by_role("button", name="Gebiet übernehmen")).to_be_enabled()
    axe(seite, "Fadenkreuz")


with sync_playwright() as pw:
    browser = pw.chromium.launch()
    seite = browser.new_context(viewport={"width": 1440, "height": 900}, locale="de-DE").new_page()
    messen_ueber_stuetzpunkte(seite)
    gebiet_ueber_koordinaten(seite)
    fadenkreuz(seite)
    browser.close()
sql("SELECT 1;")
print("Zeichnen ohne Zeiger im Browser: ok")
