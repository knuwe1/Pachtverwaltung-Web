"""
Flurstücke (Phase 1.4, #286): Suche mit der Syntax des Plugins (core/flurstueck_suche.py: Nummer, Flur, Gemarkung,
Kennzeichen, Eigentümer; mehrere Teile mit „;“) und Detail mit Losen/Verträgen und Gliederung.
"""
from __future__ import annotations

from typing import Any

from pachtkern import flurstueck_suche
from pachtkern.repository import PachtRepository

from . import listen

GEOMETRIE = ("wkb_geometry", "geom", "geometrie", "wkt")


def _ohne_geometrie(z):
    """Geometrien (auch verschachtelt, z. B. in der Gliederung) weglassen – die Karte holt sie als Kacheln."""
    if isinstance(z, dict):
        return {k: _ohne_geometrie(v) for k, v in z.items() if k not in GEOMETRIE}
    if isinstance(z, list):
        return [_ohne_geometrie(x) for x in z]
    return z


def suche(db, text: str) -> dict[str, Any]:
    if not text.strip():
        return {"treffer": [], "nicht_gefunden": [], "beschreibung": "", "eindeutig": False, "begrenzt": False}
    erg = flurstueck_suche.suche(PachtRepository(db), text)
    return {"treffer": [_ohne_geometrie(t) for t in erg.treffer], "nicht_gefunden": erg.nicht_gefunden,
            "beschreibung": erg.beschreibung, "eindeutig": erg.eindeutig and len(erg.treffer) == 1,
            "begrenzt": erg.begrenzt}


def detail(db, gml_id: str) -> dict[str, Any]:
    with db.get_cursor() as cur:
        cur.execute("""SELECT *, ST_XMin(wkb_geometry) AS x0, ST_YMin(wkb_geometry) AS y0,
                              ST_XMax(wkb_geometry) AS x1, ST_YMax(wkb_geometry) AS y1
                       FROM public.v_alkis_flurstuecke_aktuell WHERE gml_id = %s;""", (gml_id,))
        r = cur.fetchone()
    if not r:
        raise listen.HTTPException(404, "Flurstück nicht gefunden.")
    f = _ohne_geometrie(dict(r))
    f["ausdehnung"] = [f.pop("x0"), f.pop("y0"), f.pop("x1"), f.pop("y1")]
    f["lose"] = [_ohne_geometrie(z) for z in PachtRepository(db).find_vertraege_fuer_flurstuecke(gml_ids=[gml_id])]
    try:
        from pachtkern.gliederung import GliederungService

        f["gliederung"] = _ohne_geometrie(GliederungService(db).uebersicht(gml_id))
    except Exception:  # noqa: BLE001 – Gliederung optional (nicht geteilt oder Schema älter)
        f["gliederung"] = None
    return f
