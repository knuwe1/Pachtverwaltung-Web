"""
Ansichten pflegen (Phase 4.6, #372) – die Kartenfilter-Vorlagen des Plugins (pacht.alkis_filter_preset,
ui/alkis_filter_dialog.py) mit denselben Regel-Bausteinen (core/kartenfilter.py, core/kartenfilter_regeln.py):

- **Regeln**: ALKIS-Merkmal des Flurstücks, Pachtdaten (Vertrag, Pachtlos, Pächter, verpachtet) und räumlich (Lage
  zu Gebieten); UND/ODER. Feld und Vergleich nur aus den Katalogen, Werte geprüft und maskiert.
- **Live-Zähler** beim Bearbeiten: wie viele Flurstücke und Pachtflächen die Regeln ergeben (Zeitlimit).
- **Gebiete** für räumliche Regeln aus einer Zeichnung oder einer GeoJSON-Datei – vereinigt, bei „liegt ganz in“
  gepuffert und notfalls vereinfacht mit PostGIS (wie gebiete_wkt im Plugin mit QgsGeometry).
- Vorlagen nur mit frei bearbeitetem SQL (`sql_subset` ohne Regeln) führt das Web nicht aus: „nur im Plugin“.
- Gespeichert wird wie im Plugin (`sql_subset` = übersetzte Regeln), sodass beide dieselben Vorlagen nutzen.
  `ist_aktiv` (die zuletzt im Plugin aktive Vorlage) bleibt unberührt; im Web wählt jede Person ihre Ansicht selbst
  (persönliche Einstellung „ansicht“) – sie gilt für Karte, Vertrags- und Pächterliste.

Pflegen: Recht `stammdaten_pflegen`; ansehen und wählen: `lesen`.
"""
from __future__ import annotations

import json
from typing import Any

from fastapi import HTTPException
from psycopg2.extras import Json

from pachtkern import aufgaben_abfrage as aa
from pachtkern import kartenfilter as kf
from pachtkern import kartenfilter_regeln as kr
from pachtkern.repository import PachtRepository

from . import einstellungen as persoenlich
from . import schreiben
from .karte import ansicht_sql

EINSTELLUNG = "ansicht"
MAX_REGELN = 30
MAX_WKT = 400_000
ZEITLIMIT_MS = 10_000
ALKIS_FELDER = {f[0]: f for f in kr.ALKIS_FILTER_FIELDS}
ALKIS_OPS = dict(kr.ALKIS_FILTER_OPERATORS)


def _regeln(wert) -> list[dict]:
    if isinstance(wert, str):
        wert = json.loads(wert or "null")
    return list(wert or [])


# --- Katalog --------------------------------------------------------------------------------------------------------

def katalog(db) -> dict[str, Any]:
    cache: dict[str, list] = {}

    def auswahl(quelle):
        if quelle not in cache:
            cache[quelle] = [{"code": c, "titel": t} for c, t in aa.auswahlwerte(db, quelle)]
        return cache[quelle]

    return {
        "alkis": [{"code": code, "titel": titel, "typ": typ} for code, titel, typ in kr.ALKIS_FILTER_FIELDS],
        "alkis_ops": [{"code": c, "titel": t} for c, t in kr.ALKIS_FILTER_OPERATORS],
        "pacht": [{"code": k, "titel": t, "typ": f.typ, "ops": [{"code": c, "titel": x} for c, x in aa.OPS[f.typ].items()],
                   "auswahl": auswahl(f.auswahl) if f.auswahl else None} for k, t, f in kf.pacht_felder()],
        "raum_ops": [{"code": c, "titel": t} for c, t in kf.RAUM_OPS.items()],
        "ohne_wert": sorted(aa.OHNE_WERT),
    }


def vorschlaege(db, feld: str) -> list[str]:
    if feld not in ALKIS_FELDER:
        raise HTTPException(404, "Unbekanntes Merkmal.")
    return PachtRepository(db).get_alkis_attribute_suggestions(feld, 40)


# --- Liste und Auswahl ----------------------------------------------------------------------------------------------

def regel_text(db, r: dict, cache: dict) -> str:
    """Kurztext einer Regel in Fachsprache, z. B. „Vertrag: Status ist einer von Aktiv, Gekündigt“."""
    if kf.ist_raum(r):
        return kf.regel_text(r)
    if kf.ist_pacht(r):
        f = kf.pacht_feld(r["field"])
        titel = next((t for k, t, _f in kf.pacht_felder() if k == r["field"]), f.titel)
        op = aa.OPS[f.typ].get(r.get("operator"), r.get("operator"))
        wert = r.get("value")
        if r.get("operator") in aa.OHNE_WERT:
            return f"{titel} {op}"
        if f.typ == aa.AUSWAHL and f.auswahl:
            if f.auswahl not in cache:
                cache[f.auswahl] = dict(aa.auswahlwerte(db, f.auswahl))
            werte = wert if isinstance(wert, list) else [wert]
            wert = ", ".join(cache[f.auswahl].get(str(w), str(w)) for w in werte)
        return f"{titel} {op.replace(' …', '')} {wert}".strip()
    return (f"{ALKIS_FELDER.get(r.get('field'), (None, r.get('field')))[1]} "
            f"{ALKIS_OPS.get(r.get('operator'), r.get('operator'))} „{r.get('value')}“")


def _aufbereiten(db, z: dict, cache: dict) -> dict[str, Any]:
    regeln = _regeln(z["rules_json"])
    texte = []
    for r in regeln:
        try:
            texte.append(regel_text(db, r, cache))
        except (ValueError, KeyError):
            texte.append("(unbekannte Regel)")
    fehler = None
    if regeln:
        try:
            pruefen(regeln, z["combine_mode"] or "AND")
        except schreiben.Unzulaessig as exc:  # z. B. aus einer eingespielten Sicherung (Web #12)
            fehler = str(exc)
    return {"id": z["id"], "name": z["name"], "beschreibung": z.get("beschreibung") or "",
            "kombination": z["combine_mode"] or "AND", "regeln": regeln, "regel_texte": texte,
            "anwendbar": bool(regeln) and fehler is None, "fehler": fehler, "nur_plugin": not regeln and bool((z.get("sql_subset") or "").strip()),
            "im_plugin_aktiv": bool(z["ist_aktiv"]),
            "aktualisiert_am": str(z["aktualisiert_am"]) if z.get("aktualisiert_am") else None}


def liste(db) -> dict[str, Any]:
    with db.get_cursor() as cur:
        cur.execute("SELECT id, name, beschreibung, combine_mode, rules_json, sql_subset, ist_aktiv, aktualisiert_am "
                    "FROM pacht.alkis_filter_preset ORDER BY name;")
        roh = [dict(z) for z in cur.fetchall()]
    cache: dict = {}
    zeilen = [_aufbereiten(db, z, cache) for z in roh]
    meine = persoenlich.lesen(db, EINSTELLUNG)
    if meine not in {z["id"] for z in zeilen if z["anwendbar"]}:
        meine = None
    return {"ansichten": zeilen, "meine": meine}


def waehlen(db, ansicht_id: int | None) -> dict[str, Any]:
    if ansicht_id is None:
        persoenlich.loeschen(db, EINSTELLUNG)
        return {"meine": None}
    ansicht_sql(db, ansicht_id)  # 404 bzw. 422 bei „nur im Plugin“
    persoenlich.speichern(db, EINSTELLUNG, int(ansicht_id))
    return {"meine": int(ansicht_id)}


# --- Prüfen und zählen ----------------------------------------------------------------------------------------------

def pruefen(regeln, kombination: str) -> tuple[list[dict], str]:
    """Regeln vollständig und gültig? Liefert die bereinigten Regeln; sonst eine Meldung mit der Nummer der Regel."""
    if kombination not in ("AND", "OR"):
        raise schreiben.Unzulaessig("Verknüpfung: UND oder ODER.")
    if not isinstance(regeln, list) or not regeln:
        raise schreiben.Unzulaessig("Bitte mindestens eine Regel angeben.")
    if len(regeln) > MAX_REGELN:
        raise schreiben.Unzulaessig(f"Höchstens {MAX_REGELN} Regeln.")
    sauber = []
    for i, r in enumerate(regeln, 1):
        if not isinstance(r, dict):
            raise schreiben.Unzulaessig(f"Regel {i}: ungültig.")
        feld, op = str(r.get("field") or ""), str(r.get("operator") or "")
        if kf.ist_raum(r):
            if op not in kf.RAUM_OPS:
                raise schreiben.Unzulaessig(f"Regel {i}: unbekannte Lage „{op}“.")
            wkt = str(r.get("wkt") or "")
            if not wkt:
                raise schreiben.Unzulaessig(f"Regel {i}: bitte ein Gebiet zeichnen oder eine Datei laden.")
            if len(wkt) > MAX_WKT or "'" in wkt or ";" in wkt:
                raise schreiben.Unzulaessig(f"Regel {i}: ungültiges Gebiet.")
            n = {"field": kf.RAUM, "operator": op, "wkt": wkt, "layer": str(r.get("layer") or "Gebiet")[:120],
                 "anzahl": int(r.get("anzahl") or 1)}
            if op == kf.ABSTAND:
                try:
                    abstand = float(str(r.get("value")).replace(",", "."))
                except (TypeError, ValueError) as exc:
                    raise schreiben.Unzulaessig(f"Regel {i}: bitte einen Abstand in Metern angeben.") from exc
                if not 0 <= abstand <= 10_000:
                    raise schreiben.Unzulaessig(f"Regel {i}: Abstand zwischen 0 und 10.000 m.")
                n["value"] = abstand
        elif kf.ist_pacht(r):
            try:
                f = kf.pacht_feld(feld)
            except ValueError as exc:
                raise schreiben.Unzulaessig(f"Regel {i}: {exc}") from exc
            if op not in aa.OPS[f.typ]:
                raise schreiben.Unzulaessig(f"Regel {i}: unbekannter Vergleich „{op}“.")
            n = {"field": feld, "operator": op, "value": r.get("value")}
            if not kf.regel_vollstaendig(n):
                raise schreiben.Unzulaessig(f"Regel {i} ({f.titel}): bitte einen Wert angeben.")
            try:
                kf.pacht_bedingung(n)
            except ValueError as exc:
                raise schreiben.Unzulaessig(f"Regel {i}: {exc}") from exc
        else:
            if feld not in ALKIS_FELDER:
                raise schreiben.Unzulaessig(f"Regel {i}: bitte ein Merkmal wählen.")
            if op not in ALKIS_OPS:
                raise schreiben.Unzulaessig(f"Regel {i}: unbekannter Vergleich „{op}“.")
            wert = str(r.get("value") or "").strip()
            if not wert:
                raise schreiben.Unzulaessig(f"Regel {i} ({ALKIS_FELDER[feld][1]}): bitte einen Wert angeben.")
            n = {"field": feld, "operator": op, "value": wert}
        sauber.append(n)
    return sauber, kombination


def _zaehlen(db, regeln: list[dict], kombination: str) -> dict[str, int]:
    flst, pf = kr.build_combined_sql(regeln, kombination), kr.build_pacht_combined_sql(regeln, kombination)
    with db.get_cursor() as cur:
        cur.execute(f"SET LOCAL statement_timeout = {ZEITLIMIT_MS};")
        cur.execute(f"SELECT count(*) AS n FROM public.v_alkis_flurstuecke_aktuell WHERE {flst or 'TRUE'};")
        n_flst = cur.fetchone()["n"]
        cur.execute(f"SELECT count(*) AS n FROM pacht.pacht_flaeche WHERE aktiv AND ({pf or 'TRUE'});")
        n_pf = cur.fetchone()["n"]
        cur.execute("SET LOCAL statement_timeout = 0;")
    return {"flurstuecke": n_flst, "pachtflaechen": n_pf}


def zaehlen(db, regeln, kombination: str) -> dict[str, Any]:
    sauber, kombination = pruefen(regeln, kombination)
    try:
        return _zaehlen(db, sauber, kombination)
    except Exception as exc:  # noqa: BLE001 – z. B. Zeitlimit, ungültige Geometrie
        raise schreiben.technischer_fehler("Die Regeln lassen sich nicht auswerten", exc) from exc


# --- Anlegen, ändern, löschen ---------------------------------------------------------------------------------------

def speichern(db, ansicht_id: int | None, name: str, beschreibung: str, kombination: str, regeln) -> dict[str, Any]:
    name = (name or "").strip()
    if not name:
        raise schreiben.Unzulaessig("Bitte einen Namen angeben.")
    if len(name) > 120:
        raise schreiben.Unzulaessig("Der Name darf höchstens 120 Zeichen lang sein.")
    sauber, kombination = pruefen(regeln, kombination)
    zahlen = zaehlen(db, sauber, kombination)
    sql = kr.build_combined_sql(sauber, kombination)
    with db.get_cursor() as cur:
        cur.execute("SELECT id FROM pacht.alkis_filter_preset WHERE lower(name) = lower(%s) AND id IS DISTINCT FROM %s;",
                    (name, ansicht_id))
        if cur.fetchone():
            raise schreiben.Unzulaessig(f"Eine Ansicht „{name}“ gibt es schon.")
        if ansicht_id is None:
            cur.execute("""INSERT INTO pacht.alkis_filter_preset (name, beschreibung, combine_mode, rules_json, sql_subset,
                                                                  ist_aktiv, aktualisiert_am)
                           VALUES (%s, %s, %s, %s, %s, FALSE, now()) RETURNING id;""",
                        (name, (beschreibung or "").strip(), kombination, Json(sauber), sql))
        else:
            cur.execute("""UPDATE pacht.alkis_filter_preset SET name = %s, beschreibung = %s, combine_mode = %s,
                                  rules_json = %s, sql_subset = %s, aktualisiert_am = now()
                           WHERE id = %s RETURNING id;""",
                        (name, (beschreibung or "").strip(), kombination, Json(sauber), sql, ansicht_id))
        r = cur.fetchone()
        if not r:
            raise HTTPException(404, "Ansicht nicht gefunden.")
    return {"id": r["id"], **zahlen}


def loeschen(db, ansicht_id: int) -> dict[str, Any]:
    with db.get_cursor() as cur:
        cur.execute("DELETE FROM pacht.alkis_filter_preset WHERE id = %s RETURNING name;", (ansicht_id,))
        r = cur.fetchone()
        if not r:
            raise HTTPException(404, "Ansicht nicht gefunden.")
        # persönliche Auswahl dieser Ansicht bei allen zurücknehmen
        cur.execute("DELETE FROM pacht.benutzer_einstellung WHERE schluessel = %s AND wert = to_jsonb(%s::int);",
                    (EINSTELLUNG, ansicht_id))
    return {"geloescht": r["name"]}


# --- Gebiete für räumliche Regeln -----------------------------------------------------------------------------------

def _geometrien(geojson: dict) -> tuple[list[str], int]:
    """GeoJSON (Geometrie, Feature oder FeatureCollection) → Liste von GeoJSON-Geometrien als Text; dazu die SRID
    (25832, sonst 4326 laut GeoJSON-Standard bzw. „crs“-Angabe)."""
    srid = 4326
    crs = json.dumps(geojson.get("crs") or {})
    if "25832" in crs:
        srid = 25832
    elif "crs" not in geojson and geojson.get("srid") == 25832:
        srid = 25832
    if geojson.get("type") == "FeatureCollection":
        teile = [f.get("geometry") for f in geojson.get("features") or []]
    elif geojson.get("type") == "Feature":
        teile = [geojson.get("geometry")]
    else:
        teile = [geojson]
    teile = [t for t in teile if isinstance(t, dict) and t.get("type") in ("Polygon", "MultiPolygon")]
    if not teile:
        raise schreiben.Unzulaessig("Die Datei enthält keine Flächen (Polygon oder MultiPolygon).")
    if len(teile) > 5000:
        raise schreiben.Unzulaessig("Höchstens 5.000 Flächen.")
    return [json.dumps(t) for t in teile], srid


def gebiet(db, geojson: dict, lage: str) -> dict[str, Any]:
    """Flächen vereinigen (EPSG:25832), bei „liegt ganz in“ um die Toleranz puffern, notfalls vereinfachen."""
    if lage not in kf.RAUM_OPS:
        raise schreiben.Unzulaessig(f"Unbekannte Lage „{lage}“.")
    if not isinstance(geojson, dict):
        raise schreiben.Unzulaessig("Ungültige Geometrie.")
    teile, srid = _geometrien(geojson)
    puffer = kf.TOLERANZ_M if lage == kf.VOLLSTAENDIG else 0
    with db.get_cursor() as cur:
        try:
            cur.execute("""
                WITH g AS (SELECT ST_Transform(ST_SetSRID(ST_GeomFromGeoJSON(x), %s), 25832) AS geom
                           FROM unnest(%s::text[]) x),
                     u AS (SELECT ST_Multi(ST_CollectionExtract(ST_MakeValid(ST_Union(geom)), 3)) AS geom FROM g)
                SELECT ST_AsText(CASE WHEN %s > 0 THEN ST_Buffer(geom, %s, 8) ELSE geom END, 2) AS wkt,
                       ST_Area(geom) AS flaeche, ST_XMin(geom) AS x
                FROM u;""", (srid, teile, puffer, puffer))
            r = cur.fetchone()
        except Exception as exc:  # noqa: BLE001
            raise schreiben.technischer_fehler("Die Flächen lassen sich nicht lesen", exc) from exc
        wkt = r["wkt"] or ""
        if not wkt or not r["flaeche"]:
            raise schreiben.Unzulaessig("Die Flächen sind leer.")
        if not (100_000 < (r["x"] or 0) < 1_000_000):
            raise schreiben.Unzulaessig("Die Flächen liegen nicht in Deutschland (EPSG:25832) – bitte das "
                                        "Koordinatensystem der Datei prüfen (EPSG:25832 oder WGS 84).")
        toleranz = 0.5
        while len(wkt) > MAX_WKT and toleranz <= 64:
            cur.execute("SELECT ST_AsText(ST_SimplifyPreserveTopology(ST_GeomFromText(%s, 25832), %s), 2) AS wkt;",
                        (wkt, toleranz))
            wkt = cur.fetchone()["wkt"]
            toleranz *= 2
        if len(wkt) > MAX_WKT:
            raise schreiben.Unzulaessig("Die Flächen sind zu detailliert – bitte vereinfachen.")
        cur.execute("SELECT ST_AsGeoJSON(ST_GeomFromText(%s, 25832), 2)::json AS g;", (wkt,))
        geometrie = cur.fetchone()["g"]
    return {"wkt": wkt, "anzahl": len(teile), "flaeche_ha": round(float(r["flaeche"]) / 10_000, 2),
            "geometrie": geometrie}


# --- Listen nach Ansicht ----------------------------------------------------------------------------------------

def vertrag_ids(db, ansicht_id: int | None) -> set[int] | None:
    """Verträge mit mindestens einer aktiven Pachtfläche in der Ansicht; None = keine Einschränkung."""
    if not ansicht_id:
        return None
    _, pf = ansicht_sql(db, ansicht_id)
    if not pf:
        return None
    with db.get_cursor() as cur:
        cur.execute(f"SET LOCAL statement_timeout = {ZEITLIMIT_MS};")
        cur.execute(f"SELECT DISTINCT vertrag_id FROM pacht.pacht_flaeche WHERE aktiv AND ({pf});")
        ids = {r["vertrag_id"] for r in cur.fetchall()}
        cur.execute("SET LOCAL statement_timeout = 0;")
    return ids


def paechter_ids(db, ansicht_id: int | None) -> set[int] | None:
    vids = vertrag_ids(db, ansicht_id)
    if vids is None:
        return None
    with db.get_cursor() as cur:
        cur.execute("SELECT DISTINCT paechter_id FROM pacht.vertrag WHERE id = ANY(%s);", (list(vids),))
        return {r["paechter_id"] for r in cur.fetchall()}
