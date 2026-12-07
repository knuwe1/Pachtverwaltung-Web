"""
Oberflächentest Lageplan ohne QGIS (#339) auf dem Wegwerf-Mandanten „e2e-schreiben“: Reiter „Lageplan“ am Vertrag mit
Vorschau, Ersteller-Auswahl, PDF, Ablage (und Ersetzen) und Ansicht des abgelegten Blatts; die Auskunft sieht den
Reiter nicht (kein Recht „drucken“); axe-core. Am Ende ist alles wie vorher.
"""
import os
import sys
import urllib.request

import psycopg2
from playwright.sync_api import expect, sync_playwright

from warten import warten

BASIS = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8090"
M = "e2e-schreiben"
NR = "PV-2024-001"
DB = dict(host="localhost", port=int(os.environ.get("PACHT_DEMO_DB_PORT", "55436")), dbname="pacht_wegwerf_e2e_schreiben",
          user="pacht_admin", password=os.environ.get("PACHT_DEMO_DB_PASSWORT", "pacht_geheim"))
AXE = urllib.request.urlopen("https://cdn.jsdelivr.net/npm/axe-core@4.10.2/axe.min.js", timeout=30).read().decode()
REGELN = {"runOnly": {"type": "tag", "values": ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]}}


def sql(text: str, *werte):
    conn = psycopg2.connect(**DB)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute("SELECT set_config('pacht.quelle', 'QGIS (Test)', false), set_config('pacht.aenderungsgrund', 'Test', false);")
        cur.execute(text, werte)
        erg = cur.fetchall() if cur.description else None
    conn.close()
    return erg


def anmelden(seite, benutzer, ziel):
    seite.goto(f"{BASIS}{ziel}")
    seite.wait_for_selector("#username", timeout=20000)
    seite.fill("#username", benutzer)
    seite.fill("#password", "demo")
    seite.click("#kc-login")


def axe(seite, name):
    seite.evaluate(AXE)  # über das Debug-Protokoll: nicht von der CSP blockiert (#15)
    v = seite.evaluate("async (r) => (await axe.run(document, r)).violations", REGELN)
    assert not v, f"{name}: " + "; ".join(f"{x['id']} ({len(x['nodes'])}×)" for x in v)


def lageplaene():
    return sql("""SELECT d.ersteller FROM pacht.dokument d JOIN pacht.vertrag v ON v.id = d.vertrag_id
                  WHERE v.vertragsnummer = %s AND d.dokument_art_code = 'LAGEPLAN';""", NR)


def ablauf(seite):
    anmelden(seite, "m.muster", f"/{M}/vertraege/{NR}/lageplan")
    expect(seite.get_by_role("tab", name="Lageplan")).to_have_attribute("aria-selected", "true", timeout=20000)
    blatt = seite.locator("figure.lageplan-blatt")
    expect(blatt.locator("figcaption")).to_contain_text("Blatt 1 von 1: DIN A4 quer, Maßstab 1:2.000")
    expect(blatt.locator("figcaption")).to_contain_text("Los 1a - Westacker")
    bild = blatt.get_by_role("img", name=f"Vorschau des Lageplans {NR}, Blatt 1 von 1", exact=False)
    expect(bild).to_be_visible(timeout=20000)
    warten(seite, "(b) => b.complete && b.naturalWidth > 1000", arg=bild.element_handle())

    # Ersteller: der Standard ist vorausgewählt, ein anderer lässt sich wählen
    auswahl = seite.get_by_label("Ersteller im Schriftfeld")
    expect(auswahl).to_have_value(str(STANDARD))
    auswahl.select_option(label="Paul Probe, Bauamt")
    expect(blatt.get_by_role("img")).to_be_visible(timeout=20000)
    axe(seite, "Reiter Lageplan")

    # PDF, ohne abzulegen
    with seite.expect_download() as dl:
        seite.get_by_role("button", name="Als PDF herunterladen").click()
    assert dl.value.suggested_filename == f"Lageplan {NR}.pdf", dl.value.suggested_filename
    assert open(dl.value.path(), "rb").read(5) == b"%PDF-"
    assert lageplaene() == []

    # ablegen …
    seite.get_by_role("button", name="Am Vertrag ablegen").click()
    expect(seite.locator(".erfolg")).to_contain_text("Lageplan abgelegt (1 Blatt)", timeout=20000)
    assert lageplaene() == [("Paul Probe, Bauamt",)], lageplaene()
    eintrag = seite.locator(".liste-schlicht li")
    expect(eintrag).to_have_count(1)
    expect(eintrag).to_contain_text(f"Lageplan {NR}")
    eintrag.get_by_role("button", name=f"Lageplan {NR} ansehen").click()
    dialog = seite.locator("dialog.vorschau")
    expect(dialog.get_by_role("img", name=f"Lageplan {NR}")).to_be_visible(timeout=20000)
    seite.get_by_role("button", name="Vorschau schließen").click()

    # … und ersetzen (nach Rückfrage), mit dem Standard-Ersteller
    seite.get_by_label("Ersteller im Schriftfeld").select_option(label="Erika Beispiel, Liegenschaftsamt")
    seite.get_by_role("button", name="Am Vertrag ablegen").click()
    rueckfrage = seite.get_by_role("group", name="Lageplan ersetzen")
    expect(rueckfrage).to_contain_text("Der neue ersetzt ihn.")
    axe(seite, "Rückfrage Ersetzen")
    rueckfrage.get_by_role("button", name="Ersetzen").click()
    expect(rueckfrage).to_have_count(0, timeout=20000)
    assert lageplaene() == [("Erika Beispiel, Liegenschaftsamt",)], lageplaene()

    # im Reiter Dokumente steht er auch
    seite.get_by_role("tab", name="Dokumente").click()
    expect(seite.get_by_role("tabpanel")).to_contain_text(f"Lageplan {NR}", timeout=10000)


def auskunft(seite):
    anmelden(seite, "a.auskunft", f"/{M}/vertraege/{NR}")
    expect(seite.get_by_role("tab", name="Übersicht")).to_be_visible(timeout=20000)
    expect(seite.get_by_role("tab", name="Lageplan")).to_have_count(0)


[(STANDARD,)] = sql("INSERT INTO pacht.ersteller (name, dienststelle, ist_standard) "
                    "VALUES ('Erika Beispiel', 'Liegenschaftsamt', TRUE) RETURNING id;")
sql("INSERT INTO pacht.ersteller (name, dienststelle) VALUES ('Paul Probe', 'Bauamt');")
try:
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        ablauf(browser.new_page(viewport={"width": 1440, "height": 900}, locale="de-DE"))
        auskunft(browser.new_context(locale="de-DE").new_page())
        browser.close()
finally:
    sql("""DELETE FROM pacht.dokument WHERE dokument_art_code = 'LAGEPLAN'
           AND vertrag_id = (SELECT id FROM pacht.vertrag WHERE vertragsnummer = %s);""", NR)
    sql("DELETE FROM pacht.ersteller WHERE name IN ('Erika Beispiel', 'Paul Probe');")
print("ok")
