"""
Oberflächentest Pächter-Paket (#371) auf dem Wegwerf-Mandanten „e2e-schreiben“ mit dem Test-Mailserver Mailpit
aus dem Compose (nimmt alle Nachrichten an, stellt keine zu; Ansicht/API nur auf localhost:8025):

- Sachbearbeitung (m.muster): Pächter wählen (Fehler am Feld ohne Auswahl), zwei Pakete mit eigenen Passwörtern
  erzeugen, ZIP und Passwortliste getrennt herunterladen; das Paket im Browser mit dem Passwort öffnen
- E-Mail-Versand mit gemeinsamem Passwort: Nachricht mit Anhang im Test-Mailserver, das Passwort steht nicht darin
- Auskunft sieht das Pächter-Paket nicht. axe-core ohne Befund.
"""
import csv
import io
import json
import os
import sys
import tempfile
import time
import urllib.request
import zipfile

import psycopg2
from playwright.sync_api import expect, sync_playwright

BASIS = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8090"
MAILPIT = "http://localhost:8025"
M = "e2e-schreiben"
PORT = int(os.environ.get("PACHT_DEMO_DB_PORT", "55436"))
PASSWORT_DB = os.environ.get("PACHT_DEMO_DB_PASSWORT", "pacht_geheim")
AXE = urllib.request.urlopen("https://cdn.jsdelivr.net/npm/axe-core@4.10.2/axe.min.js", timeout=30).read().decode()
REGELN = {"runOnly": {"type": "tag", "values": ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]}}


def sql(dbname: str, text: str, *werte):
    conn = psycopg2.connect(host="localhost", port=PORT, dbname=dbname, user="pacht_admin", password=PASSWORT_DB)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute(text, werte)
        erg = cur.fetchall() if cur.description else None
    conn.close()
    return erg


def mailpit(pfad: str, methode: str = "GET"):
    with urllib.request.urlopen(urllib.request.Request(MAILPIT + pfad, method=methode), timeout=10) as r:
        daten = r.read()
    return json.loads(daten) if daten.strip().startswith(b"{") else daten


def anmelden(seite, benutzer, ziel):
    seite.goto(f"{BASIS}/{M}/{ziel}")
    seite.wait_for_selector("#username", timeout=20000)
    seite.fill("#username", benutzer)
    seite.fill("#password", "demo")
    seite.click("#kc-login")


def axe(seite, name):
    seite.evaluate(AXE)  # über das Debug-Protokoll: nicht von der CSP blockiert (#15)
    v = seite.evaluate("async (r) => (await axe.run(document, r)).violations", REGELN)
    assert not v, f"{name}: " + "; ".join(f"{x['id']} ({len(x['nodes'])}×: {[n['target'] for n in x['nodes'][:3]]})" for x in v)


def laden(seite, knopf) -> bytes:
    with seite.expect_download() as d:
        seite.get_by_role("button", name=knopf).click()
    return open(d.value.path(), "rb").read()


def pakete(seite, kontext):
    anmelden(seite, "m.muster", "paechter")
    seite.get_by_role("button", name="Pächter-Paket …").first.click(timeout=20000)
    expect(seite.get_by_role("heading", name="Pächter-Paket", exact=True)).to_be_visible()
    axe(seite, "Pächter-Paket")
    seite.get_by_role("button", name="Paket erzeugen").click()
    expect(seite.locator(".fehleruebersicht")).to_contain_text("mindestens einen Pächter")
    tabelle = seite.get_by_role("table", name="Pächter mit Vertrag")
    kaesten = tabelle.locator("tbody").get_by_role("checkbox")
    kaesten.nth(0).check()
    kaesten.nth(1).check()
    seite.get_by_role("button", name="2 Pakete erzeugen").click()
    ergebnis = seite.locator("section[aria-labelledby=pp-ergebnis]")
    expect(ergebnis).to_contain_text("2 Paket(e) erzeugt", timeout=60000)
    axe(seite, "Ergebnis")
    zipf = zipfile.ZipFile(io.BytesIO(laden(seite, "Pakete herunterladen (ZIP)")))
    liste = list(csv.DictReader(io.StringIO(laden(seite, "Passwortliste herunterladen (CSV)").decode("utf-8-sig")),
                                delimiter=";"))
    assert len(zipf.namelist()) == 2 and sorted(zipf.namelist()) == sorted(z["Datei"] for z in liste)
    assert len({z["Passwort"] for z in liste}) == 2

    # das Paket im Browser öffnen (ohne Server, aus der Datei)
    z = liste[0]
    with tempfile.TemporaryDirectory() as ordner:
        pfad = os.path.join(ordner, z["Datei"])
        with open(pfad, "wb") as f:
            f.write(zipf.read(z["Datei"]))
        p = kontext.new_page()
        p.goto(f"file://{pfad}")
        p.fill("#s_passwort", "falsch-falsch-falsch")
        p.click("#s_knopf")
        expect(p.locator("body")).to_contain_text("Passwort", timeout=20000)
        p.fill("#s_passwort", z["Passwort"])
        p.click("#s_knopf")
        expect(p.locator("#k_name")).to_contain_text(z["Pächter"].split(",")[0], timeout=30000)
        p.close()


def versand(seite):
    mailpit("/api/v1/messages", "DELETE")
    seite.goto(f"{BASIS}/{M}/paechter/paket")
    tabelle = seite.get_by_role("table", name="Pächter mit Vertrag")
    zeile = tabelle.locator("tbody tr").filter(has_text="hinterlegt").first
    name = zeile.locator("td").nth(1).inner_text()
    zeile.get_by_role("checkbox").check()
    seite.get_by_label("ein gemeinsames Passwort für alle").check()
    passwort = seite.locator("#feld-passwort").input_value()
    assert len(passwort) >= 10
    seite.get_by_label("zusätzlich per E-Mail an die hinterlegte Adresse senden").check()
    axe(seite, "Versand")
    seite.get_by_role("button", name="Paket erzeugen").click()
    ergebnis = seite.locator("section[aria-labelledby=pp-ergebnis]")
    expect(ergebnis).to_contain_text("1 per E-Mail versendet", timeout=60000)
    expect(ergebnis.get_by_role("table", name="Erzeugte Pakete")).to_contain_text("versendet an")
    for _ in range(20):
        nachrichten = mailpit("/api/v1/messages")["messages"]
        if nachrichten:
            break
        time.sleep(0.5)
    assert len(nachrichten) == 1, nachrichten
    n = mailpit(f"/api/v1/message/{nachrichten[0]['ID']}")
    assert n["Attachments"] and n["Attachments"][0]["FileName"].endswith(".html")
    assert "anderen Weg" in n["Text"] and passwort not in n["Text"] and passwort not in n["HTML"]
    roh = mailpit(f"/api/v1/message/{nachrichten[0]['ID']}/raw")
    assert passwort.encode() not in roh
    return name


def auskunft(seite):
    anmelden(seite, "a.auskunft", "paechter")
    expect(seite.get_by_role("heading", name="Pächter", exact=False).first).to_be_visible(timeout=20000)
    expect(seite.get_by_role("button", name="Pächter-Paket …")).to_have_count(0)


# SMTP des Wegwerf-Mandanten auf den Test-Mailserver; API und Worker lesen die Steuerdatenbank nach ≤ 30 s neu
sql("pacht_steuerung", """UPDATE mandant SET einstellungen = einstellungen || '{"smtp": {"host": "mailpit", "port": 1025,
    "absender": "pachtverwaltung@musterstadt.invalid"}}'::jsonb WHERE kennung = %s;""", M)
beginn = time.monotonic()
with sync_playwright() as pw:
    browser = pw.chromium.launch()
    kontext = browser.new_context(viewport={"width": 1440, "height": 900}, locale="de-DE", accept_downloads=True)
    seite = kontext.new_page()
    pakete(seite, kontext)
    time.sleep(max(0.0, 32 - (time.monotonic() - beginn)))
    versand(seite)
    auskunft(browser.new_context(viewport={"width": 1440, "height": 900}, locale="de-DE").new_page())
    browser.close()
db = "pacht_wegwerf_e2e_schreiben"
assert sql(db, "SELECT count(*) FROM pacht.vorgang_aktion WHERE aktion = 'PAECHTER_AUSKUNFT';")[0][0] == 3
assert sql(db, "SELECT count(*) FROM pacht_job.auftrag WHERE parameter ? 'passwort';")[0][0] == 0
assert sql(db, "SELECT count(*) FROM pacht.fn_vorgang_pruefen();")[0][0] == 0
print("Pächter-Paket im Browser: ok")
