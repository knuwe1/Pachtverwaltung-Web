"""
Oberflächentest der Hintergrundaufgaben (#272) gegen die laufende Demo-Umgebung (make web-up), Playwright:
Anmelden als r.revision → Integritätsprüfung starten → Ergebnis; Probelauf → Fortschritt erscheint live
(Ereignisstrom durch nginx ungepuffert) → fertig.
Meldungen (#415): Statuskennzeichen als Text, Meldung ausblenden und wieder einblenden, „Erledigte ausblenden“,
Ergebnis aus der Meldung herunterladen (Sicherung), axe-core ohne Befund.
"""
import os
import re
import sys
import urllib.request

import psycopg2
from playwright.sync_api import expect, sync_playwright

BASIS = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8090"
AXE = urllib.request.urlopen("https://cdn.jsdelivr.net/npm/axe-core@4.10.2/axe.min.js", timeout=30).read().decode()
WEGWERF = dict(host="localhost", port=int(os.environ.get("PACHT_DEMO_DB_PORT", "55436")),
               dbname="pacht_wegwerf_e2e_schreiben", user="pacht_admin",
               password=os.environ.get("PACHT_DEMO_DB_PASSWORT", "pacht_geheim"))
REGELN = {"runOnly": {"type": "tag", "values": ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]}}


def anmelden(seite, benutzer: str, mandant: str = "musterstadt") -> None:
    seite.goto(f"{BASIS}/{mandant}")
    seite.wait_for_selector("#username", timeout=20000)
    seite.fill("#username", benutzer)
    seite.fill("#password", "demo")
    seite.click("#kc-login")
    seite.wait_for_selector("text=Hintergrundaufgaben", timeout=20000)


def axe(seite, name: str) -> None:
    seite.wait_for_timeout(600)
    seite.evaluate(AXE)  # über das Debug-Protokoll: nicht von der CSP blockiert (#15)
    erg = seite.evaluate("async (r) => await axe.run(document.querySelector('section.auftraege'), r)", REGELN)
    befunde = [f"{v['id']} ({len(v['nodes'])}×: {v['nodes'][0]['target']})" for v in erg["violations"]]
    assert not befunde, f"{name}: {befunde}"


with sync_playwright() as pw:
    browser = pw.chromium.launch()
    seite = browser.new_page(viewport={"width": 1280, "height": 800}, locale="de-DE")
    anmelden(seite, "r.revision")

    seite.click("button:has-text('Integrität der Vorgänge prüfen')")
    seite.wait_for_selector("text=Prüfsummenkette in Ordnung", timeout=30000)

    seite.click("button:has-text('Probelauf')")
    seite.wait_for_selector(".auftrag-liste li[data-status='laeuft'] progress", timeout=15000)
    wert = seite.get_attribute(".auftrag-liste li[data-status='laeuft'] progress", "value")
    seite.wait_for_selector(".auftrag-liste li:first-child[data-status='fertig']", timeout=30000)
    erste = seite.locator(".auftrag-liste li").first
    expect(erste).to_contain_text("Fertig")
    expect(erste).to_contain_text(re.compile(r"heute \d\d:\d\d"))
    expect(erste).to_contain_text("Schritte gezählt")
    axe(seite, "Meldungen")

    # einzeln ausblenden, über „Ausgeblendete zeigen“ wieder einblenden
    kennung = erste.get_attribute("aria-labelledby")
    erste.get_by_role("button", name=re.compile("^Meldung ausblenden: Probelauf")).click()
    expect(seite.locator(f".auftrag-liste li[aria-labelledby='{kennung}']")).to_have_count(0)
    seite.get_by_role("button", name=re.compile(r"^Ausgeblendete zeigen \(\d+\)")).click()
    versteckt = seite.locator(f".auftrag-liste.ausgeblendet li[aria-labelledby='{kennung}']")
    expect(versteckt).to_be_visible()
    axe(seite, "Ausgeblendete Meldungen")
    versteckt.get_by_role("button", name="Wieder einblenden").click()
    expect(seite.locator(f".auftrag-liste:not(.ausgeblendet) li[aria-labelledby='{kennung}']")).to_be_visible()

    # alle erledigten ausblenden: danach steht keine fertige Meldung mehr da
    seite.get_by_role("button", name=re.compile(r"^Erledigte ausblenden")).click()
    expect(seite.locator(".auftrag-liste:not(.ausgeblendet) li[data-status='fertig']")).to_have_count(0)
    seite.reload()
    seite.wait_for_selector("text=Hintergrundaufgaben", timeout=20000)
    expect(seite.locator(".auftrag-liste:not(.ausgeblendet) li[data-status='fertig']")).to_have_count(0)

    # Sachbearbeitung auf dem Wegwerf-Mandanten (die Aufgaben schreiben in dessen Datenbank)
    seite = browser.new_context(viewport={"width": 1280, "height": 800}, locale="de-DE").new_page()
    anmelden(seite, "m.muster", "e2e-schreiben")
    seite.click("button:has-text('Gliederung der Flurstücke prüfen')")
    karte = seite.locator(".auftrag-liste li[data-status='fertig']", has_text="Gliederung der Flurstücke prüfen").first
    expect(karte).to_contain_text(re.compile("doppelt verpachtet|Keine Befunde"), timeout=60000)
    seite.screenshot(path="/e2e-bilder/auftraege.png") if len(sys.argv) > 2 else None
    karte.get_by_role("button", name=re.compile("^Meldung ausblenden")).click()
    # erzeugtes Ergebnis aus der Meldung herunterladen: Sicherung als GeoPackage
    seite.click("button:has-text('Sicherung erstellen')")
    karte = seite.locator(".auftrag-liste li[data-status='fertig']", has_text="Sicherung erstellen").first
    expect(karte).to_contain_text(re.compile(r"Sicherung .*\.gpkg erstellt"), timeout=120000)
    with seite.expect_download() as dl:
        karte.get_by_role("button", name="Herunterladen (.gpkg)").click()
    assert dl.value.suggested_filename.endswith(".gpkg"), dl.value.suggested_filename
    axe(seite, "Meldung mit Ergebnis")
    # die Sicherung nicht in der Zwischenablage des Wegwerf-Mandanten liegen lassen (spätere Tests erwarten sie leer)
    conn = psycopg2.connect(**WEGWERF)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute("DELETE FROM pacht_job.datei;")
    conn.close()
    browser.close()
print(f"Hintergrundaufgaben im Browser: ok (Fortschritt live gesehen bei Schritt {wert}; Meldungen aus- und "
      "eingeblendet, Ergebnis heruntergeladen, axe ohne Befund)")
