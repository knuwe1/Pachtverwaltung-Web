"""
ALKIS-Fortführungen als Arbeitsliste (Phase 4.4, #370) – auf der Logik der Datenbank, wie der Fortführungs-Dialog des
Plugins (ui/fortfuehrung_dialog.py):

- **erkennen:** pacht.v_alkis_fortfuehrung_konflikte – je Flurstücksbezug eines aktiven Loses, dessen ALKIS-Flurstück
  untergegangen bzw. fortgeführt ist, mit räumlich ermittelten Nachfolgern;
- **übernehmen:** pacht.fn_resolve_alkis_fortfuehrung je Pachtfläche – alte Bezüge historisieren, neue aus dem
  aktuellen ALKIS bilden, Eintrag im Revisionslog (pacht.fortfuehrung_historie) und damit im Vorgang;
- **zurückstellen** mit Vermerk und Wiedervorlage (pacht.fortfuehrung_zurueckgestellt, nur Web) und wieder öffnen;
- **Revisionslog** gesamt bzw. je Vertrag.

Recht: lesen zum Ansehen, `bearbeiten` zum Übernehmen und Zurückstellen (wie im Plugin die Sachbearbeitung).
"""
from __future__ import annotations

import json
from datetime import date
from typing import Any

from fastapi import HTTPException

from pachtkern.repository import PachtRepository

from . import schreiben

STANDARD_VERMERK = "Katasterfortführung übernommen"
MAX_SAMMEL = 200


def _fall_zeilen(db, pacht_flaeche_id: int | None = None) -> list[dict[str, Any]]:
    with db.get_cursor() as cur:
        cur.execute(f"""
            SELECT k.ref_id, k.pacht_flaeche_id, k.los_bezeichnung, k.vertrag_id, k.vertragsnummer, k.paechter_name,
                   trim(k.alt_gml_id) AS alt_gml_id, k.alt_kennzeichen, k.flurnummer, k.alt_flurstueck_nr,
                   k.alt_amtliche_flaeche_m2, k.alt_pacht_schnitt_m2, k.alkis_untergegangen_am::text AS untergegangen_am,
                   k.vorgeschlagene_nachfolger, k.neu_pacht_schnitt_summe_m2,
                   z.vermerk, z.wiedervorlage::text AS wiedervorlage, z.akteur AS zurueckgestellt_von,
                   z.angelegt_am::text AS zurueckgestellt_am
            FROM pacht.v_alkis_fortfuehrung_konflikte k
            LEFT JOIN pacht.fortfuehrung_zurueckgestellt z ON z.pacht_flaeche_id = k.pacht_flaeche_id
            {"WHERE k.pacht_flaeche_id = %s" if pacht_flaeche_id else ""}
            ORDER BY k.vertragsnummer, k.los_bezeichnung, k.alt_flurstueck_nr;""",
                    (pacht_flaeche_id,) if pacht_flaeche_id else None)
        return [dict(r) for r in cur.fetchall()]


def _faelle(zeilen: list[dict]) -> list[dict[str, Any]]:
    """Zeilen je Flurstücksbezug → ein Fall je Pachtfläche (übernommen wird je Pachtfläche)."""
    faelle: dict[int, dict] = {}
    for z in zeilen:
        f = faelle.setdefault(z["pacht_flaeche_id"], {
            "pacht_flaeche_id": z["pacht_flaeche_id"], "los": z["los_bezeichnung"], "vertragsnummer": z["vertragsnummer"],
            "paechter": z["paechter_name"], "flurstuecke": [], "alt_m2": 0.0, "neu_m2": float(z["neu_pacht_schnitt_summe_m2"] or 0),
            "status": "zurueckgestellt" if z["vermerk"] else "offen", "vermerk": z["vermerk"],
            "wiedervorlage": z["wiedervorlage"], "zurueckgestellt_von": z["zurueckgestellt_von"],
            "faellig": bool(z["wiedervorlage"] and z["wiedervorlage"] <= date.today().isoformat())})
        f["flurstuecke"].append({"alt": z["alt_flurstueck_nr"], "flur": z["flurnummer"], "kennzeichen": z["alt_kennzeichen"],
                                 "untergegangen_am": z["untergegangen_am"], "nachfolger": z["vorgeschlagene_nachfolger"],
                                 "alt_m2": float(z["alt_pacht_schnitt_m2"] or 0)})
        f["alt_m2"] += float(z["alt_pacht_schnitt_m2"] or 0)
    for f in faelle.values():
        f["alt_m2"], f["differenz_m2"] = round(f["alt_m2"], 2), round(f["neu_m2"] - f["alt_m2"], 2)
        f["ohne_nachfolger"] = any(x["nachfolger"].startswith("Kein") for x in f["flurstuecke"])
    return list(faelle.values())


def liste(db, status: str = "offen", vertrag: str | None = None) -> dict[str, Any]:
    if status not in ("offen", "zurueckgestellt", "alle"):
        raise HTTPException(400, "Status: offen, zurueckgestellt oder alle.")
    alle = _faelle(_fall_zeilen(db))
    if vertrag:
        alle = [f for f in alle if f["vertragsnummer"] == vertrag]
    gewaehlt = alle if status == "alle" else [f for f in alle if f["status"] == status]
    return {"faelle": gewaehlt, "offen": sum(f["status"] == "offen" for f in alle),
            "zurueckgestellt": sum(f["status"] == "zurueckgestellt" for f in alle),
            "wiedervorlage_faellig": sum(f["faellig"] for f in alle),
            "vertraege": len({f["vertragsnummer"] for f in alle if f["status"] == "offen"})}


def detail(db, pacht_flaeche_id: int) -> dict[str, Any]:
    """Ein Fall mit Geometrien für die Karte: Pachtfläche, alte Flurstücke (Stand beim Bezug), neue Flurstücke."""
    zeilen = _fall_zeilen(db, pacht_flaeche_id)
    if not zeilen:
        raise HTTPException(404, "Für diese Pachtfläche gibt es keine offene Fortführung (mehr).")
    fall = _faelle(zeilen)[0]
    with db.get_cursor() as cur:
        cur.execute("""
            SELECT ST_AsGeoJSON(pf.geom, 3, 0) AS los,
                   (SELECT json_agg(json_build_object('nr', r.zaehler::text || COALESCE('/' || r.nenner, ''),
                                                      'geometrie', ST_AsGeoJSON(r.flurstueck_geom_snapshot, 3, 0)::json))
                    FROM pacht.pacht_flurstueck_ref r
                    WHERE r.pacht_flaeche_id = pf.id AND r.status_zuordnung = 'AKTIV'
                      AND r.flurstueck_geom_snapshot IS NOT NULL AND r.id = ANY(%s)) AS alt,
                   (SELECT json_agg(json_build_object('nr', ax.zaehler::text || COALESCE('/' || ax.nenner, ''),
                                                      'geometrie', ST_AsGeoJSON(ax.wkb_geometry, 3, 0)::json,
                                                      'schnitt_m2', round(ST_Area(ST_Intersection(pf.geom, ax.wkb_geometry))::numeric, 1)))
                    FROM public.ax_flurstueck ax
                    WHERE ax.endet IS NULL AND ST_Intersects(pf.geom, ax.wkb_geometry)
                      AND ST_Area(ST_Intersection(pf.geom, ax.wkb_geometry)) >= 0.5) AS neu,
                   ARRAY[ST_XMin(e), ST_YMin(e), ST_XMax(e), ST_YMax(e)] AS ausdehnung
            FROM pacht.pacht_flaeche pf, LATERAL (SELECT ST_Expand(pf.geom, 20) AS e) x
            WHERE pf.id = %s;""", ([z["ref_id"] for z in zeilen], pacht_flaeche_id))
        r = cur.fetchone()
    fall.update(los_geometrie=json.loads(r["los"]), alt_geometrien=r["alt"] or [], neu_flurstuecke=r["neu"] or [],
                ausdehnung=[float(x) for x in r["ausdehnung"]])
    return fall


def _ids(ids) -> list[int]:
    try:
        werte = sorted({int(i) for i in ids or []})
    except (TypeError, ValueError) as exc:
        raise schreiben.Unzulaessig("Ungültige Auswahl.") from exc
    if not werte:
        raise schreiben.Unzulaessig("Bitte mindestens eine Fortführung wählen.")
    if len(werte) > MAX_SAMMEL:
        raise schreiben.Unzulaessig(f"Höchstens {MAX_SAMMEL} Fortführungen auf einmal.")
    return werte


def uebernehmen(db, ids, vermerk: str | None = None) -> dict[str, Any]:
    """Je Pachtfläche die Nachfolger übernehmen (fn_resolve_alkis_fortfuehrung) – wie „Übernehmen & historisieren“."""
    werte = _ids(ids)
    vermerk = (vermerk or "").strip() or (db.grund or "").strip() or STANDARD_VERMERK
    offen = {f["pacht_flaeche_id"] for f in _faelle(_fall_zeilen(db))}
    ergebnisse = []
    with db.sitzung(grund=vermerk), db.get_cursor() as cur:
        for pid in werte:
            if pid not in offen:
                ergebnisse.append({"pacht_flaeche_id": pid, "ok": False, "text": "keine offene Fortführung (mehr)"})
                continue
            cur.execute("SELECT * FROM pacht.fn_resolve_alkis_fortfuehrung(%s, %s, %s);",
                        (pid, db.benutzer.akteur, vermerk))
            r = dict(cur.fetchone())
            cur.execute("DELETE FROM pacht.fortfuehrung_zurueckgestellt WHERE pacht_flaeche_id = %s;", (pid,))
            ergebnisse.append({"pacht_flaeche_id": pid, "ok": True, "alt": r["alt_flurstuecke"], "neu": r["neu_flurstuecke"],
                               "differenz_m2": float(r["flaechen_diff_m2"] or 0),
                               "historisiert": r["historisierte_refs"], "neue_bezuege": r["neue_aktive_refs"]})
    return {"ergebnisse": ergebnisse, "ok": sum(e["ok"] for e in ergebnisse)}


def zurueckstellen(db, ids, vermerk: str, wiedervorlage: str | None = None) -> dict[str, Any]:
    werte = _ids(ids)
    if not (vermerk or "").strip():
        raise schreiben.Unzulaessig("Bitte einen Vermerk angeben, warum die Fortführung zurückgestellt wird.")
    try:
        datum = date.fromisoformat(wiedervorlage) if wiedervorlage else None
    except ValueError as exc:
        raise schreiben.Unzulaessig("Ungültiges Datum der Wiedervorlage.") from exc
    offen = {f["pacht_flaeche_id"] for f in _faelle(_fall_zeilen(db))}
    unbekannt = [i for i in werte if i not in offen]
    if unbekannt:
        raise schreiben.Unzulaessig("Für mindestens eine Auswahl gibt es keine offene Fortführung (mehr).")
    with db.get_cursor() as cur:
        for pid in werte:
            cur.execute("""INSERT INTO pacht.fortfuehrung_zurueckgestellt (pacht_flaeche_id, vermerk, wiedervorlage, akteur)
                           VALUES (%s, %s, %s, %s) ON CONFLICT (pacht_flaeche_id) DO UPDATE
                           SET vermerk = EXCLUDED.vermerk, wiedervorlage = EXCLUDED.wiedervorlage,
                               akteur = EXCLUDED.akteur, angelegt_am = now();""",
                        (pid, vermerk.strip()[:500], datum, db.benutzer.akteur))
    return {"zurueckgestellt": len(werte)}


def wieder_oeffnen(db, ids) -> dict[str, Any]:
    werte = _ids(ids)
    with db.get_cursor() as cur:
        cur.execute("DELETE FROM pacht.fortfuehrung_zurueckgestellt WHERE pacht_flaeche_id = ANY(%s);", (werte,))
        return {"geoeffnet": cur.rowcount}


def historie(db, vertrag: str | None = None, nur_fortfuehrung: bool = True) -> list[dict[str, Any]]:
    """Revisionslog (pacht.fortfuehrung_historie) gesamt bzw. je Vertrag – über den Fachdienst des Plugins."""
    vertrag_id = None
    if vertrag:
        with db.get_cursor() as cur:
            cur.execute("SELECT id FROM pacht.vertrag WHERE vertragsnummer = %s;", (vertrag,))
            r = cur.fetchone()
        if not r:
            raise HTTPException(404, f"Vertrag {vertrag} nicht gefunden.")
        vertrag_id = r["id"]
    eintraege = PachtRepository(db).list_fortfuehrung_historie(vertrag_id)
    if nur_fortfuehrung:
        eintraege = [e for e in eintraege if e["ereignis_typ"] == "KATASTER_FORTFUEHRUNG"]
    return [{k: (str(v) if k == "ausgefuehrt_am" and v is not None else float(v) if k == "differenz_flaeche_m2" and v is not None else v)
             for k, v in e.items() if k != "alt_geom"} for e in eintraege[:500]]
