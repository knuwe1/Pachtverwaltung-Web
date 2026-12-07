#!/usr/bin/env python3
"""
Abnahme Phase 4 (#375): technische Prüfung der Phase-4-Funktionen auf der Pilotkopie (`make web-pilot`).

Alles läuft in **einer Transaktion, die am Ende verworfen wird** – auf der Kopie bleibt nichts zurück, die Quelle
wird nicht berührt. Ausgegeben werden **nur Kennzahlen** (Anzahlen, Zeiten, gleich/ungleich), keine Namen,
Flurstücke oder Vertragsnummern.

- Statistik: alle Auswertungen und die Kennzahlen; Baukasten-Auswertung = Bausteine des Plugins; Bericht als PDF
- Kartenthemen: Legende = Abfrage des Plugins, Kacheln, GeoPackage
- Räumliche Abfrage: Gebiete um die Pachtflächen, Auswertung in PostGIS = Auswertung des Plugins (mit shapely
  nachgebildet, wie im Server-Test; der Plugin-Test prüft die Nachbildung gegen QgsGeometry)
- ALKIS-Fortführungen: Arbeitsliste
- Sicherung: GeoPackage des ganzen Bestands, danach geprüft (Inhalt wie der Bestand)

    make web-pilot-abnahme4
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

import psycopg2
from shapely import wkt as swkt
from shapely.geometry import box, mapping
from shapely.ops import unary_union

from pachtkern import statistik as st
from pachtkern import statistik_eigene as se
from pachtkern import statistik_karte as sk
from pachtkern.db import DbConfig
from pachtkern.geopackage_transfer import PachtGeoPackageTransfer
from pachtserver import fortfuehrungen, raeumliche_abfrage as ra, statistik, statistik_bericht, statistik_karte
from pachtserver.karte import AUFLOESUNGEN, KACHEL_PX, URSPRUNG
from pachtserver.transaktion import Benutzer, TransaktionsDB

DB = os.environ.get("PILOT_DB", "pacht_pilot")
cfg = DbConfig(host=os.environ.get("PACHT_STEUER_HOST", "db"), port=5432, database=DB,
               user=os.environ["PACHT_ADMIN_USER"], password=os.environ["PACHT_ADMIN_PASSWORT"])
ergebnis: list[tuple[str, bool, str]] = []


def melden(name: str, ok: bool, text: str) -> None:
    ergebnis.append((name, ok, text))
    print(f"  {'ok  ' if ok else 'FEHL'} {name:<40} {text}", flush=True)


def plugin_auswerten(lose, gebiete, modus, abstand_m=0.0, mindestanteil=0.0):
    """core/raeumliche_abfrage.auswerten des Plugins, QgsGeometry → shapely (wie server/tests)."""
    puffer = max(0.0, float(abstand_m or 0)) if modus == "abstand" else 0.0
    ergebnis_ = {}
    for lo in lose:
        g = swkt.loads(lo["wkt"])
        x0, y0, x1, y1 = g.bounds
        fenster = box(x0 - puffer - 0.01, y0 - puffer - 0.01, x1 + puffer + 0.01, y1 + puffer + 0.01)
        kandidaten = [gb for gb in gebiete if fenster.intersects(box(*gb[1].bounds))]
        if not kandidaten:
            continue
        flaeche = float(lo["flaeche_m2"] or g.area or 0)
        abstaende = [(gb, g.distance(gb[1])) for gb in kandidaten]
        beruehrt = [gb for gb, d in abstaende if d <= 0.0]
        polygone = [gb[1] for gb in beruehrt if gb[1].geom_type in ("Polygon", "MultiPolygon")]
        im = g.intersection(unary_union(polygone)).area if polygone else 0.0
        anteil = 100.0 * im / flaeche if flaeche else 0.0
        kleinster = min(d for _gb, d in abstaende)
        if modus == "schneidet":
            ok = bool(beruehrt) and (im >= 0.5 or not polygone) and anteil + 1e-9 >= float(mindestanteil or 0)
        elif modus == "vollstaendig":
            ok = bool(polygone) and flaeche - im <= max(0.5, 0.0001 * flaeche)
        else:
            ok = kleinster <= puffer
        if ok:
            ergebnis_[lo["pacht_flaeche_id"]] = (round(im, 2), round(min(anteil, 100.0), 1), round(kleinster, 1))
    return ergebnis_


def main() -> None:
    conn = psycopg2.connect(host=cfg.host, port=cfg.port, dbname=cfg.database, user=cfg.user, password=cfg.password)
    conn.autocommit = False
    db = TransaktionsDB(conn, cfg, Benutzer("abnahme", "Abnahme Phase 4",
                                            frozenset({"fachadministration", "mandantenadministration"})),
                        "Web (Abnahme, verworfen)")
    try:
        with db.get_cursor() as cur:
            cur.execute("SELECT (SELECT count(*) FROM pacht.vertrag) AS v, (SELECT count(*) FROM pacht.pacht_flaeche "
                        "WHERE aktiv) AS l, (SELECT count(*) FROM public.ax_flurstueck WHERE endet IS NULL) AS f;")
            r = cur.fetchone()
        print(f"Pilotkopie „{DB}“: {r['v']} Verträge, {r['l']} aktive Pachtflächen, {r['f']} Flurstücke\n")
        pruefen(db)
    finally:
        conn.rollback()  # nichts bleibt zurück
        conn.close()
    fehler = [n for n, ok, _t in ergebnis if not ok]
    print(f"\nErgebnis: {len(ergebnis) - len(fehler)} von {len(ergebnis)} Prüfungen bestanden"
          + (f" – nicht bestanden: {', '.join(fehler)}" if fehler else "") + " (Transaktion verworfen)")
    sys.exit(1 if fehler else 0)


def pruefen(db) -> None:
    # --- Statistik ---------------------------------------------------------------------------------------------
    svc = statistik.WebStatistik(db)
    t = time.perf_counter()
    erg, fehlgeschlagen = [], []
    for a in st.AUSWERTUNGEN:
        try:
            erg.append(statistik._rechnen(svc, a))
        except Exception as exc:  # noqa: BLE001
            fehlgeschlagen.append(f"{a.code}: {str(getattr(exc, 'detail', exc))[:80]}")
    melden("Statistik: alle Auswertungen", not fehlgeschlagen,
           f"{len(erg)} von {len(st.AUSWERTUNGEN)} in {time.perf_counter() - t:.1f} s"
           + (f"; {fehlgeschlagen[:2]}" if fehlgeschlagen else ""))
    kennzahlen = svc.kennzahlen()
    melden("Statistik: Kennzahlen", len(kennzahlen) == len(st.KENNZAHLEN), f"{len(kennzahlen)} Kennzahlen")
    definition = {"abfrage": {"objekt": "PACHTLOS", "verknuepfung": "UND", "bedingungen": []}, "gruppe": "nutzungsart",
                  "wert": "objekte"}
    web = statistik.vorschau(db, {"art": "BAUKASTEN", "titel": "Abnahme", "definition": definition})
    b = se.baukasten(definition)
    with db.get_cursor() as cur:
        cur.execute(b["sql"], b["werte"] or None)
        soll = sum(z["objekte"] for z in cur.fetchall())
    melden("Statistik: Baukasten = Plugin-Bausteine", web["summen"]["objekte"] == soll,
           f"{web['summen']['objekte']:.0f} Pachtlose in {len(web['zeilen'])} Gruppen")
    t = time.perf_counter()
    pdf = statistik_bericht.bericht_pdf(statistik_bericht.bericht_html(erg, kennzahlen, "Pilot", None))
    melden("Statistik: Bericht (PDF, alle)", pdf.startswith(b"%PDF"),
           f"{len(pdf) / 1024:.0f} KB in {time.perf_counter() - t:.1f} s")
    xlsx = statistik.export_xlsx(erg[0])
    melden("Statistik: Export XLSX", xlsx[:2] == b"PK", f"{len(xlsx) / 1024:.0f} KB")

    # --- Kartenthemen -------------------------------------------------------------------------------------------
    karte = statistik_karte.WebKarte(db)
    bereit = [x for x in sk.THEMEN if not x.braucht_eigentuemer or karte.eigentuemer()]
    for th in bereit:
        leg = statistik_karte.legende(db, th.code)
        with db.get_cursor() as cur:
            cur.execute(f"SELECT count(*) AS n FROM ({karte.sql(th)}) q;".replace("%", "%%"))
            soll = cur.fetchone()["n"]
        melden(f"Kartenthema {th.code}", leg["anzahl"] == soll, f"{leg['anzahl']} Flächen in {len(leg['klassen'])} Klassen")
    with db.get_cursor() as cur:
        cur.execute("SELECT ST_X(c) AS x, ST_Y(c) AS y FROM (SELECT ST_Centroid(ST_Collect(geom)) AS c "
                    "FROM pacht.pacht_flaeche WHERE aktiv) s;")
        mitte = cur.fetchone()
    breite = KACHEL_PX * AUFLOESUNGEN[11]
    z, x, y = 11, int((mitte["x"] - URSPRUNG[0]) // breite), int((URSPRUNG[1] - mitte["y"]) // breite)
    t = time.perf_counter()
    kachel = statistik_karte.kachel(db, "nutzungsart", z, x, y)
    melden("Kartenthema: Kachel (Stufe 11)", len(kachel) > 0, f"{len(kachel) / 1024:.0f} KB in "
           f"{(time.perf_counter() - t) * 1000:.0f} ms")
    daten, _name = statistik_karte.gpkg(db, [th.code for th in bereit])
    melden("Kartenthemen: GeoPackage", daten[:15] == b"SQLite format 3", f"{len(daten) / 1024:.0f} KB, {len(bereit)} Ebenen")

    # --- Räumliche Abfrage --------------------------------------------------------------------------------------
    with db.get_cursor() as cur:
        cur.execute("SELECT pf.id AS pacht_flaeche_id, pf.flaeche_gis_m2 AS flaeche_m2, ST_AsText(pf.geom) AS wkt, "
                    "v.status FROM pacht.pacht_flaeche pf JOIN pacht.vertrag v ON v.id = pf.vertrag_id "
                    "WHERE pf.aktiv AND pf.geom IS NOT NULL AND NOT ST_IsEmpty(pf.geom) ORDER BY pf.id;")
        lose = [dict(r, flaeche_m2=float(r["flaeche_m2"] or 0)) for r in cur.fetchall()]
    # Gebiete: ein Raster von Kreisen über die Pachtflächen (erfunden, nur Geometrie)
    alle = unary_union([swkt.loads(lo["wkt"]) for lo in lose])
    x0, y0, x1, y1 = alle.bounds
    schritt = max(x1 - x0, y1 - y0) / 6
    teile = [(f"Zone {i}-{j}", box(x0 + i * schritt, y0 + j * schritt, x0 + i * schritt + schritt * 0.45,
                                   y0 + j * schritt + schritt * 0.45).buffer(schritt * 0.1))
             for i in range(6) for j in range(6)]
    gebiet = ra._anlegen(db, "Abnahme", "Abnahme", teile, 25832)
    gleich, gesamt = 0, 0
    t = time.perf_counter()
    for modus, abstand, mindest in (("schneidet", 0, 0), ("schneidet", 0, 50), ("vollstaendig", 0, 0),
                                    ("abstand", 100, 0), ("abstand", 500, 0)):
        web = {x["pacht_flaeche_id"]: (x["im_gebiet_m2"], x["anteil"], x["abstand_m"])
               for x in ra._treffer(db, ra.parameter(gebiet["id"], modus, abstand, mindest))}
        soll = plugin_auswerten(lose, teile, modus, abstand, mindest)
        gesamt += 1
        if set(web) == set(soll) and all(abs(web[k][0] - soll[k][0]) <= 0.05 and abs(web[k][1] - soll[k][1]) <= 0.11
                                         and abs(web[k][2] - soll[k][2]) <= 0.11 for k in soll):
            gleich += 1
        else:
            print(f"       {modus}: Web {len(web)}, Plugin {len(soll)} Treffer, verschieden: "
                  f"{len(set(web) ^ set(soll))}")
    melden("Räumliche Abfrage = Plugin", gleich == gesamt, f"{gleich} von {gesamt} Bedingungen gleich, "
           f"{len(lose)} Lose, {len(teile)} Gebiete, {time.perf_counter() - t:.1f} s")
    melden("Räumliche Abfrage: Export XLSX", ra.export(db, ra.parameter(gebiet["id"], "abstand", 100), "xlsx")[0][:2]
           == b"PK", "ok")

    # --- ALKIS-Fortführungen ------------------------------------------------------------------------------------
    t = time.perf_counter()
    ff = fortfuehrungen.liste(db, "alle")
    melden("ALKIS-Fortführungen: Arbeitsliste", True, f"{ff['offen']} offen, {ff['zurueckgestellt']} zurückgestellt, "
           f"{time.perf_counter() - t:.1f} s")

    # --- Sicherung ----------------------------------------------------------------------------------------------
    with tempfile.TemporaryDirectory() as ordner:
        pfad = Path(ordner) / "pilot.gpkg"
        t = time.perf_counter()
        PachtGeoPackageTransfer(db).export_to_gpkg(pfad)
        dauer = time.perf_counter() - t
        info = PachtGeoPackageTransfer(db).inspect_gpkg(pfad)
        with db.get_cursor() as cur:
            cur.execute("SELECT (SELECT count(*) FROM pacht.vertrag) AS v, (SELECT count(*) FROM pacht.partei) AS p, "
                        "(SELECT count(*) FROM pacht.pacht_flaeche) AS l;")
            r = cur.fetchone()
        gleich = (info["count_vertraege"], info["count_parteien"], info["count_pacht_flaechen"]) == (r["v"], r["p"], r["l"])
        melden("Sicherung: GeoPackage des Bestands", gleich,
               f"{pfad.stat().st_size / 1024 / 1024:.1f} MB in {dauer:.1f} s, Inhalt {'wie' if gleich else 'NICHT wie'} "
               "der Bestand")


if __name__ == "__main__":
    main()
