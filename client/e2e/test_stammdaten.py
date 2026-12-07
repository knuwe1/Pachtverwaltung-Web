"""
Oberflächentest Stammdaten (#311) auf dem Wegwerf-Mandanten „e2e-schreiben“ (Fachadministration): Ersteller,
Vertragsarten (anlegen, Reihenfolge, deaktivieren, löschen), Nutzungsarten, Pachtzins, Pachtflächen, Aufgaben; axe-core.
"""
import os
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


def sql(text, *werte):
    conn = psycopg2.connect(**DB)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute(text, werte)
        erg = cur.fetchall() if cur.description else None
    conn.close()
    return erg


def axe(seite, wo):
    seite.evaluate(AXE)  # über das Debug-Protokoll: nicht von der CSP blockiert (#15)
    v = seite.evaluate("async (r) => (await axe.run(document, r)).violations", REGELN)
    assert not v, wo + ": " + "; ".join(f"{x['id']} ({len(x['nodes'])}×: {x['nodes'][0]['target']})" for x in v)


with sync_playwright() as pw:
    browser = pw.chromium.launch()
    seite = browser.new_page(viewport={"width": 1440, "height": 900}, locale="de-DE")
    seite.goto(f"{BASIS}/{M}/verwaltung")
    seite.wait_for_selector("#username", timeout=20000)
    seite.fill("#username", "v.verwaltung")
    seite.fill("#password", "demo")
    seite.click("#kc-login")
    nav = seite.get_by_role("navigation", name="Stammdaten")

    # Ersteller
    expect(seite.get_by_role("heading", name="Ersteller", exact=True)).to_be_visible(timeout=20000)
    seite.get_by_role("button", name="Neuer Ersteller").click()
    seite.get_by_label("Name *").fill("Erika Muster")
    seite.get_by_label("Dienststelle").fill("Liegenschaften")
    seite.get_by_label("Anmeldename").fill("e.muster")
    axe(seite, "Ersteller")
    seite.get_by_role("button", name="Speichern").click()
    expect(seite.locator(".erfolg")).to_have_text("„Erika Muster“ gespeichert.", timeout=10000)
    assert sql("SELECT dienststelle, anmeldename FROM pacht.ersteller WHERE name = 'Erika Muster';") == \
        [("Liegenschaften", "e.muster")]

    # Vertragsarten
    nav.get_by_role("button", name="Vertragsarten").click()
    seite.get_by_label("Neue Vertragsart").fill("Fischereipacht")
    seite.get_by_role("button", name="Anlegen").click()
    zeile = seite.locator("tbody tr", has_text="Fischereipacht")
    expect(zeile).to_contain_text("FISCHEREIPACHT", timeout=10000)
    seite.get_by_role("button", name="Fischereipacht nach oben").click()
    expect(seite.locator(".erfolg")).to_have_text("Reihenfolge gespeichert.", timeout=10000)
    seite.get_by_role("button", name="Fischereipacht bearbeiten").click()
    seite.get_by_label("aktiv").uncheck()
    seite.get_by_role("button", name="Speichern").click()
    expect(seite.locator("tbody tr", has_text="Fischereipacht")).to_contain_text("nein", timeout=10000)
    expect(seite.get_by_role("button", name="Landpacht löschen")).to_be_disabled()
    axe(seite, "Vertragsarten")
    seite.get_by_role("button", name="Fischereipacht löschen").click()
    expect(seite.locator("tbody tr", has_text="Fischereipacht")).to_have_count(0, timeout=10000)

    # Nutzungsarten
    nav.get_by_role("button", name="Nutzungsarten").click()
    seite.get_by_role("button", name="Neue Nutzungsart").click()
    seite.get_by_label("Bezeichnung *").fill("Blühstreifen")
    seite.get_by_label("Standardpreis (€/ha)").fill("120.50")
    seite.get_by_role("button", name="Speichern").click()
    expect(seite.locator("tbody tr", has_text="Blühstreifen")).to_contain_text("120,50", timeout=10000)
    axe(seite, "Nutzungsarten")

    # Pachtzins, Pachtflächen, Aufgaben
    nav.get_by_role("button", name="Pachtzins").click()
    seite.get_by_label("Aus den Pachtlosen berechnen", exact=False).check()
    expect(seite.locator(".erfolg")).to_have_text("Gespeichert.", timeout=10000)
    axe(seite, "Pachtzins")
    nav.get_by_role("button", name="Pachtflächen").click()
    seite.get_by_label("löschen", exact=True).check()
    expect(seite.locator(".erfolg")).to_have_text("Gespeichert.", timeout=10000)
    nav.get_by_role("button", name="Aufgaben").click()
    seite.get_by_label("Standard-Vorlauf (Tage)").fill("21")
    seite.get_by_label("Vorschläge für Titel: neuer Eintrag").fill("Pachtzins prüfen")
    seite.keyboard.press("Enter")
    seite.get_by_role("button", name="Speichern").click()
    expect(seite.locator(".erfolg")).to_have_text("Gespeichert.", timeout=10000)
    axe(seite, "Aufgaben")
    werte = dict(sql("SELECT schluessel, wert FROM pacht.einstellung WHERE schluessel IN "
                     "('pachtzins.berechnung', 'aufteilung.leere_lose', 'aufgabe.vorlauf_tage');"))
    assert werte.get("aufteilung.leere_lose") == "loeschen" and werte.get("aufgabe.vorlauf_tage") == "21", werte
    assert sql("SELECT count(*) FROM pacht.fn_vorgang_pruefen();")[0][0] == 0
    browser.close()
print("Stammdaten im Browser: ok")
