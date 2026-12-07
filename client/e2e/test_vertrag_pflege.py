"""
Oberflächentest Verträge anlegen, bearbeiten, löschen (#305) auf dem Wegwerf-Mandanten „e2e-schreiben“:
Neuer Vertrag (Nummer vorgeschlagen, unbefristet), bearbeiten mit eigener Adresse, Nummer ändern, löschen nur
Fachadministration mit Begründung, nicht löschbar bei Pachtflächen; axe-core.
"""
import os
import sys
import urllib.request
from datetime import date

import psycopg2
from playwright.sync_api import expect, sync_playwright

BASIS = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8090"
M = "e2e-schreiben"
DB = dict(host="localhost", port=int(os.environ.get("PACHT_DEMO_DB_PORT", "55436")), dbname="pacht_wegwerf_e2e_schreiben",
          user="pacht_admin", password=os.environ.get("PACHT_DEMO_DB_PASSWORT", "pacht_geheim"))
AXE = urllib.request.urlopen("https://cdn.jsdelivr.net/npm/axe-core@4.10.2/axe.min.js", timeout=30).read().decode()
REGELN = {"runOnly": {"type": "tag", "values": ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]}}
NR = f"PV-{date.today().year}-001"


def sql(text, *werte):
    conn = psycopg2.connect(**DB)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute(text, werte)
        erg = cur.fetchall() if cur.description else None
    conn.close()
    return erg


def pruefe_axe(seite, wo):
    seite.evaluate(AXE)  # über das Debug-Protokoll: nicht von der CSP blockiert (#15)
    v = seite.evaluate("async (r) => (await axe.run(document, r)).violations", REGELN)
    assert not v, wo + ": " + "; ".join(f"{x['id']} ({len(x['nodes'])}×)" for x in v)


def anmelden(seite, benutzer, ziel):
    seite.goto(f"{BASIS}{ziel}")
    seite.wait_for_selector("#username", timeout=20000)
    seite.fill("#username", benutzer)
    seite.fill("#password", "demo")
    seite.click("#kc-login")


with sync_playwright() as pw:
    browser = pw.chromium.launch()
    maria = browser.new_context(viewport={"width": 1440, "height": 900}, locale="de-DE").new_page()
    anmelden(maria, "m.muster", f"/{M}/vertraege")
    maria.get_by_role("button", name="Neuer Vertrag").click(timeout=20000)
    assert maria.url.endswith(f"/{M}/vertraege/neu"), maria.url
    expect(maria.get_by_label("Vertragsnummer *")).to_have_value(NR, timeout=10000)
    maria.get_by_label("Pächter *").select_option(label="Westhoff Agrar KG, Markus (P-2026-003)")
    maria.get_by_label("Pachtende").fill("")  # unbefristet
    maria.get_by_label("Aktenzeichen").fill("AZ-E2E-1")
    maria.evaluate(AXE)  # über das Debug-Protokoll: nicht von der CSP blockiert (#15)
    v = maria.evaluate("async (r) => (await axe.run(document, r)).violations", REGELN)
    assert not v, "; ".join(f"{x['id']} ({len(x['nodes'])}×)" for x in v)
    maria.get_by_role("button", name="Anlegen", exact=True).click()
    expect(maria.locator(".detail h2")).to_have_text(NR, timeout=10000)
    assert maria.url.endswith(f"/{M}/vertraege/{NR}"), maria.url
    expect(maria.locator(".detail dd", has_text="unbefristet")).to_have_count(1)

    # Bearbeiten: Status und Ende, dann die Nummer
    maria.get_by_role("button", name="Bearbeiten").click()
    assert maria.url.endswith(f"/{M}/vertraege/{NR}/bearbeiten"), maria.url
    maria.get_by_label("Status *").select_option(label="Gekündigt")
    maria.get_by_label("Pachtende").fill("2031-09-30")
    pruefe_axe(maria, "Vertrag bearbeiten")
    maria.get_by_role("button", name="Speichern (2)").click()
    expect(maria.locator(".detail .leise").first).to_contain_text("Gekündigt", timeout=10000)
    expect(maria.locator(".detail dd", has_text="30.09.2031")).to_have_count(1)
    maria.get_by_role("button", name="Bearbeiten").click()
    maria.get_by_label("Vertragsnummer *").fill(NR + "A")
    maria.get_by_role("button", name="Speichern (1)").click()
    expect(maria.locator(".detail h2")).to_have_text(NR + "A", timeout=10000)
    assert maria.url.endswith(f"/{M}/vertraege/{NR}A"), maria.url
    expect(maria.get_by_role("button", name="Löschen")).to_have_count(0)  # Sachbearbeitung löscht nicht

    # Löschen (Fachadministration): mit Pachtflächen nicht möglich, sonst mit Begründung
    volker = browser.new_context(viewport={"width": 1440, "height": 900}, locale="de-DE").new_page()
    anmelden(volker, "v.verwaltung", f"/{M}/vertraege/PV-2025-002")
    volker.get_by_role("button", name="Löschen").click(timeout=20000)
    expect(volker.locator(".hinweise", has_text="Nicht löschbar")).to_contain_text("Pachtlos", timeout=10000)
    volker.get_by_role("button", name="Abbrechen", exact=True).click()
    volker.goto(f"{BASIS}/{M}/vertraege/{NR}A")
    volker.get_by_role("button", name="Löschen").click(timeout=20000)
    volker.get_by_role("button", name="Vertrag löschen").click()
    expect(volker.get_by_label("Begründung (vorgeschrieben)")).to_be_focused(timeout=10000)
    pruefe_axe(volker, "Vertrag löschen mit Begründung")
    volker.get_by_label("Begründung (vorgeschrieben)").fill("Testanlage")
    volker.get_by_role("button", name="Vertrag löschen").click()
    expect(volker.locator(".detail h2")).to_have_count(0, timeout=10000)
    assert volker.url.endswith(f"/{M}/vertraege"), volker.url
    assert sql("SELECT grund FROM pacht.vertrag_loeschung WHERE vertragsnummer = %s;", NR + "A") == [("Testanlage",)]
    assert sql("SELECT count(*) FROM pacht.fn_vorgang_pruefen();")[0][0] == 0
    browser.close()
print("Verträge anlegen, bearbeiten und löschen im Browser: ok")
