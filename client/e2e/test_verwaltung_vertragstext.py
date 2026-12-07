"""
Oberflächentest Verwaltung → Vertragstexte (#310) auf dem Wegwerf-Mandanten „e2e-schreiben“ (Fachadministration):
Textbaustein anlegen und als neue Version ändern, in einer Vorlage als Standard wählen, Vorschauen mit Musterwerten,
Verpächter, Umstellung „nur im Web“; axe-core.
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
    seite.goto(f"{BASIS}/{M}/verwaltung/vertragsvorlagen")
    seite.wait_for_selector("#username", timeout=20000)
    seite.fill("#username", "v.verwaltung")
    seite.fill("#password", "demo")
    seite.click("#kc-login")
    expect(seite.get_by_role("heading", name="Vertragsvorlagen")).to_be_visible(timeout=20000)
    seite.get_by_role("button", name="Fehlende Grundgerüste anlegen").click()
    expect(seite.get_by_role("button", name="Landpachtvertrag (Grundgerüst)")).to_be_visible(timeout=10000)
    axe(seite, "Vorlagen")

    # Textbaustein anlegen, dann ändern → Version 2
    seite.get_by_role("button", name="Textbausteine", exact=True).click()
    seite.get_by_role("button", name="Neuer Textbaustein").click()
    seite.get_by_label("Bezeichnung *").fill("Pachtzins Musterstadt")
    seite.get_by_label("Abschnitt", exact=True).select_option("PACHTZINS")
    seite.get_by_label("Landpacht", exact=True).check()
    text = seite.get_by_role("textbox", name="Text des Bausteins")
    text.click()
    seite.keyboard.type("Der Pachtzins beträgt {jahrespacht")
    expect(seite.get_by_role("listbox", name="Platzhalter").get_by_role("option").first).to_contain_text("«Vertrag.Jahrespacht»")
    seite.keyboard.press("Enter")
    seite.keyboard.type(" Euro.")
    seite.get_by_role("button", name="Speichern", exact=True).click()
    expect(seite.locator(".erfolg")).to_have_text("Gespeichert – Version 1.", timeout=10000)
    axe(seite, "Textbaustein")
    text.click()
    seite.keyboard.press("End")
    seite.keyboard.type(" Fällig am 1. Oktober.")
    seite.get_by_role("button", name="Speichern", exact=True).click()
    expect(seite.locator(".erfolg")).to_have_text("Gespeichert – Version 2.", timeout=10000)
    expect(seite.locator("details.versionen summary")).to_have_text("Frühere Versionen (1)")
    seite.get_by_role("button", name="Vorschau mit Musterwerten").click()
    expect(seite.locator("dialog.vorschau iframe")).to_be_visible(timeout=20000)
    seite.get_by_role("button", name="Vorschau schließen").click()
    assert sql("""SELECT v.version, v.inhalt_html FROM pacht.textbaustein b
                  JOIN pacht.textbaustein_version v ON v.baustein_id = b.id WHERE b.bezeichnung = 'Pachtzins Musterstadt'
                  ORDER BY v.version DESC LIMIT 1;""") == \
        [(2, "<p>Der Pachtzins beträgt «Vertrag.Jahrespacht» Euro. Fällig am 1. Oktober.</p>")]

    # in der Landpacht-Vorlage als Standard wählen
    seite.get_by_role("button", name="Vertragsvorlagen").click()
    seite.get_by_role("button", name="Landpachtvertrag (Grundgerüst)").click()
    zeile = seite.locator("tr", has=seite.locator("input[value='Pachtzins und Zahlung']"))
    zeile.get_by_role("combobox", name="Textbaustein Abschnitt", exact=False).select_option(label="Pachtzins Musterstadt (V2)")
    seite.get_by_role("button", name="Speichern", exact=True).click()
    expect(seite.locator(".erfolg")).to_have_text("Gespeichert.", timeout=10000)
    axe(seite, "Vorlage bearbeiten")
    seite.get_by_role("button", name="Vorschau mit Musterwerten").click()
    expect(seite.locator("dialog.vorschau iframe")).to_be_visible(timeout=20000)
    seite.get_by_role("button", name="Vorschau schließen").click()
    assert sql("""SELECT b.bezeichnung FROM pacht.vertragsvorlage_abschnitt a JOIN pacht.vertragsvorlage v ON v.id = a.vorlage_id
                  JOIN pacht.textbaustein b ON b.id = a.standard_baustein_id
                  WHERE v.bezeichnung = 'Landpachtvertrag (Grundgerüst)' AND a.abschnitt_typ = 'PACHTZINS';""") == \
        [("Pachtzins Musterstadt",)]

    # Verpächter
    seite.get_by_role("button", name="Verpächter").click()
    seite.get_by_label("Name").fill("Stadt Musterstadt")
    seite.get_by_label("Ort", exact=True).fill("Musterstadt")
    seite.get_by_role("button", name="Speichern").click()
    expect(seite.locator(".erfolg")).to_have_text("Gespeichert.", timeout=10000)
    axe(seite, "Verpächter")

    # Umstellung: nur im Web
    seite.get_by_role("button", name="Vertragstexte im Web").click()
    seite.get_by_role("button", name="Übernehmen und Editor im Plugin sperren").click()
    expect(seite.get_by_text("✓ Umgestellt: Bearbeitung nur im Web.")).to_be_visible(timeout=15000)
    axe(seite, "Umstellung")
    assert sql("SELECT wert FROM pacht.einstellung WHERE schluessel = 'vertragstext.bearbeitung';") == [("web",)]
    seite.get_by_role("button", name="Bearbeitung im Plugin wieder erlauben").click()
    expect(seite.get_by_text("Noch nicht umgestellt", exact=False)).to_be_visible(timeout=10000)
    assert sql("SELECT count(*) FROM pacht.fn_vorgang_pruefen();")[0][0] == 0
    browser.close()
print("Verwaltung der Vertragstexte im Browser: ok")
