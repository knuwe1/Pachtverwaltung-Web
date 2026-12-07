"""
Flurstück aufteilen und Gliederung bearbeiten (Phase 3.5, #337) – über den Fachdienst des Plugins
(`core/gliederung.py`, heute `flurstueck_aufteilen_dialog.py`, `aufteilung_werkzeug.py`, `gliederung_dialog.py`).

- **Übersicht** eines Flurstücks oder eines Gebiets aus mehreren aneinandergrenzenden Flurstücken: Lose aller
  Verträge, überlagernde Nutzungen, Doppelverpachtung, Gliederung – mit Geometrien für die Karte.
- **Teile bilden** aus Schnittlinien (beliebig viele, auch geschlossen = Ausschnitt): Endpunkte rasten am Rand, an
  vorhandenen Kanten und an anderen Linien ein (`teilflaeche_teilen.linien_einrasten`), dann `teile_bilden`.
- **Vorschau** je Vertrag (Fläche vorher/nachher, leer ausgehende Lose, anpassbarer Betrag) und **Aufteilen** in einer
  Transaktion. Leer ausgehende Lose werden wie im Plugin nach der Einstellung beendet oder gelöscht.
- **Gliederung pflegen**: Teilfläche umbenennen, eine unverpachtete Teilfläche einem Vertrag zuordnen, benachbarte
  Teilflächen zusammenlegen.
"""
from __future__ import annotations

import json
from typing import Any

from fastapi import HTTPException

from pachtkern import gliederung as gl
from pachtkern import teilflaeche_teilen as tt
from pachtkern.dokumente import StammdatenService, pachtzins_berechnet
from pachtkern.repository import PachtRepository

from . import pachtflaechen, schreiben, vertraege

#: höchstens so viele Flurstücke in einem Gebiet
MAX_FLURSTUECKE = 30
#: höchstens so viele Schnittlinien bzw. Stützpunkte je Linie
MAX_LINIEN, MAX_PUNKTE = 50, 500

_json = pachtflaechen._json


def _dienst(db) -> gl.GliederungService:
    return gl.GliederungService(db)


def _gml_ids(gml_ids) -> list[str]:
    if isinstance(gml_ids, str):
        gml_ids = gml_ids.split(",")
    ids = list(dict.fromkeys(str(g).strip() for g in gml_ids or [] if str(g).strip()))
    if not ids:
        raise schreiben.Unzulaessig("Bitte mindestens ein Flurstück angeben.")
    if len(ids) > MAX_FLURSTUECKE:
        raise schreiben.Unzulaessig(f"Höchstens {MAX_FLURSTUECKE} Flurstücke auf einmal.")
    return ids


def _fachfehler(exc: ValueError) -> Exception:
    return schreiben.Unzulaessig(str(exc))


def _geojson(db, wkts: list[str]) -> list[Any]:
    """WKT (EPSG:25832) → GeoJSON-Geometrien für die Karte, gleiche Reihenfolge."""
    if not wkts:
        return []
    with db.get_cursor() as cur:
        cur.execute("""SELECT ST_AsGeoJSON(ST_GeomFromText(w, 25832), 3, 0) AS g
                       FROM unnest(%s::text[]) WITH ORDINALITY AS u(w, n) ORDER BY n;""", (list(wkts),))
        return [json.loads(r["g"]) for r in cur.fetchall()]


def _ausdehnung(db, wkt: str) -> list[float]:
    with db.get_cursor() as cur:
        cur.execute("""SELECT ST_XMin(g) AS x0, ST_YMin(g) AS y0, ST_XMax(g) AS x1, ST_YMax(g) AS y1
                       FROM (SELECT ST_GeomFromText(%s, 25832) AS g) a;""", (wkt,))
        r = cur.fetchone()
    return [float(r["x0"]), float(r["y0"]), float(r["x1"]), float(r["y1"])]


def _liste(nummern: list[str]) -> str:
    return nummern[0] if len(nummern) == 1 else ", ".join(nummern[:-1]) + " und " + nummern[-1]


def zusammenhang(db, gml_ids) -> dict[str, Any]:
    """Bilden die Flurstücke ein zusammenhängendes Gebiet (#390)? Dieselbe Regel wie im Plugin: die Vereinigung ist
    eine einzige Fläche (`core/gliederung.py`, `uebersicht`). Je Flurstück die Gruppe (zusammenhängender Teil); `text`
    nennt bei getrennten Teilen, welche Flurstücke nicht an die übrigen grenzen."""
    ids = _gml_ids(gml_ids)
    with db.get_cursor() as cur:
        cur.execute(
            """
            WITH f AS (SELECT gml_id::text AS gml_id, zaehler::text || COALESCE('/' || nenner::text, '') AS nr,
                              flurnummer, ST_MakeValid(wkb_geometry) AS g
                       FROM public.ax_flurstueck WHERE gml_id = ANY(%s) AND endet IS NULL),
                 u AS (SELECT ST_Union(g) AS geom FROM f),
                 t AS (SELECT d.path[1] AS gruppe, d.geom FROM u, ST_Dump(u.geom) d)
            SELECT f.gml_id, f.nr, f.flurnummer, (SELECT ST_NumGeometries(geom) FROM u) AS teile,
                   (SELECT min(t.gruppe) FROM t WHERE ST_Intersects(t.geom, ST_PointOnSurface(f.g))) AS gruppe
            FROM f ORDER BY array_position(%s::text[], f.gml_id);
            """,
            (ids, ids),
        )
        zeilen = [dict(r) for r in cur.fetchall()]
    gefunden = {z["gml_id"].strip() for z in zeilen}
    fehlend = [g for g in ids if g.strip() not in gefunden]
    teile = int(zeilen[0]["teile"] or 0) if zeilen else 0
    gruppen: dict[int, list[str]] = {}
    for z in zeilen:
        gruppen.setdefault(int(z["gruppe"] or 0), []).append(z["nr"])
    text = ""
    if fehlend:
        text = ("Ein gewähltes Flurstück gibt es nicht (mehr)." if len(fehlend) == 1 else
                f"{len(fehlend)} der gewählten Flurstücke gibt es nicht (mehr).") + " Bitte die Auswahl prüfen."
    elif len(zeilen) > 1 and teile != 1:
        if len(gruppen) > 1:
            haupt = max(gruppen.values(), key=len)
            rest = [n for g in gruppen.values() if g is not haupt for n in g]
            text = (f"Die gewählten Flurstücke grenzen nicht alle aneinander: {_liste(rest)} "
                    f"{'grenzt' if len(rest) == 1 else 'grenzen'} nicht an {_liste(haupt)}. "
                    "Bitte ein zusammenhängendes Gebiet wählen.")
        else:
            text = "Die gewählten Flurstücke bilden kein zusammenhängendes Gebiet. Bitte die Auswahl prüfen."
    return {"flurstuecke": [{"gml_id": z["gml_id"], "nr": z["nr"], "flurnummer": z["flurnummer"],
                             "gruppe": z["gruppe"]} for z in zeilen],
            "nicht_gefunden": fehlend, "zusammenhaengend": not text, "text": text}


def _info(db, ids: list[str]) -> dict[str, Any]:
    if len(ids) > 1:
        z = zusammenhang(db, ids)
        if not z["zusammenhaengend"]:
            raise schreiben.Unzulaessig(z["text"])
    try:
        return _dienst(db).uebersicht(ids if len(ids) > 1 else ids[0])
    except ValueError as exc:
        raise _fachfehler(exc) from exc


def uebersicht(db, gml_ids) -> dict[str, Any]:
    """Alles für die Seite „Flurstück aufteilen“ bzw. „Gliederung“: Übersicht des Fachdienstes mit Geometrien, dazu
    Vorgaben für neue Lose (Nutzungsarten, Vorschlag aus ALKIS, Hektarpreis gilt?) und die Einstellung für leer
    ausgehende Lose."""
    ids = _gml_ids(gml_ids)
    info = _info(db, ids)
    f = info["flurstueck"]
    geo = _geojson(db, [f["wkt"]] + [t["wkt"] for t in info["teilflaechen"]])
    f["geometrie"], f["ausdehnung"] = geo[0], _ausdehnung(db, f["wkt"])
    for t, g in zip(info["teilflaechen"], geo[1:]):
        t["geometrie"] = g
    for x in [f, *info["flurstuecke"], *info["teilflaechen"]]:
        x.pop("wkt", None)
    berechnet = pachtzins_berechnet(db)
    info.update(
        gebiet=len(ids) > 1, pachtzins_berechnet=berechnet,
        betrag_bezeichnung="Pauschalpacht" if berechnet else "Jahrespacht",
        leere_lose=StammdatenService(db).leere_lose_aktion(),
        nutzungsarten=[{"code": n["code"], "bezeichnung": n["bezeichnung"],
                        "standard_preis_ha": float(n["standard_preis_ha"] or 0)}
                       for n in PachtRepository(db).list_nutzungsarten()],
        nutzungsart_vorschlag=pachtflaechen.nutzungsart_vorschlag(db, ids),
        gegliedert=bool(info["teilflaechen"]) or (len(ids) > 1 and bool(info["lose"])),
    )
    return _json(info)


def _linien(linien) -> list[list[tuple[float, float]]]:
    if not isinstance(linien, list) or len(linien) > MAX_LINIEN:
        raise schreiben.Unzulaessig(f"Bitte höchstens {MAX_LINIEN} Schnittlinien zeichnen.")
    erg = []
    for linie in linien:
        try:
            pts = [(float(p[0]), float(p[1])) for p in linie]
        except (TypeError, ValueError, IndexError) as exc:
            raise schreiben.Unzulaessig("Ungültige Schnittlinie.") from exc
        if len(pts) > MAX_PUNKTE:
            raise schreiben.Unzulaessig("Eine Schnittlinie hat zu viele Punkte.")
        if len(pts) >= 2:
            erg.append(pts)
    return erg


def teile(db, gml_ids, linien: list | None = None, mit_gliederung: bool = True,
          flurstuecksgrenzen: bool = False) -> dict[str, Any]:
    """Teile aus Schnittlinien und Gliederung (maßgeblich für das Speichern) – wie im Plugin: Endpunkte rasten am
    Rand, an den vorhandenen Kanten (falls sie mitgelten) und an anderen Linien ein; endet eine Linie nahe ihrem Anfang,
    entsteht ein Ausschnitt."""
    ids = _gml_ids(gml_ids)
    gebiet = len(ids) > 1
    dienst = _dienst(db)
    info = _info(db, ids)
    roh = _linien(linien or [])
    linien_wkt: list[str] = []
    if roh:
        kanten: list[str] = []
        if not gebiet and mit_gliederung:
            kanten = [t["wkt"] for t in info["teilflaechen"]]
        elif gebiet and (mit_gliederung or flurstuecksgrenzen):
            try:
                ohne = dienst.teile_bilden(ids, [], mit_gliederung=mit_gliederung, flurstuecksgrenzen=flurstuecksgrenzen)
            except ValueError:
                ohne = []
            kanten = [t["wkt"] for t in ohne] if len(ohne) > 1 else []
        linien_wkt = tt.linien_einrasten(db, info["flurstueck"]["wkt"], roh, kanten)
    try:
        erg = dienst.teile_bilden(ids if gebiet else ids[0], linien_wkt, mit_gliederung=bool(mit_gliederung),
                                  flurstuecksgrenzen=gebiet and bool(flurstuecksgrenzen))
    except ValueError as exc:
        raise _fachfehler(exc) from exc
    for t, g in zip(erg, _geojson(db, [t["wkt"] for t in erg])):
        t["geometrie"] = g
    return _json({"teile": erg, "linien": len(roh)})


# --- Zuordnung prüfen, Vorschau, Aufteilen --------------------------------------------------------------------------

def _vorlage(db, vorlage: dict | None, ids: list[str]) -> dict[str, Any]:
    """Nutzungsart und Hektarpreis neuer Lose; ohne Pachtzinsberechnung gilt der Standardpreis (wie im Plugin)."""
    vorlage = vorlage or {}
    arten = {n["code"]: n for n in PachtRepository(db).list_nutzungsarten()}
    code = vorlage.get("nutzungsart_code") or pachtflaechen.nutzungsart_vorschlag(db, ids) or "ACKER"
    if code not in arten:
        raise schreiben.Unzulaessig("Unbekannte oder inaktive Nutzungsart.")
    preis = vorlage.get("preis_pro_einheit_eur")
    if preis is None or not pachtzins_berechnet(db):
        preis = arten[code]["standard_preis_ha"] or 0
    try:
        preis = float(preis)
    except (TypeError, ValueError) as exc:
        raise schreiben.Unzulaessig("Der Hektarpreis ist keine Zahl.") from exc
    if not 0 <= preis <= 50000:
        raise schreiben.Unzulaessig("Der Hektarpreis muss zwischen 0 und 50.000 € liegen.")
    return {"nutzungsart_code": code, "preis_pro_einheit_eur": preis}


def _zuordnung(db, teile_ein: list, flurstueck_nr: str) -> list[dict[str, Any]]:
    """Teile aus der Anfrage → Einträge für den Fachdienst (neue Lose: Vertragsnummer → ID, Bezeichnung)."""
    if not isinstance(teile_ein, list) or not teile_ein:
        raise schreiben.Unzulaessig("Es gibt keine Teile – bitte zuerst Schnittlinien zeichnen.")
    vertrag_ids: dict[str, int] = {}
    erg = []
    for i, t in enumerate(teile_ein, start=1):
        if not isinstance(t, dict) or not isinstance(t.get("wkt"), str):
            raise schreiben.Unzulaessig(f"Teil {i}: ungültig – bitte die Teile neu bilden.")
        nr = t.get("nr") or i
        ziel = t.get("ziel")
        name = str(t.get("bezeichnung") or "").strip()[:100]
        e = {"nr": nr, "wkt": t["wkt"], "flaeche_m2": float(t.get("flaeche_m2") or 0), "ziel": ziel,
             "bezeichnung": name}
        if ziel == gl.LOS:
            try:
                e["los_id"] = int(t.get("los_id"))
            except (TypeError, ValueError) as exc:
                raise schreiben.Unzulaessig(f"Teil {nr}: bitte ein Los wählen.") from exc
        elif ziel == gl.NEUES_LOS:
            nummer = str(t.get("vertragsnummer") or "").strip()
            if not nummer:
                raise schreiben.Unzulaessig(f"Teil {nr}: für ein neues Pachtlos fehlt der Vertrag.")
            if nummer not in vertrag_ids:
                vertrag_ids[nummer] = vertraege.vertrag(db, nummer)["id"]
            e["vertrag_id"] = vertrag_ids[nummer]
            e["bezeichnung"] = name or f"Los Flst. {flurstueck_nr} – Teil {nr}"[:100]
        elif ziel != gl.NICHT_VERPACHTET:
            raise schreiben.Unzulaessig(f"Teil {nr}: bitte eine Zuordnung wählen (vorhandenes Los, neues Pachtlos "
                                        "oder unverpachtet).")
        erg.append(e)
    return erg


def vorschau(db, gml_ids, teile_ein: list) -> dict[str, Any]:
    """Zusammenfassung je Vertrag vor dem Speichern (Fachdienst), dazu je Vertrag, ob sich der Betrag anpassen lässt
    (wie `ui/jahrespacht.jahrespacht_abfragen`: ohne Pachtzinsberechnung die Jahrespacht, sonst nur eine vorhandene
    Pauschalpacht) und was mit leer ausgehenden Losen geschieht."""
    ids = _gml_ids(gml_ids)
    info = _info(db, ids)
    eintraege = _zuordnung(db, teile_ein, info["flurstueck"]["flurstueck_nr"])
    try:
        v = _dienst(db).aufteilen_vorschau(ids if len(ids) > 1 else ids[0], eintraege)
    except ValueError as exc:
        raise _fachfehler(exc) from exc
    berechnet = pachtzins_berechnet(db)
    for x in v["vertraege"]:
        x["geaendert"] = abs(float(x["nachher_m2"]) - float(x["vorher_m2"])) >= 0.5
        x["anpassbar"] = x["geaendert"] and (not berechnet or x["pachtzins_pauschal_eur"] is not None)
    v["leere_lose"] = [{"id": lo["id"], "los_bezeichnung": lo["los_bezeichnung"],
                        "vertragsnummer": lo["vertragsnummer"]} for lo in v["leere_lose"]]
    v.update(leere_lose_aktion=StammdatenService(db).leere_lose_aktion(), pachtzins_berechnet=berechnet,
             betrag_bezeichnung="Pauschalpacht" if berechnet else "Jahrespacht", anzahl_teile=len(eintraege))
    return _json(v)


def aufteilen(db, gml_ids, teile_ein: list, vorlage: dict | None = None, pacht_neu: dict | None = None,
              beendet_am: str | None = None) -> dict[str, Any]:
    """Teilt das Flurstück bzw. Gebiet in einer Transaktion auf (Fachdienst). `pacht_neu`: {Vertragsnummer: neuer
    Betrag | None (keine Angabe)} – nur für Verträge, deren Fläche sich ändert."""
    from datetime import date

    ids = _gml_ids(gml_ids)
    v = vorschau(db, ids, teile_ein)
    nr = _info(db, ids)["flurstueck"]["flurstueck_nr"]
    eintraege = _zuordnung(db, teile_ein, nr)
    if any(x["art"] in ("geaendert", "leer") for vt in v["vertraege"] for x in vt["lose"]):
        schreiben.begruendung_pruefen(db, "PACHTFLAECHE_GEOMETRIE")
    try:
        datum = date.fromisoformat(beendet_am) if beendet_am else None
    except ValueError as exc:
        raise schreiben.Unzulaessig("Ungültiges Datum.") from exc
    betraege: dict[int, Any] = {}
    for nummer, betrag in (pacht_neu or {}).items():
        x = next((y for y in v["vertraege"] if y["vertragsnummer"] == nummer), None)
        if not x or not x["anpassbar"]:
            raise schreiben.Unzulaessig(f"Für Vertrag {nummer} lässt sich der Betrag hier nicht anpassen.")
        if betrag is not None and (not isinstance(betrag, (int, float)) or betrag < 0):
            raise schreiben.Unzulaessig("Der Betrag muss eine Zahl ab 0 sein.")
        betraege[x["vertrag_id"]] = None if betrag is None or (betrag == 0 and not v["pachtzins_berechnet"]) \
            else round(float(betrag), 2)
    try:
        erg = _dienst(db).aufteilen(ids if len(ids) > 1 else ids[0], eintraege, _vorlage(db, vorlage, ids),
                                    leere_lose=v["leere_lose_aktion"], bearbeiter=db.benutzer.akteur, grund=db.grund,
                                    pacht_neu=betraege, beendet_am=datum)
    except ValueError as exc:
        raise _fachfehler(exc) from exc
    erg["teile"] = [{"nr": t["nr"], "ziel": t["ziel"], "los_id": t.get("los_id"),
                     "teilflaeche_id": t.get("teilflaeche_id")} for t in erg["teile"]]
    return _json(erg)


# --- Gliederung pflegen -------------------------------------------------------------------------------------------

def umbenennen(db, teilflaeche_id: int, bezeichnung: str, bemerkung: str | None = None) -> dict[str, Any]:
    try:
        _dienst(db).umbenennen(teilflaeche_id, bezeichnung, bemerkung)
    except ValueError as exc:
        raise _fachfehler(exc) from exc
    return {"id": teilflaeche_id}


def zuordnen(db, teilflaeche_id: int, vertragsnummer: str, los_bezeichnung: str | None = None,
             vorlage: dict | None = None) -> dict[str, Any]:
    """Unverpachtete Teilfläche als neues Pachtlos einem Vertrag zuordnen."""
    with db.get_cursor() as cur:
        cur.execute("SELECT alkis_gml_id FROM pacht.teilflaeche WHERE id = %s AND aktiv;", (teilflaeche_id,))
        r = cur.fetchone()
    if not r:
        raise HTTPException(404, "Teilfläche nicht gefunden – bitte die Gliederung neu laden.")
    vid = vertraege.vertrag(db, vertragsnummer)["id"]
    try:
        los_id = _dienst(db).zuordnen(teilflaeche_id, vid, los_bezeichnung or "",
                                      _vorlage(db, vorlage, [r["alkis_gml_id"]]))
    except ValueError as exc:
        raise _fachfehler(exc) from exc
    return {"pacht_flaeche_id": los_id}


def zusammenlegen_vorschau(db, ids: list) -> dict[str, Any]:
    try:
        return _json(_dienst(db).zusammenlegen_vorschau(pachtflaechen._ids(ids)))
    except ValueError as exc:
        raise _fachfehler(exc) from exc


def zusammenlegen(db, ids: list) -> dict[str, Any]:
    v = zusammenlegen_vorschau(db, ids)
    if v["los"]:  # das Los wird größer → Geometrieänderung mit Begründungspflicht
        schreiben.begruendung_pruefen(db, "PACHTFLAECHE_GEOMETRIE")
    try:
        bleibt = _dienst(db).zusammenlegen(pachtflaechen._ids(ids), bearbeiter=db.benutzer.akteur, grund=db.grund)
    except ValueError as exc:
        raise _fachfehler(exc) from exc
    return {"id": bleibt}
