"""
Pachtflächen anlegen (Phase 3.2, #334) und bearbeiten (Phase 3.3, #335, siehe unten).

Pachtfläche anlegen – wie der Assistent des Plugins (`ui/teilflaeche_wizard.py`):

- ganze Flurstücke (eines oder mehrere) bilden **ein** Pachtlos; gespeichert über dieselbe Datenbankfunktion wie im
  Plugin (`PachtRepository.create_pacht_flaechen_from_alkis` → `pacht.fn_create_pacht_flaeche_from_alkis`), damit
  Fläche, Teilfläche, Flurstücksbezüge und Pachtzins identisch sind;
- Nutzungsart mit Vorschlag aus ALKIS (`NutzungsartService.vorschlag`), Hektarpreis nur bei Pachtzinsberechnung aus
  den Pachtlosen (#91);
- Teilflächen entstehen wie im Plugin über „Flurstück aufteilen“ (#337), nicht hier.

Vor dem Speichern zeigt die **Vorschau** die Folgen: derselbe Aufruf zur Probe in einem Savepoint, danach verworfen.
"""
from __future__ import annotations

import json
from typing import Any

from fastapi import HTTPException

from pachtkern.dokumente import pachtzins_berechnet
from pachtkern.nutzungsarten import NutzungsartService
from pachtkern.repository import PachtRepository

from . import geometrie, schreiben, vertraege

LOS_VORGABE = "Los - "


def _vertrag(db, nummer: str) -> dict[str, Any]:
    v = vertraege.vertrag(db, nummer)
    return {"id": v["id"], "vertragsnummer": v["vertragsnummer"], "paechter_name": v.get("paechter_name"),
            "status": v.get("status")}


def vorgaben(db, nummer: str) -> dict[str, Any]:
    """Vertrag, Nutzungsarten (mit Standardpreis) und ob der Hektarpreis gilt."""
    return {"vertrag": _vertrag(db, nummer), "los_bezeichnung": LOS_VORGABE,
            "pachtzins_berechnet": pachtzins_berechnet(db),
            "nutzungsarten": [{"code": n["code"], "bezeichnung": n["bezeichnung"],
                               "standard_preis_ha": float(n["standard_preis_ha"] or 0)}
                              for n in PachtRepository(db).list_nutzungsarten()]}


def flurstuecke(db, suche: str = "", nur_gemeinde: bool = True, gml_ids: list[str] | None = None) -> list[dict]:
    """Wählbare ALKIS-Flurstücke wie die Liste im Assistenten (Suche, „nur Eigentum der Gemeinde“, gewählte zuerst),
    dazu die schon verpachtete Fläche (Hinweis auf Doppelverpachtung)."""
    zeilen = PachtRepository(db).list_aktuelle_alkis_flurstuecke(search_text=suche, gemeinde_only=nur_gemeinde,
                                                                  gml_ids=gml_ids or None, limit=250)
    ids = [z["gml_id"] for z in zeilen]
    verpachtet: dict[str, float] = {}
    if ids:
        with db.get_cursor() as cur:
            cur.execute("""SELECT f.gml_id, ROUND(SUM(ST_Area(ST_Intersection(p.geom, f.wkb_geometry)))::numeric, 2) AS m2
                           FROM public.v_alkis_flurstuecke_aktuell f
                           JOIN pacht.pacht_flaeche p ON p.aktiv AND ST_Intersects(p.geom, f.wkb_geometry)
                                AND NOT pacht.fn_nutzungsart_ueberlagernd(p.nutzungsart_code)
                           WHERE f.gml_id = ANY(%s) GROUP BY f.gml_id;""", (ids,))
            verpachtet = {r["gml_id"]: float(r["m2"] or 0) for r in cur.fetchall()}
    return [{"gml_id": z["gml_id"], "nr": z["flurstuecksnummer_kurz"], "gemarkung": z["gemarkung_name"],
             "flur": z["flurnummer"], "kennzeichen": z["flurstueckskennzeichen"],
             "flaeche_m2": float(z["amtlicheflaeche"] or 0), "eigentuemer": z["eigentuemer_alkis"],
             "verpachtet_m2": verpachtet.get(z["gml_id"], 0.0)} for z in zeilen]


def nutzungsart_vorschlag(db, gml_ids: list[str]) -> str | None:
    try:
        return NutzungsartService(db).vorschlag(gml_ids=gml_ids) if gml_ids else None
    except Exception:  # noqa: BLE001 – ohne ALKIS-Nutzung
        return None


def _eintrag(db, vertrag_id: int, daten: dict) -> dict[str, Any]:
    """Prüft die Angaben und bildet den Eintrag für `create_pacht_flaechen_from_alkis`."""
    gml_ids = [str(g) for g in daten.get("flurstueck_gml_ids") or [] if str(g).strip()]
    if not gml_ids:
        raise schreiben.Unzulaessig("Bitte mindestens ein Flurstück wählen.")
    bezeichnung = str(daten.get("los_bezeichnung") or "").strip()
    if not bezeichnung or bezeichnung == LOS_VORGABE.strip():
        raise schreiben.Unzulaessig("Bitte eine Los-Bezeichnung angeben.")
    if len(bezeichnung) > 100:
        raise schreiben.Unzulaessig("Die Los-Bezeichnung ist zu lang (höchstens 100 Zeichen).")
    arten = {n["code"]: n for n in PachtRepository(db).list_nutzungsarten()}
    code = daten.get("nutzungsart_code") or nutzungsart_vorschlag(db, gml_ids) or "ACKER"
    if code not in arten:
        raise schreiben.Unzulaessig("Unbekannte oder inaktive Nutzungsart.")
    preis = daten.get("preis_pro_einheit_eur")
    if preis is None or not pachtzins_berechnet(db):
        preis = arten[code]["standard_preis_ha"] or 0  # wie im Plugin: Standardpreis, wenn der Preis nicht gilt
    try:
        preis = float(preis)
    except (TypeError, ValueError) as exc:
        raise schreiben.Unzulaessig("Der Hektarpreis ist keine Zahl.") from exc
    if not 0 <= preis <= 50000:
        raise schreiben.Unzulaessig("Der Hektarpreis muss zwischen 0 und 50.000 € liegen.")
    with db.get_cursor() as cur:
        cur.execute("SELECT gml_id FROM public.v_alkis_flurstuecke_aktuell WHERE gml_id = ANY(%s);", (gml_ids,))
        fehlen = sorted(set(gml_ids) - {r["gml_id"] for r in cur.fetchall()})
    if fehlen:
        raise schreiben.Unzulaessig(f"Flurstück nicht (mehr) im ALKIS: {', '.join(fehlen)}.")
    return {"vertrag_id": vertrag_id, "los_bezeichnung": bezeichnung, "nutzungsart_code": code,
            "preis_pro_einheit_eur": preis, "flurstueck_gml_ids": gml_ids, "teilflaeche_wkt": None}


def vorschau(db, nummer: str, daten: dict) -> dict[str, Any]:
    """Folgen des Anlegens: Probelauf mit derselben Funktion wie beim Speichern, danach verworfen."""
    v = _vertrag(db, nummer)
    eintrag = _eintrag(db, v["id"], daten)
    erg: dict[str, Any] = {"nutzungsart_code": eintrag["nutzungsart_code"],
                           "preis_pro_einheit_eur": eintrag["preis_pro_einheit_eur"]}
    try:
        with db.get_cursor() as cur:
            cur.execute("SELECT set_config('pacht.aenderungsgrund', 'Prüfung vor dem Speichern', true);")
            erg["vorher"] = {"vertrag": geometrie.jahrespacht(cur, v["id"])}
            pid = PachtRepository(db).create_pacht_flaechen_from_alkis([eintrag])[0]
            erg["nachher"] = {**geometrie.ergebnis(cur, pid), "vertrag": geometrie.jahrespacht(cur, v["id"])}
            cur.execute("SELECT ST_AsGeoJSON(geom, 3) AS g FROM pacht.pacht_flaeche WHERE id = %s;", (pid,))
            geojson = json.loads(cur.fetchone()["g"])
            erg["geometrie"] = geojson
            erg["pruefung"] = geometrie.pruefen(db, geojson, pacht_flaeche_id=pid, probelauf=False)
            raise geometrie.Probelauf
    except geometrie.Probelauf:
        pass
    p = erg["pruefung"]
    erg["probelauf"] = {"vorher": erg.pop("vorher"), "nachher": erg.pop("nachher")}
    erg["pruefung"] = {**p, "probelauf": erg["probelauf"]}
    return erg


def anlegen(db, nummer: str, daten: dict) -> dict[str, Any]:
    v = _vertrag(db, nummer)
    eintrag = _eintrag(db, v["id"], daten)
    pid = PachtRepository(db).create_pacht_flaechen_from_alkis([eintrag])[0]
    with db.get_cursor() as cur:
        erg = geometrie.ergebnis(cur, pid)
    return {"id": pid, **erg}



# --- Pachtfläche bearbeiten (Phase 3.3, #335) ---------------------------------------------------------------------
# Wie `ui/pachtflaeche_bearbeiten_dialog.py`: Umriss nachjustieren bzw. neu abschneiden oder ausschneiden – immer
# in der freien Fläche (Flurstücke ohne die anderen Pachtflächen, #87) –, Losangaben ändern; Flächenprotokoll.

def _stand(db, pid: int) -> dict[str, Any]:
    with db.get_cursor() as cur:
        cur.execute("""SELECT xmin::text AS version, ST_AsGeoJSON(geom, 3) AS g, aktiv
                       FROM pacht.pacht_flaeche WHERE id = %s;""", (pid,))
        r = cur.fetchone()
    if not r:
        raise HTTPException(404, "Pachtfläche nicht gefunden.")
    return {"version": r["version"], "geometrie": json.loads(r["g"]), "aktiv": r["aktiv"]}


def _frei_wkt(db, pid: int, gml_ids: list[str]) -> str | None:
    return PachtRepository(db).freie_flaeche_wkt(gml_ids, ausser_flaeche_id=pid)


def bearbeitung(db, pid: int) -> dict[str, Any]:
    """Alles für die Seite „Pachtfläche bearbeiten“."""
    from pachtkern.flaechen_protokoll import FlaechenProtokollService
    from pachtkern.pachtflaeche_status import PachtflaecheStatusService

    stand = _stand(db, pid)
    fp = FlaechenProtokollService(db)
    try:
        daten = fp.flaeche_fuer_bearbeitung(pid)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
    angaben = PachtflaecheStatusService(db).los_angaben(pid)
    frei = _frei_wkt(db, pid, daten["gml_ids"])
    with db.get_cursor() as cur:
        cur.execute("""SELECT ST_NumGeometries(geom) = 1 AND ST_NumInteriorRings(ST_GeometryN(geom, 1)) = 0 AS einfach,
                              (SELECT ST_AsGeoJSON(ST_GeomFromText(%s, 25832), 3)) AS frei
                       FROM pacht.pacht_flaeche WHERE id = %s;""", (frei, pid))
        r = cur.fetchone()
    hat_flst = bool(daten["flurstuecke_wkt"])
    return {
        **stand, "id": pid, "flaeche_m2": float(daten["flaeche_m2"]), "gml_ids": daten["gml_ids"],
        "frei": json.loads(r["frei"]) if r["frei"] else None,
        "angaben": {k: (float(v) if hasattr(v, "is_finite") else v) for k, v in angaben.items()},
        "pachtzins_berechnet": pachtzins_berechnet(db),
        "nutzungsarten": [{"code": n["code"], "bezeichnung": n["bezeichnung"],
                           "standard_preis_ha": float(n["standard_preis_ha"] or 0)}
                          for n in PachtRepository(db).list_nutzungsarten(auch=angaben["nutzungsart_code"])],
        "moeglich": {"nachjustieren": hat_flst and bool(r["einfach"]) and stand["aktiv"],
                     "zuschneiden": hat_flst and len(daten["gml_ids"]) == 1 and stand["aktiv"],
                     "grund": None if hat_flst else "Die Pachtfläche ist keinem aktuellen ALKIS-Flurstück zugeordnet "
                                                    "(Fortführungs-Assistent im Plugin)."},
        "protokoll": [{**p, "ausgefuehrt_am": p["ausgefuehrt_am"].isoformat() if p.get("ausgefuehrt_am") else None,
                       **{k: float(p[k]) for k in ("alt_flaeche_m2", "neu_flaeche_m2", "differenz_flaeche_m2")
                          if p.get(k) is not None}}
                      for p in fp.list_bearbeitungen(pid)],
    }


def zuschnitt(db, pid: int, art: str, punkte: list, klickpunkte: list | None = None,
              gewaehlt: list[int] | None = None) -> dict[str, Any]:
    """Neuer Umriss in der freien Fläche: `frei` (nachjustierter oder frei gezeichneter Umriss, zugeschnitten),
    `ausschneiden` (Fläche beginnt innen) oder `abschneiden` (Linie; Teile mit den Klickpunkten wählen wie im Plugin
    oder – in der Liste der Oberfläche – mit ihren Nummern `gewaehlt`, 0-basiert)."""
    from pachtkern import teilflaeche_teilen as tt
    from pachtkern.flaechen_protokoll import FlaechenProtokollService

    daten = FlaechenProtokollService(db).flaeche_fuer_bearbeitung(pid)
    if not daten["flurstuecke_wkt"]:
        raise schreiben.Unzulaessig("Die Pachtfläche ist keinem aktuellen ALKIS-Flurstück zugeordnet.")
    if art != "frei" and len(daten["gml_ids"]) != 1:
        raise schreiben.Unzulaessig("Neu zuschneiden ist nur bei Pachtflächen aus genau einem Flurstück möglich.")
    frei = _frei_wkt(db, pid, daten["gml_ids"])
    if not frei:
        raise schreiben.Unzulaessig("In den Flurstücken ist keine Fläche mehr frei.")
    erg: dict[str, Any] = {}
    try:
        if art == "abschneiden":
            teile = tt.teile_mit_linie(db, frei, punkte)
            if gewaehlt is None:
                gewaehlt, _ = tt.teile_waehlen(db, teile, klickpunkte or [])
            gewaehlt = [i for i in gewaehlt if 0 <= i < len(teile)]
            erg["teile"] = [{**t, "gewaehlt": i in gewaehlt}
                            for i, t in enumerate(tt.teile_beschreiben(db, teile, daten["flurstuecke_wkt"]))]
            neu = tt.vereinigen(db, [teile[i] for i in gewaehlt])
        elif art in ("frei", "ausschneiden"):
            neu = tt.flaeche_ausschneiden(db, frei, punkte, innen_beginnen=art == "ausschneiden")
        else:
            raise schreiben.Unzulaessig("Unbekannte Art des Zuschnitts.")
    except tt.TeilflaechenFehler as exc:
        raise schreiben.Unzulaessig(str(exc)) from exc
    with db.get_cursor() as cur:
        for t in erg.get("teile", []):
            cur.execute("SELECT ST_AsGeoJSON(ST_GeomFromText(%s, 25832), 3) AS g;", (t.pop("wkt"),))
            t["geometrie"] = json.loads(cur.fetchone()["g"])
        if neu:
            cur.execute("""SELECT ST_AsGeoJSON(ST_Multi(ST_GeomFromText(%s, 25832)), 3) AS g,
                                  ROUND(ST_Area(ST_GeomFromText(%s, 25832))::numeric, 2) AS m2;""", (neu, neu))
            r = cur.fetchone()
            erg["geometrie"], erg["flaeche_m2"] = json.loads(r["g"]), float(r["m2"])
        else:
            erg["geometrie"], erg["flaeche_m2"] = None, 0.0
    return erg


def aendern(db, pid: int, version: str, geometrie_neu: dict | None, angaben: dict | None) -> dict[str, Any]:
    """Speichern mit Konfliktschutz: Umriss (auf die freie Fläche zugeschnitten) und/oder Losangaben."""
    from pachtkern.flaechen_protokoll import FlaechenProtokollService
    from pachtkern.pachtflaeche_status import PachtflaecheStatusService

    stand = _stand(db, pid)
    if not stand["aktiv"]:
        raise schreiben.Unzulaessig("Die Pachtfläche ist beendet.")
    if version != stand["version"]:
        sd = PachtflaecheStatusService(db).los_angaben(pid)
        raise schreiben.Konflikt(stand["version"], [{"feld": "pachtflaeche", "ihr_wert": None, "basis": None,
                                                      "aktuell": None}],
                                 {"geometrie": stand["geometrie"],
                                  "angaben": {k: sd[k] for k in ("los_bezeichnung", "nutzungsart_code", "auflagen")}})
    if not geometrie_neu and not angaben:
        raise schreiben.Unzulaessig("Es gibt nichts zu speichern.")
    erg: dict[str, Any] = {"geaendert": []}
    fp = FlaechenProtokollService(db)
    if geometrie_neu:
        schreiben.begruendung_pruefen(db, "PACHTFLAECHE_GEOMETRIE")
        daten = fp.flaeche_fuer_bearbeitung(pid)
        frei = _frei_wkt(db, pid, daten["gml_ids"])
        if not frei:
            raise schreiben.Unzulaessig("In den Flurstücken ist keine Fläche mehr frei.")
        with db.get_cursor() as cur:
            try:
                cur.execute("""SELECT ST_AsText(ST_CollectionExtract(ST_Intersection(
                                   ST_MakeValid(ST_SetSRID(ST_GeomFromGeoJSON(%s), 25832)), ST_GeomFromText(%s, 25832)), 3)) AS w;""",
                            (json.dumps(geometrie_neu), frei))
            except Exception as exc:  # noqa: BLE001
                raise schreiben.Unzulaessig("Die Geometrie ist nicht lesbar.") from exc
            wkt = cur.fetchone()["w"]
        try:
            neu = fp.geometrie_aendern(pid, wkt, grund=db.grund, bearbeiter=db.benutzer.akteur)
        except ValueError as exc:
            raise schreiben.Unzulaessig(str(exc)) from exc
        erg["differenz_m2"] = round(float(neu["neu_m2"]) - float(daten["flaeche_m2"]), 2)
        erg["geaendert"].append("Fläche")
    if angaben:
        sd = PachtflaecheStatusService(db)
        preis = angaben.get("preis_pro_einheit_eur")
        try:
            erg["geaendert"] += sd.angaben_aendern(pid, angaben.get("los_bezeichnung") or "",
                                                   angaben.get("nutzungsart_code"), angaben.get("auflagen"),
                                                   db.grund, bearbeiter=db.benutzer.akteur,
                                                   preis_pro_einheit_eur=float(preis) if preis is not None else None)
        except ValueError as exc:
            if "Grund" in str(exc):  # der Fachdienst verlangt immer einen Grund (wie der Dialog im Plugin)
                from .paechter import BegruendungFehlt
                raise BegruendungFehlt("Für die Änderung der Losangaben ist eine Begründung vorgeschrieben.") from exc
            raise schreiben.Unzulaessig(str(exc)) from exc
    with db.get_cursor() as cur:
        erg.update(geometrie.ergebnis(cur, pid))
    erg["version"] = _stand(db, pid)["version"]
    return erg


# --- Erweitert: gemeinsame Grenze zweier Pachtflächen verschieben (Phase 3.3b, #347) -----------------------------
# Ein Stützpunkt auf der Grenze zur Nachbarfläche wird gezogen, die Nachbarfläche folgt. Im Plugin gibt es dafür nur
# das topologische Bearbeiten von QGIS. Regeln:
# - A (die bearbeitete Fläche) bleibt innerhalb von A_alt ∪ B_alt – über die gemeinsame Außengrenze hinaus wächst
#   keine der beiden (dafür gibt es „Umriss nachjustieren“).
# - B bekommt nur die Teile, die A abgibt *und* die an B grenzen; was A woanders abgibt (z. B. ein Außenpunkt nach
#   innen gezogen), wird frei. B verliert, was A neu überdeckt.
# - Gespeichert werden beide Flächen in einer Transaktion (zuerst die kleiner werdende), Konfliktschutz über beide
#   Versionen; Flächenprotokoll, Vorgang und Pachtzins je Fläche über die Trigger wie beim Bearbeiten.

#: so lang muss die gemeinsame Grenze mindestens sein (m); Toleranz für „gemeinsam“ (Digitalisierung)
GRENZE_MIN_M = 0.5
GRENZE_TOLERANZ_M = 0.05
#: kleinere Splitter (m²) fallen beim Neuberechnen weg
SPLITTER_M2 = 0.5


def nachbarn(db, pid: int) -> list[dict[str, Any]]:
    """Aktive Pachtflächen, die mit `pid` eine Grenze teilen – mit gemeinsamer Grenze und Version."""
    _stand(db, pid)
    with db.get_cursor() as cur:
        cur.execute("""
            WITH a AS (SELECT geom FROM pacht.pacht_flaeche WHERE id = %(pid)s)
            SELECT b.id, b.los_bezeichnung AS los, v.vertragsnummer, b.xmin::text AS version,
                   ROUND(b.flaeche_gis_m2::numeric, 2) AS flaeche_m2, ST_AsGeoJSON(b.geom, 3) AS g,
                   ST_AsGeoJSON(ST_Intersection(ST_Boundary(a.geom), ST_Buffer(ST_Boundary(b.geom), %(tol)s)), 3) AS grenze,
                   ROUND(ST_Length(ST_Intersection(ST_Boundary(a.geom), ST_Buffer(ST_Boundary(b.geom), %(tol)s)))::numeric, 1)
                     AS laenge_m
            FROM a, pacht.pacht_flaeche b JOIN pacht.vertrag v ON v.id = b.vertrag_id
            WHERE b.id <> %(pid)s AND b.aktiv AND b.geom && ST_Expand(a.geom, %(tol)s)
              AND ST_Length(ST_Intersection(ST_Boundary(a.geom), ST_Buffer(ST_Boundary(b.geom), %(tol)s))) > %(min)s
            ORDER BY v.vertragsnummer, b.los_bezeichnung;""",
                    {"pid": pid, "tol": GRENZE_TOLERANZ_M, "min": GRENZE_MIN_M})
        zeilen = cur.fetchall()
    return [{"id": r["id"], "los": r["los"], "vertragsnummer": r["vertragsnummer"], "version": r["version"],
             "flaeche_m2": float(r["flaeche_m2"] or 0), "geometrie": json.loads(r["g"]),
             "grenze": json.loads(r["grenze"]), "laenge_m": float(r["laenge_m"])} for r in zeilen]


def _grenze_rechnen(db, pid: int, nachbar_id: int, geometrie_neu: dict) -> tuple[str, str]:
    """(WKT A neu, WKT B neu) nach den Regeln oben."""
    if not isinstance(geometrie_neu, dict) or geometrie_neu.get("type") not in ("Polygon", "MultiPolygon"):
        raise schreiben.Unzulaessig("Bitte den Umriss der Pachtfläche übergeben.")
    if nachbar_id not in {n["id"] for n in nachbarn(db, pid)}:
        raise schreiben.Unzulaessig("Die gewählte Fläche grenzt nicht (mehr) an diese Pachtfläche.")
    try:
        with db.get_cursor() as cur:
            cur.execute(f"""
                WITH a AS (SELECT geom FROM pacht.pacht_flaeche WHERE id = %(a)s),
                     b AS (SELECT geom FROM pacht.pacht_flaeche WHERE id = %(b)s),
                     u AS (SELECT ST_Union(a.geom, b.geom) AS g FROM a, b),
                     an AS (SELECT ST_CollectionExtract(ST_Intersection({geometrie.GEOM_SQL.replace("%s", "%(g)s")},
                                                                         u.g), 3) AS g FROM u),
                     -- was A abgibt, zerlegt; an B grenzende Teile gehen an B
                     ab AS (SELECT (ST_Dump(ST_CollectionExtract(ST_Difference(a.geom, an.g), 3))).geom AS g FROM a, an),
                     bn AS (SELECT ST_Union(ARRAY[ST_CollectionExtract(ST_Difference(b.geom, an.g), 3)]
                                            || ARRAY(SELECT ab.g FROM ab, b WHERE ST_DWithin(ab.g, b.geom, %(tol)s)
                                                     AND ST_Area(ab.g) >= %(spl)s)) AS g FROM b, an)
                SELECT (SELECT ST_AsText(ST_Multi(ST_Union(d.geom))) FROM
                          (SELECT (ST_Dump(an.g)).geom FROM an) d WHERE ST_Area(d.geom) >= %(spl)s) AS a_wkt,
                       (SELECT ST_AsText(ST_Multi(ST_Union(d.geom))) FROM
                          (SELECT (ST_Dump(ST_CollectionExtract(ST_MakeValid(bn.g), 3))).geom FROM bn) d
                        WHERE ST_Area(d.geom) >= %(spl)s) AS b_wkt;""",
                        {"a": pid, "b": nachbar_id, "tol": GRENZE_TOLERANZ_M, "spl": SPLITTER_M2,
                         "g": json.dumps(geometrie_neu)})
            r = cur.fetchone()
    except Exception as exc:  # noqa: BLE001
        raise schreiben.Unzulaessig("Die Geometrie ist nicht lesbar.") from exc
    if not r["a_wkt"]:
        raise schreiben.Unzulaessig("Die Pachtfläche wäre danach leer.")
    if not r["b_wkt"]:
        raise schreiben.Unzulaessig("Die Nachbarfläche wäre danach leer.")
    return r["a_wkt"], r["b_wkt"]


def _grenze_setzen(db, pid: int, nachbar_id: int, a_wkt: str, b_wkt: str, grund: str) -> None:
    """Beide Umrisse setzen – zuerst die kleiner werdende Fläche (nie zwei Flächen zugleich über demselben Boden)."""
    from pachtkern.flaechen_protokoll import FlaechenProtokollService

    fp = FlaechenProtokollService(db)
    with db.get_cursor() as cur:
        cur.execute("SELECT ST_Area(ST_GeomFromText(%s, 25832)) < ST_Area(geom) AS kleiner FROM pacht.pacht_flaeche "
                    "WHERE id = %s;", (a_wkt, pid))
        a_zuerst = cur.fetchone()["kleiner"]
    reihe = [(pid, a_wkt), (nachbar_id, b_wkt)]
    for fid, wkt in (reihe if a_zuerst else reversed(reihe)):
        try:
            fp.geometrie_aendern(fid, wkt, grund=grund, bearbeiter=db.benutzer.akteur)
        except ValueError as exc:
            raise schreiben.Unzulaessig(str(exc)) from exc


def _flaeche(cur, fid: int) -> dict[str, Any]:
    cur.execute("""SELECT pf.id, pf.los_bezeichnung AS los, pf.vertrag_id, v.vertragsnummer,
                          ST_AsGeoJSON(pf.geom, 3) AS g FROM pacht.pacht_flaeche pf
                   JOIN pacht.vertrag v ON v.id = pf.vertrag_id WHERE pf.id = %s;""", (fid,))
    r = cur.fetchone()
    return {"id": r["id"], "los": r["los"], "vertragsnummer": r["vertragsnummer"], "vertrag_id": r["vertrag_id"],
            "geometrie": json.loads(r["g"]), **geometrie.ergebnis(cur, fid)}


def grenze_vorschau(db, pid: int, nachbar_id: int, geometrie_neu: dict) -> dict[str, Any]:
    """Folgen für beide Flächen und ihre Verträge: Probelauf über die Trigger, danach verworfen."""
    a_wkt, b_wkt = _grenze_rechnen(db, pid, nachbar_id, geometrie_neu)
    erg: dict[str, Any] = {}
    try:
        with db.get_cursor() as cur:
            vorher = [_flaeche(cur, pid), _flaeche(cur, nachbar_id)]
            vertraege_ = list(dict.fromkeys(f["vertrag_id"] for f in vorher))
            pacht_vorher = {vid: geometrie.jahrespacht(cur, vid) for vid in vertraege_}
            _grenze_setzen(db, pid, nachbar_id, a_wkt, b_wkt, "Prüfung vor dem Speichern")
            nachher = [_flaeche(cur, pid), _flaeche(cur, nachbar_id)]
            erg["flaechen"] = [
                {"id": n["id"], "los": n["los"], "vertragsnummer": n["vertragsnummer"], "geometrie": n["geometrie"],
                 "vorher_m2": v["flaeche_gis_m2"], "nachher_m2": n["flaeche_gis_m2"],
                 "differenz_m2": round(float(n["flaeche_gis_m2"] or 0) - float(v["flaeche_gis_m2"] or 0), 2),
                 "pachtzins_vorher": v["pachtzins_berechnet_eur"], "pachtzins_nachher": n["pachtzins_berechnet_eur"],
                 "flurstuecksbezuege": n["flurstuecksbezuege"]}
                for v, n in zip(vorher, nachher)]
            erg["vertraege"] = [
                {"vertragsnummer": pacht_vorher[vid]["vertragsnummer"],
                 "jahrespacht_vorher": pacht_vorher[vid]["jahrespacht_eur"],
                 "jahrespacht_nachher": geometrie.jahrespacht(cur, vid)["jahrespacht_eur"],
                 "flaeche_vorher_m2": pacht_vorher[vid]["flaeche_m2"],
                 "flaeche_nachher_m2": geometrie.jahrespacht(cur, vid)["flaeche_m2"]} for vid in vertraege_]
            raise geometrie.Probelauf
    except geometrie.Probelauf:
        pass
    erg["vertraege"] = [{k: (float(v) if hasattr(v, "is_finite") else v) for k, v in x.items()}
                        for x in erg["vertraege"]]
    return erg


def grenze_speichern(db, pid: int, nachbar_id: int, geometrie_neu: dict, version: str,
                     nachbar_version: str) -> dict[str, Any]:
    """Beide Flächen in einer Transaktion; Konfliktschutz über beide Versionen, Begründung wie beim Umriss."""
    for fid, v in ((pid, version), (nachbar_id, nachbar_version)):
        stand = _stand(db, fid)
        if not stand["aktiv"]:
            raise schreiben.Unzulaessig("Eine der beiden Pachtflächen ist beendet.")
        if v != stand["version"]:
            raise schreiben.Konflikt(stand["version"], [{"feld": "pachtflaeche", "ihr_wert": None, "basis": None,
                                                          "aktuell": None, "pachtflaeche_id": fid}],
                                     {"geometrie": stand["geometrie"], "pachtflaeche_id": fid})
    schreiben.begruendung_pruefen(db, "PACHTFLAECHE_GEOMETRIE")
    a_wkt, b_wkt = _grenze_rechnen(db, pid, nachbar_id, geometrie_neu)
    _grenze_setzen(db, pid, nachbar_id, a_wkt, b_wkt, db.grund)
    with db.get_cursor() as cur:
        flaechen = [_flaeche(cur, pid), _flaeche(cur, nachbar_id)]
    return {"flaechen": [{k: f[k] for k in ("id", "los", "vertragsnummer", "flaeche_gis_m2", "pachtzins_berechnet_eur")}
                         | {"version": _stand(db, f["id"])["version"]} for f in flaechen]}


# --- Pachtflächen-Aktionen (Phase 3.4, #336) ----------------------------------------------------------------------
# Beenden, wieder aktivieren, endgültig löschen, verschmelzen, einem anderen Vertrag zuordnen – über den Fachdienst
# des Plugins (`core/pachtflaeche_status.py`), jeweils mit Vorschau der Folgen und Grund (Protokoll, Vorgang).

def _json(wert: Any) -> Any:
    """Decimal → float, Datum → ISO-Text (rekursiv)."""
    if isinstance(wert, dict):
        return {k: _json(v) for k, v in wert.items()}
    if isinstance(wert, list):
        return [_json(v) for v in wert]
    if hasattr(wert, "is_finite"):
        return float(wert)
    if hasattr(wert, "isoformat"):
        return wert.isoformat()
    return wert


def _status_dienst(db):
    from pachtkern.pachtflaeche_status import PachtflaecheStatusService
    return PachtflaecheStatusService(db)


def _fachfehler(exc: ValueError) -> Exception:
    """ValueError des Fachdienstes → fehlende Begründung (422 mit Rückfrage) oder Unzulaessig (422)."""
    from .paechter import BegruendungFehlt
    if "Grund" in str(exc):
        return BegruendungFehlt("Für diese Aktion ist eine Begründung vorgeschrieben.")
    return schreiben.Unzulaessig(str(exc))


def _ids(ids: list) -> list[int]:
    try:
        return sorted({int(i) for i in ids or []})
    except (TypeError, ValueError) as exc:
        raise schreiben.Unzulaessig("Ungültige Pachtflächen.") from exc


def status_vorschau(db, ids: list, aktion: str) -> dict[str, Any]:
    from pachtkern.pachtflaeche_status import BEENDEN, LOESCHEN, REAKTIVIEREN
    if aktion not in (BEENDEN, REAKTIVIEREN, LOESCHEN):
        raise schreiben.Unzulaessig("Unbekannte Aktion.")
    try:
        return _json(_status_dienst(db).vorschau(_ids(ids), aktion))
    except ValueError as exc:
        raise _fachfehler(exc) from exc


def status_ausfuehren(db, ids: list, aktion: str, beendet_am: str | None = None,
                      neue_pauschalpacht: float | None = None) -> dict[str, Any]:
    from datetime import date

    status_vorschau(db, ids, aktion)  # prüft Aktion und Lose
    try:
        datum = date.fromisoformat(beendet_am) if beendet_am else None
    except ValueError as exc:
        raise schreiben.Unzulaessig("Ungültiges Datum.") from exc
    try:
        return _json(_status_dienst(db).ausfuehren(_ids(ids), aktion, db.grund, bearbeiter=db.benutzer.akteur,
                                                   beendet_am=datum, neue_pauschalpacht=neue_pauschalpacht))
    except ValueError as exc:
        raise _fachfehler(exc) from exc


def verschmelzen_vorschau(db, ids: list) -> dict[str, Any]:
    try:
        return _json(_status_dienst(db).verschmelzen_vorschau(_ids(ids)))
    except ValueError as exc:
        raise _fachfehler(exc) from exc


def verschmelzen(db, ids: list, fuehrend_id: int, los_bezeichnung: str | None = None) -> dict[str, Any]:
    try:
        return _json(_status_dienst(db).verschmelzen(_ids(ids), fuehrend_id, db.grund, bearbeiter=db.benutzer.akteur,
                                                     los_bezeichnung=los_bezeichnung))
    except ValueError as exc:
        raise _fachfehler(exc) from exc


def _vertrag_kurz(db, nummer: str) -> dict[str, Any]:
    v = vertraege.vertrag(db, nummer)
    return {"vertrag_id": v["id"], "vertragsnummer": v["vertragsnummer"], "paechter_name": v.get("paechter_name"),
            "pachtzins_pauschal_eur": _json(v.get("pachtzins_pauschal_eur")),
            "jahrespacht_eur": _json(v.get("jahrespacht_eur"))}


def vertrag_wechsel_vorschau(db, pid: int, ziel_nummer: str) -> dict[str, Any]:
    """Beide Verträge mit dem Betrag, der sich anpassen lässt (wie `ui/jahrespacht.jahrespacht_abfragen`): ohne
    Pachtzinsberechnung die Jahrespacht, sonst nur eine vorhandene Pauschalpacht."""
    try:
        alt = _status_dienst(db).los_angaben(pid)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
    if not alt["aktiv"]:
        raise schreiben.Unzulaessig("Beendete Pachtflächen lassen sich keinem anderen Vertrag zuordnen.")
    berechnet = pachtzins_berechnet(db)
    bisher, ziel = _vertrag_kurz(db, alt["vertragsnummer"]), _vertrag_kurz(db, ziel_nummer)
    if ziel["vertrag_id"] == bisher["vertrag_id"]:
        raise schreiben.Unzulaessig("Bitte einen anderen Vertrag wählen.")
    for v in (bisher, ziel):
        v["anpassbar"] = not berechnet or v["pachtzins_pauschal_eur"] is not None
    return {"los": _json(alt), "pachtzins_berechnet": berechnet,
            "betrag_bezeichnung": "Pauschalpacht" if berechnet else "Jahrespacht", "vertraege": [bisher, ziel]}


def vertrag_wechseln(db, pid: int, ziel_nummer: str, weiterverpachten_zum: str | None = None,
                     pacht_neu: dict | None = None) -> dict[str, Any]:
    """Los einem anderen Vertrag zuordnen; `pacht_neu`: {Vertragsnummer: neuer Betrag | None (keine Angabe)}."""
    from datetime import date

    info = vertrag_wechsel_vorschau(db, pid, ziel_nummer)
    try:
        datum = date.fromisoformat(weiterverpachten_zum) if weiterverpachten_zum else None
    except ValueError as exc:
        raise schreiben.Unzulaessig("Ungültiges Datum.") from exc
    betraege: dict[int, Any] = {}
    for nummer, betrag in (pacht_neu or {}).items():
        v = next((x for x in info["vertraege"] if x["vertragsnummer"] == nummer), None)
        if not v or not v["anpassbar"]:
            raise schreiben.Unzulaessig(f"Für Vertrag {nummer} lässt sich der Betrag hier nicht anpassen.")
        if betrag is not None and (not isinstance(betrag, (int, float)) or betrag < 0):
            raise schreiben.Unzulaessig("Der Betrag muss eine Zahl ab 0 sein.")
        betraege[v["vertrag_id"]] = None if betrag is None or (betrag == 0 and not info["pachtzins_berechnet"]) \
            else round(float(betrag), 2)
    try:
        return _json(_status_dienst(db).vertrag_wechseln(pid, info["vertraege"][1]["vertrag_id"], db.grund,
                                                         bearbeiter=db.benutzer.akteur, weiterverpachten_zum=datum,
                                                         pacht_neu=betraege))
    except ValueError as exc:
        raise _fachfehler(exc) from exc
