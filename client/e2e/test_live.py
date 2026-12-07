"""
Oberflächentest Live-Aktualisierung (#289) gegen die Demo-Umgebung (make web-up): Eine Meldung wie aus dem Plugin
(pg_notify auf „pacht_aenderung“, es werden keine Daten geändert) lädt Vertragsdetail, Liste und Kartenkacheln neu
und zeigt „Soeben geändert von …“.
"""
import json
import os
import sys
import time

import psycopg2
from playwright.sync_api import expect, sync_playwright

BASIS = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8090"
DB = dict(host="localhost", port=int(os.environ.get("PACHT_DEMO_DB_PORT", "55436")), dbname="kommunal_pacht",
          user="pacht_admin", password=os.environ.get("PACHT_DEMO_DB_PASSWORT", "pacht_geheim"))

conn = psycopg2.connect(**DB)
conn.autocommit = True
with conn.cursor() as cur:
    cur.execute("SELECT id FROM pacht.vertrag WHERE vertragsnummer = 'PV-2024-001' ORDER BY version DESC LIMIT 1;")
    vid = cur.fetchone()[0]
meldung = json.dumps({"objekte": [{"art": "VERTRAG", "schluessel": str(vid), "bezeichnung": "PV-2024-001"}],
                      "akteur": "Paula Plugin", "quelle": "QGIS", "ebenen": ["FACHLICH"]})

with sync_playwright() as pw:
    browser = pw.chromium.launch()
    seite = browser.new_page(viewport={"width": 1440, "height": 900}, locale="de-DE")
    anfragen = []
    seite.on("request", lambda r: anfragen.append(r.url))
    seite.goto(f"{BASIS}/musterstadt/vertraege/PV-2024-001")
    seite.wait_for_selector("#username", timeout=20000)
    seite.fill("#username", "m.muster")
    seite.fill("#password", "demo")
    seite.click("#kc-login")
    expect(seite.locator(".detail h2")).to_have_text("PV-2024-001", timeout=20000)
    seite.wait_for_timeout(1500)
    assert any(u.endswith("/aenderungen") for u in anfragen), "Ereignisstrom geöffnet"
    vorher = len(anfragen)
    hinweis = seite.locator(".detail .live-hinweis")
    ende = time.time() + 15
    with conn.cursor() as cur:
        while time.time() < ende and "Paula Plugin" not in (hinweis.text_content() or ""):
            cur.execute("SELECT pg_notify('pacht_aenderung', %s);", (meldung,))
            seite.wait_for_timeout(700)
    expect(hinweis).to_have_text("↻ Soeben geändert von Paula Plugin (QGIS)")
    neu = anfragen[vorher:]
    assert any(u.endswith("/vertraege/PV-2024-001") for u in neu), "Detail neu geladen"
    assert any("/vertraege?" in u for u in neu), "Liste neu geladen"
    seite.wait_for_timeout(1500)
    assert any("/kacheln/pachtflaechen/" in u and "stand=" in u for u in anfragen[vorher:]), "Kacheln neu geladen"
    # Meldung zu einem anderen Vertrag: Detail bleibt, Liste lädt neu
    vorher = len(anfragen)
    with conn.cursor() as cur:
        cur.execute("SELECT pg_notify('pacht_aenderung', %s);", (json.dumps(
            {"objekte": [{"art": "VERTRAG", "schluessel": "999999", "bezeichnung": "PV-X"}], "akteur": "X"}),))
    seite.wait_for_timeout(1500)
    neu = anfragen[vorher:]
    assert any("/vertraege?" in u for u in neu) and not any(u.endswith("/vertraege/PV-2024-001") for u in neu), neu
    browser.close()
conn.close()
print("Live-Aktualisierung im Browser: ok")
