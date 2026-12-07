"""
Räumliche Abfrage ohne QGIS (Phase 4.7, #373) – Gegenstück zu `core/raeumliche_abfrage.py` des Plugins (#168):
Pachtlose, die Gebiete schneiden, ganz darin liegen oder höchstens einen Abstand davon entfernt sind, z. B. alle
Pachtflächen in oder bis 500 m an Wasserschutzgebieten.

- **Gebiete** aus einer Datei (GeoJSON, GeoPackage, Shape als ZIP), aus einem WFS der Kartendienste oder gezeichnet;
  das Namensfeld ist wählbar. Ein Gebiet besteht aus Teilen mit Namen (pacht.gebiet_teil, EPSG:25832). Ohne
  Speichern gilt es nur für die Abfrage der Person (nach einem Tag entfernt); die Fachadministration kann es für alle
  speichern – dann steht es auch für Ansichten zur Verfügung (#372).
- **Auswertung** in PostGIS mit denselben Regeln wie im Plugin: je Pachtlos Fläche im Gebiet (Vereinigung der
  berührten Flächen-Teile), Anteil, kleinster Abstand und die betroffenen Teile; schneidet (optional Mindestanteil),
  vollständig (Toleranz wie im Plugin), Abstand in m; optional nur aktive Verträge. Linien und Punkte gehen, Fläche
  und Anteil nur bei Flächen.
- **Ergebnis** als Liste, für die Karte, als CSV (Semikolon, UTF-8 mit BOM) und XLSX (openpyxl statt GDAL), als
  Filter der Vertragsliste (Parameter `raum`) und für Aufgaben und Kartenkopie (über die Oberfläche).
- **WFS**: nur Dienste, die der Betrieb je Mandant in der Steuerdatenbank einträgt (mandant.einstellungen → "wfs":
  [{"id", "titel", "url", optional "typen": [...]}]); der Server ruft keine frei eingegebenen Adressen ab. Geladen
  wird der Ausschnitt um die Pachtflächen der Kommune, als GeoJSON oder GML (gelesen mit ST_GeomFromGML).

Rechte: abfragen `lesen`; exportieren `personendaten_exportieren` (Pächternamen); Gebiete für alle speichern und
löschen `stammdaten_pflegen`.
"""
from __future__ import annotations

import io
import json
import os
import re
import sqlite3
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from pachtkern import csv_sicher

from . import schreiben, zwischenablage

SCHNEIDET, VOLLSTAENDIG, ABSTAND = "schneidet", "vollstaendig", "abstand"
#: Auswahltexte nach „Pachtflächen, die …“
MODI = {SCHNEIDET: "das Gebiet schneiden", VOLLSTAENDIG: "ganz im Gebiet liegen",
        ABSTAND: "höchstens … m vom Gebiet entfernt liegen"}
#: Toleranz für „vollständig darin“ (m²), wie im Plugin
TOLERANZ_M2 = 0.5
MAX_MB = 50
MAX_TEILE = 5000
MAX_EBENEN = 50
GPKG_FRIST_S = 20  # Lesen eines hochgeladenen GeoPackage (Web #11)
MAX_ABSTAND_M = 50_000
ZEITLIMIT_MS = 30_000
#: Ausschnitt für WFS-Abrufe: Ausdehnung der Pachtflächen plus Rand (m)
WFS_RAND_M = 2000
WFS_ZEITLIMIT_S = 30
AGENT = "Pachtverwaltung-Abfrage/1.0"
ENDUNGEN = (".geojson", ".json", ".gpkg", ".zip")
#: Koordinatensysteme zur Auswahl, wenn die Datei keines nennt (alle anderen über EPSG-Code in der Datei)
KBS = {25832: "ETRS89 / UTM 32N (EPSG:25832)", 25833: "ETRS89 / UTM 33N (EPSG:25833)",
       4326: "WGS 84 geographisch (EPSG:4326)", 4258: "ETRS89 geographisch (EPSG:4258)",
       31466: "DHDN / Gauß-Krüger 2 (EPSG:31466)", 31467: "DHDN / Gauß-Krüger 3 (EPSG:31467)",
       31468: "DHDN / Gauß-Krüger 4 (EPSG:31468)"}

SPALTEN = [("Vertrag-Nr.", "vertragsnummer"), ("Pächter", "paechter_name"), ("Pachtlos", "los_bezeichnung"),
           ("Nutzungsart", "nutzungsart"), ("Status", "status"), ("Fläche (m²)", "flaeche_m2"),
           ("im Gebiet (m²)", "im_gebiet_m2"), ("Anteil (%)", "anteil"), ("Abstand (m)", "abstand_m"),
           ("Gebiet(e)", "gebiete")]
ZAHLEN = {"flaeche_m2", "im_gebiet_m2", "anteil", "abstand_m"}


# --------------------------------------------------------------------------------------------------------------
# Dateien lesen → Ebenen mit Objekten (Eigenschaften + Geometrie als shapely)
# --------------------------------------------------------------------------------------------------------------
class Ebene:
    def __init__(self, name: str, srid: int | None, objekte: list[tuple[dict, Any]]):
        self.name, self.srid, self.objekte = name, srid, objekte

    def felder(self) -> list[str]:
        namen: dict[str, None] = {}
        for props, _g in self.objekte[:200]:
            for k, v in props.items():
                if isinstance(v, (str, int, float)) and not isinstance(v, bool):
                    namen.setdefault(str(k))
        return list(namen)

    def info(self) -> dict[str, Any]:
        typen = sorted({g.geom_type.replace("Multi", "") for _p, g in self.objekte})
        felder = self.felder()
        return {"name": self.name, "anzahl": len(self.objekte), "felder": felder, "srid": self.srid,
                "typen": typen, "namensfeld": _namensfeld_vorschlag(felder)}


def _namensfeld_vorschlag(felder: list[str]) -> str:
    for muster in ("name", "bezeichnung", "bez", "titel", "gebiet"):
        for f in felder:
            if f.lower() == muster:
                return f
    for f in felder:
        if "name" in f.lower() or "bez" in f.lower():
            return f
    return ""


def _shape(geojson: Any):
    from shapely.geometry import shape

    if not isinstance(geojson, dict) or not geojson.get("type"):
        return None
    try:
        g = shape(geojson)
    except Exception:  # noqa: BLE001 – kaputte Geometrie: Objekt überspringen
        return None
    return None if g.is_empty else g


def _srid_aus_text(text: str) -> int | None:
    """EPSG-Code aus einer GeoJSON-„crs“-Angabe oder einer .prj (WKT) – nur eindeutige Fälle."""
    t = text or ""
    if "CRS84" in t.upper():
        return 4326
    # WKT: die letzte AUTHORITY gehört zum Koordinatensystem selbst (davor Ellipsoid, Datum …)
    m = re.findall(r'AUTHORITY\[\s*"EPSG"\s*,\s*"?(\d+)"?\s*\]', t, re.I)
    if m:
        return int(m[-1])
    m = re.search(r"EPSG\D{0,4}(\d{4,5})", t, re.I)
    if m:
        return int(m.group(1))
    u = t.upper().replace(" ", "_")
    if "UTM_ZONE_32N" in u or "UTM_32N" in u:
        return 32632 if "WGS_1984_UTM" in u or "WGS_84_/_UTM" in u else 25832
    if "UTM_ZONE_33N" in u or "UTM_33N" in u:
        return 32633 if "WGS_1984_UTM" in u else 25833
    for zone, code in (("ZONE_2", 31466), ("ZONE_3", 31467), ("ZONE_4", 31468)):
        if ("GAUSS" in u or "DHDN" in u or "GK" in u) and zone in u:
            return code
    if u.startswith("GEOGCS"):
        if "ETRS" in u:
            return 4258
        if "WGS_1984" in u or "WGS_84" in u or "WGS84" in u:
            return 4326
    return None


def _geojson_ebenen(name: str, daten: bytes) -> list[Ebene]:
    try:
        gj = json.loads(daten.decode("utf-8-sig"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise schreiben.Unzulaessig("Die Datei ist kein gültiges GeoJSON.") from exc
    if not isinstance(gj, dict):
        raise schreiben.Unzulaessig("Die Datei ist kein gültiges GeoJSON.")
    srid = _srid_aus_text(json.dumps(gj.get("crs"))) if gj.get("crs") else 4326  # Standard laut RFC 7946
    if gj.get("type") == "FeatureCollection":
        features = gj.get("features") or []
    elif gj.get("type") == "Feature":
        features = [gj]
    else:
        features = [{"type": "Feature", "properties": {}, "geometry": gj}]
    objekte = []
    for f in features:
        g = _shape((f or {}).get("geometry")) if isinstance(f, dict) else None
        if g is not None:
            objekte.append((dict(f.get("properties") or {}), g))
    return [Ebene(Path(name).stem or "Gebiet", srid, objekte)]


def _gpkg_geometrie(blob: bytes):
    """GeoPackage-Geometrie: Kopf („GP“, Version, Flags, srs_id, Hülle) und dahinter WKB."""
    from shapely import wkb

    if not blob or len(blob) < 8 or blob[:2] != b"GP":
        return None
    flags = blob[3]
    if flags & 0b10000:  # leere Geometrie
        return None
    huelle = {0: 0, 1: 32, 2: 48, 3: 48, 4: 64}.get((flags >> 1) & 0b111, 0)
    try:
        g = wkb.loads(bytes(blob[8 + huelle:]))
    except Exception:  # noqa: BLE001
        return None
    return None if g.is_empty else g


def _zeilen(cur, stapel: int = 500):
    """Zeilen eines Cursors stapelweise (nicht alles auf einmal in den Speicher)."""
    while zeilen := cur.fetchmany(stapel):
        yield from zeilen


def _gpkg_ebenen(daten: bytes) -> list[Ebene]:
    with tempfile.TemporaryDirectory(prefix="pacht-gpkg-") as ordner:
        pfad = Path(ordner) / "gebiete.gpkg"
        pfad.write_bytes(daten)
        try:
            con = sqlite3.connect(f"file:{pfad}?mode=ro", uri=True)
        except sqlite3.Error as exc:
            raise schreiben.Unzulaessig("Das GeoPackage lässt sich nicht öffnen.") from exc
        frist = time.monotonic() + GPKG_FRIST_S
        # Die Datei bestimmt selbst, was eine „Tabelle“ ist: Sichten oder Trigger könnten endlos rechnen (Web #11).
        # Daher keine Funktionen aus dem Schema, nur echte Tabellen und ein Zeitlimit für jede Abfrage.
        con.set_progress_handler(lambda: 1 if time.monotonic() > frist else 0, 10_000)
        try:
            cur = con.cursor()
            cur.execute("PRAGMA trusted_schema = OFF;")
            echte = {r[0] for r in cur.execute("SELECT name FROM sqlite_master WHERE type = 'table';")}
            cur.execute("SELECT g.table_name, g.column_name, s.organization, s.organization_coordsys_id, g.srs_id "
                        "FROM gpkg_geometry_columns g LEFT JOIN gpkg_spatial_ref_sys s ON s.srs_id = g.srs_id;")
            tabellen = [t for t in cur.fetchmany(MAX_EBENEN + 1) if t[0] in echte]
            if len(tabellen) > MAX_EBENEN:
                raise schreiben.Unzulaessig(f"Das GeoPackage hat mehr als {MAX_EBENEN} Ebenen.")
            ebenen = []
            for tabelle, spalte, org, code, srs_id in tabellen:
                srid = int(code) if (org or "").upper() == "EPSG" and code else (int(srs_id) if srs_id and srs_id > 0
                                                                                  else None)
                q = '"' + str(tabelle).replace('"', '""') + '"'
                cur.execute(f"SELECT * FROM {q};")  # noqa: S608 – Tabellenname aus gpkg_geometry_columns, maskiert
                namen = [d[0] for d in cur.description]
                objekte = []
                for zeile in _zeilen(cur):
                    werte = dict(zip(namen, zeile))
                    g = _gpkg_geometrie(werte.pop(spalte, None))
                    if g is None:
                        continue
                    props = {k: v for k, v in werte.items() if not isinstance(v, (bytes, bytearray, memoryview))}
                    objekte.append((props, g))
                    if len(objekte) > MAX_TEILE:
                        break
                ebenen.append(Ebene(str(tabelle), srid, objekte))
        except sqlite3.OperationalError as exc:
            if time.monotonic() > frist:
                raise schreiben.Unzulaessig("Das GeoPackage lässt sich nicht in angemessener Zeit lesen.") from exc
            raise schreiben.Unzulaessig("Die Datei ist kein GeoPackage mit Geometrien.") from exc
        except sqlite3.Error as exc:
            raise schreiben.Unzulaessig("Die Datei ist kein GeoPackage mit Geometrien.") from exc
        finally:
            con.close()
    return ebenen


def _shape_ebenen(daten: bytes) -> list[Ebene]:
    """Shape-Dateien im ZIP (je .shp eine Ebene; .dbf, .prj und .cpg daneben)."""
    import shapefile  # pyshp

    try:
        z = zipfile.ZipFile(io.BytesIO(daten))
    except zipfile.BadZipFile as exc:
        raise schreiben.Unzulaessig("Die Datei ist kein ZIP-Archiv.") from exc
    namen = {n.lower(): n for n in z.namelist() if not n.endswith("/") and "__MACOSX" not in n}
    if sum(z.getinfo(n).file_size for n in namen.values()) > 4 * MAX_MB * 1024 * 1024:
        raise schreiben.Unzulaessig("Das ZIP-Archiv ist entpackt zu groß.")

    def teil(stamm: str, endung: str) -> bytes | None:
        n = namen.get(stamm + endung)
        return z.read(n) if n else None

    ebenen = []
    for klein in sorted(namen):
        if not klein.endswith(".shp"):
            continue
        stamm = klein[:-4]
        dbf, shx = teil(stamm, ".dbf"), teil(stamm, ".shx")
        prj, cpg = teil(stamm, ".prj"), teil(stamm, ".cpg")
        kodierung = (cpg or b"").decode("ascii", "ignore").strip().lower() or "utf-8"
        kodierung = {"1252": "cp1252", "ansi 1252": "cp1252", "utf8": "utf-8"}.get(kodierung, kodierung)
        try:
            r = shapefile.Reader(shp=io.BytesIO(z.read(namen[klein])), dbf=io.BytesIO(dbf) if dbf else None,
                                 shx=io.BytesIO(shx) if shx else None, encoding=kodierung, encodingErrors="replace")
            felder = [f[0] for f in r.fields[1:]] if dbf else []
            objekte = []
            for i, sr in enumerate(r.iterShapeRecords() if dbf else ((s, None) for s in r.iterShapes())):
                form, satz = sr if isinstance(sr, tuple) else (sr.shape, sr.record)
                g = _shape(form.__geo_interface__) if form.shapeType != 0 else None
                if g is None:
                    continue
                objekte.append((dict(zip(felder, list(satz))) if satz is not None else {}, g))
                if i > MAX_TEILE:
                    break
        except Exception as exc:  # noqa: BLE001 – kaputte Shape-Datei
            raise schreiben.Unzulaessig(f"Die Shape-Datei „{Path(namen[klein]).name}“ lässt sich nicht lesen.") from exc
        srid = _srid_aus_text(prj.decode("latin-1")) if prj else None
        ebenen.append(Ebene(Path(namen[klein]).stem, srid, objekte))
    if not ebenen:
        raise schreiben.Unzulaessig("Im ZIP-Archiv ist keine Shape-Datei (.shp).")
    return ebenen


def ebenen_lesen(dateiname: str, daten: bytes) -> list[Ebene]:
    endung = Path(dateiname or "").suffix.lower()
    if endung in (".geojson", ".json"):
        ebenen = _geojson_ebenen(dateiname, daten)
    elif endung == ".gpkg":
        ebenen = _gpkg_ebenen(daten)
    elif endung == ".zip":
        ebenen = _shape_ebenen(daten)
    else:
        raise schreiben.Unzulaessig("Bitte eine Datei als GeoJSON, GeoPackage (.gpkg) oder Shape (als .zip) wählen.")
    ebenen = [e for e in ebenen if e.objekte]
    if not ebenen:
        raise schreiben.Unzulaessig("Die Datei enthält keine Geometrien.")
    return ebenen


# --------------------------------------------------------------------------------------------------------------
# Zwischenablage, Gebiete anlegen
# --------------------------------------------------------------------------------------------------------------
def _ablegen(db, name: str, daten: bytes) -> int:
    return zwischenablage.ablegen(db, name, daten, db.benutzer.kennung)


def _datei(db, datei_id: int) -> tuple[str, bytes]:
    r = zwischenablage.lesen(db, int(datei_id or 0), db.benutzer.kennung)
    if not r:
        raise HTTPException(404, "Die Datei gibt es nicht mehr – bitte erneut laden.")
    return r["dateiname"], bytes(r["inhalt"])


def _einlesen_antwort(datei_id: int, ebenen: list[Ebene]) -> dict[str, Any]:
    return {"datei_id": datei_id, "ebenen": [e.info() for e in ebenen],
            "kbs": [{"code": k, "titel": t} for k, t in KBS.items()]}


def hochladen(db, daten: bytes, dateiname: str) -> dict[str, Any]:
    """Datei in die Zwischenablage; Antwort: Ebenen mit Anzahl, Feldern, erkanntem Koordinatensystem."""
    name = Path(dateiname or "").name[:200]
    if Path(name).suffix.lower() not in ENDUNGEN:
        raise schreiben.Unzulaessig("Bitte eine Datei als GeoJSON, GeoPackage (.gpkg) oder Shape (als .zip) wählen.")
    if not daten:
        raise schreiben.Unzulaessig("Die Datei ist leer.")
    if len(daten) > MAX_MB * 1024 * 1024:
        raise schreiben.Unzulaessig(f"Die Datei ist größer als {MAX_MB} MB.")
    ebenen = ebenen_lesen(name, daten)
    return _einlesen_antwort(_ablegen(db, name, daten), ebenen)


def _aufraeumen(db) -> None:
    with db.get_cursor() as cur:
        cur.execute("DELETE FROM pacht.gebiet WHERE NOT gespeichert AND angelegt_am < now() - interval '1 day';")


def _anlegen(db, name: str, quelle: str, teile: list[tuple[str, Any]], srid: int) -> dict[str, Any]:
    """Gebiet mit Teilen (Name, shapely-Geometrie im Koordinatensystem `srid`) nach EPSG:25832, repariert."""
    if not teile:
        raise schreiben.Unzulaessig("Das Gebiet enthält keine Geometrien.")
    if len(teile) > MAX_TEILE:
        raise schreiben.Unzulaessig(f"Höchstens {MAX_TEILE:,} Objekte je Gebiet.".replace(",", "."))
    _aufraeumen(db)
    with db.get_cursor() as cur:
        cur.execute("SELECT 1 FROM spatial_ref_sys WHERE srid = %s;", (int(srid),))
        if not cur.fetchone():
            raise schreiben.Unzulaessig(f"Unbekanntes Koordinatensystem EPSG:{srid}.")
        cur.execute("INSERT INTO pacht.gebiet (name, quelle, angelegt_kennung, akteur) VALUES (%s, %s, %s, %s) "
                    "RETURNING id;", (name[:120] or "Gebiet", quelle[:200], db.benutzer.kennung, db.benutzer.akteur))
        gid = cur.fetchone()["id"]
        try:
            cur.execute("""
                INSERT INTO pacht.gebiet_teil (gebiet_id, nr, name, geom)
                SELECT %s, t.nr, t.name, g.geom
                FROM unnest(%s::text[], %s::text[]) WITH ORDINALITY AS t(name, wkb, nr)
                CROSS JOIN LATERAL (
                    SELECT ST_Force2D(ST_MakeValid(ST_Transform(ST_SetSRID(ST_GeomFromWKB(decode(t.wkb, 'hex')), %s),
                                                                25832))) AS geom) g
                WHERE NOT ST_IsEmpty(g.geom);""",
                        (gid, [n[:200] for n, _g in teile], [g.wkb_hex for _n, g in teile], int(srid)))
        except Exception as exc:  # noqa: BLE001
            raise schreiben.technischer_fehler("Die Geometrien lassen sich nicht übernehmen", exc) from exc
        cur.execute("SELECT ST_XMin(ST_Extent(geom)) AS x, ST_YMin(ST_Extent(geom)) AS y FROM pacht.gebiet_teil "
                    "WHERE gebiet_id = %s;", (gid,))
        r = cur.fetchone()
    if r["x"] is None:
        raise schreiben.Unzulaessig("Das Gebiet enthält keine gültigen Geometrien.")
    if not (100_000 < r["x"] < 1_000_000 and 5_000_000 < r["y"] < 6_200_000):
        raise schreiben.Unzulaessig("Das Gebiet liegt nicht in Deutschland – bitte das Koordinatensystem prüfen.")
    return gebiet(db, gid)


def _teile_aus_datei(db, datei_id: int, ebene: str | None, namensfeld: str, srid: int | None):
    """(Dateiname, Zahl der Ebenen, gewählte Ebene, Koordinatensystem, [(Name, Geometrie)]) der geladenen Datei."""
    dateiname, daten = _datei(db, datei_id)
    ebenen = ebenen_lesen(dateiname, daten)
    e = next((x for x in ebenen if x.name == ebene), ebenen[0]) if ebene else ebenen[0]
    srid = int(srid) if srid else e.srid
    if not srid:
        raise schreiben.Unzulaessig("Die Datei nennt kein Koordinatensystem – bitte eines wählen.")
    if namensfeld and namensfeld not in e.felder():
        raise schreiben.Unzulaessig(f"Unbekanntes Namensfeld „{namensfeld}“.")
    teile = []
    for i, (props, g) in enumerate(e.objekte, start=1):
        wert = props.get(namensfeld) if namensfeld else None
        teile.append((str(wert) if wert not in (None, "") else f"Objekt {i}", g))
    return dateiname, len(ebenen), e, srid, teile


def aus_datei(db, datei_id: int, ebene: str | None, namensfeld: str, srid: int | None, name: str = "") \
        -> dict[str, Any]:
    dateiname, anzahl, e, srid, teile = _teile_aus_datei(db, datei_id, ebene, namensfeld, srid)
    return _anlegen(db, name.strip() or e.name, f"Datei {dateiname}" + (f", Ebene {e.name}" if anzahl > 1 else ""),
                    teile, srid)


# --------------------------------------------------------------------------------------------------------------
# Anzeige in der Karte (#389): Teile als GeoJSON in EPSG:25832, für die Anzeige vereinfacht
# --------------------------------------------------------------------------------------------------------------
#: höchstens so viele Stützpunkte gehen unvereinfacht in die Karte; darüber wird für die Anzeige vereinfacht
ANZEIGE_MAX_PUNKTE = 50_000
ART = {0: "Punkt", 1: "Linie", 2: "Fläche"}

#: aus einer Quelle (nr, name, geom in EPSG:25832) die Anzeige: Teile mit Art und Fläche, vereinfachte Geometrie
_ANZEIGE_SQL = """
    WITH t AS ({quelle}),
         m AS (SELECT sum(ST_NPoints(geom)) AS punkte, ST_Extent(geom) AS e FROM t),
         tol AS (SELECT CASE WHEN m.punkte > %(max)s
                             THEN greatest(ST_XMax(m.e) - ST_XMin(m.e), ST_YMax(m.e) - ST_YMin(m.e)) / 4000.0
                             ELSE 0 END AS v, m.punkte, m.e FROM m)
    SELECT t.nr, t.name, ST_Dimension(t.geom) AS dim,
           CASE WHEN ST_Dimension(t.geom) = 2 THEN ST_Area(t.geom) END AS flaeche_m2,
           CASE WHEN ST_Dimension(t.geom) = 1 THEN ST_Length(t.geom) END AS laenge_m,
           ST_AsGeoJSON(CASE WHEN tol.v > 0 THEN ST_SimplifyPreserveTopology(t.geom, tol.v) ELSE t.geom END, 1)::json
               AS geometrie,
           tol.v > 0 AS vereinfacht, ST_XMin(tol.e) AS x0, ST_YMin(tol.e) AS y0, ST_XMax(tol.e) AS x1,
           ST_YMax(tol.e) AS y1
    FROM t, tol ORDER BY t.nr;"""


def _anzeige(cur, quelle: str, werte: dict) -> dict[str, Any]:
    cur.execute(_ANZEIGE_SQL.format(quelle=quelle), {**werte, "max": ANZEIGE_MAX_PUNKTE})
    zeilen = cur.fetchall()
    if not zeilen:
        return {"objekte": {"type": "FeatureCollection", "features": []}, "teile": [], "bbox": None,
                "vereinfacht": False, "in_deutschland": False}
    z0 = zeilen[0]
    bbox = [round(float(z0[k]), 1) for k in ("x0", "y0", "x1", "y1")]
    teile = [{"nr": z["nr"], "name": z["name"], "art": ART.get(z["dim"], "Fläche"),
              "flaeche_m2": round(float(z["flaeche_m2"]), 1) if z["flaeche_m2"] is not None else None,
              "laenge_m": round(float(z["laenge_m"]), 1) if z["laenge_m"] is not None else None} for z in zeilen]
    features = [{"type": "Feature", "geometry": z["geometrie"],
                 "properties": {"nr": z["nr"], "name": z["name"], "art": ART.get(z["dim"], "Fläche")}}
                for z in zeilen if z["geometrie"]]
    return {"objekte": {"type": "FeatureCollection", "features": features}, "teile": teile, "bbox": bbox,
            "vereinfacht": bool(z0["vereinfacht"]),
            "in_deutschland": 100_000 < bbox[0] < 1_000_000 and 5_000_000 < bbox[1] < 6_200_000}


def vorschau(db, datei_id: int, ebene: str | None, namensfeld: str, srid: int | None) -> dict[str, Any]:
    """Objekte der geladenen Ebene für die Karte – vor dem Übernehmen, nichts wird gespeichert."""
    _dateiname, _anzahl, e, srid, teile = _teile_aus_datei(db, datei_id, ebene, namensfeld, srid)
    if len(teile) > MAX_TEILE:
        raise schreiben.Unzulaessig(f"Höchstens {MAX_TEILE:,} Objekte je Gebiet.".replace(",", "."))
    with db.get_cursor() as cur:
        cur.execute("SELECT 1 FROM spatial_ref_sys WHERE srid = %s;", (int(srid),))
        if not cur.fetchone():
            raise schreiben.Unzulaessig(f"Unbekanntes Koordinatensystem EPSG:{srid}.")
        try:
            erg = _anzeige(cur, """
                SELECT u.nr, u.name, ST_Force2D(ST_MakeValid(ST_Transform(
                           ST_SetSRID(ST_GeomFromWKB(decode(u.wkb, 'hex')), %(srid)s), 25832))) AS geom
                FROM unnest(%(namen)s::text[], %(wkb)s::text[]) WITH ORDINALITY AS u(name, wkb, nr)""",
                           {"srid": int(srid), "namen": [n[:200] for n, _g in teile],
                            "wkb": [g.wkb_hex for _n, g in teile]})
        except Exception as exc:  # noqa: BLE001 – z. B. Umrechnung außerhalb des Gültigkeitsbereichs
            raise schreiben.Unzulaessig(f"Die Objekte lassen sich aus EPSG:{srid} nicht umrechnen – die Koordinaten "
                                        "passen nicht zu diesem Koordinatensystem. Bitte das Koordinatensystem "
                                        "prüfen.") from exc
    return {**erg, "ebene": e.name, "srid": srid, "anzahl": len(teile)}


def aus_zeichnung(db, geometrie: dict, name: str = "") -> dict[str, Any]:
    g = _shape(geometrie)
    if g is None or g.geom_type not in ("Polygon", "MultiPolygon"):
        raise schreiben.Unzulaessig("Bitte eine Fläche zeichnen.")
    return _anlegen(db, name.strip() or "Gezeichnetes Gebiet", "gezeichnet", [(name.strip() or "Zeichnung", g)], 25832)


# --------------------------------------------------------------------------------------------------------------
# WFS
# --------------------------------------------------------------------------------------------------------------
def wfs_dienste(mandant_einstellungen: dict | None) -> list[dict[str, Any]]:
    return [d for d in (mandant_einstellungen or {}).get("wfs") or []
            if isinstance(d, dict) and d.get("id") and str(d.get("url") or "").startswith(("http://", "https://"))]


def _dienst(mandant_einstellungen: dict | None, dienst_id: str) -> dict[str, Any]:
    d = next((x for x in wfs_dienste(mandant_einstellungen) if x["id"] == dienst_id), None)
    if not d:
        raise HTTPException(404, "Unbekannter Kartendienst.")
    return d


def _abrufen(url: str, params: dict[str, str]) -> bytes:
    trenner = "&" if "?" in url else "?"
    voll = url + trenner + urllib.parse.urlencode(params)
    try:
        with urllib.request.urlopen(urllib.request.Request(voll, headers={"User-Agent": AGENT}),  # noqa: S310
                                    timeout=float(os.environ.get("PACHT_WFS_ZEITLIMIT", WFS_ZEITLIMIT_S))) as antwort:
            daten = antwort.read(MAX_MB * 1024 * 1024 + 1)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise schreiben.Unzulaessig(f"Der Kartendienst antwortet nicht: {getattr(exc, 'reason', exc)}") from exc
    if len(daten) > MAX_MB * 1024 * 1024:
        raise schreiben.Unzulaessig(f"Der Kartendienst liefert mehr als {MAX_MB} MB – bitte einen kleineren Typ.")
    return daten


def _lokal(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def wfs_typen(mandant_einstellungen: dict | None, dienst_id: str) -> list[dict[str, str]]:
    d = _dienst(mandant_einstellungen, dienst_id)
    if d.get("typen"):
        return [{"name": str(t), "titel": str(t)} if not isinstance(t, dict) else
                {"name": str(t.get("name")), "titel": str(t.get("titel") or t.get("name"))} for t in d["typen"]]
    daten = _abrufen(d["url"], {"service": "WFS", "request": "GetCapabilities", "version": "2.0.0"})
    try:
        wurzel = ET.fromstring(daten)
    except ET.ParseError as exc:
        raise schreiben.Unzulaessig("Der Kartendienst liefert keine gültigen Capabilities.") from exc
    typen = []
    for ft in wurzel.iter():
        if _lokal(ft.tag) != "FeatureType":
            continue
        name = next((c.text for c in ft if _lokal(c.tag) == "Name"), None)
        titel = next((c.text for c in ft if _lokal(c.tag) == "Title"), None)
        if name:
            typen.append({"name": name.strip(), "titel": (titel or name).strip()})
    if not typen:
        raise schreiben.Unzulaessig("Der Kartendienst bietet keine Objektarten an.")
    return typen


GML_GEOMETRIEN = {"Polygon", "MultiPolygon", "MultiSurface", "Surface", "LineString", "MultiLineString",
                  "MultiCurve", "Curve", "Point", "MultiPoint"}


def _gml_objekte(daten: bytes) -> list[tuple[dict, str]]:
    """Objekte aus einer GML-Antwort: (Eigenschaften, Geometrie als GML-Text)."""
    try:
        wurzel = ET.fromstring(daten)
    except ET.ParseError as exc:
        raise schreiben.Unzulaessig("Der Kartendienst liefert weder GeoJSON noch GML.") from exc
    if _lokal(wurzel.tag) in ("ExceptionReport", "ServiceExceptionReport"):
        text = " ".join(t.strip() for t in wurzel.itertext() if t.strip())[:300]
        raise schreiben.Unzulaessig(f"Der Kartendienst meldet einen Fehler: {text}")
    objekte = []
    for mitglied in wurzel.iter():
        if _lokal(mitglied.tag) not in ("member", "featureMember", "featureMembers"):
            continue
        for objekt in list(mitglied):
            props, geometrie = {}, None
            for kind in objekt:
                unter = list(kind)
                if unter and geometrie is None:
                    g = next((x for x in kind.iter() if _lokal(x.tag) in GML_GEOMETRIEN), None)
                    if g is not None:
                        geometrie = ET.tostring(g, encoding="unicode")
                        continue
                if not unter and kind.text and kind.text.strip():
                    props[_lokal(kind.tag)] = kind.text.strip()
            if geometrie:
                objekte.append((props, geometrie))
    return objekte


def wfs_laden(db, mandant_einstellungen: dict | None, dienst_id: str, typ: str) -> dict[str, Any]:
    """Objekte einer Objektart im Ausschnitt um die Pachtflächen holen und als GeoJSON (EPSG:25832) ablegen."""
    d = _dienst(mandant_einstellungen, dienst_id)
    if not typ or len(typ) > 200:
        raise schreiben.Unzulaessig("Bitte eine Objektart wählen.")
    with db.get_cursor() as cur:
        cur.execute("SELECT ST_XMin(e) AS x0, ST_YMin(e) AS y0, ST_XMax(e) AS x1, ST_YMax(e) AS y1 FROM "
                    "(SELECT ST_Extent(geom) AS e FROM pacht.pacht_flaeche WHERE aktiv) s;")
        r = cur.fetchone()
    if r["x0"] is None:
        raise schreiben.Unzulaessig("Es gibt noch keine Pachtflächen – der Ausschnitt für den Abruf fehlt.")
    bbox = ",".join(str(round(v)) for v in (r["x0"] - WFS_RAND_M, r["y0"] - WFS_RAND_M, r["x1"] + WFS_RAND_M,
                                            r["y1"] + WFS_RAND_M)) + ",urn:ogc:def:crs:EPSG::25832"
    basis = {"service": "WFS", "version": "2.0.0", "request": "GetFeature", "typeNames": typ,
             "srsName": "urn:ogc:def:crs:EPSG::25832", "bbox": bbox, "count": str(MAX_TEILE)}
    daten = _abrufen(d["url"], {**basis, "outputFormat": "application/json"})
    features = None
    try:
        gj = json.loads(daten.decode("utf-8"))
        if isinstance(gj, dict) and gj.get("type") == "FeatureCollection":
            features = [f for f in gj.get("features") or [] if isinstance(f, dict) and f.get("geometry")]
    except (ValueError, UnicodeDecodeError):
        pass
    if features is None:
        if not daten.lstrip().startswith(b"<") or b"Exception" in daten[:2000]:
            daten = _abrufen(d["url"], basis)
        objekte = _gml_objekte(daten)
        features = []
        if objekte:
            with db.get_cursor() as cur:
                cur.execute("""SELECT ST_AsGeoJSON(CASE WHEN ST_SRID(g) = 0 THEN ST_SetSRID(g, 25832)
                                                        ELSE ST_Transform(g, 25832) END, 2)::json AS g
                               FROM (SELECT ST_GeomFromGML(x) AS g FROM unnest(%s::text[]) WITH ORDINALITY u(x, n)
                                     ORDER BY n) s;""", ([g for _p, g in objekte],))
                geometrien = [z["g"] for z in cur.fetchall()]
            features = [{"type": "Feature", "properties": p, "geometry": g}
                        for (p, _x), g in zip(objekte, geometrien) if g]
    if not features:
        raise schreiben.Unzulaessig("Der Kartendienst liefert für die Kommune keine Objekte dieser Art.")
    sammlung = {"type": "FeatureCollection", "crs": {"type": "name", "properties": {"name": "EPSG:25832"}},
                "features": features}
    titel = re.sub(r"[^\w\- ]+", "_", typ.split(":")[-1])[:80] or "WFS"
    name = f"{titel}.geojson"
    inhalt = json.dumps(sammlung).encode("utf-8")
    ebenen = ebenen_lesen(name, inhalt)
    ebenen[0].name = titel
    return {**_einlesen_antwort(_ablegen(db, name, inhalt), ebenen), "quelle": f"WFS {d.get('titel') or d['id']}"}


# --------------------------------------------------------------------------------------------------------------
# Gebiete: ansehen, speichern, löschen
# --------------------------------------------------------------------------------------------------------------
def _gebiet_zeile(db, gebiet_id: int) -> dict[str, Any]:
    with db.get_cursor() as cur:
        cur.execute("SELECT * FROM pacht.gebiet WHERE id = %s;", (int(gebiet_id),))
        r = cur.fetchone()
    if not r or not (r["gespeichert"] or r["angelegt_kennung"] == db.benutzer.kennung):
        raise HTTPException(404, "Das Gebiet gibt es nicht (mehr) – bitte neu laden.")
    return r


def gebiet(db, gebiet_id: int, mit_geometrie: bool = True) -> dict[str, Any]:
    r = _gebiet_zeile(db, gebiet_id)
    with db.get_cursor() as cur:
        cur.execute("""SELECT count(*) AS teile, sum(ST_Area(geom)) FILTER (WHERE ST_Dimension(geom) = 2) AS flaeche,
                              array_agg(DISTINCT replace(GeometryType(geom), 'MULTI', '')) AS typen,
                              CASE WHEN %s THEN ST_AsGeoJSON(ST_SimplifyPreserveTopology(ST_Collect(geom), 1), 1)::json
                              END AS geometrie,
                              ARRAY[ST_XMin(ST_Extent(geom)), ST_YMin(ST_Extent(geom)), ST_XMax(ST_Extent(geom)),
                                    ST_YMax(ST_Extent(geom))] AS bbox
                       FROM pacht.gebiet_teil WHERE gebiet_id = %s;""", (mit_geometrie, r["id"]))
        t = cur.fetchone()
        anzeige = _anzeige(cur, "SELECT nr, name, geom FROM pacht.gebiet_teil WHERE gebiet_id = %(g)s",
                           {"g": r["id"]}) if mit_geometrie else None
    typen = {"POLYGON": "Flächen", "LINESTRING": "Linien", "POINT": "Punkte"}
    return {"id": r["id"], "name": r["name"], "beschreibung": r["beschreibung"], "quelle": r["quelle"],
            "gespeichert": r["gespeichert"], "teile": t["teile"],
            "flaeche_ha": round(float(t["flaeche"]) / 10_000, 2) if t["flaeche"] else None,
            "typen": [typen.get(x, x) for x in sorted(t["typen"] or [])],
            "geometrie": t["geometrie"], "bbox": [round(float(v), 1) for v in t["bbox"]] if t["bbox"][0] else None,
            # #389: Teile mit Name, Art, Fläche bzw. Länge und als Objekte für die Kartenebene
            **({"liste": anzeige["teile"], "objekte": anzeige["objekte"], "vereinfacht": anzeige["vereinfacht"]}
               if anzeige else {})}


def gebiete(db) -> list[dict[str, Any]]:
    """Für alle gespeicherte Gebiete."""
    with db.get_cursor() as cur:
        cur.execute("""SELECT g.id, g.name, g.beschreibung, g.quelle, count(t.id) AS teile,
                              round((sum(ST_Area(t.geom)) FILTER (WHERE ST_Dimension(t.geom) = 2) / 10000)::numeric, 2)
                              AS flaeche_ha
                       FROM pacht.gebiet g LEFT JOIN pacht.gebiet_teil t ON t.gebiet_id = g.id
                       WHERE g.gespeichert GROUP BY g.id ORDER BY lower(g.name);""")
        return [dict(r, flaeche_ha=float(r["flaeche_ha"]) if r["flaeche_ha"] is not None else None)
                for r in cur.fetchall()]


def speichern(db, gebiet_id: int, name: str, beschreibung: str = "") -> dict[str, Any]:
    _gebiet_zeile(db, gebiet_id)
    name = (name or "").strip()
    if not name:
        raise schreiben.Unzulaessig("Bitte einen Namen angeben.")
    if len(name) > 120:
        raise schreiben.Unzulaessig("Der Name ist zu lang (höchstens 120 Zeichen).")
    with db.get_cursor() as cur:
        cur.execute("SELECT 1 FROM pacht.gebiet WHERE gespeichert AND lower(name) = lower(%s) AND id <> %s;",
                    (name, int(gebiet_id)))
        if cur.fetchone():
            raise schreiben.Unzulaessig(f"Es gibt schon ein Gebiet „{name}“.")
        cur.execute("UPDATE pacht.gebiet SET name = %s, beschreibung = %s, gespeichert = true, akteur = %s, "
                    "geaendert_am = now() WHERE id = %s;",
                    (name, (beschreibung or "").strip()[:500], db.benutzer.akteur, int(gebiet_id)))
    return gebiet(db, gebiet_id, mit_geometrie=False)


def loeschen(db, gebiet_id: int) -> dict[str, Any]:
    r = _gebiet_zeile(db, gebiet_id)
    with db.get_cursor() as cur:
        cur.execute("DELETE FROM pacht.gebiet WHERE id = %s;", (r["id"],))
    return {"geloescht": r["name"]}


def fuer_ansicht(db, gebiet_id: int, lage: str) -> dict[str, Any]:
    """Flächen des Gebiets als Gebiet einer Lage-Regel (#372): vereinigt, bei „liegt ganz in“ gepuffert."""
    from . import ansichten

    r = _gebiet_zeile(db, gebiet_id)
    with db.get_cursor() as cur:
        cur.execute("SELECT ST_AsGeoJSON(geom)::json AS g FROM pacht.gebiet_teil "
                    "WHERE gebiet_id = %s AND ST_Dimension(geom) = 2 ORDER BY nr;", (r["id"],))
        teile = [z["g"] for z in cur.fetchall()]
    if not teile:
        raise schreiben.Unzulaessig("Das Gebiet enthält keine Flächen – Ansichten brauchen Flächen.")
    sammlung = {"type": "FeatureCollection", "crs": {"type": "name", "properties": {"name": "EPSG:25832"}},
                "features": [{"type": "Feature", "properties": {}, "geometry": g} for g in teile]}
    return {**ansichten.gebiet(db, sammlung, lage), "name": r["name"]}


# --------------------------------------------------------------------------------------------------------------
# Auswertung
# --------------------------------------------------------------------------------------------------------------
def parameter(gebiet_id: Any, modus: Any, abstand_m: Any = 0, mindestanteil: Any = 0, nur_aktive: Any = False) \
        -> dict[str, Any]:
    try:
        p = {"gebiet": int(gebiet_id), "modus": str(modus or SCHNEIDET),
             "abstand_m": float(abstand_m or 0), "mindestanteil": float(mindestanteil or 0),
             "nur_aktive": str(nur_aktive).lower() in ("1", "true", "ja")}
    except (TypeError, ValueError) as exc:
        raise schreiben.Unzulaessig("Die Angaben zur Abfrage sind unvollständig.") from exc
    if p["modus"] not in MODI:
        raise schreiben.Unzulaessig(f"Unbekannte Bedingung „{p['modus']}“.")
    if not 0 <= p["abstand_m"] <= MAX_ABSTAND_M:
        raise schreiben.Unzulaessig(f"Der Abstand muss zwischen 0 und {MAX_ABSTAND_M:,} m liegen.".replace(",", "."))
    if not 0 <= p["mindestanteil"] <= 100:
        raise schreiben.Unzulaessig("Der Mindestanteil muss zwischen 0 und 100 % liegen.")
    return p


def als_text(p: dict[str, Any]) -> str:
    """Kurzform für Adressen: gebiet:modus:abstand:mindestanteil:nur_aktive (z. B. für die Vertragsliste)."""
    return f"{p['gebiet']}:{p['modus']}:{p['abstand_m']:g}:{p['mindestanteil']:g}:{int(p['nur_aktive'])}"


def aus_text(text: str) -> dict[str, Any]:
    teile = (text or "").split(":")
    if len(teile) != 5:
        raise schreiben.Unzulaessig("Ungültige räumliche Abfrage.")
    return parameter(*teile)


def _treffer(db, p: dict[str, Any], mit_geometrie: bool = False) -> list[dict[str, Any]]:
    _gebiet_zeile(db, p["gebiet"])
    puffer = p["abstand_m"] if p["modus"] == ABSTAND else 0.0
    with db.get_cursor() as cur:
        cur.execute(f"SET LOCAL statement_timeout = {ZEITLIMIT_MS};")
        cur.execute("""
            WITH lo AS (
                SELECT pf.id AS pacht_flaeche_id, pf.los_bezeichnung, pf.nutzungsart_code,
                       COALESCE(nk.bezeichnung, pf.nutzungsart_code) AS nutzungsart,
                       pf.flaeche_gis_m2 AS flaeche_m2, v.id AS vertrag_id, v.vertragsnummer, v.status,
                       pa.nachname_oder_firma || COALESCE(', ' || pa.vorname, '') AS paechter_name, pf.geom
                FROM pacht.pacht_flaeche pf
                JOIN pacht.vertrag v ON v.id = pf.vertrag_id
                JOIN pacht.partei pa ON pa.id = v.paechter_id
                LEFT JOIN pacht.nutzungsart_katalog nk ON nk.code = pf.nutzungsart_code
                WHERE pf.aktiv AND pf.geom IS NOT NULL AND NOT ST_IsEmpty(pf.geom)
                  AND (NOT %(nur)s OR v.status = 'AKTIV')
                  AND EXISTS (SELECT 1 FROM pacht.gebiet_teil t
                              WHERE t.gebiet_id = %(g)s AND ST_DWithin(pf.geom, t.geom, %(p)s)))
            SELECT lo.pacht_flaeche_id, lo.los_bezeichnung, lo.nutzungsart_code, lo.nutzungsart, lo.flaeche_m2,
                   lo.vertrag_id, lo.vertragsnummer, lo.status, lo.paechter_name, ST_Area(lo.geom) AS geom_flaeche,
                   CASE WHEN %(geo)s THEN ST_AsGeoJSON(lo.geom, 1)::json END AS geometrie, d.*
            FROM lo CROSS JOIN LATERAL (
                SELECT min(x.dist) AS kleinster,
                       array_agg(x.name ORDER BY x.nr) FILTER (WHERE x.beruehrt) AS beruehrt,
                       array_agg(x.name ORDER BY x.nr) FILTER (WHERE x.beruehrt AND x.flaeche) AS beruehrt_flaechen,
                       array_agg(x.name ORDER BY x.dist, x.nr) FILTER (WHERE x.dist <= %(p)s) AS im_abstand,
                       COALESCE(ST_Area(ST_Intersection(lo.geom,
                           ST_Union(x.geom) FILTER (WHERE x.beruehrt AND x.flaeche))), 0) AS im_gebiet
                FROM (SELECT t.nr, t.name, t.geom, ST_Distance(lo.geom, t.geom) AS dist,
                             ST_Intersects(lo.geom, t.geom) AS beruehrt, ST_Dimension(t.geom) = 2 AS flaeche
                      FROM pacht.gebiet_teil t
                      WHERE t.gebiet_id = %(g)s AND ST_DWithin(lo.geom, t.geom, %(p)s)) x
            ) d
            ORDER BY lo.vertragsnummer, lo.los_bezeichnung;""",
                    {"nur": p["nur_aktive"], "g": p["gebiet"], "p": puffer, "geo": mit_geometrie})
        zeilen = cur.fetchall()
    ergebnis = []
    mindest = p["mindestanteil"]
    for z in zeilen:
        flaeche = float(z["flaeche_m2"] or z["geom_flaeche"] or 0)
        im_gebiet = float(z["im_gebiet"] or 0)
        anteil = 100.0 * im_gebiet / flaeche if flaeche else 0.0
        beruehrt, flaechen = z["beruehrt"] or [], z["beruehrt_flaechen"] or []
        kleinster = float(z["kleinster"] or 0)
        if p["modus"] == SCHNEIDET:
            ok = bool(beruehrt) and (im_gebiet >= TOLERANZ_M2 or not flaechen) and anteil + 1e-9 >= mindest
            namen = beruehrt
        elif p["modus"] == VOLLSTAENDIG:
            ok = bool(flaechen) and flaeche - im_gebiet <= max(TOLERANZ_M2, 0.0001 * flaeche)
            namen = flaechen
        else:
            ok = kleinster <= puffer
            namen = z["im_abstand"] or []
        if not ok:
            continue
        ergebnis.append({
            "pacht_flaeche_id": z["pacht_flaeche_id"], "vertrag_id": z["vertrag_id"],
            "vertragsnummer": z["vertragsnummer"], "paechter_name": z["paechter_name"],
            "los_bezeichnung": z["los_bezeichnung"], "nutzungsart": z["nutzungsart"], "status": z["status"],
            "flaeche_m2": round(flaeche, 2), "im_gebiet_m2": round(im_gebiet, 2),
            "anteil": round(min(anteil, 100.0), 1), "abstand_m": round(kleinster, 1),
            "gebiete": list(dict.fromkeys(namen)),
            **({"geometrie": z["geometrie"]} if mit_geometrie else {})})
    return ergebnis


def auswerten(db, p: dict[str, Any], karte_max: int = 3000) -> dict[str, Any]:
    treffer = _treffer(db, p, mit_geometrie=True)
    je_gebiet: dict[str, dict[str, Any]] = {}
    for t in treffer:
        for n in t["gebiete"]:
            e = je_gebiet.setdefault(n, {"name": n, "lose": 0, "flaeche_m2": 0.0, "vertraege": set()})
            e["lose"] += 1
            e["flaeche_m2"] += t["im_gebiet_m2"] if p["modus"] != ABSTAND else t["flaeche_m2"]
            e["vertraege"].add(t["vertrag_id"])
    if len(treffer) > karte_max:
        for t in treffer[karte_max:]:
            t.pop("geometrie", None)
    return {
        "parameter": p, "kurz": als_text(p), "text": beschreibung(db, p),
        "treffer": treffer, "vertraege": sorted({t["vertrag_id"] for t in treffer}),
        "vertragsnummern": sorted({t["vertragsnummer"] for t in treffer}),
        "flaeche_ha": round(sum(t["flaeche_m2"] for t in treffer) / 10_000, 2),
        "im_gebiet_ha": round(sum(t["im_gebiet_m2"] for t in treffer) / 10_000, 2),
        "je_gebiet": [{"name": e["name"], "lose": e["lose"], "vertraege": len(e["vertraege"]),
                       "flaeche_ha": round(e["flaeche_m2"] / 10_000, 2)}
                      for e in sorted(je_gebiet.values(), key=lambda x: x["name"].lower())],
        "karte_vollstaendig": len(treffer) <= karte_max,
    }


def beschreibung(db, p: dict[str, Any]) -> str:
    """Lage als Wendung nach „Pachtlose …“, z. B. „ganz in „Wasserschutz““ oder „bis 500 m an „Wasserschutz““."""
    r = _gebiet_zeile(db, p["gebiet"])
    bedingung = {SCHNEIDET: "in", VOLLSTAENDIG: "ganz in", ABSTAND: f"bis {p['abstand_m']:g} m an"}[p["modus"]]
    text = f"{bedingung} „{r['name']}“"
    if p["modus"] == SCHNEIDET and p["mindestanteil"]:
        text += f" (mind. {p['mindestanteil']:g} % der Fläche)"
    return text + (", nur aktive Verträge" if p["nur_aktive"] else "")


def vertrag_ids(db, text: str | None) -> set[int] | None:
    """Verträge der räumlichen Abfrage (Parameter `raum` der Vertragsliste); None = ohne Abfrage."""
    if not text:
        return None
    return {t["vertrag_id"] for t in _treffer(db, aus_text(text))}


# --------------------------------------------------------------------------------------------------------------
# Export
# --------------------------------------------------------------------------------------------------------------
def zeilen(treffer: list[dict[str, Any]]) -> list[list[Any]]:
    return [[", ".join(t["gebiete"]) if k == "gebiete" else t.get(k) for _titel, k in SPALTEN] for t in treffer]


def export_csv(treffer: list[dict[str, Any]]) -> bytes:
    puffer = io.StringIO()
    w = csv_sicher.writer(puffer, delimiter=";")
    w.writerow([t for t, _k in SPALTEN])
    for z in zeilen(treffer):
        w.writerow([str(v).replace(".", ",") if isinstance(v, float) else ("" if v is None else v) for v in z])
    return puffer.getvalue().encode("utf-8-sig")


def export_xlsx(treffer: list[dict[str, Any]], titel: str = "") -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = "Pachtflächen"
    ws.append([t for t, _k in SPALTEN])
    for zelle in ws[1]:
        zelle.font = Font(bold=True)
    for z in zeilen(treffer):
        ws.append(["" if v is None else v for v in z])
    for i, (t, k) in enumerate(SPALTEN, start=1):
        buchstabe = get_column_letter(i)
        if k in ZAHLEN:
            for (zelle,) in ws.iter_rows(min_row=2, min_col=i, max_col=i):
                zelle.number_format = "#,##0.0" if k in ("anteil", "abstand_m") else "#,##0.00"
        breite = max([len(t)] + [len(str(c.value or "")) for (c,) in ws.iter_rows(min_row=2, min_col=i, max_col=i)])
        ws.column_dimensions[buchstabe].width = min(60, breite + 2)
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    if titel:
        wb.properties.title = titel[:200]
    puffer = io.BytesIO()
    wb.save(puffer)
    return puffer.getvalue()


def export(db, p: dict[str, Any], format_: str) -> tuple[bytes, str, str]:
    treffer = _treffer(db, p)
    name = re.sub(r"[^\w\-]+", "_", _gebiet_zeile(db, p["gebiet"])["name"]).strip("_")[:60] or "Gebiet"
    if format_ == "csv":
        return export_csv(treffer), f"Abfrage_{name}.csv", "text/csv; charset=utf-8"
    if format_ == "xlsx":
        return (export_xlsx(treffer, beschreibung(db, p)), f"Abfrage_{name}.xlsx",
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    raise schreiben.Unzulaessig("Bitte CSV oder XLSX wählen.")
