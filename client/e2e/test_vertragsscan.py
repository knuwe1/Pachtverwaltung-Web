"""
Oberflächentest Vertragsscan (#309) auf dem Wegwerf-Mandanten „e2e-schreiben“ (Analyse durch den Worker der
Demo-Umgebung): Scan hochladen, erkannte Angaben prüfen, neuen Vertrag mit neuem Pächter und Flurstück aus ALKIS
anlegen; zweiten Scan demselben Vertrag zuordnen und ein abweichendes Aktenzeichen übernehmen; dritten Scan
verwerfen; axe-core.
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


def vertrag(az="23.4-9001/2026"):
    """Musterstadt-Landpachtvertrag (Demodaten wie server/tests/pdf_beispiel.py)."""
    return ["Landpachtvertrag", "Vertrags-Nr.: LP-2026-777", f"Az.: {az}", "", "zwischen",
            "der Stadt Musterstadt, vertreten durch den Buergermeister,", "Rathausplatz 1, 48143 Musterstadt",
            "- nachstehend \x84Verpaechter\x93 genannt -", "", "und", "", "Herrn Paul Probe", "Feldweg 3",
            "48143 Musterstadt", "- nachstehend \x84Paechter\x93 genannt -", "", "\xa7 1 Pachtgegenstand",
            "Verpachtet wird folgendes Grundstueck der Gemarkung Musterstadt-Nord, Flur 3:",
            "Flurstueck Nr. 104 mit 0,2000 ha", "Die Flaeche wird als Ackerland genutzt.", "", "\xa7 2 Pachtzeit",
            "Das Pachtverhaeltnis beginnt am 01.10.2026 und endet am 30.09.2032.",
            "Die Kuendigungsfrist betraegt sechs Monate zum Ende des Pachtjahres.", "", "\xa7 3 Pachtzins",
            "Der Pachtzins betraegt jaehrlich 250,00 EUR.", "", "Musterstadt, den 15.09.2026"]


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


def hochladen(seite, name, inhalt):
    seite.goto(f"{BASIS}/{M}/vertraege/scan")
    seite.get_by_label("Vertragsscan wählen").set_input_files(
        [{"name": name, "mimeType": "application/pdf", "buffer": inhalt}])
    expect(seite.get_by_role("heading", name="Vertragsscan prüfen")).to_be_visible(timeout=90000)


with sync_playwright() as pw:
    browser = pw.chromium.launch()
    seite = browser.new_page(viewport={"width": 1440, "height": 900}, locale="de-DE")
    seite.goto(f"{BASIS}/{M}/vertraege")
    seite.wait_for_selector("#username", timeout=20000)
    seite.fill("#username", "m.muster")
    seite.fill("#password", "demo")
    seite.click("#kc-login")
    seite.get_by_role("button", name="Vertragsscan …").click(timeout=20000)
    expect(seite.get_by_role("button", name="PDF wählen …")).to_be_visible()

    # 1. neuer Vertrag aus dem Scan
    hochladen(seite, "Vertrag Probe.pdf", pdf(vertrag()))
    erkannt = seite.locator("table.erkannt")
    expect(erkannt.locator("tr", has_text="Vertragsnummer")).to_contain_text("LP-2026-777")
    expect(erkannt.locator("tr", has_text="Pachtbeginn")).to_contain_text("01.10.2026")
    expect(erkannt.locator("tr", has_text="Pächter").first).to_contain_text("Probe, Paul")
    expect(seite.get_by_label("Neuen Vertrag anlegen")).to_be_checked()
    expect(seite.locator("#feld-vertragsnummer")).to_have_value("LP-2026-777")
    expect(seite.locator("#feld-nachname_oder_firma")).to_have_value("Probe")
    expect(seite.get_by_label("Flurstück Gemarkung Musterstadt-Nord, Flur 3, Flst. 104 übernehmen", exact=False)).to_be_checked()
    seite.evaluate(AXE)  # über das Debug-Protokoll: nicht von der CSP blockiert (#15)
    v = seite.evaluate("async (r) => (await axe.run(document, r)).violations", REGELN)
    assert not v, "; ".join(f"{x['id']} ({len(x['nodes'])}×)" for x in v)
    seite.get_by_role("button", name="Scan ansehen").click()
    expect(seite.locator("dialog.vorschau iframe")).to_be_visible(timeout=10000)
    seite.get_by_role("button", name="Vorschau schließen").click()
    seite.get_by_role("button", name="Vertrag anlegen").click()
    seite.wait_for_url(f"**/{M}/vertraege/LP-2026-777", timeout=20000)
    expect(seite.locator(".detail h2").first).to_contain_text("LP-2026-777")
    assert sql("""SELECT v.status, p.nachname_oder_firma, count(DISTINCT pf.id), count(DISTINCT d.id), count(DISTINCT t.dokument_id)
                  FROM pacht.vertrag v JOIN pacht.partei p ON p.id = v.paechter_id
                  LEFT JOIN pacht.pacht_flaeche pf ON pf.vertrag_id = v.id AND pf.aktiv
                  LEFT JOIN pacht.dokument d ON d.vertrag_id = v.id AND d.dokument_art_code = 'VERTRAG_SCAN'
                  LEFT JOIN pacht.dokument_text t ON t.dokument_id = d.id
                  WHERE v.vertragsnummer = 'LP-2026-777' GROUP BY 1, 2;""") == [("ENTWURF", "Probe", 1, 1, 1)]

    # 2. zweiter Scan → Vorschlag „vorhandener Vertrag“, abweichendes Aktenzeichen übernehmen
    hochladen(seite, "Vertrag Probe Nachtrag.pdf", pdf(vertrag("23.4-9002/2026")))
    expect(seite.get_by_label("Einem vorhandenen Vertrag zuordnen", exact=False)).to_be_checked()
    expect(seite.locator("#scan-nummer")).to_have_value("LP-2026-777")
    seite.get_by_role("button", name="Erkannte Angaben vergleichen").click()
    seite.get_by_label("Aktenzeichen übernehmen").check()
    seite.get_by_role("button", name="Scan zuordnen").click()
    seite.wait_for_url(f"**/{M}/vertraege/LP-2026-777", timeout=20000)
    assert sql("SELECT aktenzeichen FROM pacht.vertrag WHERE vertragsnummer = 'LP-2026-777';") == [("23.4-9002/2026",)]
    assert sql("""SELECT count(*) FROM pacht.dokument d JOIN pacht.vertrag v ON v.id = d.vertrag_id
                  WHERE v.vertragsnummer = 'LP-2026-777' AND d.dokument_art_code = 'VERTRAG_SCAN';""")[0][0] == 2

    # 3. verwerfen
    hochladen(seite, "Fehlscan.pdf", pdf(vertrag()))
    seite.get_by_role("button", name="Scan verwerfen").click()
    seite.wait_for_url(f"**/{M}/vertraege", timeout=10000)
    assert sql("SELECT count(*) FROM pacht_job.datei;")[0][0] == 0, "Zwischenablage geleert"
    assert sql("SELECT count(*) FROM pacht.fn_vorgang_pruefen();")[0][0] == 0
    browser.close()
print("Vertragsscan im Browser: ok")
