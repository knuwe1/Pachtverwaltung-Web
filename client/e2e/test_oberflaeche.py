"""
Oberflächentest „Civic Modernism“ und UX-Befunde (#363, #361) auf dem Wegwerf-Mandanten „e2e-schreiben“ (make web-e2e
legt ihn an und entfernt ihn wieder):

- Seitenleiste mit echten Links (Adresse, neuer Tab), einklappbar, Zustand nach Neuladen erhalten
- KPI-Leiste auf der Startseite mit Weg zu allen Kennzahlen
- Listen: Link in der ersten Zelle, gewählte Zeile mit aria-current; Status als Badge mit Text
- Fokus: Öffnen per Tastatur → Überschrift des Details; Schließen → zurück zum Link der Zeile; Kontexthilfe → zurück
  zum Hilfe-Knopf
- globale Suche: „Alle … anzeigen“ öffnet die Pächterliste mit dem Suchtext
- axe-core ohne Befund. Die zusätzlichen Pächter werden am Ende wieder gelöscht.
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
NAMEN = [f"Civic Testbetrieb {i}" for i in range(1, 9)]  # mehr als eine Gruppe der Suche fasst (6)


def sql(text: str, *werte):
    conn = psycopg2.connect(**DB)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute("SELECT set_config('pacht.quelle', 'QGIS (Test)', false), set_config('pacht.aenderungsgrund', 'Test', false);")
        cur.execute(text, werte)
        erg = cur.fetchall() if cur.description else None
    conn.close()
    return erg


def axe(seite, name):
    seite.evaluate(AXE)  # über das Debug-Protokoll: nicht von der CSP blockiert (#15)
    v = seite.evaluate("async (r) => (await axe.run(document, r)).violations", REGELN)
    assert not v, f"{name}: " + "; ".join(f"{x['id']} ({len(x['nodes'])}×)" for x in v)


def ablauf(seite):
    seite.goto(f"{BASIS}/{M}")
    seite.wait_for_selector("#username", timeout=20000)
    seite.fill("#username", "m.muster")
    seite.fill("#password", "demo")
    seite.click("#kc-login")
    expect(seite.locator("main h1")).to_have_text("Start", timeout=20000)

    # Seitenleiste: Links mit Adresse, einklappbar
    nav = seite.get_by_role("navigation", name="Bereiche")
    vertraege = nav.get_by_role("link", name="Verträge")
    expect(vertraege).to_have_attribute("href", f"/{M}/vertraege")
    expect(nav.get_by_role("link", name="Start")).to_have_attribute("aria-current", "page")
    # KPI-Leiste
    expect(seite.get_by_role("heading", name="Kennzahlen")).to_be_visible(timeout=10000)
    expect(seite.locator(".kpi-leiste .kachel")).to_have_count(4)
    axe(seite, "Start mit Kennzahlen")
    knopf = nav.get_by_role("button", name="Seitenleiste einklappen")
    knopf.click()
    expect(seite.locator(".rahmen")).to_have_class("rahmen eingeklappt")
    expect(nav.get_by_role("link", name="Verträge")).to_be_visible()  # Name bleibt (sr-only)
    seite.reload()
    expect(seite.locator(".rahmen.eingeklappt")).to_be_visible(timeout=20000)
    axe(seite, "Seitenleiste eingeklappt")
    nav.get_by_role("button", name="Seitenleiste ausklappen").click()
    expect(seite.locator(".rahmen.eingeklappt")).to_have_count(0)

    # Vertragsliste: Link in der ersten Zelle, Fokus auf das Detail und zurück
    nav.get_by_role("link", name="Verträge").click()
    # Zeile über ihren Link finden – frühere Tests legen weitere Verträge an, die Reihenfolge ist nicht fest
    ziel = f'a.zeilen-link[href="/{M}/vertraege/PV-2024-001"]'
    link = seite.locator(f".tabelle tbody {ziel}")
    zeile = seite.locator(".tabelle tbody tr", has=seite.locator(ziel))  # has: relativ zur Zeile
    expect(link).to_be_visible(timeout=20000)
    expect(zeile.locator(".badge", has_text="Aktiv")).to_be_visible()
    link.focus()
    seite.keyboard.press("Enter")
    titel = seite.locator(".detail h2")
    expect(titel).to_have_text("PV-2024-001", timeout=10000)
    expect(titel).to_be_focused()
    expect(zeile).to_have_attribute("aria-current", "true")
    axe(seite, "Vertrag geöffnet")
    seite.get_by_role("button", name="Detail schließen").click()
    expect(seite.locator(".detail")).to_have_count(0)
    expect(link).to_be_focused()

    # Kontexthilfe: Schließen bringt den Fokus zum Hilfe-Knopf zurück
    hilfe = seite.get_by_role("button", name="Hilfe zu dieser Seite (F1)")
    hilfe.click()
    seite.get_by_role("button", name="Hilfe schließen").click()
    expect(hilfe).to_be_focused()

    # globale Suche: mehr Pächter als eine Gruppe fasst → „Alle … anzeigen“ öffnet die Liste mit dem Suchtext
    suche = seite.get_by_role("combobox", name="Globale Suche")
    suche.fill("Civic Testbetrieb")
    alle = seite.get_by_role("option", name="Alle 8 in Pächter anzeigen", exact=False)
    expect(alle).to_be_visible(timeout=10000)
    alle.click()
    assert seite.url.endswith(f"/{M}/paechter"), seite.url
    expect(seite.get_by_role("searchbox").first).to_have_value("Civic Testbetrieb")
    # die Listensuche ist breiter als die globale Suche (frühere Tests legen weitere Pächter an): alle 8 sind dabei
    expect(seite.locator(".tabelle tbody tr", has_text="Civic Testbetrieb")).to_have_count(8, timeout=10000)


start = sql("SELECT coalesce(max(id), 0) FROM pacht.partei;")[0][0]
for i, name in enumerate(NAMEN, start=1):
    sql("INSERT INTO pacht.partei (partei_nr, nachname_oder_firma, ort) VALUES (%s, %s, 'Musterstadt');", f"CIV-{i}", name)
try:
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        ablauf(browser.new_context(viewport={"width": 1440, "height": 900}, locale="de-DE").new_page())
        browser.close()
finally:
    sql("DELETE FROM pacht.partei WHERE id > %s AND partei_nr LIKE 'CIV-%%';", start)
print("Oberfläche (Civic Modernism, Fokus, Links, Suche) im Browser: ok")
