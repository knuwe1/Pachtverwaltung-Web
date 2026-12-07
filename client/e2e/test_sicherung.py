"""
Oberflächentest Sicherung und Wiederherstellung (#367) auf dem Wegwerf-Mandanten „e2e-schreiben“ (make web-e2e legt
ihn an und entfernt ihn wieder): Sachbearbeitung erstellt nur Sicherungen; die Mandantenadministration (v.verwaltung)
erstellt eine Sicherung, lädt sie herunter, prüft dieselbe Datei und spielt sie ein – erst zusammenführen, dann
ersetzen (Grund und Bestätigung Pflicht, Fehler am Feld). Danach ist der Bestand unverändert (dieselbe Sicherung),
die Prüfkette gültig. axe-core ohne Befund.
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


def sql(text: str, *werte):
    conn = psycopg2.connect(**DB)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute(text, werte)
        erg = cur.fetchall() if cur.description else None
    conn.close()
    return erg


def anmelden(seite, benutzer, ziel):
    seite.goto(f"{BASIS}/{M}/{ziel}")
    seite.wait_for_selector("#username", timeout=20000)
    seite.fill("#username", benutzer)
    seite.fill("#password", "demo")
    seite.click("#kc-login")


def axe(seite, name):
    seite.evaluate(AXE)  # über das Debug-Protokoll: nicht von der CSP blockiert (#15)
    v = seite.evaluate("async (r) => (await axe.run(document, r)).violations", REGELN)
    assert not v, f"{name}: " + "; ".join(f"{x['id']} ({len(x['nodes'])}×)" for x in v)


def ergebnis(seite):
    """Auf das Ende des Einspielens warten; bei einem Fehler dessen Meldung zeigen."""
    bereich = seite.locator("section[aria-labelledby=sicherung-einspielen]")
    ende = bereich.locator("p.erfolg, p[role=alert]")
    ende.first.wait_for(timeout=180000)
    if not bereich.get_by_text("Die Prüfkette der Vorgänge ist in Ordnung.").is_visible():
        raise AssertionError("Einspielen: " + " | ".join(ende.all_inner_texts()))


def sachbearbeitung(seite):
    anmelden(seite, "m.muster", "verwaltung/sicherung")
    expect(seite.get_by_role("heading", name="Sicherung", exact=True)).to_be_visible(timeout=20000)
    expect(seite.get_by_role("button", name="Sicherung jetzt erstellen")).to_be_visible()
    expect(seite.get_by_text("Eine Sicherung einspielen darf nur die Mandantenadministration.")).to_be_visible()
    expect(seite.get_by_label("GeoPackage-Datei (.gpkg)")).to_have_count(0)


def mandantenadministration(seite, ordner):
    anmelden(seite, "v.verwaltung", "verwaltung/sicherung")
    expect(seite.get_by_role("heading", name="Sicherung", exact=True)).to_be_visible(timeout=20000)
    axe(seite, "Sicherung")
    seite.get_by_role("button", name="Sicherung jetzt erstellen").click()
    expect(seite.get_by_text("Sicherung erstellt:")).to_be_visible(timeout=120000)
    with seite.expect_download(timeout=60000) as dl:
        seite.get_by_role("button", name="Herunterladen").click()
    assert dl.value.suggested_filename.endswith(".gpkg"), dl.value.suggested_filename
    pfad = os.path.join(ordner, dl.value.suggested_filename)
    dl.value.save_as(pfad)
    assert open(pfad, "rb").read(16) == b"SQLite format 3\x00"
    expect(seite.get_by_role("table", name="Sicherungen und Wiederherstellungen")).to_contain_text("Sicherung")

    # prüfen und zusammenführen
    seite.get_by_label("GeoPackage-Datei (.gpkg)").set_input_files(pfad)
    inhalt = seite.get_by_label("Inhalt der Sicherung")
    expect(inhalt).to_contain_text("Verträge", timeout=60000)
    axe(seite, "Sicherung geprüft")
    seite.get_by_role("button", name="Zusammenführen", exact=True).click()
    ergebnis(seite)

    # ersetzen: Grund und Bestätigung Pflicht – Fehler am Feld
    seite.get_by_label("GeoPackage-Datei (.gpkg)").set_input_files(pfad)
    expect(inhalt).to_contain_text("Verträge", timeout=60000)
    seite.get_by_label("Ersetzen", exact=False).check()
    seite.get_by_role("button", name="Bestand ersetzen").click()
    expect(seite.locator(".fehleruebersicht")).to_contain_text("Bitte einen Grund angeben.")
    expect(seite.get_by_label("Grund *")).to_have_attribute("aria-invalid", "true")
    axe(seite, "Ersetzen mit Fehlern")
    seite.get_by_label("Grund *").fill("Wiederherstellung im Test (E2E)")
    seite.get_by_label("Ich habe verstanden", exact=False).check()
    seite.get_by_role("button", name="Bestand ersetzen").click()
    ergebnis(seite)
    with seite.expect_download(timeout=60000) as dl:
        seite.get_by_role("button", name="Stand vor dem Einspielen herunterladen").click()
    assert "vor_Wiederherstellung" in dl.value.suggested_filename


vorher = sql("SELECT count(*), string_agg(vertragsnummer, ',' ORDER BY vertragsnummer) FROM pacht.vertrag;")[0]
with sync_playwright() as pw:
    import tempfile
    browser = pw.chromium.launch()
    sachbearbeitung(browser.new_context(viewport={"width": 1440, "height": 900}, locale="de-DE").new_page())
    with tempfile.TemporaryDirectory() as ordner:
        mandantenadministration(browser.new_context(viewport={"width": 1440, "height": 900}, locale="de-DE",
                                                    accept_downloads=True).new_page(), ordner)
    browser.close()
assert sql("SELECT count(*), string_agg(vertragsnummer, ',' ORDER BY vertragsnummer) FROM pacht.vertrag;")[0] == vorher
assert sql("SELECT count(*) FROM pacht.fn_vorgang_pruefen();")[0][0] == 0
print("Sicherung und Wiederherstellung im Browser: ok")
