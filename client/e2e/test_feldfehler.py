"""
Oberflächentest Fehler am Feld und Warnung bei ungespeicherten Änderungen (#359) auf dem Wegwerf-Mandanten
„e2e-schreiben“:

- Neuer Vertrag ohne Pächter und Pachtbeginn: Fehlerübersicht bekommt den Fokus, verweist auf die Felder; die Felder
  tragen aria-invalid und ihre Meldung (aria-describedby); korrigiert verschwindet der Fehler sofort
- Wechsel innerhalb der Anwendung, Zurück-Knopf und Abbrechen fragen bei Änderungen nach; „Abbrechen“ der Rückfrage
  bleibt im Formular; beim Schließen des Tabs hält beforeunload an
- nach dem Speichern bzw. ohne Änderung keine Rückfrage
- Vertrag bearbeiten (gemeinsamer Rahmen): Pachtende vor Pachtbeginn am Feld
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
TITEL = "Zaun prüfen (E2E Feldfehler)"


def sql(text, *werte):
    conn = psycopg2.connect(**DB)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute("SELECT set_config('pacht.quelle', 'QGIS (Test)', false), set_config('pacht.aenderungsgrund', 'Test', false);")
        cur.execute(text, werte)
        erg = cur.fetchall() if cur.description else None
    conn.close()
    return erg


def axe(seite, wo):
    seite.evaluate(AXE)  # über das Debug-Protokoll: nicht von der CSP blockiert (#15)
    v = seite.evaluate("async (r) => (await axe.run(document, r)).violations", REGELN)
    assert not v, wo + ": " + "; ".join(f"{x['id']} ({len(x['nodes'])}×: {x['nodes'][0]['target']})" for x in v)


def haelt_an(seite):
    """Würde das Schließen des Tabs aufgehalten (beforeunload)?"""
    return seite.evaluate("() => { const e = new Event('beforeunload', { cancelable: true }); "
                          "window.dispatchEvent(e); return e.defaultPrevented; }")


def ablauf(seite):
    rueckfragen = []
    antwort = {"ja": False}
    seite.on("dialog", lambda d: (rueckfragen.append(d.message), d.accept() if antwort["ja"] else d.dismiss()))

    seite.goto(f"{BASIS}/{M}/vertraege/neu")
    seite.wait_for_selector("#username", timeout=20000)
    seite.fill("#username", "m.muster")
    seite.fill("#password", "demo")
    seite.click("#kc-login")
    expect(seite.get_by_role("heading", name="Neuer Vertrag")).to_be_visible(timeout=20000)
    assert not haelt_an(seite)  # unverändert: keine Rückfrage

    # Pachtbeginn leeren, ohne Pächter anlegen → Fehler am Feld, Übersicht mit Fokus
    seite.locator("#feld-pachtbeginn").fill("")
    seite.get_by_role("button", name="Anlegen", exact=True).click()
    uebersicht = seite.locator(".fehleruebersicht")
    expect(uebersicht).to_be_focused(timeout=5000)
    expect(uebersicht.get_by_role("heading")).to_have_text("Bitte prüfen Sie diese 2 Angaben:")
    pachter = seite.locator("#feld-paechter_id")
    expect(pachter).to_have_attribute("aria-invalid", "true")
    expect(pachter).to_have_attribute("aria-describedby", "feld-paechter_id-fehler")
    expect(seite.locator("#feld-paechter_id-fehler")).to_have_text("Bitte einen Pächter wählen.")
    expect(seite.locator("#feld-pachtbeginn")).to_have_attribute("aria-invalid", "true")
    axe(seite, "Fehler am Feld")
    uebersicht.get_by_role("link", name="Bitte den Pachtbeginn angeben.").click()
    expect(seite.locator("#feld-pachtbeginn")).to_be_focused()

    # korrigiert: Fehler verschwindet sofort, Übersicht schrumpft
    seite.locator("#feld-pachtbeginn").fill("2027-01-01")
    expect(seite.locator("#feld-pachtbeginn")).not_to_have_attribute("aria-invalid", "true")
    expect(uebersicht.get_by_role("heading")).to_have_text("Bitte prüfen Sie diese Angabe:")
    pachter.select_option(index=1)
    expect(uebersicht).to_have_count(0)
    assert haelt_an(seite)  # geändert: Schließen des Tabs würde aufgehalten

    # Wechsel in einen anderen Bereich: Rückfrage, „Abbrechen“ bleibt im Formular
    seite.get_by_role("navigation", name="Bereiche").get_by_role("link", name="Pächter", exact=True).click()
    assert len(rueckfragen) == 1 and "noch nicht gespeichert" in rueckfragen[0], rueckfragen
    expect(seite.get_by_role("heading", name="Neuer Vertrag")).to_be_visible()
    assert seite.url.endswith(f"/{M}/vertraege/neu"), seite.url
    # Zurück im Browser: ebenfalls Rückfrage, Adresse bleibt
    seite.evaluate("() => history.back()")
    seite.wait_for_timeout(800)
    assert len(rueckfragen) == 2, rueckfragen
    expect(seite.get_by_role("heading", name="Neuer Vertrag")).to_be_visible()
    assert seite.url.endswith(f"/{M}/vertraege/neu"), seite.url
    # Abbrechen im Formular: Rückfrage; mit „OK“ verwerfen
    antwort["ja"] = True
    seite.get_by_role("button", name="Abbrechen", exact=True).click()
    assert len(rueckfragen) == 3, rueckfragen
    expect(seite.get_by_role("heading", name="Neuer Vertrag")).to_have_count(0, timeout=5000)
    assert not haelt_an(seite)

    # nach dem Speichern keine Rückfrage: neue Aufgabe anlegen
    antwort["ja"] = False
    seite.goto(f"{BASIS}/{M}/aufgaben/neu")
    expect(seite.locator("#feld-titel")).to_be_visible(timeout=20000)
    seite.get_by_role("button", name="Anlegen", exact=True).click()
    expect(seite.locator("#feld-titel-fehler")).to_have_text("Bitte einen Titel angeben.")
    seite.locator("#feld-titel").fill(TITEL)
    seite.locator("#feld-faellig_am").fill("2027-03-01")
    seite.get_by_role("button", name="Anlegen", exact=True).click()
    expect(seite.get_by_role("heading", name=TITEL)).to_be_visible(timeout=20000)
    assert len(rueckfragen) == 3, rueckfragen

    # gemeinsamer Rahmen (Vertrag bearbeiten): Pachtende vor Pachtbeginn am Feld, ohne zu speichern
    seite.goto(f"{BASIS}/{M}/vertraege/PV-2024-001/bearbeiten")
    expect(seite.locator("#feld-pachtende")).to_be_visible(timeout=20000)
    seite.locator("#feld-pachtende").fill("2000-01-01")
    seite.get_by_role("button", name="Speichern (1)").click()
    expect(seite.locator("#feld-pachtende-fehler")).to_have_text("Das Pachtende liegt vor dem Pachtbeginn.")
    expect(seite.locator(".fehleruebersicht")).to_be_focused()
    axe(seite, "Fehler am Feld im Bearbeiten")
    antwort["ja"] = True
    seite.get_by_role("button", name="Abbrechen", exact=True).click()
    assert len(rueckfragen) == 4, rueckfragen


try:
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        ablauf(browser.new_context(viewport={"width": 1440, "height": 900}, locale="de-DE").new_page())
        browser.close()
finally:
    sql("DELETE FROM pacht.aufgabe WHERE titel = %s;", TITEL)
    sql("DELETE FROM pacht.benutzer_einstellung WHERE schluessel LIKE 'entwurf.%%';")
print("Fehler am Feld und Rückfrage bei ungespeicherten Änderungen im Browser: ok")
