"""
Oberflächentest Dokumente (#308) auf dem Wegwerf-Mandanten „e2e-schreiben“: zwei Dateien hochladen (sonstiges
Dokument und Scan), Angaben ändern, zweite Scan-Version und aktive Version wählen, Volltext über die globale Suche,
löschen; axe-core.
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


def pdf(zeilen, auffuellen_mb=0):
    """Gültiges PDF mit Textebene (wie server/tests/pdf_beispiel.py); `auffuellen_mb`: Kommentarzeilen für große
    Dateien (Grenze des Webservers, 413)."""
    roh = ("BT /F1 12 Tf 50 750 Td 14 TL " + " ".join(f"({z}) '" for z in zeilen) + " ET").encode("latin-1")
    objekte = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
               b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
               b"<< /Length " + str(len(roh)).encode() + b" >>\nstream\n" + roh + b"\nendstream",
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"]
    aus, versatz = bytearray(b"%PDF-1.4\n" + (b"%" + b"0" * 1022 + b"\n") * (auffuellen_mb * 1024)), []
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


with sync_playwright() as pw:
    browser = pw.chromium.launch()
    seite = browser.new_page(viewport={"width": 1440, "height": 900}, locale="de-DE")
    seite.goto(f"{BASIS}/{M}/vertraege/PV-2024-001/dokumente")
    seite.wait_for_selector("#username", timeout=20000)
    seite.fill("#username", "m.muster")
    seite.fill("#password", "demo")
    seite.click("#kc-login")
    expect(seite.get_by_role("button", name="Dateien wählen …")).to_be_visible(timeout=20000)

    # zwei Dateien: sonstiges Dokument mit Textebene und Vertragsscan (Art aus dem Namen vorgeschlagen)
    seite.get_by_label("Dateien zum Hochladen wählen").set_input_files([
        {"name": "Bescheid.pdf", "mimeType": "application/pdf", "buffer": pdf(["Bescheid zur Knickpflege am Feldrand"])},
        {"name": "Vertragsscan.pdf", "mimeType": "application/pdf", "buffer": pdf(["Pachtvertrag Unterschrift"], 3)}])
    expect(seite.locator("#art-1")).to_have_value("VERTRAG_SCAN")
    expect(seite.locator("#art-0")).to_have_value("SONSTIGES")
    seite.get_by_label("Bezeichnung *").fill("Bescheid Knickpflege")
    seite.evaluate(AXE)  # über das Debug-Protokoll: nicht von der CSP blockiert (#15)
    v = seite.evaluate("async (r) => (await axe.run(document, r)).violations", REGELN)
    assert not v, "; ".join(f"{x['id']} ({len(x['nodes'])}×)" for x in v)
    seite.get_by_role("button", name="2 hochladen").click()
    expect(seite.locator(".erfolg")).to_have_text("2 Dokument(e) gespeichert.", timeout=15000)
    expect(seite.locator(".tabelle.dokumente tbody tr", has_text="Bescheid Knickpflege")).to_have_count(1)
    expect(seite.locator(".tabelle.dokumente tbody tr", has_text="1 – aktiv")).to_have_count(1)
    # schmales Fenster: die Tabelle passt in die Detailspalte, die Spalte selbst läuft nicht über
    seite.set_viewport_size({"width": 1155, "height": 900})
    seite.wait_for_timeout(300)
    breiten = seite.evaluate("""() => { const d = document.querySelector('.detail');
        return [d.scrollWidth, d.clientWidth, document.querySelector('.tabelle-ueberlauf').scrollWidth,
                document.querySelector('.tabelle-ueberlauf').clientWidth]; }""")
    assert breiten[0] <= breiten[1] and breiten[2] <= breiten[3] + 1, f"Dokumente zu breit: {breiten}"
    seite.set_viewport_size({"width": 1440, "height": 900})

    # Angaben ändern
    seite.get_by_role("button", name="Angaben zu Bescheid Knickpflege ändern").click()
    seite.get_by_label("Bezeichnung *").fill("Bescheid Knickpflege 2026")
    v = seite.evaluate("async (r) => (await axe.run(document, r)).violations", REGELN)
    assert not v, "Angaben: " + "; ".join(f"{x['id']} ({len(x['nodes'])}×)" for x in v)
    seite.get_by_role("button", name="Speichern (1)").click()
    expect(seite.locator(".tabelle.dokumente tbody tr", has_text="Bescheid Knickpflege 2026")).to_have_count(1, timeout=10000)

    # zweite Scan-Version (aktiv), dann die erste wieder aktiv setzen
    seite.get_by_label("Dateien zum Hochladen wählen").set_input_files(
        [{"name": "Vertragsscan neu.pdf", "mimeType": "application/pdf", "buffer": pdf(["Pachtvertrag Nachdruck"])}])
    seite.get_by_role("button", name="1 hochladen").click()
    expect(seite.locator(".tabelle.dokumente tbody tr", has_text="2 – aktiv")).to_have_count(1, timeout=15000)
    seite.get_by_label("frühere Versionen zeigen", exact=False).check()
    seite.get_by_role("button", name="(Version 1) aktiv setzen", exact=False).click()
    expect(seite.locator(".erfolg")).to_have_text("Version 1 ist jetzt aktiv.", timeout=10000)

    # Volltext über die globale Suche → Reiter Dokumente
    seite.keyboard.press("Control+k")
    seite.keyboard.type("Knickpflege")
    eintrag = seite.locator("[role=group][aria-label='Dokumente (Volltext)'] [role=option]")
    expect(eintrag.first).to_contain_text("Bescheid Knickpflege 2026", timeout=10000)
    eintrag.first.click()
    assert seite.url.endswith(f"/{M}/vertraege/PV-2024-001/dokumente"), seite.url

    # löschen mit Rückfrage
    seite.get_by_role("button", name="Bescheid Knickpflege 2026 löschen").click()
    seite.get_by_role("button", name="Wirklich löschen").click()
    expect(seite.locator(".tabelle.dokumente tbody tr", has_text="Bescheid Knickpflege 2026")).to_have_count(0, timeout=10000)
    assert sql("SELECT count(*) FROM pacht.dokument WHERE titel = 'Bescheid Knickpflege 2026';")[0][0] == 0
    assert sql("SELECT count(*) FROM pacht.fn_vorgang_pruefen();")[0][0] == 0
    browser.close()
print("Dokumente hochladen und pflegen im Browser: ok")
