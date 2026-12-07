"""
Oberflächentest Dokumente, Aufgaben, Vorgänge und Auswertungen (#288) gegen die Demo-Umgebung (make web-up).

Testdaten (eine Aufgabe mit Notiz, ein PDF am Vertrag PV-2024-001, ein Bearbeiter mit Anmeldename m.muster) werden
als Eigentümer ohne Trigger angelegt und am Ende wieder entfernt – es bleiben keine Vorgangseinträge zurück.
"""
import os
import sys

import psycopg2
from playwright.sync_api import expect, sync_playwright

BASIS = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8090"
BILD = sys.argv[2] if len(sys.argv) > 2 else ""
DB = dict(host="localhost", port=int(os.environ.get("PACHT_DEMO_DB_PORT", "55436")), dbname="kommunal_pacht",
          user="pacht_admin", password=os.environ.get("PACHT_DEMO_DB_PASSWORT", "pacht_geheim"))
PDF = (b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
       b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 300 200]>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF")
TITEL = "E2E-288"


def anlegen(cur) -> dict:
    cur.execute("SET session_replication_role = replica;")
    cur.execute("SELECT id FROM pacht.vertrag WHERE vertragsnummer = 'PV-2024-001' ORDER BY version DESC LIMIT 1;")
    vid = cur.fetchone()[0]
    cur.execute("INSERT INTO pacht.ersteller (name, anmeldename) VALUES ('Maria Muster (E2E)', 'm.muster') RETURNING id;")
    ersteller = cur.fetchone()[0]
    cur.execute("""INSERT INTO pacht.aufgabe (titel, prioritaet, zustaendig, vertrag_id, bezug, faellig_am)
                   VALUES (%s, 'HOCH', 'Maria Muster (E2E)', %s, 'FEST', CURRENT_DATE - 2) RETURNING id;""",
                (f"{TITEL} Pachtzins prüfen", vid))
    aufgabe = cur.fetchone()[0]
    cur.execute("INSERT INTO pacht.aufgabe_notiz (aufgabe_id, text) VALUES (%s, 'Rückruf vereinbart');", (aufgabe,))
    cur.execute("""INSERT INTO pacht.dokument (vertrag_id, dokument_art_code, titel, dateiname, mime_type, ablage,
                                               inhalt, groesse_bytes, ist_aktiv)
                   VALUES (%s, 'SONSTIGES', %s, 'Bescheid.pdf', 'application/pdf', 'DB', %s, %s, TRUE) RETURNING id;""",
                (vid, f"{TITEL} Bescheid", psycopg2.Binary(PDF), len(PDF)))
    return {"ersteller": ersteller, "aufgabe": aufgabe, "dokument": cur.fetchone()[0]}


def entfernen(cur, ids: dict) -> None:
    cur.execute("SET session_replication_role = replica;")
    cur.execute("DELETE FROM pacht.dokument WHERE id = %s;", (ids["dokument"],))
    cur.execute("DELETE FROM pacht.aufgabe_notiz WHERE aufgabe_id = %s;", (ids["aufgabe"],))
    cur.execute("DELETE FROM pacht.aufgabe WHERE id = %s;", (ids["aufgabe"],))
    cur.execute("DELETE FROM pacht.ersteller WHERE id = %s;", (ids["ersteller"],))


def anmelden(seite, benutzer, ziel):
    seite.goto(f"{BASIS}{ziel}")
    seite.wait_for_selector("#username", timeout=20000)
    seite.fill("#username", benutzer)
    seite.fill("#password", "demo")
    seite.click("#kc-login")


conn = psycopg2.connect(**DB)
with conn.cursor() as cur:
    ids = anlegen(cur)
conn.commit()
try:
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        kontext = browser.new_context(viewport={"width": 1440, "height": 900}, locale="de-DE", accept_downloads=True)
        seite = kontext.new_page()
        anmelden(seite, "m.muster", "/musterstadt")

        # Arbeitskorb auf der Startseite → Aufgabe mit Notiz
        korb = seite.locator(".arbeitskorb .korb-eintrag", has_text=f"{TITEL} Pachtzins prüfen")
        expect(korb).to_be_visible(timeout=20000)
        expect(korb).to_contain_text("überfällig seit 2 Tagen")
        expect(korb).to_contain_text("ich")
        korb.click()
        expect(seite.locator(".detail h2")).to_have_text(f"{TITEL} Pachtzins prüfen", timeout=10000)
        assert f"/musterstadt/aufgaben/{ids['aufgabe']}" in seite.url, seite.url
        expect(seite.locator(".detail")).to_contain_text("Rückruf vereinbart")
        seite.select_option("select[aria-label='Ansicht']", "meine")
        expect(seite.locator(".tabelle tbody tr", has_text=TITEL)).to_have_count(1, timeout=10000)

        # Vom Aufgabendetail zum Vertrag, Reiter Dokumente: Vorschau und Herunterladen
        seite.locator(".detail .verweis-knopf", has_text="PV-2024-001").click()
        expect(seite.locator(".detail h2")).to_have_text("PV-2024-001", timeout=10000)
        seite.click("role=tab[name='Dokumente']")
        zeile = seite.locator(".tabelle.dokumente tbody tr", has_text=f"{TITEL} Bescheid")
        expect(zeile).to_have_count(1, timeout=10000)
        zeile.get_by_role("button", name=f"{TITEL} Bescheid ansehen").click()
        dialog = seite.locator("dialog.vorschau")
        expect(dialog).to_be_visible()
        expect(dialog.locator("iframe.vorschau-inhalt")).to_be_visible(timeout=10000)
        assert dialog.locator("iframe").get_attribute("src").startswith("blob:")
        seite.keyboard.press("Escape")
        expect(dialog).to_have_count(0)
        with seite.expect_download() as dl:
            zeile.get_by_role("button", name=f"{TITEL} Bescheid herunterladen").click()
        assert dl.value.suggested_filename == "Bescheid.pdf", dl.value.suggested_filename

        # Vorgang des Vertrags, verknüpfter Pächter
        seite.click("role=tab[name='Vorgang']")
        expect(seite.locator(".vorgang .aktionen li").first).to_be_visible(timeout=10000)
        seite.locator(".vorgang .verknuepft .verweis-knopf").first.click()
        expect(seite.locator(".detail h2")).to_have_text("Hof Schulze-Berge GbR, Heinrich", timeout=10000)
        seite.locator(".detail .akte summary").click()
        expect(seite.locator(".detail .akte .aktionen li").first).to_be_visible(timeout=10000)

        # Auswertungen: Kennzahlen, eine Auswertung mit Diagramm und Tabelle; Journal nur mit Recht
        seite.click("nav.bereiche >> text=Auswertungen")
        expect(seite.locator(".kachel", has_text="Aktive Verträge")).to_be_visible(timeout=10000)
        expect(seite.locator("role=tab[name='Vorgangsjournal']")).to_have_count(0)
        seite.click("role=tab[name='Auswertungen']")
        seite.locator(".auswertung-katalog button", has_text="Nutzungsart").first.click()
        expect(seite.locator(".auswertung-ergebnis table tbody tr").first).to_be_visible(timeout=10000)
        expect(seite.locator(".balken li").first).to_be_visible()
        assert "/musterstadt/auswertungen/auswertung/" in seite.url, seite.url
        if BILD:
            seite.screenshot(path=BILD)

        # Prüfung: Vorgangsjournal mit Filter und CSV
        k2 = browser.new_context(viewport={"width": 1440, "height": 900}, locale="de-DE", accept_downloads=True)
        rita = k2.new_page()
        anmelden(rita, "r.revision", "/musterstadt/auswertungen/journal")
        expect(rita.locator("table[aria-label='Journal'] tbody tr").first).to_be_visible(timeout=20000)
        rita.select_option("select[aria-label='Objektart']", "PAECHTER")
        expect(rita.locator("table[aria-label='Journal'] tbody tr").first).to_contain_text("Pächter", timeout=10000)
        with rita.expect_download() as dl:
            rita.click("text=Als CSV exportieren")
        assert dl.value.suggested_filename == "vorgangsjournal.csv"
        inhalt = open(dl.value.path(), encoding="utf-8-sig").read().splitlines()
        assert inhalt[0].startswith("Zeitpunkt;Vorgang;Objekt") and all(";Pächter;" in z for z in inhalt[1:])
        # Zugriffsprotokoll (#44): der Export steht darin – mit Person und Art des Zugriffs
        rita.click("role=tab[name='Zugriffsprotokoll']")
        rita.select_option("select[aria-label='Zugriffsart']", "export")
        zeile = rita.locator("table[aria-label='Zugriffe'] tbody tr").first
        expect(zeile).to_contain_text("r.revision", timeout=10000)
        expect(zeile).to_contain_text("Vorgangsjournal (CSV)")
        assert "/musterstadt/auswertungen/zugriffe" in rita.url, rita.url
        browser.close()
finally:
    with conn.cursor() as cur:
        entfernen(cur, ids)
    conn.commit()
    conn.close()
print("Dokumente, Aufgaben, Vorgänge und Auswertungen im Browser: ok")
