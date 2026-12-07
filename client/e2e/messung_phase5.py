"""
Messung Phase 5 (#401) im Browser, mit Demodaten auf dem Wegwerf-Mandanten „e2e-schreiben“ – kein Test der Kette,
sondern Kennzahlen für den Abnahmebericht (Netz zu basemap.de nötig):

- Paket mit Grundkarte (grau) für alle Demo-Verträge mit Pachtflächen: Packen, Laden aufs Gerät (Dauer),
  Speicher auf dem Gerät (navigator.storage.estimate) vorher und nachher.
- dazu ein Paket „Ortsteil“ (2 × 2 km mit Grundkarte), wie das Ortsteil-Paket der Pilotmessung.
- 5 Feststellungen mit je 10 Fotos (fotoähnliche Bilder 2400 × 1800, auf dem Gerät auf 2048 px verkleinert):
  Dauer des Verkleinerns, Speicher, Dauer der Übertragung (lokal, ohne Mobilfunk).

    make web-messung5
"""
import os
import random
import re
import struct
import sys
import time
import zlib

import psycopg2
from playwright.sync_api import expect, sync_playwright

BASIS = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8090"
M = "e2e-schreiben"
DB = dict(host="localhost", port=int(os.environ.get("PACHT_DEMO_DB_PORT", "55436")), dbname="pacht_wegwerf_e2e_schreiben",
          user="pacht_admin", password=os.environ.get("PACHT_DEMO_DB_PASSWORT", "pacht_geheim"))
TITEL = "Messung (Abnahme E2E)"
TITEL2 = "Messung Ortsteil (Abnahme E2E)"


def sql(text: str, *werte):
    conn = psycopg2.connect(**DB)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute(text, werte)
        erg = cur.fetchall() if cur.description else None
    conn.close()
    return erg


def foto(breite, hoehe, saat):
    """fotoähnlich: Verläufe und Flecken mit leichtem Rauschen (komprimiert ähnlich wie ein Foto, nicht wie Rauschen)"""
    r = random.Random(saat)
    flecken = [(r.randrange(breite), r.randrange(hoehe), r.randrange(80, 400), [r.randrange(256) for _ in range(3)])
               for _ in range(40)]
    zeilen = bytearray()
    rausch = bytes(r.randrange(24) for _ in range(4096))
    for y in range(hoehe):
        zeilen.append(0)
        basis = [int(60 + 120 * y / hoehe), int(90 + 80 * (1 - y / hoehe)), 60]
        zeile = bytearray()
        for x in range(0, breite):
            zeile += bytes(min(255, basis[i] + (x * (i + 1)) % 50 + rausch[(x * 3 + y * 7 + i) % 4096]) for i in range(3))
        for fx, fy, fr, farbe in flecken:
            if abs(y - fy) < fr:
                halb = int((fr * fr - (y - fy) ** 2) ** 0.5)
                for x in range(max(0, fx - halb), min(breite, fx + halb)):
                    zeile[3 * x:3 * x + 3] = bytes(min(255, c + rausch[(x + y) % 4096]) for c in farbe)
        zeilen += zeile

    def block(art, daten):
        return struct.pack(">I", len(daten)) + art + daten + struct.pack(">I", zlib.crc32(art + daten) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + block(b"IHDR", struct.pack(">IIBBBBB", breite, hoehe, 8, 2, 0, 0, 0))
            + block(b"IDAT", zlib.compress(bytes(zeilen), 1)) + block(b"IEND", b""))


def speicher(seite):
    """Byte der verschlüsselten Inhalte in der IndexedDB (navigator.storage.estimate ist in Chromium nachlaufend)"""
    return seite.evaluate("""() => new Promise((ok) => { const r = indexedDB.open('pacht-aussendienst');
        r.onsuccess = () => { const db = r.result; let summe = 0; let offen = db.objectStoreNames.length;
          if (!offen) ok(0);
          for (const name of db.objectStoreNames) {
            const c = db.transaction(name).objectStore(name).openCursor();
            c.onsuccess = () => { const z = c.result;
              if (z) { const d = z.value.daten; summe += d ? (d.byteLength ?? d.size ?? 0) : 0; z.continue(); }
              else if (--offen === 0) ok(summe); }; } };
        r.onerror = () => ok(0); })""")


def mb(byte):
    return f"{byte / 1024 / 1024:.1f} MB".replace(".", ",")


dateien = []
for i in range(10):
    dateien.append(f"/tmp/messung-{i}.png")
    if not os.path.exists(dateien[-1]):
        with open(dateien[-1], "wb") as f:
            f.write(foto(2400, 1800, i))
sql("INSERT INTO pacht.einstellung (schluessel, wert) VALUES ('aussendienst.sicherheit', 'mdm') "
    "ON CONFLICT (schluessel) DO UPDATE SET wert = 'mdm';")
try:
    with sync_playwright() as pw:
        b = pw.chromium.launch()
        k = b.new_context(viewport={"width": 1280, "height": 900}, locale="de-DE")
        seite = k.new_page()
        seite.goto(f"{BASIS}/{M}/aussendienst/auftraege")
        seite.wait_for_selector("#username", timeout=20000)
        seite.fill("#username", "f.feld")
        seite.fill("#password", "demo")
        seite.click("#kc-login")
        expect(seite.get_by_role("heading", name="Aufträge und Pakete")).to_be_visible(timeout=20000)
        # alle Demo-Verträge mit Pachtflächen
        nummern = ", ".join(n for (n,) in sql("SELECT DISTINCT v.vertragsnummer FROM pacht.vertrag v JOIN "
                                              "pacht.pacht_flaeche pf ON pf.vertrag_id = v.id WHERE pf.aktiv ORDER BY 1;"))
        seite.get_by_role("button", name="Neuer Auftrag …").click()
        seite.get_by_label("Titel *").fill(TITEL)
        seite.get_by_label("Vertragsnummern").fill(nummern)
        seite.get_by_label("Hintergrund ohne Netz").select_option(label="Grundkarte (grau)")
        seite.get_by_role("button", name="Auftrag anlegen").click()
        karte = seite.locator(".auftrag-karten > li").filter(has_text=TITEL)
        t = time.perf_counter()
        karte.get_by_role("button", name="Paket packen").click()
        expect(karte).to_contain_text("Paket bereit", timeout=300000)
        packen = time.perf_counter() - t
        [(groesse, inhalt)] = sql("""SELECT p.groesse, p.inhalt FROM pacht.aussendienst_paket p
                                     JOIN pacht.aussendienst_auftrag a ON a.id = p.auftrag_id WHERE a.titel = %s;""", TITEL)
        vorher = speicher(seite)
        karte.get_by_role("button", name="Auf dieses Gerät laden …").click()
        t = time.perf_counter()
        seite.get_by_role("button", name="Laden", exact=True).click()
        expect(seite.get_by_text(f"„{TITEL}“ ist auf diesem Gerät")).to_be_visible(timeout=300000)
        laden = time.perf_counter() - t
        mit_paket = speicher(seite)
        print(f"Paket: {inhalt['vertraege']} Verträge, {inhalt['km2']} km², {inhalt['kacheln']} Kacheln, "
              f"{inhalt['dokumente']} Dokumente, {mb(groesse)}; packen {packen:.0f} s, laden aufs Gerät {laden:.1f} s, "
              f"Speicher auf dem Gerät +{mb(mit_paket - vorher)}")

        # Ortsteil 2 × 2 km mit Grundkarte (so groß wie das Ortsteil-Paket der Pilotmessung); Auftrag wie der erste
        sql("""INSERT INTO pacht.aussendienst_auftrag (titel, zustaendig_kennung, zustaendig_name, art, auswahl,
                   hintergrund, angelegt_kennung, akteur)
               SELECT %s, zustaendig_kennung, zustaendig_name, 'gebiet', json_build_object('bbox', json_build_array(
                   ST_X(c) - 1000, ST_Y(c) - 1000, ST_X(c) + 1000, ST_Y(c) + 1000)), 'basemap_grau', angelegt_kennung, akteur
               FROM pacht.aussendienst_auftrag,
                    (SELECT ST_Centroid(ST_Extent(geom)) AS c FROM pacht.pacht_flaeche WHERE aktiv) m
               WHERE titel = %s;""", TITEL2, TITEL)
        seite.reload()
        karte2 = seite.locator(".auftrag-karten > li").filter(has_text=TITEL2)
        t = time.perf_counter()
        karte2.get_by_role("button", name="Paket packen").click(timeout=20000)
        expect(karte2).to_contain_text("Paket bereit", timeout=600000)
        packen = time.perf_counter() - t
        [(groesse, inhalt)] = sql("""SELECT p.groesse, p.inhalt FROM pacht.aussendienst_paket p
                                     JOIN pacht.aussendienst_auftrag a ON a.id = p.auftrag_id WHERE a.titel = %s;""", TITEL2)
        vorher = speicher(seite)
        karte2.get_by_role("button", name="Auf dieses Gerät laden …").click()
        t = time.perf_counter()
        seite.get_by_role("button", name="Laden", exact=True).click()
        expect(seite.get_by_text(f"„{TITEL2}“ ist auf diesem Gerät")).to_be_visible(timeout=600000)
        laden = time.perf_counter() - t
        print(f"Paket Ortsteil: {inhalt['km2']} km², {inhalt['kacheln']} Kacheln, {mb(groesse)}; packen {packen:.0f} s, "
              f"laden aufs Gerät {laden:.1f} s (lokal), Speicher auf dem Gerät +{mb(speicher(seite) - vorher)}")
        mit_paket = speicher(seite)

        seite.get_by_role("button", name=f"Paket {TITEL} öffnen").click()
        expect(seite.get_by_role("heading", name=TITEL)).to_be_visible(timeout=20000)
        k.set_offline(True)
        verkleinern = 0.0
        for n in range(5):
            seite.get_by_role("button", name="Feststellung …").click()
            form = seite.locator("form.erfassen")
            form.get_by_label("Was wurde festgestellt? *").fill(f"Messung {n + 1}")
            t = time.perf_counter()
            form.locator("input[type=file]").set_input_files(dateien)
            expect(form.get_by_role("img", name="Foto 10")).to_be_visible(timeout=120000)
            verkleinern += time.perf_counter() - t
            form.get_by_role("button", name="Auf dem Gerät speichern").click()
            expect(seite.get_by_text("Feststellung auf dem Gerät gespeichert.")).to_be_visible(timeout=30000)
        mit_fotos = speicher(seite)
        print(f"50 Fotos: verkleinern {verkleinern:.1f} s (je Foto {verkleinern / 50:.2f} s), Speicher "
              f"+{mb(mit_fotos - mit_paket)}")
        k.set_offline(False)
        t = time.perf_counter()
        expect(seite.get_by_text("5 Erfassung(en) übertragen")).to_be_visible(timeout=300000)  # automatisch
        uebertragen = time.perf_counter() - t
        [(n_fotos, byte)] = sql("""SELECT count(*), sum(f.groesse_bytes) FROM pacht.aussendienst_foto f
                                   JOIN pacht.aussendienst_auftrag a ON a.id = f.auftrag_id WHERE a.titel = %s;""", TITEL)
        byte = int(byte)
        print(f"Übertragen: {n_fotos} Fotos, {mb(byte)} (je Foto {byte / n_fotos / 1024:.0f} KB) in {uebertragen:.1f} s "
              f"(lokal); bei 5 Mbit/s Upload etwa {byte * 8 / 5e6:.0f} s")
        seite.get_by_role("button", name="Paket schließen").click()
        b.close()
finally:
    sql("DELETE FROM pacht.einstellung WHERE schluessel = 'aussendienst.sicherheit';")
    sql("DELETE FROM pacht.aussendienst_auftrag WHERE titel IN (%s, %s);", TITEL, TITEL2)
print("Messung Phase 5: fertig")
