"""
Einheitliche Listen der API (Phase 1, #283): Seite, Seitengröße, Sortierung, Gesamtzahl.

Antwortform jeder Liste:  {"eintraege": [...], "gesamt": n, "seite": s, "groesse": g, "seiten": k, "sortierung": "…"}
Sortierung: Spaltenname, absteigend mit vorangestelltem „-“ (z. B. „-pachtende“). Texte nach DIN 5007 (ä wie a),
Nummern natürlich (PV-2 vor PV-10), leere Werte immer zuletzt.
"""
from __future__ import annotations

import math
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Iterable

from fastapi import HTTPException

from pachtkern.vertrag_sortierung import _natuerlich, _wort

GROESSE_STANDARD, GROESSE_MAX = 50, 500


def _schluessel(wert: Any) -> tuple:
    if wert is None or wert == "":
        return (1,)
    if isinstance(wert, bool):
        return (0, 0, int(wert))
    if isinstance(wert, (int, float, Decimal)):
        return (0, 1, float(wert))
    if isinstance(wert, (date, datetime)):
        return (0, 2, wert.isoformat())
    return (0, 3, _natuerlich(_wort(wert)))


def sortiere(eintraege: list[dict], sortierung: str, erlaubt: Iterable[str]) -> list[dict]:
    spalte = sortierung.lstrip("-")
    if spalte not in set(erlaubt):
        raise HTTPException(400, f"Nach „{spalte}“ kann nicht sortiert werden.")
    absteigend = sortierung.startswith("-")
    gefuellt = [e for e in eintraege if e.get(spalte) not in (None, "")]
    leer = [e for e in eintraege if e.get(spalte) in (None, "")]
    gefuellt.sort(key=lambda e: _schluessel(e.get(spalte)), reverse=absteigend)
    return gefuellt + leer  # leere Werte immer zuletzt


def seite(eintraege: list[dict], nummer: int, groesse: int, sortierung: str = "") -> dict:
    if nummer < 1 or not 1 <= groesse <= GROESSE_MAX:
        raise HTTPException(400, f"Seite ab 1, Seitengröße 1 bis {GROESSE_MAX}.")
    gesamt = len(eintraege)
    start = (nummer - 1) * groesse
    return {"eintraege": eintraege[start:start + groesse], "gesamt": gesamt, "seite": nummer, "groesse": groesse,
            "seiten": max(1, math.ceil(gesamt / groesse)), "sortierung": sortierung}
