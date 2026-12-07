"""
Oberflächentest Dokumentprüfung (#309) auf dem Wegwerf-Mandanten „e2e-schreiben“ (Worker der Demo-Umgebung): ein
falsch abgelegtes Schreiben am Vertrag PV-2025-002 – Prüfung aus dem Vertrag starten, Prüfliste an einer Aufgabe,
Vorschlag „Vertrag PV-2024-001“ übernehmen, abhaken, Prüfliste aus der Aufgabe öffnen; axe-core.
"""
import os
import re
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
SCHREIBEN = ["Stadt Musterstadt - Liegenschaften", "", "Hof Schulze-Berge GbR", "Heinrich Schulze-Berge", "Am Hof 1",
             "48143 Musterstadt", "", "Wegeunterhaltung am Pachtgrundstueck",
             "Gemarkung Musterstadt-Nord, Flur 3, Flurstueck 101", "", "Sehr geehrter Herr Schulze-Berge,",
             "bitte halten Sie den Wirtschaftsweg am Feldrand frei.", "Mit freundlichen Gruessen"]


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


inhalt = pdf(SCHREIBEN)
sql("""INSERT INTO pacht.dokument (vertrag_id, dokument_art_code, titel, dateiname, mime_type, ablage, inhalt,
       groesse_bytes, ist_aktiv, dokument_datum)
       SELECT id, 'SONSTIGES', 'Wegeunterhaltung', 'Wegeunterhaltung.pdf', 'application/pdf', 'DB', %s, %s, TRUE,
              current_date FROM pacht.vertrag WHERE vertragsnummer = 'PV-2025-002';""",
    psycopg2.Binary(inhalt), len(inhalt))

with sync_playwright() as pw:
    browser = pw.chromium.launch()
    seite = browser.new_page(viewport={"width": 1440, "height": 900}, locale="de-DE")
    seite.goto(f"{BASIS}/{M}/vertraege/PV-2025-002/dokumente")
    seite.wait_for_selector("#username", timeout=20000)
    seite.fill("#username", "m.muster")
    seite.fill("#password", "demo")
    seite.click("#kc-login")
    seite.get_by_role("button", name="Dokumente prüfen …").click(timeout=20000)
    expect(seite.locator("#pruef-vertrag")).to_have_value("PV-2025-002")
    axe(seite)
    seite.get_by_role("button", name="Dokumente von PV-2025-002 prüfen").click()
    expect(seite.get_by_role("heading", name=re.compile(r"Dokumentprüfung vom .* – PV-2025-002"))).to_be_visible(timeout=120000)
    aufgabe_id = int(seite.url.rstrip("/").split("/")[-1])
    zeile = seite.locator(".ordner-tabelle tbody tr", has_text="Wegeunterhaltung")
    expect(zeile).to_contain_text("Abweichung")
    expect(zeile).to_contain_text("Vorschlag: Vertrag PV-2024-001")
    axe(seite)

    # Vorschlag übernehmen: neu zuordnen
    zeile.get_by_role("button", name="Wegeunterhaltung (PV-2025-002) bearbeiten").click()
    expect(seite.locator(f"[id^='ziel-']")).to_have_value("PV-2024-001")
    seite.get_by_role("button", name="Zuordnen", exact=True).click()
    expect(seite.locator(".erfolg, .begruendung.pflicht").first).to_be_visible(timeout=15000)
    if seite.locator(".begruendung.pflicht").count():
        seite.locator("#grund-aktion").fill("Schreiben betrifft Flurstück 101")
        seite.get_by_role("button", name="Zuordnen", exact=True).click()
    expect(seite.locator(".erfolg")).to_contain_text("PV-2024-001 zugeordnet", timeout=15000)
    zeile = seite.locator(".ordner-tabelle tbody tr", has_text="Wegeunterhaltung")
    expect(zeile).to_contain_text("stimmt")
    expect(zeile).to_contain_text("neu zugeordnet")
    assert sql("""SELECT v.vertragsnummer FROM pacht.dokument d JOIN pacht.vertrag v ON v.id = d.vertrag_id
                  WHERE d.titel = 'Wegeunterhaltung';""") == [("PV-2024-001",)], sql(
        "SELECT d.id, v.vertragsnummer FROM pacht.dokument d JOIN pacht.vertrag v ON v.id = d.vertrag_id WHERE d.titel = 'Wegeunterhaltung';")

    # abhaken → verschwindet aus „offene“
    with seite.expect_response(lambda r: r.request.method == "PATCH" and "/dokumentpruefung/" in r.url):
        zeile.get_by_role("checkbox").click()  # die Zeile verschwindet sofort aus „offene“
    expect(seite.locator(".ordner-tabelle tbody tr", has_text="Wegeunterhaltung")).to_have_count(0, timeout=10000)
    daten = sql("SELECT daten FROM pacht.aufgabe_pruefliste WHERE aufgabe_id = %s;", aufgabe_id)[0][0]
    assert next(e for e in daten["befunde"] if e["titel"] == "Wegeunterhaltung")["erledigt"] is True

    # aus der Aufgabe zurück in die Prüfliste
    seite.goto(f"{BASIS}/{M}/aufgaben/{aufgabe_id}")
    seite.get_by_role("button", name="Prüfliste der Dokumentprüfung öffnen").click(timeout=15000)
    seite.wait_for_url(f"**/{M}/vertraege/dokumentpruefung/{aufgabe_id}", timeout=10000)
    seite.get_by_label("Zeigen").select_option("alle")
    expect(seite.locator(".ordner-tabelle tbody tr", has_text="Wegeunterhaltung")).to_have_count(1)
    assert sql("SELECT count(*) FROM pacht.fn_vorgang_pruefen();")[0][0] == 0
    browser.close()
print("Dokumentprüfung im Browser: ok")
