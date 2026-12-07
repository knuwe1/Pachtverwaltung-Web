"""
Kartenbearbeitung (Phase 3.1, #333): Grundlage aller Geometriewerkzeuge.

- **Ausschnitt**: Flurstücke, Pachtflächen und Teilflächen der Gliederung im Kartenausschnitt vollständig (nicht aus
  Kacheln) – darauf wird im Browser gezeichnet und gefangen. Pachtflächen tragen ihre Version (`xmin`) für den
  Konfliktschutz beim Speichern.
- **Prüfung vor dem Speichern**: Fläche, Gültigkeit, betroffene Flurstücke (ganz oder anteilig), Fläche außerhalb von
  Flurstücken, Überlappung mit anderen Pachtflächen. Mit Pachtfläche oder Vertrag zusätzlich ein **Probelauf über die
  Trigger der Datenbank** in einem Savepoint, der danach verworfen wird: Fläche, Teilfläche, Flurstücksbezüge und
  Pachtzins kommen so genau aus derselben Rechnung wie beim Speichern im Plugin.
- **Teilen**: Abschneiden, Ausschneiden und Aufteilen mit `core/teilflaeche_teilen.py` (dieselben Regeln wie im Plugin).
"""
from __future__ import annotations

import json
from typing import Any

from fastapi import HTTPException

from pachtkern import teilflaeche_teilen as tt

from . import schreiben

#: größter Ausschnitt, der vollständig geladen wird (Kantenlänge in m; darüber: „weiter hineinzoomen“)
MAX_KANTE_M = 3000.0
#: höchstens so viele Objekte je Ebene im Ausschnitt
MAX_OBJEKTE = 4000
#: Anteil eines Flurstücks, ab dem es als ganz überdeckt gilt (wie der Trigger, 04_triggers_spatial.sql)
GANZ_ANTEIL = 0.98

GEOM_SQL = "ST_Multi(ST_CollectionExtract(ST_MakeValid(ST_SetSRID(ST_GeomFromGeoJSON(%s), 25832)), 3))"


def _m2(wert: float) -> str:
    """Fläche wie in der Oberfläche: 10.586,00 m²"""
    return f"{wert:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".") + " m²"


class Probelauf(Exception):
    """Bricht den Savepoint des Probelaufs ab (das Ergebnis wird vorher gemerkt)."""


def _fc(zeilen: list[dict], geom: str = "geojson") -> dict[str, Any]:
    return {"type": "FeatureCollection", "features": [
        {"type": "Feature", "id": r.get("id"), "geometry": json.loads(r[geom]),
         "properties": {k: (float(v) if hasattr(v, "is_finite") else v) for k, v in r.items() if k != geom}}
        for r in zeilen]}


def _bbox(bbox: str) -> tuple[float, float, float, float]:
    try:
        x1, y1, x2, y2 = (float(v) for v in bbox.split(","))
    except ValueError as exc:
        raise HTTPException(400, "Ausschnitt als „x1,y1,x2,y2“ in EPSG:25832 angeben.") from exc
    if x2 <= x1 or y2 <= y1:
        raise HTTPException(400, "Ungültiger Ausschnitt.")
    if x2 - x1 > MAX_KANTE_M or y2 - y1 > MAX_KANTE_M:
        raise schreiben.Unzulaessig("Der Ausschnitt ist zum Bearbeiten zu groß – bitte weiter hineinzoomen.")
    return x1, y1, x2, y2


def ausschnitt(db, bbox: str) -> dict[str, Any]:
    """Flurstücke, aktive Pachtflächen und aktive Teilflächen der Gliederung im Ausschnitt (GeoJSON, EPSG:25832)."""
    x1, y1, x2, y2 = _bbox(bbox)
    rahmen = "ST_MakeEnvelope(%(x1)s, %(y1)s, %(x2)s, %(y2)s, 25832)"
    w = {"x1": x1, "y1": y1, "x2": x2, "y2": y2, "n": MAX_OBJEKTE + 1}
    with db.get_cursor() as cur:
        cur.execute(f"""SELECT gml_id AS id, flurstuecksnummer_kurz AS nr, flurstueckskennzeichen AS kennzeichen,
                               gemarkung_name AS gemarkung, ST_AsGeoJSON(wkb_geometry, 3) AS geojson
                        FROM public.v_alkis_flurstuecke_aktuell
                        WHERE wkb_geometry && {rahmen} ORDER BY gml_id LIMIT %(n)s;""", w)
        flst = cur.fetchall()
        cur.execute(f"""SELECT pf.id, pf.vertrag_id, v.vertragsnummer, pf.los_bezeichnung AS los, pf.ist_teilflaeche,
                               pf.nutzungsart_code, pf.flaeche_gis_m2, pf.xmin::text AS version,
                               ST_AsGeoJSON(pf.geom, 3) AS geojson
                        FROM pacht.pacht_flaeche pf JOIN pacht.vertrag v ON v.id = pf.vertrag_id
                        WHERE pf.aktiv AND pf.geom && {rahmen} ORDER BY pf.id LIMIT %(n)s;""", w)
        pacht = cur.fetchall()
        cur.execute(f"""SELECT t.id, t.alkis_gml_id AS gml_id, t.bezeichnung, t.pacht_flaeche_id,
                               ST_AsGeoJSON(t.geom, 3) AS geojson
                        FROM pacht.teilflaeche t
                        WHERE t.aktiv AND t.geom && {rahmen} ORDER BY t.id LIMIT %(n)s;""", w)
        teile = cur.fetchall()
    if max(len(flst), len(pacht), len(teile)) > MAX_OBJEKTE:
        raise schreiben.Unzulaessig("Im Ausschnitt liegen zu viele Objekte – bitte weiter hineinzoomen.")
    return {"flurstuecke": _fc(flst), "pachtflaechen": _fc(pacht), "teilflaechen": _fc(teile)}


def jahrespacht(cur, vertrag_id: int) -> dict[str, Any]:
    """Fläche und Jahrespacht des Vertrags – derselbe Ausdruck wie `PachtRepository.list_vertraege` (#91)."""
    cur.execute("""SELECT v.vertragsnummer,
                          COALESCE(ROUND(SUM(pf.flaeche_gis_m2)::numeric, 2), 0) AS flaeche_m2,
                          CASE WHEN (SELECT wert FROM pacht.einstellung WHERE schluessel = 'pachtzins.berechnung')
                                    = 'PACHTLOSE'
                               THEN COALESCE(v.pachtzins_pauschal_eur, COALESCE(SUM(pf.pachtzins_berechnet_eur), 0))
                               ELSE v.pachtzins_pauschal_eur END AS jahrespacht_eur
                   FROM pacht.vertrag v
                   LEFT JOIN pacht.pacht_flaeche pf ON pf.vertrag_id = v.id AND pf.aktiv = TRUE
                   WHERE v.id = %s GROUP BY v.id;""", (vertrag_id,))
    r = cur.fetchone()
    return {k: (float(v) if hasattr(v, "is_finite") else v) for k, v in dict(r).items()} if r else {}


def ergebnis(cur, pid: int) -> dict[str, Any]:
    cur.execute("""SELECT flaeche_gis_m2, ist_teilflaeche, pachtzins_berechnet_eur,
                          (SELECT count(*) FROM pacht.pacht_flurstueck_ref r
                           WHERE r.pacht_flaeche_id = pf.id AND r.status_zuordnung = 'AKTIV') AS flurstuecksbezuege
                   FROM pacht.pacht_flaeche pf WHERE id = %s;""", (pid,))
    return {k: (float(v) if hasattr(v, "is_finite") else v) for k, v in dict(cur.fetchone()).items()}


def pruefen(db, geometrie: dict, pacht_flaeche_id: int | None = None, vertrag_id: int | None = None,
            probelauf: bool = True) -> dict[str, Any]:
    """Prüfung vor dem Speichern (siehe Modulbeschreibung). `pacht_flaeche_id`: geänderter Umriss einer Pachtfläche;
    `vertrag_id`: neue Pachtfläche an diesem Vertrag. Ohne beides (oder ohne `probelauf`) nur die räumliche Prüfung."""
    geojson = json.dumps(geometrie)
    if not isinstance(geometrie, dict) or geometrie.get("type") not in ("Polygon", "MultiPolygon"):
        raise schreiben.Unzulaessig("Bitte eine Fläche (Polygon) übergeben.")
    try:
        with db.get_cursor() as cur:
            cur.execute("SELECT ST_IsValid(ST_SetSRID(ST_GeomFromGeoJSON(%s), 25832)) AS v;", (geojson,))
            gueltig = bool(cur.fetchone()["v"])
    except Exception as exc:  # noqa: BLE001 – kaputtes GeoJSON
        raise schreiben.Unzulaessig("Die Geometrie ist nicht lesbar.") from exc
    with db.get_cursor() as cur:
        cur.execute(f"""
            WITH g AS (SELECT {GEOM_SQL} AS geom)
            SELECT ROUND(ST_Area(g.geom)::numeric, 2) AS flaeche_m2,
              (SELECT COALESCE(json_agg(json_build_object(
                         'gml_id', f.gml_id, 'nr', f.flurstuecksnummer_kurz, 'gemarkung', f.gemarkung_name,
                         'anteil_m2', ROUND(ST_Area(ST_Intersection(g.geom, f.wkb_geometry))::numeric, 2),
                         'ganz', ST_Area(ST_Intersection(g.geom, f.wkb_geometry)) >= %s * ST_Area(f.wkb_geometry))
                       ORDER BY f.gemarkung_name, f.flurstuecksnummer_kurz), '[]'::json)
               FROM public.v_alkis_flurstuecke_aktuell f
               WHERE ST_Intersects(g.geom, f.wkb_geometry)
                 AND ST_Area(ST_Intersection(g.geom, f.wkb_geometry)) >= %s) AS flurstuecke,
              (SELECT COALESCE(json_agg(json_build_object(
                         'id', p.id, 'vertragsnummer', v.vertragsnummer, 'los', p.los_bezeichnung,
                         'ueberlappung_m2', ROUND(ST_Area(ST_Intersection(g.geom, p.geom))::numeric, 2),
                         'ueberlagernd', pacht.fn_nutzungsart_ueberlagernd(p.nutzungsart_code))
                       ORDER BY v.vertragsnummer, p.los_bezeichnung), '[]'::json)
               FROM pacht.pacht_flaeche p JOIN pacht.vertrag v ON v.id = p.vertrag_id
               WHERE p.aktiv AND p.id IS DISTINCT FROM %s AND ST_Intersects(g.geom, p.geom)
                 AND ST_Area(ST_Intersection(g.geom, p.geom)) >= %s) AS ueberlappungen,
              (SELECT COALESCE(ROUND(ST_Area(ST_Difference(g.geom, ST_Union(f.wkb_geometry)))::numeric, 2),
                               ROUND(ST_Area(g.geom)::numeric, 2))
               FROM public.v_alkis_flurstuecke_aktuell f WHERE ST_Intersects(g.geom, f.wkb_geometry))
               AS ausserhalb_m2
            FROM g;""", (geojson, GANZ_ANTEIL, tt.MIN_TEIL_M2, pacht_flaeche_id, tt.MIN_TEIL_M2))
        r = dict(cur.fetchone())
    pruefung: dict[str, Any] = {
        "gueltig": gueltig, "flaeche_m2": float(r["flaeche_m2"] or 0),
        "flurstuecke": r["flurstuecke"], "ueberlappungen": r["ueberlappungen"],
        "ausserhalb_m2": float(r["ausserhalb_m2"] or 0)}
    hinweise = []
    if pruefung["flaeche_m2"] < tt.MIN_TEIL_M2:
        hinweise.append("Die Fläche ist leer oder kleiner als 0,5 m².")
    if not pruefung["gueltig"]:
        hinweise.append("Der Umriss schneidet sich selbst; er wird beim Speichern repariert.")
    if pruefung["ausserhalb_m2"] >= tt.MIN_TEIL_M2:
        hinweise.append(f"{_m2(pruefung['ausserhalb_m2'])} liegen außerhalb von Flurstücken.")
    if any(not u["ueberlagernd"] for u in pruefung["ueberlappungen"]):
        hinweise.append("Die Fläche überlappt andere Pachtflächen (Doppelverpachtung).")
    pruefung["hinweise"] = hinweise
    if probelauf and (pacht_flaeche_id or vertrag_id) and pruefung["flaeche_m2"] >= tt.MIN_TEIL_M2:
        pruefung["probelauf"] = _probelauf(db, geojson, pacht_flaeche_id, vertrag_id)
    return pruefung


def _probelauf(db, geojson: str, pacht_flaeche_id: int | None, vertrag_id: int | None) -> dict[str, Any]:
    """Speichern zur Probe in einem Savepoint – die Trigger rechnen wie beim echten Speichern; danach verworfen."""
    erg: dict[str, Any] = {}
    try:
        with db.get_cursor() as cur:
            # Begründungspflicht gilt erst beim echten Speichern
            cur.execute("SELECT set_config('pacht.aenderungsgrund', 'Prüfung vor dem Speichern', true);")
            if pacht_flaeche_id:
                cur.execute("SELECT vertrag_id FROM pacht.pacht_flaeche WHERE id = %s AND aktiv;", (pacht_flaeche_id,))
                zeile = cur.fetchone()
                if not zeile:
                    raise HTTPException(404, "Pachtfläche nicht gefunden oder beendet.")
                vid = zeile["vertrag_id"]
                erg["vorher"] = {**ergebnis(cur, pacht_flaeche_id), "vertrag": jahrespacht(cur, vid)}
                cur.execute(f"UPDATE pacht.pacht_flaeche SET geom = {GEOM_SQL} WHERE id = %s;",
                            (geojson, pacht_flaeche_id))
                pid = pacht_flaeche_id
            else:
                cur.execute("SELECT 1 FROM pacht.vertrag WHERE id = %s;", (vertrag_id,))
                if not cur.fetchone():
                    raise HTTPException(404, "Vertrag nicht gefunden.")
                vid = vertrag_id
                erg["vorher"] = {"vertrag": jahrespacht(cur, vid)}
                cur.execute(f"""INSERT INTO pacht.pacht_flaeche (vertrag_id, los_bezeichnung, geom)
                                VALUES (%s, 'Prüfung', {GEOM_SQL}) RETURNING id;""", (vid, geojson))
                pid = cur.fetchone()["id"]
            erg["nachher"] = {**ergebnis(cur, pid), "vertrag": jahrespacht(cur, vid)}
            raise Probelauf
    except Probelauf:
        pass
    return erg


def _ausgang(db, gml_ids: list[str], frei: bool) -> str:
    """Ausgangsfläche: die Flurstücke (vereinigt); mit `frei` ohne die vorhandenen Pachtflächen (nicht überlagernd)."""
    if not gml_ids:
        raise schreiben.Unzulaessig("Bitte mindestens ein Flurstück wählen.")
    with db.get_cursor() as cur:
        cur.execute("""
            WITH f AS (SELECT ST_Union(ST_MakeValid(wkb_geometry)) AS g FROM public.v_alkis_flurstuecke_aktuell
                       WHERE gml_id = ANY(%s))
            SELECT ST_AsText(CASE WHEN %s THEN COALESCE(ST_Difference(f.g,
                       (SELECT ST_Union(p.geom) FROM pacht.pacht_flaeche p
                        WHERE p.aktiv AND NOT pacht.fn_nutzungsart_ueberlagernd(p.nutzungsart_code)
                          AND ST_Intersects(p.geom, f.g))), f.g) ELSE f.g END) AS wkt
            FROM f;""", (gml_ids, frei))
        r = cur.fetchone()
    if not r or not r["wkt"]:
        raise HTTPException(404, "Flurstück nicht gefunden.")
    return r["wkt"]


def teilen(db, gml_ids: list[str], art: str, punkte: list | None = None, linien: list | None = None,
           frei: bool = False) -> dict[str, Any]:
    """Teile der Ausgangsfläche: `linie` (abschneiden), `ausschnitt` (Fläche ausschneiden) oder `linien`
    (aufteilen mit beliebig vielen Linien). Ergebnis als GeoJSON mit Nummer, Fläche und Anteil."""
    ausgang = _ausgang(db, gml_ids, frei)
    try:
        if art == "linie":
            teile = tt.teile_mit_linie(db, ausgang, punkte or [])
        elif art == "ausschnitt":
            teile = [tt.flaeche_ausschneiden(db, ausgang, punkte or [])]
        elif art == "linien":
            teile = tt.teile_aus_linien(db, ausgang, linien or [])
        else:
            raise schreiben.Unzulaessig("Unbekannte Art des Teilens.")
    except tt.TeilflaechenFehler as exc:
        raise schreiben.Unzulaessig(str(exc)) from exc
    beschrieben = tt.teile_beschreiben(db, teile, ausgang)
    with db.get_cursor() as cur:
        for t in beschrieben:
            cur.execute("SELECT ST_AsGeoJSON(ST_GeomFromText(%s, 25832), 3) AS g;", (t.pop("wkt"),))
            t["geojson"] = cur.fetchone()["g"]
    return _fc(beschrieben)
