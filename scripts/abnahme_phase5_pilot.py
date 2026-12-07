#!/usr/bin/env python3
"""
Abnahme Phase 5 (#401): Messungen zum Außendienst auf der Pilotkopie (`make web-pilot`).

Alles läuft in **einer Transaktion, die am Ende verworfen wird** – auf der Kopie bleibt nichts zurück, die Quelle
wird nicht berührt. Ausgegeben werden **nur Kennzahlen** (Anzahlen, Größen, Zeiten), keine Namen, Flurstücke oder
Vertragsnummern. Die Kacheln kommen echt von basemap.de (Netz nötig).

- Pakete in drei Größen mit Grundkarte (grau): ein Vertrag (mittlere Fläche), ein Ortsteil (2 × 2 km um die meisten
  Pachtflächen), das ganze Gebiet (alle Pachtflächen) – Umfang, Schätzung, Packen (Dauer, Größe, Kacheln).
  Beim ganzen Gebiet müssen die Obergrenzen der Kommune greifen.
- Herunterladen auf dem Server: alle Blöcke des Ortsteil-Pakets lesen.
- Abgleich auf dem Server: 5 Feststellungen mit zusammen 50 Fotos (je etwa 600 KB) annehmen, wiederholt (nichts doppelt).

    make web-pilot-abnahme5
"""
from __future__ import annotations

import os
import sys
import time
import uuid

import psycopg2

from pachtkern.db import DbConfig
from pachtserver import aussendienst as ad
from pachtserver.transaktion import Benutzer, TransaktionsDB

DB = os.environ.get("PILOT_DB", "pacht_pilot")
cfg = DbConfig(host=os.environ.get("PACHT_STEUER_HOST", "db"), port=5432, database=DB,
               user=os.environ["PACHT_ADMIN_USER"], password=os.environ["PACHT_ADMIN_PASSWORT"])
ergebnis: list[tuple[str, bool, str]] = []
FOTO = b"\xff\xd8\xff\xe0" + os.urandom(600 * 1024) + b"\xff\xd9"  # Größe wie ein Foto mit 2048 px (JPEG 0,82)


def melden(name: str, ok: bool, text: str) -> None:
    ergebnis.append((name, ok, text))
    print(f"  {'ok  ' if ok else 'FEHL'} {name:<40} {text}", flush=True)


def mb(byte: float) -> str:
    return f"{byte / 1024 / 1024:.1f} MB".replace(".", ",")


def main() -> None:
    conn = psycopg2.connect(host=cfg.host, port=cfg.port, dbname=cfg.database, user=cfg.user, password=cfg.password)
    conn.autocommit = False
    db = TransaktionsDB(conn, cfg, Benutzer("abnahme", "Abnahme Phase 5", frozenset({"aussendienst", "bearbeiten"})),
                        "Web (Abnahme, verworfen)")
    try:
        with db.get_cursor() as cur:
            cur.execute("SELECT (SELECT count(*) FROM pacht.vertrag WHERE status = 'AKTIV') AS v, (SELECT count(*) "
                        "FROM pacht.pacht_flaeche WHERE aktiv) AS l, (SELECT count(*) FROM public.ax_flurstueck "
                        "WHERE endet IS NULL) AS f;")
            r = cur.fetchone()
        print(f"Pilotkopie „{DB}“: {r['v']} aktive Verträge, {r['l']} aktive Pachtflächen, {r['f']} Flurstücke\n")
        pruefen(db)
    finally:
        conn.rollback()  # nichts bleibt zurück
        conn.close()
    fehler = [n for n, ok, _t in ergebnis if not ok]
    print(f"\nErgebnis: {len(ergebnis) - len(fehler)} von {len(ergebnis)} Prüfungen bestanden"
          + (f" – nicht bestanden: {', '.join(fehler)}" if fehler else "") + " (Transaktion verworfen)")
    sys.exit(1 if fehler else 0)


def packen(db, name: str, daten: dict) -> int | None:
    """Auftrag anlegen, Umfang schätzen, packen; Kennzahlen melden. Liefert die Paket-Nummer."""
    a = ad.auftrag_anlegen(db, {"titel": f"Abnahme {name}", "hintergrund": "basemap_grau", **daten})
    u = a["umfang"]
    if u["probleme"]:
        melden(f"Paket {name}: Umfang", False, f"{u['vertraege']} Verträge, {u['km2']} km² – {' '.join(u['probleme'])}")
        return None
    p = ad.paket_beauftragen(db, a["id"])
    t = time.perf_counter()
    erg = ad.packen(db, {"paket_id": p["paket_id"]}, lambda *_a: True)
    dauer = time.perf_counter() - t
    abweichung = erg["groesse"] / u["groesse_geschaetzt"] - 1 if u["groesse_geschaetzt"] else 0
    melden(f"Paket {name}", True,
           f"{u['vertraege']} Verträge, {u['flurstuecke']} Flurstücke, {u['km2']} km², {erg['kacheln']} Kacheln, "
           f"{erg['dokumente']} Dokumente → {mb(erg['groesse'])} in {dauer:.1f} s (Schätzung {mb(u['groesse_geschaetzt'])}, "
           f"{abweichung:+.0%})")
    return p["paket_id"]


def pruefen(db) -> None:
    e = ad.einstellungen(db)
    print(f"Grenzen der Kommune: {e['max_mb']} MB, {e['max_km2']:g} km², {e['max_vertraege']} Verträge, "
          f"{e['max_pakete_geraet']} Pakete je Gerät, {e['gueltig_tage']} Tage\n")
    with db.get_cursor() as cur:
        # ein Vertrag mittlerer Fläche
        cur.execute("""SELECT v.vertragsnummer FROM pacht.vertrag v JOIN pacht.pacht_flaeche pf ON pf.vertrag_id = v.id
                       WHERE v.status = 'AKTIV' AND pf.aktiv GROUP BY v.id
                       ORDER BY sum(ST_Area(pf.geom)) LIMIT 1 OFFSET (SELECT count(DISTINCT vertrag_id) / 2
                       FROM pacht.pacht_flaeche WHERE aktiv);""")
        nummer = cur.fetchone()["vertragsnummer"]
        # Ortsteil: 2 × 2 km um den Punkt mit den meisten Pachtflächen im Umkreis von 1 km
        cur.execute("""WITH m AS (SELECT ST_Centroid(geom) AS c FROM pacht.pacht_flaeche WHERE aktiv)
                       SELECT ST_X(a.c) AS x, ST_Y(a.c) AS y FROM m a
                       ORDER BY (SELECT count(*) FROM m b WHERE ST_DWithin(a.c, b.c, 1000)) DESC LIMIT 1;""")
        o = cur.fetchone()
        cur.execute("SELECT ST_XMin(e) AS x0, ST_YMin(e) AS y0, ST_XMax(e) AS x1, ST_YMax(e) AS y1 "
                    "FROM (SELECT ST_Extent(geom) AS e FROM pacht.pacht_flaeche WHERE aktiv) x;")
        g = cur.fetchone()

    packen(db, "ein Vertrag", {"art": "vertraege", "auswahl": {"nummern": [nummer]}})
    ortsteil = packen(db, "Ortsteil 2 × 2 km", {"art": "gebiet", "auswahl": {"bbox": [o["x"] - 1000, o["y"] - 1000,
                                                                                    o["x"] + 1000, o["y"] + 1000]}})
    # das ganze Gebiet: die Grenzen der Kommune müssen greifen
    a = ad.auftrag_anlegen(db, {"titel": "Abnahme ganzes Gebiet", "hintergrund": "basemap_grau", "art": "gebiet",
                                "auswahl": {"bbox": [g["x0"], g["y0"], g["x1"], g["y1"]]}})
    u = a["umfang"]
    try:
        ad.paket_beauftragen(db, a["id"])
        abgelehnt = False
    except ad.schreiben.Unzulaessig:
        abgelehnt = True
    zu_gross = u["km2"] > e["max_km2"] or u["vertraege"] > e["max_vertraege"] or \
        u["groesse_geschaetzt"] > e["max_mb"] * 1024 * 1024
    melden("Ganzes Gebiet: Grenzen greifen", abgelehnt == zu_gross,
           f"{u['vertraege']} Verträge, {u['km2']} km², {u['kacheln']} Kacheln, geschätzt {mb(u['groesse_geschaetzt'])}"
           f" → {'abgelehnt (' + str(len(u['probleme'])) + ' Grenze(n))' if abgelehnt else 'zulässig'}")

    if ortsteil:
        t = time.perf_counter()
        info = ad.paket_bereit(db, ortsteil)
        gelesen = sum(len(ad.block(db, ortsteil, nr)) for nr in range(info["bloecke"]))
        dauer = time.perf_counter() - t
        melden("Herunterladen (Server liest Blöcke)", gelesen == info["groesse"],
               f"{info['bloecke']} Blöcke, {mb(gelesen)} in {dauer:.2f} s")

        # Abgleich: 5 Feststellungen mit je 10 Fotos, dann alles noch einmal (Wiederholung nach Abbruch)
        with db.get_cursor() as cur:
            cur.execute("UPDATE pacht.aussendienst_paket SET status = 'auf_geraet' WHERE id = %s;", (ortsteil,))
        erfassungen = [{"id": str(uuid.uuid4()), "art": "feststellung", "kategorie": "Schaden", "text": "Abnahme",
                        "erstellt_am": "2026-11-30T10:00:00Z", "fotos": [{"id": str(uuid.uuid4())} for _ in range(10)]}
                       for _ in range(5)]
        dauern = []
        for _runde in range(2):
            t = time.perf_counter()
            for f in erfassungen:
                ad.erfassung_empfangen(db, ortsteil, f, "Abnahme")
                for foto in f["fotos"]:
                    ad.foto_empfangen(db, f["id"], foto["id"], FOTO, "2026-11-30T10:00:00Z", None)
            dauern.append(time.perf_counter() - t)
        with db.get_cursor() as cur:
            cur.execute("""SELECT (SELECT count(*) FROM pacht.aussendienst_erfassung WHERE paket_id = %(p)s) AS e,
                                  (SELECT count(*) FROM pacht.aussendienst_foto f JOIN pacht.aussendienst_erfassung e
                                     ON e.id = f.erfassung_id WHERE e.paket_id = %(p)s) AS f;""", {"p": ortsteil})
            n = cur.fetchone()
        melden("Abgleich: 5 Feststellungen, 50 Fotos", (n["e"], n["f"]) == (5, 50),
               f"{mb(50 * len(FOTO))} in {dauern[0]:.1f} s, Wiederholung {dauern[1]:.1f} s, danach {n['e']} "
               f"Erfassungen und {n['f']} Fotos (nichts doppelt)")


if __name__ == "__main__":
    main()
