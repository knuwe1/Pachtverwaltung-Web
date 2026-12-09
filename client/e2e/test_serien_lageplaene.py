"""
Oberflächentest Serien-Lagepläne (#342) auf dem Wegwerf-Mandanten „e2e-schreiben“: aus der gefilterten
Vertragsliste starten, Fortschritt bis zum Ergebnis (Worker der Demo-Umgebung), ZIP herunterladen, Ablage am Vertrag;
andere Auswahl über Vertragsnummern; die Auskunft sieht keinen Einstieg; axe-core. Am Ende ist alles wie vorher.
"""
import io
import os
import sys
import urllib.request
import zipfile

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
        cur.execute("SELECT set_config('pacht.quelle', 'QGIS (Test)', false), set_config('pacht.aenderungsgrund', 'Test', false);")
        cur.execute(text, werte)
        erg = cur.fetchall() if cur.description else None
    conn.close()
    return erg


def axe(seite, wo):
    seite.evaluate(AXE)  # über das Debug-Protokoll: nicht von der CSP blockiert (#15)
    v = seite.evaluate("async (r) => (await axe.run(document, r)).violations", REGELN)
    assert not v, wo + ": " + "; ".join(f"{x['id']} ({len(x['nodes'])}×: {x['nodes'][0]['target']})" for x in v)


def anmelden(seite, benutzer, ziel):
    seite.goto(f"{BASIS}/{M}{ziel}")
    seite.wait_for_selector("#username", timeout=20000)
    seite.fill("#username", benutzer)
    seite.fill("#password", "demo")
    seite.click("#kc-login")


def lageplaene():
    return sql("""SELECT v.vertragsnummer FROM pacht.dokument d JOIN pacht.vertrag v ON v.id = d.vertrag_id
                  WHERE d.dokument_art_code = 'LAGEPLAN' AND d.ist_aktiv ORDER BY 1;""")


def serie(seite):
    anmelden(seite, "m.muster", "/vertraege")
    zeilen = seite.locator(".liste tbody tr")
    expect(zeilen.first).to_be_visible(timeout=20000)
    seite.fill("input[aria-label='Verträge durchsuchen']", "PV-2024")
    expect(zeilen).to_have_count(1, timeout=10000)
    seite.get_by_role("button", name="Serien-Lagepläne …").click()
    expect(seite.get_by_role("heading", name="Serien-Lagepläne")).to_be_visible(timeout=20000)
    assert seite.url.endswith(f"/{M}/vertraege/serien-lageplaene"), seite.url
    form = seite.get_by_role("form", name="Serien-Lagepläne")
    expect(form).to_contain_text("Verträge der Vertragsliste (Suche „PV-2024“)")
    expect(form).to_contain_text("1 Vertrag: PV-2024-001", timeout=10000)
    seite.get_by_label("Am jeweiligen Vertrag ablegen", exact=False).check()
    axe(seite, "Serien-Lagepläne")
    seite.get_by_role("button", name="1 Lageplan erzeugen").click()
    stand = seite.get_by_role("region", name="Stand")
    expect(stand).to_contain_text("1 von 1 Lageplänen erzeugt (1 Blatt), am jeweiligen Vertrag abgelegt.", timeout=90000)
    assert lageplaene() == [("PV-2024-001",)]
    with seite.expect_download(timeout=30000) as dl:
        stand.get_by_role("button", name="ZIP herunterladen").click()
    assert dl.value.suggested_filename.startswith("Lageplaene_") and dl.value.suggested_filename.endswith(".zip")
    z = zipfile.ZipFile(io.BytesIO(open(dl.value.path(), "rb").read()))
    assert z.namelist() == ["Lageplan_PV-2024-001.pdf"] and z.read(z.namelist()[0])[:5] == b"%PDF-"
    axe(seite, "Serien-Lagepläne, Ergebnis")

    # andere Auswahl: Liste nicht verwenden, Nummern eingeben (eine ohne Pachtflächen)
    seite.get_by_role("button", name="Liste nicht verwenden").click()
    seite.get_by_label("Nur diese Verträge", exact=False).fill("PV-2025-002; PV-0000-000")
    expect(form).to_contain_text("1 Vertrag: PV-2025-002 · ohne aktive Pachtflächen: PV-0000-000", timeout=10000)
    seite.get_by_label("Als ZIP herunterladen", exact=False).uncheck()
    seite.get_by_label("Am jeweiligen Vertrag ablegen", exact=False).uncheck()
    expect(seite.get_by_role("button", name="1 Lageplan erzeugen")).to_be_disabled()

    # Prüflauf geht auch ohne ZIP und Ablage; legt nichts ab und stellt die Auswahl für den Lauf zusammen
    seite.get_by_role("button", name="Prüflauf").click()
    expect(stand).to_contain_text("Prüflauf: 1 von 1 Lageplan würde erzeugt. Es wurde nichts abgelegt.", timeout=90000)
    assert lageplaene() == [("PV-2024-001",)]
    axe(seite, "Serien-Lagepläne, Prüflauf")
    # Seite verlassen: das Ergebnis ist über die Meldung auf der Startseite wieder erreichbar (mit Auftrag in der Adresse)
    adresse = seite.url
    assert "/vertraege/serien-lageplaene/" in adresse, adresse
    seite.goto(f"{BASIS}/{M}")
    seite.get_by_role("link", name="Zum Ergebnis des Prüflaufs").first.click()
    expect(seite).to_have_url(adresse, timeout=20000)
    stand = seite.get_by_role("region", name="Stand")
    expect(stand).to_contain_text("Prüflauf: 1 von 1 Lageplan würde erzeugt.", timeout=20000)
    seite.get_by_role("button", name="Lauf mit dem funktionierenden Vertrag vorbereiten").click()
    expect(seite).to_have_url(f"{BASIS}/{M}/vertraege/serien-lageplaene")
    expect(seite.get_by_label("Nur diese Verträge", exact=False)).to_have_value("PV-2025-002")
    expect(seite.get_by_label("Nur diese Verträge", exact=False)).to_be_focused()
    expect(form).to_contain_text("1 Vertrag: PV-2025-002", timeout=10000)
    expect(form).not_to_contain_text("ohne aktive Pachtflächen")


def auskunft(seite):
    anmelden(seite, "a.auskunft", "/vertraege")
    expect(seite.locator(".liste tbody tr").first).to_be_visible(timeout=20000)
    expect(seite.get_by_role("button", name="Serien-Lagepläne …")).to_have_count(0)


try:
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        serie(browser.new_context(viewport={"width": 1440, "height": 1000}, locale="de-DE",
                                  accept_downloads=True).new_page())
        auskunft(browser.new_context(locale="de-DE").new_page())
        browser.close()
finally:
    sql("DELETE FROM pacht.dokument WHERE dokument_art_code = 'LAGEPLAN';")
print("ok")
