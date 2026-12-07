"""
Oberflächentest Vertragstext (#310) auf dem Wegwerf-Mandanten „e2e-schreiben“: Grundgerüste anlegen (Fachadministration),
Entwurf aus Vorlage, im Editor schreiben – Platzhalter per „{“-Autovervollständigung, fett, Seitenumbruch –, speichern,
Vorschau, Kopf-/Fußzeile, Endfassung, Konflikt mit einer Änderung von anderer Seite; axe-core.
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
    seite.goto(f"{BASIS}/{M}/vertraege/PV-2025-002/vertragstext")
    seite.wait_for_selector("#username", timeout=20000)
    seite.fill("#username", "v.verwaltung")
    seite.fill("#password", "demo")
    seite.click("#kc-login")

    # Grundgerüste und Entwurf aus Vorlage
    seite.get_by_role("button", name="Grundgerüste anlegen", exact=False).click(timeout=20000)
    expect(seite.locator("#vt-vorlage")).to_be_visible(timeout=15000)
    seite.locator("#vt-vorlage").select_option(label="Landpachtvertrag (Grundgerüst)")
    expect(seite.get_by_label("Textbaustein für Pachtgegenstand")).to_be_visible()
    axe(seite, "Reiter Vertragstext")
    seite.get_by_role("button", name="Entwurf anlegen").click()
    seite.wait_for_url(f"**/{M}/vertraege/PV-2025-002/vertragstext-bearbeiten", timeout=15000)

    # Editor: Abschnitt wählen, Platzhalter hervorgehoben
    seite.get_by_role("button", name="§ 1 Pachtgegenstand").click()
    text = seite.get_by_role("textbox", name="Text des Abschnitts Pachtgegenstand")
    expect(text.locator(".platzhalter").first).to_be_visible()
    text.locator("p").first.click()
    seite.keyboard.press("End")
    seite.keyboard.type(" Pächter: {pächter na")
    vorschlag = seite.get_by_role("listbox", name="Platzhalter")
    expect(vorschlag.get_by_role("option").first).to_contain_text("«Pächter.Name»")
    seite.keyboard.press("Enter")
    expect(text).to_contain_text("Pächter: «Pächter.Name»")
    seite.keyboard.press("Enter")
    seite.get_by_role("button", name="Fett (Strg+B)").click()
    seite.keyboard.type("Wichtig")
    seite.get_by_role("button", name="Seitenumbruch vor diesem Absatz").click()
    expect(text.locator("p[style*='break-before']")).to_have_count(1)  # im DOM „break-before: page“
    axe(seite, "Editor")
    seite.get_by_role("button", name="Speichern (Strg+S)").click()
    expect(seite.locator(".erfolg")).to_have_text("Gespeichert.", timeout=10000)
    inhalt = sql("""SELECT e.inhalt FROM pacht.vertragstext_entwurf e JOIN pacht.vertrag v ON v.id = e.vertrag_id
                    WHERE v.vertragsnummer = 'PV-2025-002';""")[0][0]
    html = next(a["html"] for a in inhalt["abschnitte"] if a["titel"] == "Pachtgegenstand")
    assert inhalt["format"] == "web-1" and "Pächter: «Pächter.Name»" in html, html
    assert '<p style="page-break-before: always"><strong>Wichtig</strong></p>' in html, html

    # Vorschau, Seite mit Kopf-/Fußzeile
    seite.get_by_role("button", name="Vorschau (PDF)").click()
    expect(seite.locator("dialog.vorschau iframe")).to_be_visible(timeout=20000)
    seite.get_by_role("button", name="Vorschau schließen").click()
    seite.get_by_role("button", name="Seite, Kopf- und Fußzeile").click()
    fuss = seite.get_by_role("textbox", name="Fußzeile")
    expect(fuss.locator(".platzhalter", has_text="«Seite.Nummer»")).to_be_visible()
    expect(fuss.locator(".platzhalter.falsch")).to_have_count(0)

    # Konflikt: der Entwurf wird an anderer Stelle geändert
    sql("""UPDATE pacht.vertragstext_entwurf SET inhalt = jsonb_set(inhalt, '{titel}', '"Von anderer Seite"')
           WHERE vertrag_id = (SELECT id FROM pacht.vertrag WHERE vertragsnummer = 'PV-2025-002');""")
    seite.get_by_label("Überschrift des Vertrags").fill("Landpachtvertrag Web")
    seite.keyboard.press("Control+s")
    expect(seite.get_by_role("group", name="Konflikt")).to_be_visible(timeout=10000)
    seite.get_by_role("button", name="Neu laden (meine Änderungen verwerfen)").click()
    expect(seite.get_by_label("Überschrift des Vertrags")).to_have_value("Von anderer Seite")

    # Endfassung im Reiter
    seite.get_by_role("button", name="← Zum Vertrag").click()
    seite.wait_for_url(f"**/{M}/vertraege/PV-2025-002/vertragstext", timeout=10000)
    seite.get_by_role("button", name="Endfassung erstellen …").click()
    seite.get_by_role("button", name="Endfassung erstellen", exact=True).click()
    expect(seite.locator(".erfolg")).to_have_text("Endfassung gespeichert.", timeout=20000)
    expect(seite.locator(".vertragstext-reiter table tbody tr")).to_have_count(1)
    expect(seite.locator(".vertragstext-reiter table tbody tr").first).to_contain_text("1 – aktiv")
    assert sql("""SELECT d.metadaten ->> 'satz' FROM pacht.dokument d JOIN pacht.vertrag v ON v.id = d.vertrag_id
                  WHERE v.vertragsnummer = 'PV-2025-002' AND d.dokument_art_code = 'VERTRAGSTEXT';""") == [("web",)]
    assert sql("SELECT count(*) FROM pacht.fn_vorgang_pruefen();")[0][0] == 0
    browser.close()
print("Vertragstext im Browser: ok")
