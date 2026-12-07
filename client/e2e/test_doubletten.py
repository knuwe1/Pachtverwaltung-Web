"""
Oberflächentest Pächter-Doubletten (#304) auf dem Wegwerf-Mandanten „e2e-schreiben“: Suchlauf als
Hintergrundaufgabe (Worker der Demo-Umgebung), Arbeitsliste, Vergleich mit Wahl der Angaben, Vereinigen mit
vorgeschriebener Begründung (Sachbearbeitung: Quelle wird deaktiviert), axe-core.
"""
import os
import sys
import urllib.request

import psycopg2
from playwright.sync_api import expect, sync_playwright

BASIS = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8090"
BILD = sys.argv[2] if len(sys.argv) > 2 else ""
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


dublette = sql("INSERT INTO pacht.partei (partei_nr, nachname_oder_firma, vorname, ort, telefon) VALUES "
               "('D-E2E', 'Hof Schulze Berge GbR', 'Heinrich', 'Musterstadt', '0251-77') RETURNING id;")[0][0]

with sync_playwright() as pw:
    browser = pw.chromium.launch()
    maria = browser.new_page(viewport={"width": 1440, "height": 900}, locale="de-DE")
    maria.goto(f"{BASIS}/{M}/paechter")
    maria.wait_for_selector("#username", timeout=20000)
    maria.fill("#username", "m.muster")
    maria.fill("#password", "demo")
    maria.click("#kc-login")
    maria.get_by_role("button", name="Doubletten").click(timeout=20000)
    assert maria.url.endswith(f"/{M}/paechter/doubletten"), maria.url
    expect(maria.locator("h1")).to_have_text("Pächter-Doubletten")

    # Suchlauf im Hintergrund, danach Arbeitsliste
    maria.get_by_role("button", name="Suchlauf starten").click()
    zeile = maria.locator(".tabelle tbody tr", has_text="D-E2E")
    expect(zeile).to_have_count(1, timeout=30000)
    expect(maria.locator(".liste-kopf p.leise")).to_contain_text("Suchlauf vom")
    zeile.click()

    # Vergleich: der Pächter mit Vertrag bleibt (Vorschlag); abweichende Telefonnummer wählbar
    expect(maria.get_by_role("radio", name="Hof Schulze-Berge GbR, Heinrich", exact=False).first).to_be_checked(timeout=10000)
    telefon = maria.get_by_label("Telefon übernehmen")
    expect(telefon).to_be_visible()
    telefon.select_option("0251-77")
    expect(maria.locator(".vorschau-folgen")).to_contain_text("Verträge auf den bleibenden Pächter: keine")
    expect(maria.get_by_role("radio", name="gelöscht", exact=False)).to_have_count(0)  # Sachbearbeitung: nur deaktivieren
    maria.wait_for_timeout(300)
    maria.evaluate(AXE)  # über das Debug-Protokoll: nicht von der CSP blockiert (#15)
    v = maria.evaluate("async (r) => (await axe.run(document, r)).violations", REGELN)
    assert not v, "; ".join(f"{x['id']} ({len(x['nodes'])}×)" for x in v)
    if BILD:
        maria.screenshot(path=BILD)

    # Begründung vorgeschrieben (Aktionskatalog: Pächter vereinigt = Pflicht)
    maria.get_by_role("button", name="Vereinigen", exact=True).click()
    expect(maria.locator(".detail .warnung")).to_contain_text("Begründung")
    maria.get_by_label("Begründung (vorgeschrieben)").fill("doppelt erfasst")
    maria.get_by_role("button", name="Vereinigen", exact=True).click()
    expect(maria.locator(".erfolg")).to_contain_text("vereinigt", timeout=10000)
    expect(maria.locator(".tabelle tbody tr", has_text="D-E2E")).to_have_count(0)
    aktiv, = sql("SELECT aktiv FROM pacht.partei WHERE id = %s;", dublette)[0]
    telefon_ziel, = sql("SELECT telefon FROM pacht.partei WHERE partei_nr = 'P-2026-001';")[0]
    assert aktiv is False and telefon_ziel == "0251-77", (aktiv, telefon_ziel)
    assert sql("SELECT count(*) FROM pacht.fn_vorgang_pruefen();")[0][0] == 0
    browser.close()
print("Pächter-Doubletten im Browser: ok")
