"""
Oberflächentest Kartenkopie (#341) auf dem Wegwerf-Mandanten „e2e-schreiben“: Einstieg über Flurstücke & Karte, aus
dem Kartenausschnitt und aus der gefilterten Vertragsliste; Auswahl, Umriss zusammengefasst, A3, Vorschau, PDF/PNG/SVG;
die Auskunft sieht keinen Einstieg; Stammdaten „Kartenkopie“ (Fachadministration). axe-core. Am Ende wie vorher.
"""
import json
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


def anmelden(seite, benutzer, ziel):
    seite.goto(f"{BASIS}/{M}{ziel}")
    seite.wait_for_selector("#username", timeout=20000)
    seite.fill("#username", benutzer)
    seite.fill("#password", "demo")
    seite.click("#kc-login")


def vorschau_da(seite):
    expect(seite.get_by_role("img", name="Vorschau der Kartenkopie", exact=False)).to_be_visible(timeout=30000)
    expect(seite.locator(".kartenkopie-vorschau img.veraltet")).to_have_count(0, timeout=30000)


def kartenkopie(seite):
    anmelden(seite, "m.muster", "/flurstuecke")
    seite.get_by_role("button", name="Kartenkopie …").first.click()
    expect(seite.get_by_role("heading", name="Kartenkopie", exact=True)).to_be_visible(timeout=20000)
    assert seite.url.endswith(f"/{M}/flurstuecke/kartenkopie"), seite.url
    vorschau_da(seite)

    # Verträge eingeben, Umriss zusammenfassen, A3 quer
    seite.get_by_label("Nur diese Verträge", exact=False).fill("PV-2024-001")
    form = seite.get_by_role("form", name="Einstellungen der Kartenkopie")
    expect(form).to_contain_text("2 Pachtflächen (5,40 ha)", timeout=20000)
    expect(form).to_contain_text("2 Objekte bilden 1 zusammenhängende Gruppe(n).")
    seite.get_by_label("Umriss aneinanderliegender Objekte").check()
    seite.get_by_label("DIN A3").check()
    seite.get_by_label("Ausrichtung").select_option("quer")
    seite.get_by_label("Titel").fill("Lose am Westacker")
    expect(seite.locator(".kartenkopie-blatt")).to_contain_text("DIN A3 quer, Maßstab 1:", timeout=20000)
    vorschau_da(seite)
    axe(seite, "Kartenkopie")

    for knopf, endung, anfang in (("Als PDF herunterladen", "pdf", b"%PDF-"), ("PNG (300 dpi)", "png", b"\x89PNG"),
                                  ("SVG", "svg", b"<svg")):
        with seite.expect_download(timeout=60000) as dl:
            seite.get_by_role("button", name=knopf).click()
        assert dl.value.suggested_filename.startswith("Kartenkopie_") and dl.value.suggested_filename.endswith(endung)
        inhalt = open(dl.value.path(), "rb").read()
        assert inhalt.startswith(anfang), knopf
        if endung == "svg":
            text = inhalt.decode()
            assert "Lose am Westacker" in text and "DIN A3 quer" in text and "Auswahl: 1 Vertrag (PV-2024-001)" in text

    # Einstieg aus der Karte: gewählte Ansicht und Ausschnitt
    seite.get_by_role("button", name="Zurück zur Karte").click()
    seite.get_by_role("region", name="Karte").get_by_role("button", name="Kartenkopie …").click()
    expect(seite.get_by_label("nur im Kartenausschnitt")).to_be_checked(timeout=20000)
    expect(form).to_contain_text("Pachtfläche", timeout=30000)

    # Einstieg aus der gefilterten Vertragsliste
    seite.goto(f"{BASIS}/{M}/vertraege")
    seite.fill("input[aria-label='Verträge durchsuchen']", "PV-2024")
    expect(seite.locator(".liste tbody tr")).to_have_count(1, timeout=10000)
    seite.get_by_role("button", name="Kartenkopie der Liste …").click()
    expect(seite.get_by_text("Verträge der Vertragsliste (Suche „PV-2024“)")).to_be_visible(timeout=20000)
    expect(form).to_contain_text("2 Pachtflächen (5,40 ha)", timeout=20000)
    vorschau_da(seite)
    seite.get_by_role("button", name="Liste nicht verwenden").click()
    expect(seite.get_by_label("Nur diese Verträge", exact=False)).to_be_visible()


def auskunft(seite):
    anmelden(seite, "a.auskunft", "/flurstuecke")
    expect(seite.get_by_role("heading", name="Flurstücke & Karte")).to_be_visible(timeout=20000)
    expect(seite.get_by_role("button", name="Gliederung prüfen, Doppelverpachtung …")).to_be_visible()
    expect(seite.get_by_role("button", name="Kartenkopie …")).to_have_count(0)


def stammdaten(seite):
    anmelden(seite, "v.verwaltung", "/verwaltung/kartenkopie")
    expect(seite.get_by_role("heading", name="Kartenkopie", exact=True)).to_be_visible(timeout=20000)
    seite.get_by_label("Liste der dargestellten Objekte (7) anzeigen").check()
    seite.get_by_role("button", name="+ Textzeile").click()
    seite.get_by_label("Text Text (11)").fill("Az. 61-123")
    seite.get_by_role("button", name="Text (11) nach oben").click()
    seite.get_by_label("DIN A3").check()
    seite.get_by_label("Auflösung für PNG (dpi)").fill("150")
    axe(seite, "Stammdaten Kartenkopie")
    seite.get_by_role("button", name="Speichern", exact=True).click()
    expect(seite.locator(".erfolg")).to_have_text("Gespeichert.", timeout=10000)
    [(wert,)] = sql("SELECT wert FROM pacht.einstellung WHERE schluessel = 'kartenkopie.textblock';")
    d = json.loads(wert)
    assert (d["papier"], d["png_dpi"]) == ("A3", 150)
    assert [e.get("text") for e in d["elemente"]][-2] == "Az. 61-123"
    assert next(e for e in d["elemente"] if e["typ"] == "objekte")["an"] is True


vorher = sql("SELECT wert FROM pacht.einstellung WHERE schluessel = 'kartenkopie.textblock';")
try:
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        kartenkopie(browser.new_context(viewport={"width": 1440, "height": 1000}, locale="de-DE",
                                        accept_downloads=True).new_page())
        auskunft(browser.new_context(locale="de-DE").new_page())
        stammdaten(browser.new_context(viewport={"width": 1440, "height": 1000}, locale="de-DE").new_page())
        browser.close()
finally:
    sql("DELETE FROM pacht.einstellung WHERE schluessel = 'kartenkopie.textblock';")
    if vorher:
        sql("INSERT INTO pacht.einstellung (schluessel, wert) VALUES ('kartenkopie.textblock', %s);", vorher[0][0])
print("ok")
