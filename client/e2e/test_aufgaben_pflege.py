"""
Oberflächentest Aufgaben bearbeiten (#307) auf dem Wegwerf-Mandanten „e2e-schreiben“: neue Aufgabe am Vertrag,
bearbeiten, Checkliste über Kriterien, Außendienst hakt ab, notiert und erledigt; Aufgabe für eine Pächter-Auswahl;
axe-core auf Formular und Kriterien-Baukasten.
"""
import os
import sys
import urllib.request
from datetime import date, timedelta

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


def axe(seite, name):
    seite.evaluate(AXE)  # über das Debug-Protokoll: nicht von der CSP blockiert (#15)
    v = seite.evaluate("async (r) => (await axe.run(document, r)).violations", REGELN)
    assert not v, f"{name}: " + "; ".join(f"{x['id']} ({len(x['nodes'])}×)" for x in v)


def anmelden(seite, benutzer, ziel):
    seite.goto(f"{BASIS}{ziel}")
    seite.wait_for_selector("#username", timeout=20000)
    seite.fill("#username", benutzer)
    seite.fill("#password", "demo")
    seite.click("#kc-login")


with sync_playwright() as pw:
    browser = pw.chromium.launch()
    maria = browser.new_context(viewport={"width": 1440, "height": 900}, locale="de-DE").new_page()
    anmelden(maria, "m.muster", f"/{M}/vertraege/PV-2024-001/aufgaben")
    maria.get_by_role("button", name="Neue Aufgabe am Vertrag").click(timeout=20000)
    assert maria.url.endswith(f"/{M}/aufgaben/neu/PV-2024-001"), maria.url
    expect(maria.get_by_label("Vertrag (Nummer, optional)")).to_have_value("PV-2024-001", timeout=10000)
    maria.get_by_label("Titel *").fill("Zaun prüfen")
    maria.get_by_label("Fällig am *").fill((date.today() + timedelta(days=3)).isoformat())
    axe(maria, "Neue Aufgabe")
    maria.get_by_role("button", name="Anlegen", exact=True).click()
    expect(maria.locator(".detail h2")).to_have_text("Zaun prüfen", timeout=10000)
    aufgabe = maria.url.rsplit("/", 1)[1]
    expect(maria.locator(".detail dd", has_text="PV-2024-001")).to_have_count(1)

    # bearbeiten
    maria.get_by_role("button", name="Bearbeiten").click()
    maria.get_by_label("Priorität *").select_option(label="hoch")
    maria.get_by_role("button", name="Speichern (1)").click()
    expect(maria.locator(".detail .leise").first).to_contain_text("Priorität hoch", timeout=10000)

    # Checkliste über Kriterien: aktive Verträge
    maria.get_by_role("button", name="Einträge hinzufügen …").click()
    maria.get_by_role("radio", name="nach Kriterien", exact=False).check()
    maria.get_by_role("button", name="+ Bedingung").click()
    maria.get_by_label("Bedingung 1: Feld").select_option(label="Status")
    maria.get_by_label("Bedingung 1: Werte").select_option(["AKTIV"])
    maria.get_by_role("button", name="Treffer anzeigen").click()
    expect(maria.locator(".kriterien .vorschau-folgen")).to_contain_text("Treffer", timeout=10000)
    axe(maria, "Kriterien-Baukasten")
    maria.get_by_role("button", name="Kriterien übernehmen").click()
    expect(maria.locator(".erfolg")).to_contain_text("neu in der Liste", timeout=10000)
    expect(maria.locator(".checkliste li").first).to_be_visible(timeout=10000)  # Liste lädt nach der Meldung neu
    anzahl = maria.locator(".checkliste li").count()

    # Außendienst: abhaken, Notiz, erledigen – aber nicht bearbeiten
    frieda = browser.new_context(viewport={"width": 1440, "height": 900}, locale="de-DE").new_page()
    anmelden(frieda, "f.feld", f"/{M}/aufgaben/{aufgabe}")
    expect(frieda.locator(".detail h2")).to_have_text("Zaun prüfen", timeout=20000)
    expect(frieda.get_by_role("button", name="Bearbeiten")).to_have_count(0)
    frieda.locator(".checkliste input[type=checkbox]").first.check()
    expect(frieda.locator(".detail h3", has_text="Checkliste")).to_contain_text(f"(1/{anzahl} erledigt)", timeout=10000)
    frieda.get_by_label("Neue Notiz").fill("Tor klemmt, Pächter informiert")
    frieda.get_by_role("button", name="Notiz hinzufügen").click()
    expect(frieda.locator(".aktionen li", has_text="Tor klemmt")).to_have_count(1, timeout=10000)
    frieda.get_by_role("button", name="Erledigt …").click()
    frieda.get_by_label("Vermerk zur Erledigung (optional)").fill("repariert")
    frieda.get_by_role("button", name="Als erledigt abschließen").click()
    expect(frieda.locator(".erfolg")).to_have_text("Erledigt.", timeout=10000)
    assert sql("SELECT status, erledigt_von FROM pacht.aufgabe WHERE id = %s;", int(aufgabe))[0] == \
        ("ERLEDIGT", "Frieda Feld (f.feld)")

    # Aufgabe für eine Auswahl in der Pächterliste
    maria.goto(f"{BASIS}/{M}/paechter")
    maria.get_by_label("Ökohof Brinkmann, Katharina wählen").check(timeout=20000)
    maria.get_by_label("Westhoff Agrar KG, Markus wählen").check()
    maria.get_by_role("button", name="Aufgabe für Auswahl …").click()
    expect(maria.locator(".detail")).to_contain_text("2 Pächter aus der Auswahl", timeout=10000)
    maria.get_by_label("Titel *").fill("Pachtzinsanpassung ankündigen")
    maria.get_by_label("Fällig am *").fill((date.today() + timedelta(days=10)).isoformat())
    maria.get_by_role("button", name="Anlegen", exact=True).click()
    expect(maria.locator(".detail h2")).to_have_text("Pachtzinsanpassung ankündigen", timeout=10000)
    expect(maria.locator(".checkliste li")).to_have_count(2)
    assert sql("SELECT count(*) FROM pacht.fn_vorgang_pruefen();")[0][0] == 0
    browser.close()
print("Aufgaben bearbeiten im Browser: ok")
