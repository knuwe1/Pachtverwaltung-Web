"""
Gliederung prüfen und reparieren, Doppelverpachtung (Phase 3.6, #338) – über den Fachdienst des Plugins
(`core/gliederung.py`: `befunde`, `reparieren`, `doppelverpachtungen`; heute `gliederung_reparatur_dialog.py` und
der Aufgaben-Tab „Doppelt verpachtete Flurstücke“).

- **Prüflauf** als Hintergrundaufgabe „gliederung_pruefen“; das Ergebnis bleibt am Auftrag.
- **Arbeitsliste**: die Befunde des jüngsten Prüflaufs, je Flurstück neu nachgesehen – reparierte oder anderweitig
  in Ordnung gebrachte fallen heraus, geänderte Befunde erscheinen mit aktuellem Text.
- **Reparieren** der angehakten Flurstücke mit der empfohlenen Aktion; jedes Flurstück für sich (ein Fehler hält die
  übrigen nicht auf). Pachtlose und Verträge bleiben unverändert.
- **Doppelverpachtung**: Flurstücke, auf denen sich aktive Lose verschiedener aktiver Verträge überlappen (ohne
  überlagernde Nutzungsarten), mit der doppelt verpachteten Fläche für die Karte.
- **Hinweise** für das Detail eines Flurstücks bzw. eines Vertrags.
"""
from __future__ import annotations

import json
from typing import Any

from pachtkern import gliederung as gl

from . import auftraege, schreiben

ART = "gliederung_pruefen"
#: höchstens so viele Befunde bleiben am Auftrag, so viele Flurstücke werden je Reparatur angenommen
MAX_BEFUNDE = 500
MAX_REPARATUR = 200
#: höchstens so viele Flurstücke eines Vertrags werden für den Hinweis im Detail geprüft
MAX_FLURSTUECKE_VERTRAG = 60


def _zeile(b: dict) -> dict[str, Any]:
    """Befund für Ablage und API – ohne Datenbanktypen."""
    return {"gml": b["gml"], "gemarkung": b.get("gemarkung") or "", "flurnummer": b.get("flurnummer"),
            "flurstueck_nr": b.get("flurstueck_nr") or b["gml"], "anzahl": int(b.get("anzahl") or 0),
            "aktuell": bool(b.get("aktuell")), "befund": b["befund"], "text": b["text"], "aktion": b.get("aktion"),
            "aktion_text": gl.AKTION_TEXT.get(b.get("aktion"), "keine Reparatur")}


def befunde_flurstueck(db, gml_id: str) -> list[dict[str, Any]]:
    return [_zeile(b) for b in gl.GliederungService(db).befunde(gml_id)]


@auftraege.aufgabe(ART, "Gliederung der Flurstücke prüfen", "bearbeiten")
def pruefen(db, parameter: dict, fortschritt: auftraege.Fortschritt) -> dict:
    svc = gl.GliederungService(db)
    if fortschritt(0, 2, "Gliederungen werden geprüft …") is False:
        raise auftraege.Abgebrochen
    befunde = [_zeile(b) for b in svc.befunde()]
    if fortschritt(1, 2, "Doppelverpachtungen werden gesucht …") is False:
        raise auftraege.Abgebrochen
    doppelt = len(svc.doppelverpachtungen())
    fortschritt(2, 2, f"{len(befunde)} Befund(e), {doppelt} doppelt verpachtete(s) Flurstück(e)")
    return {"anzahl": len(befunde), "befunde": befunde[:MAX_BEFUNDE], "doppelt": doppelt}


def arbeitsliste(db) -> dict[str, Any]:
    """Befunde des jüngsten erfolgreichen Prüflaufs, je Flurstück aktuell nachgesehen."""
    with db.get_cursor() as cur:
        cur.execute("SELECT id, status FROM pacht_job.auftrag WHERE art = %s ORDER BY id DESC LIMIT 1;", (ART,))
        letzter = cur.fetchone()
        cur.execute("SELECT id, ergebnis, angelegt_akteur, beendet_am FROM pacht_job.auftrag "
                    "WHERE art = %s AND status = 'fertig' ORDER BY id DESC LIMIT 1;", (ART,))
        fertig = cur.fetchone()
    laeuft = bool(letzter and letzter["status"] in ("wartend", "laeuft"))
    if not fertig:
        return {"stand": None, "laeuft": laeuft, "auftrag_id": letzter["id"] if letzter else None, "befunde": []}
    ergebnis = fertig["ergebnis"] or {}
    befunde, erledigt, gesehen = [], 0, set()
    for b in ergebnis.get("befunde", []):
        if b["gml"] in gesehen:
            continue
        gesehen.add(b["gml"])
        jetzt = befunde_flurstueck(db, b["gml"])
        if jetzt:
            befunde.extend(jetzt)
        else:
            erledigt += 1
    return {"stand": fertig["beendet_am"], "von": fertig["angelegt_akteur"], "laeuft": laeuft,
            "auftrag_id": letzter["id"], "befunde": befunde, "erledigt": erledigt,
            "gekuerzt": max(0, int(ergebnis.get("anzahl", 0)) - len(ergebnis.get("befunde", [])))}


def reparieren(db, eintraege: list[dict]) -> dict[str, Any]:
    """Je Flurstück die gewählte Reparatur; liefert je Eintrag Erfolg und Text (wie der Bericht im Plugin)."""
    if not eintraege:
        raise schreiben.Unzulaessig("Bitte mindestens ein Flurstück wählen.")
    if len(eintraege) > MAX_REPARATUR:
        raise schreiben.Unzulaessig(f"Höchstens {MAX_REPARATUR} Flurstücke auf einmal.")
    svc = gl.GliederungService(db)
    ergebnisse = []
    for e in eintraege:
        gml, aktion = str(e.get("gml") or ""), str(e.get("aktion") or "")
        if aktion not in gl.AKTION_TEXT:
            raise schreiben.Unzulaessig(f"Unbekannte Reparatur „{aktion}“.")
        try:
            n = svc.reparieren(gml, aktion)
            ergebnisse.append({"gml": gml, "ok": True, "teilflaechen": n,
                               "text": f"{gl.AKTION_TEXT[aktion]} – danach {n} Teilfläche(n)"})
        except ValueError as exc:
            ergebnisse.append({"gml": gml, "ok": False, "text": str(exc)})
    return {"ergebnisse": ergebnisse, "ok": sum(1 for e in ergebnisse if e["ok"])}


#: höchstens so viele Flurstücke in einem gemeinsam aufzuteilenden Gebiet (wie `gliederung.MAX_FLURSTUECKE`)
MAX_GEBIET = 30


def _doppelt_gebiete(db, gml_ids: list[str]) -> dict[str, list[str]]:
    """Gebiet je doppelt verpachtetem Flurstück (#390): alle doppelt verpachteten Flurstücke, die über ein beteiligtes
    Los verkettet sind – „Gebiet aufteilen“ löst die Doppelverpachtung dann in einem Durchgang. Grenzen sie nicht
    aneinander (oder sind es mehr als MAX_GEBIET), bleibt es beim Flurstück selbst."""
    with db.get_cursor() as cur:
        cur.execute(
            """
            SELECT k.flaeche_a_id, k.flaeche_b_id, array_agg(DISTINCT f.gml_id::text) AS gml
            FROM pacht.v_doppelverpachtung_warnung k
            JOIN public.ax_flurstueck f ON f.endet IS NULL AND f.gml_id = ANY(%s)
                 AND ST_Intersects(k.geom, f.wkb_geometry) AND ST_Area(ST_Intersection(k.geom, f.wkb_geometry)) >= 1
            GROUP BY k.konflikt_id, k.flaeche_a_id, k.flaeche_b_id;
            """,
            (gml_ids,),
        )
        konflikte = [dict(r) for r in cur.fetchall()]
    eltern: dict[str, str] = {}

    def wurzel(x: str) -> str:
        while eltern.setdefault(x, x) != x:
            eltern[x] = eltern[eltern[x]]
            x = eltern[x]
        return x

    for k in konflikte:
        for g in k["gml"]:
            for los in (k["flaeche_a_id"], k["flaeche_b_id"]):
                eltern[wurzel(g)] = wurzel(f"los:{los}")
    sammel: dict[str, list[str]] = {}
    for g in gml_ids:
        sammel.setdefault(wurzel(g), []).append(g)
    erg: dict[str, list[str]] = {}
    with db.get_cursor() as cur:
        for alle in sammel.values():
            gebiet = alle
            if len(alle) > MAX_GEBIET:
                gebiet = []
            elif len(alle) > 1:
                cur.execute("SELECT ST_NumGeometries(ST_Union(ST_MakeValid(wkb_geometry))) = 1 AS ok "
                            "FROM public.ax_flurstueck WHERE gml_id = ANY(%s) AND endet IS NULL;", (alle,))
                gebiet = alle if cur.fetchone()["ok"] else []
            for g in alle:
                erg[g] = gebiet or [g]
    return erg


def doppelverpachtungen(db) -> list[dict[str, Any]]:
    """Doppelt verpachtete Flurstücke (Fachdienst) mit der doppelt verpachteten Fläche und Ausdehnung für die Karte."""
    zeilen = gl.GliederungService(db).doppelverpachtungen()
    if not zeilen:
        return []
    with db.get_cursor() as cur:
        cur.execute(
            """
            SELECT f.gml_id, ST_AsGeoJSON(g.geom, 1, 0) AS geometrie,
                   ARRAY[ST_XMin(f.wkb_geometry), ST_YMin(f.wkb_geometry), ST_XMax(f.wkb_geometry),
                         ST_YMax(f.wkb_geometry)] AS ausdehnung,
                   (SELECT gm.bezeichnung FROM public.ax_gemarkung gm WHERE gm.land = f.land
                    AND gm.gemarkungsnummer = f.gemarkungsnummer AND gm.endet IS NULL LIMIT 1) AS gemarkung_name
            FROM public.ax_flurstueck f
            CROSS JOIN LATERAL (
                SELECT ST_Multi(ST_CollectionExtract(ST_Union(ST_Intersection(k.geom, f.wkb_geometry)), 3)) AS geom
                FROM pacht.v_doppelverpachtung_warnung k WHERE ST_Intersects(k.geom, f.wkb_geometry)) g
            WHERE f.endet IS NULL AND f.gml_id = ANY(%s);
            """,
            ([z["gml_id"] for z in zeilen],),
        )
        extra = {r["gml_id"]: r for r in cur.fetchall()}
    gebiete = _doppelt_gebiete(db, [z["gml_id"] for z in zeilen])
    for z in zeilen:
        z["gebiet"] = gebiete.get(z["gml_id"], [z["gml_id"]])
        e = extra.get(z["gml_id"]) or {}
        z["geometrie"] = json.loads(e["geometrie"]) if e.get("geometrie") else None
        z["ausdehnung"] = [float(x) for x in e["ausdehnung"]] if e.get("ausdehnung") else None
        z["gemarkung_name"] = e.get("gemarkung_name")
    return zeilen


def vertrag_hinweise(db, vertrag_id: int, nummer: str) -> list[dict[str, Any]]:
    """Doppelverpachtung und Gliederungsbefunde auf den Flurstücken eines Vertrags (für die Übersicht)."""
    hinweise: list[dict[str, Any]] = []
    with db.get_cursor() as cur:
        cur.execute(
            """
            SELECT f.gml_id, f.zaehler::text || COALESCE('/' || f.nenner::text, '') AS flurstueck_nr,
                   ROUND(ST_Area(ST_Union(ST_Intersection(k.geom, f.wkb_geometry)))::numeric, 0) AS m2,
                   array_agg(DISTINCT CASE WHEN k.vertrag_a_nr = %(nr)s THEN k.vertrag_b_nr ELSE k.vertrag_a_nr END)
                       AS andere
            FROM pacht.v_doppelverpachtung_warnung k
            JOIN public.ax_flurstueck f ON f.endet IS NULL AND ST_Intersects(k.geom, f.wkb_geometry)
            WHERE (k.vertrag_a_nr = %(nr)s OR k.vertrag_b_nr = %(nr)s)
              AND ST_Area(ST_Intersection(k.geom, f.wkb_geometry)) >= 1
            GROUP BY f.gml_id, f.zaehler, f.nenner ORDER BY 2;
            """,
            {"nr": nummer},
        )
        for r in cur.fetchall():
            andere = sorted(a for a in r["andere"] if a != nummer)
            hinweise.append({"art": "doppelt", "gml": r["gml_id"], "flurstueck_nr": r["flurstueck_nr"],
                             "text": f"Flurstück {r['flurstueck_nr']}: {float(r['m2']):,.0f}".replace(",", ".") + " m² doppelt verpachtet"
                                     + (f" (auch {', '.join(andere)})" if andere else "")})
        cur.execute(
            """
            SELECT DISTINCT r.alkis_gml_id AS gml FROM pacht.pacht_flurstueck_ref r
            JOIN pacht.pacht_flaeche pf ON pf.id = r.pacht_flaeche_id AND pf.aktiv
            WHERE pf.vertrag_id = %s AND r.status_zuordnung = 'AKTIV' ORDER BY 1 LIMIT %s;
            """,
            (vertrag_id, MAX_FLURSTUECKE_VERTRAG),
        )
        gmls = [r["gml"] for r in cur.fetchall()]
    for gml in gmls:
        for b in befunde_flurstueck(db, gml):
            hinweise.append({"art": "gliederung", "gml": gml, "flurstueck_nr": b["flurstueck_nr"],
                             "text": f"Flurstück {b['flurstueck_nr']}: Gliederung prüfen – {b['text']}"})
    return hinweise
