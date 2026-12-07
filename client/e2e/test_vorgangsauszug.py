"""
Oberflächentest Vorgangsauszug und Integritätsprüfung (#312) auf dem Wegwerf-Mandanten „e2e-schreiben“: Prüfung
startet die Integritätsprüfung im Arbeitskorb (Worker der Demo-Umgebung), Auszug als PDF und CSV aus der Vertragsakte;
die Fachadministration legt einen Auszug am Vertrag ab; axe-core.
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


def anmelden(browser, wer, adresse):
    seite = browser.new_context(viewport={"width": 1440, "height": 900}, locale="de-DE", accept_downloads=True).new_page()
    seite.goto(adresse)
    seite.wait_for_selector("#username", timeout=20000)
    seite.fill("#username", wer)
    seite.fill("#password", "demo")
    seite.click("#kc-login")
    return seite


with sync_playwright() as pw:
    browser = pw.chromium.launch()
    # Prüfung: Integrität im Arbeitskorb
    rita = anmelden(browser, "r.revision", f"{BASIS}/{M}/start")
    kasten = rita.locator("section.integritaet")
    expect(kasten).to_contain_text("Noch keine Integritätsprüfung", timeout=20000)
    axe(rita, "Start mit Integrität")
    kasten.get_by_role("button", name="Jetzt prüfen und versiegeln").click()
    expect(kasten).to_contain_text("Prüfsummenkette in Ordnung", timeout=60000)
    expect(kasten).to_contain_text("Alle Einträge sind versiegelt.")

    # Auszug aus der Vertragsakte
    rita.goto(f"{BASIS}/{M}/vertraege/PV-2024-001/vorgang")
    rita.get_by_role("button", name="Vorgangsauszug …").click(timeout=20000)
    rita.locator("#az-sicht").select_option("bearbeitung")
    axe(rita, "Vorgangsauszug")
    rita.get_by_role("button", name="Auszug (PDF)").click()
    expect(rita.locator("dialog.vorschau iframe")).to_be_visible(timeout=20000)
    rita.get_by_role("button", name="Vorschau schließen").click()
    with rita.expect_download() as dl:
        rita.get_by_role("button", name="CSV").click()
    assert dl.value.suggested_filename.endswith(".csv")
    expect(rita.get_by_role("button", name="Am Vertrag ablegen")).to_have_count(0)  # Prüfung bearbeitet nicht

    # Fachadministration legt den Auszug am Vertrag ab
    vera = anmelden(browser, "v.verwaltung", f"{BASIS}/{M}/vertraege/PV-2024-001/vorgang")
    vera.get_by_role("button", name="Vorgangsauszug …").click(timeout=20000)
    vera.get_by_role("button", name="Am Vertrag ablegen").click()
    expect(vera.locator(".auszug .erfolg")).to_contain_text("unter Dokumente abgelegt", timeout=20000)
    assert sql("""SELECT count(*) FROM pacht.dokument d JOIN pacht.vertrag v ON v.id = d.vertrag_id
                  WHERE v.vertragsnummer = 'PV-2024-001' AND d.titel LIKE 'Vorgangsauszug %%';""")[0][0] == 1
    assert sql("SELECT count(*) FROM pacht.fn_vorgang_pruefen();")[0][0] == 0
    browser.close()
print("Vorgangsauszug und Integritätsprüfung im Browser: ok")
