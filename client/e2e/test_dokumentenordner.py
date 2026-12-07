"""
Oberflächentest Dokumentenordner (#309) auf dem Wegwerf-Mandanten „e2e-schreiben“ (Worker der Demo-Umgebung):
Ordner mit Unterordnern hochladen, Prüfergebnis ansehen (nichts geändert), ausführen – neuer Vertrag aus dem
Pachtvertrag, Schreiben am vorhandenen Vertrag –, liegengebliebenes Dokument im Vertragsscan öffnen und verwerfen;
axe-core.
"""
import os
import sys
import tempfile
import urllib.request
from pathlib import Path

import psycopg2
from playwright.sync_api import expect, sync_playwright

BASIS = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8090"
M = "e2e-schreiben"
DB = dict(host="localhost", port=int(os.environ.get("PACHT_DEMO_DB_PORT", "55436")), dbname="pacht_wegwerf_e2e_schreiben",
          user="pacht_admin", password=os.environ.get("PACHT_DEMO_DB_PASSWORT", "pacht_geheim"))
AXE = urllib.request.urlopen("https://cdn.jsdelivr.net/npm/axe-core@4.10.2/axe.min.js", timeout=30).read().decode()
REGELN = {"runOnly": {"type": "tag", "values": ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]}}

VERTRAG = ["Landpachtvertrag", "Vertrags-Nr.: LP-2026-888", "", "zwischen",
           "der Stadt Musterstadt, vertreten durch den Buergermeister,", "Rathausplatz 1, 48143 Musterstadt",
           "- nachstehend \x84Verpaechter\x93 genannt -", "", "und", "", "Frau Erika Beispiel", "Lindenweg 5",
           "48143 Musterstadt", "- nachstehend \x84Paechter\x93 genannt -", "", "\xa7 1 Pachtgegenstand",
           "Verpachtet wird folgendes Grundstueck der Gemarkung Musterstadt-Nord, Flur 3:",
           "Flurstueck Nr. 103/2 mit 0,5000 ha", "Die Flaeche wird als Gruenland genutzt.", "", "\xa7 2 Pachtzeit",
           "Das Pachtverhaeltnis beginnt am 01.11.2026 und endet am 31.10.2030.", "", "\xa7 3 Pachtzins",
           "Der Pachtzins betraegt jaehrlich 120,00 EUR.", "", "Musterstadt, den 20.10.2026"]
SCHREIBEN = ["Stadt Musterstadt - Liegenschaften", "", "Hof Schulze-Berge GbR", "Heinrich Schulze-Berge", "Am Hof 1",
             "48143 Musterstadt", "", "Grabenraeumung am Pachtgrundstueck",
             "Gemarkung Musterstadt-Nord, Flur 3, Flurstueck 101", "", "Sehr geehrter Herr Schulze-Berge,",
             "bitte raeumen Sie den Graben am Feldrand bis zum 31.03. und melden Sie Vollzug.",
             "Mit freundlichen Gruessen"]
RUNDSCHREIBEN = ["Einladung zur Versammlung der Paechter", "am 12.03.2027 im Rathaus Musterstadt."]


def pdf(zeilen):
    roh = ("BT /F1 12 Tf 50 750 Td 14 TL " + " ".join(f"({z}) '" for z in zeilen) + " ET").encode("latin-1")
    objekte = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
               b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
               b"<< /Length " + str(len(roh)).encode() + b" >>\nstream\n" + roh + b"\nendstream",
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"]
    aus, versatz = bytearray(b"%PDF-1.4\n"), []
    for i, o in enumerate(objekte, start=1):
        versatz.append(len(aus))
        aus += f"{i} 0 obj\n".encode() + o + b"\nendobj\n"
    xref = len(aus)
    aus += f"xref\n0 {len(objekte) + 1}\n0000000000 65535 f \n".encode() + b"".join(f"{v:010d} 00000 n \n".encode() for v in versatz)
    aus += f"trailer\n<< /Size {len(objekte) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(aus)


def sql(text, *werte):
    conn = psycopg2.connect(**DB)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute(text, werte)
        erg = cur.fetchall() if cur.description else None
    conn.close()
    return erg


def axe(seite):
    seite.evaluate(AXE)  # über das Debug-Protokoll: nicht von der CSP blockiert (#15)
    v = seite.evaluate("async (r) => (await axe.run(document, r)).violations", REGELN)
    assert not v, "; ".join(f"{x['id']} ({len(x['nodes'])}×)" for x in v)


ordner = Path(tempfile.mkdtemp()) / "Posteingang"
for name, inhalt in (("Neu/Vertrag Beispiel.pdf", pdf(VERTRAG)), ("Post/Grabenraeumung.pdf", pdf(SCHREIBEN)),
                     ("Post/Rundschreiben.pdf", pdf(RUNDSCHREIBEN)), ("Post/Notiz.txt", b"nur Text")):
    (ordner / name).parent.mkdir(parents=True, exist_ok=True)
    (ordner / name).write_bytes(inhalt)

with sync_playwright() as pw:
    browser = pw.chromium.launch()
    seite = browser.new_page(viewport={"width": 1440, "height": 900}, locale="de-DE")
    seite.goto(f"{BASIS}/{M}/vertraege")
    seite.wait_for_selector("#username", timeout=20000)
    seite.fill("#username", "v.verwaltung")
    seite.fill("#password", "demo")
    seite.click("#kc-login")
    seite.get_by_role("button", name="Dokumentenordner …").click(timeout=20000)
    expect(seite.get_by_role("heading", name="Ordner hochladen")).to_be_visible()
    axe(seite)

    # Ordner hochladen → Prüfung (Simulation)
    seite.get_by_label("Ordner wählen").set_input_files(str(ordner))
    expect(seite.get_by_role("heading", name="Prüfergebnis – noch ist nichts geändert")).to_be_visible(timeout=120000)
    assert "/vertraege/ordner/" in seite.url, seite.url
    zeilen = seite.locator(".ordner-tabelle tbody tr")
    expect(zeilen).to_have_count(3)
    expect(zeilen.filter(has_text="Vertrag Beispiel.pdf")).to_contain_text("neuer Vertrag LP-2026-888")
    expect(zeilen.filter(has_text="Grabenraeumung.pdf")).to_contain_text("ablegen bei PV-2024-001")
    expect(zeilen.filter(has_text="Rundschreiben.pdf")).to_contain_text("bleibt liegen")
    expect(seite.get_by_text("1 Datei(en) übersprungen", exact=False)).to_be_visible()
    assert sql("SELECT count(*) FROM pacht.vertrag WHERE vertragsnummer = 'LP-2026-888';")[0][0] == 0
    axe(seite)

    # ausführen
    seite.get_by_role("button", name="2 Dokument(e) ablegen").click()
    expect(seite.get_by_role("heading", name="Ergebnis", exact=True)).to_be_visible(timeout=120000)
    expect(zeilen.filter(has_text="Vertrag Beispiel.pdf")).to_contain_text("✓ neuer Vertrag LP-2026-888")
    assert sql("""SELECT v.status, p.nachname_oder_firma, count(pf.id) FROM pacht.vertrag v
                  JOIN pacht.partei p ON p.id = v.paechter_id LEFT JOIN pacht.pacht_flaeche pf ON pf.vertrag_id = v.id
                  WHERE v.vertragsnummer = 'LP-2026-888' GROUP BY 1, 2;""") == [("ENTWURF", "Beispiel", 1)]
    assert sql("""SELECT count(*) FROM pacht.dokument d JOIN pacht.vertrag v ON v.id = d.vertrag_id
                  WHERE v.vertragsnummer = 'PV-2024-001' AND d.titel = 'Grabenraeumung';""")[0][0] == 1
    with seite.expect_download() as dl:
        seite.get_by_role("button", name="Protokoll speichern").click()
    assert "LP-2026-888 angelegt" in Path(dl.value.path()).read_text(encoding="utf-8")

    # liegengebliebenes Dokument einzeln im Vertragsscan
    seite.get_by_role("button", name="Im Vertragsscan prüfen").click()
    expect(seite.get_by_role("heading", name="Vertragsscan prüfen")).to_be_visible(timeout=90000)
    seite.get_by_role("button", name="Scan verwerfen").click()
    seite.wait_for_url(f"**/{M}/vertraege", timeout=10000)
    assert sql("SELECT count(*) FROM pacht_job.datei;")[0][0] == 0, "Zwischenablage leer"

    # Vertrag öffnen über die Vertragsliste
    seite.goto(f"{BASIS}/{M}/vertraege/LP-2026-888")
    expect(seite.locator(".detail h2").first).to_contain_text("LP-2026-888", timeout=15000)
    assert sql("SELECT count(*) FROM pacht.fn_vorgang_pruefen();")[0][0] == 0
    browser.close()
print("Dokumentenordner im Browser: ok")
