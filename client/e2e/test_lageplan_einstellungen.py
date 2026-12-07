"""
Oberflächentest Lageplan-Einstellungen (#340) auf dem Wegwerf-Mandanten „e2e-schreiben“ (Fachadministration):
Stammdaten „Kartendienste“ (Esri-Luftbild einschalten) und „Lageplan“ – Inhalt, Übersichtsfenster, Kartenebenen (hinzufügen, Deckkraft, Reihenfolge, entfernen),
Logo hochladen und entfernen; danach im Reiter „Lageplan“ die Kartenebenen sehen und für den Druck abschalten.
Die Kartenebenen sind die Grundkarten von basemap.de; ob der Dienst antwortet, spielt für den Test keine Rolle (ohne
Netz zeigt der Reiter einen Hinweis). axe-core. Am Ende ist alles wie vorher.
"""
import json
import os
import struct
import sys
import urllib.request
import zlib

import psycopg2
from playwright.sync_api import expect, sync_playwright

BASIS = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8090"
M = "e2e-schreiben"
NR = "PV-2024-001"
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


def einstellung(schluessel):
    r = sql("SELECT wert FROM pacht.einstellung WHERE schluessel = %s;", schluessel)
    return r[0][0] if r else None


def axe(seite, wo):
    seite.evaluate(AXE)  # über das Debug-Protokoll: nicht von der CSP blockiert (#15)
    v = seite.evaluate("async (r) => (await axe.run(document, r)).violations", REGELN)
    assert not v, wo + ": " + "; ".join(f"{x['id']} ({len(x['nodes'])}×: {x['nodes'][0]['target']})" for x in v)


def png(breite, hoehe, rgb):
    """Einfarbiges PNG ohne Bildbibliothek."""
    zeile = b"\x00" + bytes(rgb) * breite
    roh = zlib.compress(zeile * hoehe)

    def block(art, daten):
        return struct.pack(">I", len(daten)) + art + daten + struct.pack(">I", zlib.crc32(art + daten) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + block(b"IHDR", struct.pack(">IIBBBBB", breite, hoehe, 8, 2, 0, 0, 0))
            + block(b"IDAT", roh) + block(b"IEND", b""))


vorher = sql("SELECT schluessel, wert FROM pacht.einstellung WHERE schluessel LIKE 'lageplan.%%' "
             "OR schluessel = 'karte.optionale_dienste';")
try:
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        seite = browser.new_page(viewport={"width": 1440, "height": 900}, locale="de-DE")
        seite.goto(f"{BASIS}/{M}/verwaltung/kartendienste")
        seite.wait_for_selector("#username", timeout=20000)
        seite.fill("#username", "v.verwaltung")
        seite.fill("#password", "demo")
        seite.click("#kc-login")

        # Kartendienste: Esri-Luftbild ist je Kommune einzuschalten (Standard: aus, mit Hinweis)
        expect(seite.get_by_role("heading", name="Kartendienste", exact=True)).to_be_visible(timeout=20000)
        esri = seite.get_by_label("Luftbild (Esri World Imagery)")
        expect(esri).not_to_be_checked()
        expect(seite.locator(".kd-liste", has_text="Esri World Imagery")).to_contain_text("Nutzungsbedingungen von Esri")
        expect(seite.locator(".kd-liste").first).to_contain_text("immer verfügbar")
        axe(seite, "Stammdaten Kartendienste")
        esri.check()
        expect(seite.locator(".erfolg")).to_have_text("„Luftbild (Esri World Imagery)“ eingeschaltet.", timeout=10000)
        assert json.loads(einstellung("karte.optionale_dienste")) == ["esri_luftbild"]  # Stand nach Esri

        # freie Dienste (#423): nach Bund und Ländern gruppiert, Standard aus
        expect(seite.get_by_label("TopPlusOpen (farbig)")).not_to_be_checked()
        seite.get_by_label("Schutzgebiete (Natur- und Landschaftsschutz, FFH, Vogelschutz)").check()
        expect(seite.locator(".erfolg")).to_contain_text("Schutzgebiete", timeout=10000)
        seite.locator("summary", has_text="Baden-Württemberg").click()
        expect(seite.get_by_label("Luftbild Baden-Württemberg (DOP 20 cm)")).to_be_visible()
        # eigener Dienst: interne Adressen ohne Freigabe des Betriebs werden abgewiesen (kein Netz nötig)
        seite.get_by_role("button", name="Kartendienst hinzufügen …").click()
        formular = seite.get_by_role("form", name="Kartendienst hinzufügen")
        formular.get_by_label("Adresse", exact=True).fill("https://127.0.0.1/wms")
        formular.get_by_role("button", name="Dienst lesen").click()
        expect(formular.get_by_role("alert")).to_contain_text("interner Server", timeout=15000)
        axe(seite, "Kartendienst hinzufügen")
        formular.get_by_role("button", name="Prüfen und speichern").click()  # Pflichtfelder: der Browser hält an
        expect(formular).to_be_visible()
        formular.get_by_role("button", name="Abbrechen").click()
        expect(formular).to_have_count(0)

        seite.get_by_role("navigation", name="Stammdaten").get_by_role("button", name="Lageplan").click()
        expect(seite.get_by_role("heading", name="Lageplan", exact=True)).to_be_visible(timeout=20000)
        expect(seite.get_by_label("Kartenebene hinzufügen").locator("option", has_text="Luftbild (Esri World Imagery)")) \
            .to_have_count(1)
        expect(seite.get_by_role("navigation", name="Stammdaten").get_by_role("button", name="Lageplan")) \
            .to_have_attribute("aria-current", "page")
        speichern = seite.get_by_role("button", name="Speichern", exact=True)
        expect(speichern).to_be_disabled()
        expect(seite.get_by_text("Keine Kartenebenen")).to_be_visible()

        # Inhalt und Übersichtsfenster
        seite.get_by_label("Flurstücke des Vertrags", exact=False).check()
        seite.get_by_label("Übersichtsfenster", exact=False).uncheck()

        # Kartenebenen: zwei hinzufügen (die neue kommt oben auf), Deckkraft, Reihenfolge
        neu = seite.get_by_label("Kartenebene hinzufügen")
        neu.select_option(label="Grundkarte (grau)")
        seite.get_by_role("button", name="Hinzufügen").click()
        neu.select_option(label="Grundkarte (farbig)")
        seite.get_by_role("button", name="Hinzufügen").click()
        ebenen = seite.get_by_role("list", name="Kartenebenen").get_by_role("listitem")
        expect(ebenen).to_have_count(2)
        expect(ebenen.first).to_contain_text("Grundkarte (farbig)")
        seite.get_by_label("Deckkraft Grundkarte (grau)").select_option(label="60 %")
        seite.get_by_role("button", name="Grundkarte (grau) höher legen").click()
        expect(ebenen.first).to_contain_text("Grundkarte (grau)")
        expect(seite.get_by_role("button", name="Grundkarte (grau) höher legen")).to_be_disabled()
        axe(seite, "Stammdaten Lageplan")
        speichern.click()
        expect(seite.locator(".erfolg")).to_have_text("Gespeichert.", timeout=10000)
        assert json.loads(einstellung("lageplan.web_ebenen")) == [
            {"id": "basemap_farbe", "deckkraft": 1.0}, {"id": "basemap_grau", "deckkraft": 0.6}]
        assert (einstellung("lageplan.inhalt"), einstellung("lageplan.uebersicht")) == ("FLURSTUECKE", "0")
        # entfernen → nur noch die graue Grundkarte
        seite.get_by_role("button", name="Grundkarte (farbig) entfernen").click()
        speichern.click()
        expect(speichern).to_be_disabled(timeout=10000)
        assert json.loads(einstellung("lageplan.web_ebenen")) == [{"id": "basemap_grau", "deckkraft": 0.6}]

        # Logo hochladen (Hochformat), Vorschau der Logozeile, entfernen
        seite.locator("#lp-logo-datei").set_input_files(
            files=[{"name": "wappen.png", "mimeType": "image/png", "buffer": png(60, 120, (150, 20, 20))}])
        expect(seite.locator(".erfolg")).to_have_text("Logo übernommen.", timeout=10000)
        expect(seite.get_by_text("wappen.png · Hochformat (60 × 120)")).to_be_visible()
        bild = seite.get_by_role("img", name="Logozeile im Lageplan mit wappen.png")
        expect(bild).to_be_visible(timeout=20000)
        assert json.loads(einstellung("lageplan.logo"))["name"] == "wappen.png"
        seite.locator("#lp-logo-datei").set_input_files(
            files=[{"name": "kaputt.png", "mimeType": "image/png", "buffer": b"kein Bild"}])
        expect(seite.get_by_role("alert")).to_contain_text("„kaputt.png“: Der Inhalt (Text) passt nicht zur Endung „.png“.",
                                                           timeout=10000)  # Dateiprüfung (#45)
        axe(seite, "Stammdaten Lageplan mit Logo")
        seite.get_by_role("button", name="Logo entfernen").click()
        expect(seite.get_by_text("Kein Logo")).to_be_visible(timeout=10000)
        assert not einstellung("lageplan.logo")

        # Reiter „Lageplan“ am Vertrag: Kartenebenen genannt und je Druck wählbar (#423)
        seite.goto(f"{BASIS}/{M}/vertraege/{NR}/lageplan")
        reiter = seite.locator(".lageplan-reiter")
        expect(reiter).to_contain_text("Kartenebenen: Grundkarte (grau)", timeout=20000)
        expect(reiter).to_contain_text("Flurstücke")
        wahl = reiter.get_by_role("group", name="Kartenebenen für diesen Druck")
        schalter = wahl.get_by_label("Grundkarte (grau)")
        expect(schalter).to_be_checked()
        expect(wahl.get_by_label("Grundkarte (farbig)")).not_to_be_checked()
        expect(wahl.get_by_role("group", name="Überlagerung")).to_contain_text("Schutzgebiete")
        # mit Netz: Vorschau mit Grundkarte; ohne Netz: Vorschau ohne sie und ein Hinweis – beides ist in Ordnung
        expect(reiter.locator("figure img")).to_be_visible(timeout=60000)
        schalter.uncheck()
        expect(reiter.locator("figure img")).to_be_visible(timeout=20000)
        expect(reiter.locator(".hinweis")).to_have_count(0)
        expect(reiter.get_by_text("Ohne Kartenebenen")).to_be_visible()
        axe(seite, "Reiter Lageplan mit Kartenebenen")

        # Karte: Überlagerung einschalten, Deckkraft wählen (#423)
        seite.goto(f"{BASIS}/{M}/flurstuecke")
        ueber = seite.locator(".karte-ebenen")
        ueber.locator("summary").click(timeout=20000)
        ueber.get_by_label("Schutzgebiete (Natur- und Landschaftsschutz, FFH, Vogelschutz)").check()
        regler = ueber.get_by_label("Deckkraft Schutzgebiete (Natur- und Landschaftsschutz, FFH, Vogelschutz)")
        expect(regler).to_have_value("70")
        regler.fill("40")
        expect(ueber.locator("summary")).to_have_text("Überlagerungen (1)")
        expect(seite.get_by_label("Hintergrund").locator("option", has_text="Schutzgebiete")).to_have_count(0)
        axe(seite, "Karte mit Überlagerung")
        browser.close()
finally:
    sql("DELETE FROM pacht.einstellung WHERE schluessel LIKE 'lageplan.%%' OR schluessel = 'karte.optionale_dienste';")
    for schluessel, wert in vorher:
        sql("INSERT INTO pacht.einstellung (schluessel, wert) VALUES (%s, %s);", schluessel, wert)
print("ok")
