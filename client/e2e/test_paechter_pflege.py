"""
Oberflächentest Pächter anlegen und entfernen (#303) auf dem Wegwerf-Mandanten „e2e-schreiben“: Neuer Pächter mit
Nummernvorschlag und Doubletten-Hinweis, deaktivieren und reaktivieren (auch mit Auswahl, Pächter mit Vertrag
bleiben), löschen nur für die Fachadministration mit Begründung.
"""
import os
import sys
from datetime import date

import urllib.request

import psycopg2
from playwright.sync_api import expect, sync_playwright

BASIS = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8090"
BILD = sys.argv[2] if len(sys.argv) > 2 else ""
AXE = urllib.request.urlopen("https://cdn.jsdelivr.net/npm/axe-core@4.10.2/axe.min.js", timeout=30).read().decode()
REGELN = {"runOnly": {"type": "tag", "values": ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]}}
M = "e2e-schreiben"
DB = dict(host="localhost", port=int(os.environ.get("PACHT_DEMO_DB_PORT", "55436")), dbname="pacht_wegwerf_e2e_schreiben",
          user="pacht_admin", password=os.environ.get("PACHT_DEMO_DB_PASSWORT", "pacht_geheim"))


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
    anmelden(maria, "m.muster", f"/{M}/paechter")
    expect(maria.locator("h1")).to_have_text("Pächter", timeout=20000)

    # Neuer Pächter: Nummer vorgeschlagen, Doubletten-Hinweis, dann anderer Name
    maria.get_by_role("button", name="Neuer Pächter").click()
    assert maria.url.endswith(f"/{M}/paechter/neu"), maria.url
    jahr = date.today().year
    expect(maria.get_by_label("Pächternummer *")).to_have_value(f"P-{jahr}-004" if jahr == 2026 else f"P-{jahr}-001")
    maria.get_by_label("Name bzw. Firma *").fill("Hof Schulze Berge GbR")
    maria.get_by_label("Vorname").fill("Heinrich")
    maria.get_by_role("button", name="Anlegen", exact=True).click()
    hinweis = maria.locator(".hinweise.doubletten")
    expect(hinweis).to_contain_text("Hof Schulze-Berge GbR, Heinrich", timeout=10000)
    expect(maria.get_by_role("button", name="Trotzdem anlegen")).to_be_visible()
    axe(maria, "Neuer Pächter mit Doubletten-Hinweis")
    if BILD:
        maria.screenshot(path=BILD)
    maria.get_by_label("Name bzw. Firma *").fill("Grünland Meyer")
    maria.get_by_label("Vorname").fill("Jana")
    expect(hinweis).to_have_count(0)  # geänderte Angaben → neu prüfen
    maria.get_by_role("button", name="Anlegen", exact=True).click()
    expect(maria.locator(".detail h2")).to_have_text("Grünland Meyer, Jana", timeout=10000)
    neu_id = maria.url.rsplit("/", 1)[1]
    assert neu_id.isdigit(), maria.url

    # Deaktivieren aus dem Detail
    maria.get_by_role("button", name="Deaktivieren").click()
    expect(maria.get_by_role("button", name="1 Pächter deaktivieren")).to_be_visible(timeout=10000)
    maria.get_by_role("button", name="1 Pächter deaktivieren").click()
    expect(maria.locator(".erfolg")).to_have_text("1 Pächter deaktiviert.", timeout=10000)
    expect(maria.locator(".tabelle tbody tr", has_text="Grünland Meyer")).to_have_count(0)  # Filter „aktive“

    # Auswahl im Filter „alle“: mit Vertrag bleibt, der inaktive wird reaktiviert
    maria.select_option("select[aria-label='Filter']", "alle")
    maria.get_by_label("Grünland Meyer, Jana wählen").check()
    maria.get_by_label("Hof Schulze-Berge GbR, Heinrich wählen").check()
    maria.get_by_role("toolbar").get_by_role("button", name="Deaktivieren").click()
    expect(maria.locator(".hinweise", has_text="Bleiben bestehen")).to_contain_text("PV-2024-001", timeout=10000)
    axe(maria, "Pächter entfernen")
    maria.get_by_role("button", name="Abbrechen", exact=True).click()
    maria.get_by_role("toolbar").get_by_role("button", name="Reaktivieren").click()
    maria.get_by_role("button", name="1 Pächter reaktivieren").click()
    expect(maria.locator(".erfolg")).to_have_text("1 Pächter reaktiviert.", timeout=10000)
    assert sql("SELECT aktiv FROM pacht.partei WHERE id = %s;", int(neu_id))[0][0] is True
    expect(maria.get_by_role("button", name="Löschen")).to_have_count(0)  # Sachbearbeitung löscht nicht

    # Löschen: Fachadministration, Begründung laut Katalog vorgeschrieben
    sql("UPDATE pacht.vorgang_aktionsart SET begruendung = 'PFLICHT' WHERE code = 'PAECHTER_GELOESCHT';")
    volker = browser.new_context(viewport={"width": 1440, "height": 900}, locale="de-DE").new_page()
    anmelden(volker, "v.verwaltung", f"/{M}/paechter/{neu_id}")
    expect(volker.locator(".detail h2")).to_have_text("Grünland Meyer, Jana", timeout=20000)
    volker.get_by_role("button", name="Löschen").click()
    knopf = volker.get_by_role("button", name="1 Pächter löschen")
    knopf.click()
    feld = volker.get_by_label("Begründung (vorgeschrieben)")
    expect(feld).to_be_focused(timeout=10000)
    feld.fill("Testanlage")
    knopf.click()
    expect(volker.locator(".erfolg")).to_have_text("1 Pächter gelöscht.", timeout=10000)
    assert volker.url.endswith(f"/{M}/paechter"), volker.url
    assert sql("SELECT count(*) FROM pacht.partei WHERE id = %s;", int(neu_id))[0][0] == 0
    assert sql("SELECT abschlussgrund FROM pacht.vorgang WHERE objekt_art = 'PAECHTER' AND objekt_schluessel = %s;",
               neu_id)[0][0] == "Pächter gelöscht: Testanlage"
    assert sql("SELECT count(*) FROM pacht.fn_vorgang_pruefen();")[0][0] == 0
    browser.close()
print("Pächter anlegen und entfernen im Browser: ok")
