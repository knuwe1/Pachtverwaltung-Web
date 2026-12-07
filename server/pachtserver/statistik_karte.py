"""
Kartenthemen der Statistik im Web (Phase 4.8, #374) – die Themen des Plugins (`core/statistik_karte.py`: nach
Nutzungsart, Pachtpreis, Restlaufzeit; Flurstücke der Kommune verpachtet oder nicht), statt als QGIS-Layer:

- **Legende** mit Farbe, Anzahl und Hektar je Klasse (feste Klassen in ihrer Reihenfolge, sonst nach Fläche) – wie
  `StatistikKarteService.legende`, aber ohne „SET TRANSACTION READ ONLY“ (läuft in der Transaktion der Anfrage).
- **Vektorkacheln** je Thema im Kachelgitter der Karte (Ebene `thema`, Attribute `id` und `klasse`); die Oberfläche
  färbt nach der Legende.
- **GeoPackage** mit einer Ebene je Thema über sqlite3 (ohne GDAL, wie die Sicherung) und der Darstellung als
  QGIS-Standardstil (Tabelle `layer_styles`), damit die Datei in QGIS eingefärbt öffnet.
- Einstellung **„Eigentümer der Kommune“** (für das Thema „Flurstücke der Kommune“) mit Vorschlägen aus ALKIS.

Rechte: ansehen `lesen`; GeoPackage `personendaten_exportieren` (Pächternamen); Eigentümer `stammdaten_pflegen`.
"""
from __future__ import annotations

import sqlite3
import tempfile
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from xml.sax.saxutils import quoteattr

from fastapi import HTTPException

from pachtkern import statistik_karte as sk
from pachtkern.geopackage_transfer import PachtGeoPackageTransfer, wkb_to_gpkg_binary

from . import schreiben
from .karte import MVT_EXTENT, kachel_ausdehnung

ZEITLIMIT_MS = 30_000


class WebKarte(sk.StatistikKarteService):
    def legende(self, t) -> list[dict[str, Any]]:
        t = sk.thema(t) if isinstance(t, str) else t
        with self.db.get_cursor() as cur:
            cur.execute(f"SET LOCAL statement_timeout = {ZEITLIMIT_MS};")
            cur.execute(f"SELECT klasse, COUNT(*) AS anzahl, COALESCE(SUM(ha), 0) AS ha FROM ({self.sql(t)}) q "
                        "GROUP BY klasse ORDER BY 3 DESC, 1;".replace("%", "%%"))
            zeilen = {r["klasse"]: r for r in cur.fetchall()}
        if t.klassen:
            return [{"klasse": k.wert, "farbe": k.farbe,
                     "anzahl": int(zeilen[k.wert]["anzahl"]) if k.wert in zeilen else 0,
                     "ha": float(zeilen[k.wert]["ha"]) if k.wert in zeilen else 0.0} for k in t.klassen]
        return [{"klasse": k or "(ohne)", "farbe": sk.PALETTE[i % len(sk.PALETTE)], "anzahl": int(r["anzahl"]),
                 "ha": float(r["ha"])} for i, (k, r) in enumerate(zeilen.items())]


def _thema(code: str) -> sk.Kartenthema:
    try:
        return sk.thema(code)
    except KeyError as exc:
        raise HTTPException(404, "Unbekanntes Kartenthema.") from exc


def _sql(svc: WebKarte, t: sk.Kartenthema) -> str:
    try:
        return svc.sql(t)
    except sk.EigentuemerFehlt as exc:
        raise schreiben.Unzulaessig(str(exc)) from exc


def themen(db) -> dict[str, Any]:
    svc = WebKarte(db)
    eigentuemer = svc.eigentuemer()
    return {"themen": [{"code": t.code, "titel": t.titel, "beschreibung": t.beschreibung,
                        "deckkraft": t.deckkraft, "bereit": not t.braucht_eigentuemer or bool(eigentuemer),
                        "braucht_eigentuemer": t.braucht_eigentuemer} for t in sk.THEMEN],
            "eigentuemer": eigentuemer}


def legende(db, code: str) -> dict[str, Any]:
    t = _thema(code)
    svc = WebKarte(db)
    _sql(svc, t)  # Eigentümer fehlt → 422
    klassen = svc.legende(t)
    return {"code": t.code, "titel": t.titel, "beschreibung": t.beschreibung, "deckkraft": t.deckkraft,
            "klassen": klassen, "anzahl": sum(k["anzahl"] for k in klassen),
            "ha": round(sum(k["ha"] for k in klassen), 4)}


def kachel(db, code: str, z: int, x: int, y: int) -> bytes:
    t = _thema(code)
    sql = _sql(WebKarte(db), t).replace("%", "%%")
    env = kachel_ausdehnung(z, x, y)
    with db.get_cursor() as cur:
        cur.execute(f"SET LOCAL statement_timeout = {ZEITLIMIT_MS};")
        cur.execute(f"""
            WITH env AS (SELECT ST_MakeEnvelope(%s, %s, %s, %s, 25832) AS g)
            SELECT COALESCE((SELECT ST_AsMVT(t, 'thema', {MVT_EXTENT}, 'geom') FROM (
                SELECT q.id, COALESCE(q.klasse, '(ohne)') AS klasse,
                       ST_AsMVTGeom(q.geom, env.g, {MVT_EXTENT}, 64, true) AS geom
                FROM ({sql}) q, env WHERE q.geom && env.g) t), ''::bytea) AS mvt;""", env)
        return bytes(cur.fetchone()["mvt"] or b"")


# --------------------------------------------------------------------------------------------------------------
# Eigentümer der Kommune
# --------------------------------------------------------------------------------------------------------------
def eigentuemer(db) -> dict[str, Any]:
    svc = WebKarte(db)
    return {"eigentuemer": svc.eigentuemer(),
            "vorschlaege": [{"name": n, "anzahl": a} for n, a in svc.eigentuemer_vorschlaege()]}


def eigentuemer_speichern(db, text: str) -> dict[str, Any]:
    text = (text or "").strip()
    if len(text) > 500:
        raise schreiben.Unzulaessig("Die Angabe ist zu lang (höchstens 500 Zeichen).")
    with db.get_cursor() as cur:
        cur.execute("INSERT INTO pacht.einstellung (schluessel, wert) VALUES (%s, %s) ON CONFLICT (schluessel) "
                    "DO UPDATE SET wert = EXCLUDED.wert, aktualisiert_am = NOW();", (sk.KEY_EIGENTUEMER, text))
    return eigentuemer(db)


# --------------------------------------------------------------------------------------------------------------
# GeoPackage
# --------------------------------------------------------------------------------------------------------------
def _sqlite_wert(w):
    if isinstance(w, Decimal):
        return float(w)
    if isinstance(w, (date, datetime)):
        return w.isoformat()
    return w


def _rgb(farbe: str) -> str:
    f = farbe.lstrip("#")
    return ",".join(str(int(f[i:i + 2], 16)) for i in (0, 2, 4)) + ",255"


def stil_qml(legende: list[dict], deckkraft: float) -> str:
    """Kategorisierte Darstellung nach „klasse“ als QGIS-Stil (QML) – wie `_renderer` im Plugin."""
    kategorien, symbole = [], []
    for i, k in enumerate(legende):
        wert = "" if k["klasse"] == "(ohne)" else k["klasse"]
        beschriftung = f"{k['klasse']} ({k['anzahl']})"
        kategorien.append(f'<category symbol="{i}" value={quoteattr(wert)} label={quoteattr(beschriftung)} '
                          'render="true"/>')
        symbole.append(
            f'<symbol type="fill" name="{i}" alpha="1" clip_to_extent="1" force_rhr="0">'
            '<layer class="SimpleFill" enabled="1" locked="0" pass="0"><Option type="Map">'
            f'<Option name="color" type="QString" value="{_rgb(k["farbe"])}"/>'
            '<Option name="outline_color" type="QString" value="85,85,85,255"/>'
            '<Option name="outline_width" type="QString" value="0.2"/>'
            '<Option name="outline_width_unit" type="QString" value="MM"/>'
            '<Option name="style" type="QString" value="solid"/>'
            '<Option name="outline_style" type="QString" value="solid"/>'
            "</Option></layer></symbol>")
    return ("<!DOCTYPE qgis PUBLIC 'http://mrcc.com/qgis.dtd' 'SYSTEM'>"
            '<qgis version="3.34" styleCategories="Symbology|Rendering">'
            '<renderer-v2 type="categorizedSymbol" attr="klasse" symbollevels="0" enableorderby="0" forceraster="0">'
            f"<categories>{''.join(kategorien)}</categories><symbols>{''.join(symbole)}</symbols></renderer-v2>"
            f"<layerOpacity>{deckkraft}</layerOpacity></qgis>")


def gpkg(db, codes: list[str]) -> tuple[bytes, str]:
    """Themen als Ebenen eines GeoPackage (EPSG:25832) mit Darstellung; Dateiname."""
    if not isinstance(codes, list) or not codes:
        raise schreiben.Unzulaessig("Bitte mindestens ein Kartenthema wählen.")
    themen_ = [_thema(str(c)) for c in dict.fromkeys(codes)]
    svc = WebKarte(db)
    with tempfile.TemporaryDirectory(prefix="pacht-themen-") as ordner:
        pfad = Path(ordner) / "themen.gpkg"
        con = sqlite3.connect(pfad)
        try:
            con.execute("PRAGMA application_id = 1196444487;")  # „GPKG“
            con.execute("PRAGMA user_version = 10300;")
            PachtGeoPackageTransfer._init_gpkg_system_tables(None, con)
            con.execute("""CREATE TABLE layer_styles (id INTEGER PRIMARY KEY AUTOINCREMENT, f_table_catalog TEXT,
                f_table_schema TEXT, f_table_name TEXT, f_geometry_column TEXT, styleName TEXT, styleQML TEXT,
                styleSLD TEXT, useAsDefault BOOLEAN, description TEXT, owner TEXT, ui TEXT, update_time DATETIME);""")
            for t in themen_:
                _ebene(con, db, svc, t)
            con.commit()
        finally:
            con.close()
        daten = pfad.read_bytes()
    return daten, f"Statistik_Kartenthemen_{date.today():%Y-%m-%d}.gpkg"


def _ebene(con: sqlite3.Connection, db, svc: WebKarte, t: sk.Kartenthema) -> None:
    sql = _sql(svc, t).replace("%", "%%")
    with db.get_cursor() as cur:
        cur.execute(f"SET LOCAL statement_timeout = {ZEITLIMIT_MS};")
        cur.execute(f"SELECT q.*, ST_AsBinary(q.geom) AS wkb, ST_XMin(q.geom) AS x0, ST_YMin(q.geom) AS y0, "
                    f"ST_XMax(q.geom) AS x1, ST_YMax(q.geom) AS y1 FROM ({sql}) q;")
        zeilen = cur.fetchall()
        spalten = [d[0] for d in cur.description if d[0] not in ("geom", "wkb", "x0", "y0", "x1", "y1", "id")]
    tabelle = t.code
    typen = {}
    for s in spalten:
        probe = next((z[s] for z in zeilen if z[s] is not None), None)
        typen[s] = "REAL" if isinstance(probe, (float, Decimal)) else "INTEGER" if isinstance(probe, int) \
            and not isinstance(probe, bool) else "TEXT"
    con.execute(f'CREATE TABLE "{tabelle}" (fid INTEGER PRIMARY KEY AUTOINCREMENT, geom MULTIPOLYGON, '
                + ", ".join(f'"{s}" {typen[s]}' for s in spalten) + ");")
    namen = ", ".join(f'"{s}"' for s in spalten)
    platz = ", ".join("?" for _ in range(len(spalten) + 2))
    for z in zeilen:
        geom = wkb_to_gpkg_binary(bytes(z["wkb"]), 25832, (z["x0"], z["y0"], z["x1"], z["y1"])) if z["wkb"] else None
        con.execute(f'INSERT INTO "{tabelle}" (fid, geom, {namen}) VALUES ({platz});',
                    [z["id"], geom] + [_sqlite_wert(z[s]) for s in spalten])
    x0 = min((z["x0"] for z in zeilen if z["x0"] is not None), default=None)
    y0 = min((z["y0"] for z in zeilen if z["y0"] is not None), default=None)
    x1 = max((z["x1"] for z in zeilen if z["x1"] is not None), default=None)
    y1 = max((z["y1"] for z in zeilen if z["y1"] is not None), default=None)
    con.execute("INSERT INTO gpkg_contents (table_name, data_type, identifier, description, min_x, min_y, max_x, "
                "max_y, srs_id) VALUES (?, 'features', ?, ?, ?, ?, ?, ?, 25832);",
                (tabelle, t.titel, t.beschreibung, x0, y0, x1, y1))
    con.execute("INSERT INTO gpkg_geometry_columns VALUES (?, 'geom', 'MULTIPOLYGON', 25832, 0, 0);", (tabelle,))
    con.execute("INSERT INTO layer_styles (f_table_catalog, f_table_schema, f_table_name, f_geometry_column, "
                "styleName, styleQML, styleSLD, useAsDefault, description, owner, ui, update_time) "
                "VALUES ('', '', ?, 'geom', ?, ?, '', 1, ?, '', NULL, ?);",
                (tabelle, t.code, stil_qml(svc.legende(t), t.deckkraft), t.titel, datetime.now().isoformat()))
