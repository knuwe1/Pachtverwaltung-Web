"""
Globale Suche (Phase 1.5, #287): ein Suchfeld für Verträge (Nummer, Pächter, Aktenzeichen, Flurstücke der Lose),
Pächter (Name, Nummer, Ort, Betriebsnummer …) und Flurstücke (Syntax des Plugins: Nummer, Flur, Gemarkung,
Kennzeichen). Je Gruppe wenige Treffer, die besten zuerst; Sprungziel ergibt sich aus Art und Schlüssel.
"""
from __future__ import annotations

import re
from typing import Any

from pachtkern import flurstueck_suche
from pachtkern.repository import PachtRepository
from pachtkern.vertrag_sortierung import _wort

from . import paechter as paechterdienst

JE_GRUPPE = 6
MINDESTLAENGE = 2


def _rang_vertrag(v: dict, text: str) -> tuple:
    nr, t = _wort(v["vertragsnummer"]), _wort(text)
    return (0 if nr == t else 1 if nr.startswith(t) else 2 if t in nr else 3, v["vertragsnummer"])


def _grund_vertrag(v: dict, text: str) -> str:
    t = _wort(text)
    if t in _wort(v["vertragsnummer"]):
        return ""
    if t in _wort(v.get("paechter_name") or ""):
        return "Pächter"
    if t in _wort(v.get("aktenzeichen") or ""):
        return f"Aktenzeichen {v['aktenzeichen']}"
    return "Flurstück"


def suche(db, text: str, je_gruppe: int = JE_GRUPPE) -> dict[str, Any]:
    text = text.strip()
    erg: dict[str, Any] = {"text": text, "vertraege": [], "paechter": [], "flurstuecke": [], "dokumente": [], "mehr": {}}
    if len(text) < MINDESTLAENGE:
        return erg

    vertraege = [v for v in PachtRepository(db).list_vertraege(search_text=text) if v.get("ist_aktuelle_version", True)]
    vertraege.sort(key=lambda v: _rang_vertrag(v, text))
    erg["vertraege"] = [{"vertragsnummer": v["vertragsnummer"], "paechter_name": v.get("paechter_name"),
                         "status": v["status"], "grund": _grund_vertrag(v, text)} for v in vertraege[:je_gruppe]]
    erg["mehr"]["vertraege"] = max(0, len(vertraege) - je_gruppe)

    p = paechterdienst.liste(db, text, "alle", "name", 1, je_gruppe)  # ohne Bankverbindung
    erg["paechter"] = [{"id": x["id"], "name": x["name"], "partei_nr": x["partei_nr"], "ort": x.get("ort"),
                        "aktiv": x["aktiv"]} for x in p["eintraege"]]
    erg["mehr"]["paechter"] = max(0, p["gesamt"] - je_gruppe)

    # Flurstücke nur bei Angaben mit Ziffern (Nummer, Flur, Kennzeichen) – reiner Text sucht sonst Eigentümer
    if re.search(r"\d", text):
        f = flurstueck_suche.suche(PachtRepository(db), text)
        erg["flurstuecke"] = [{"gml_id": t["gml_id"], "nummer": t["flurstuecksnummer_kurz"], "flur": t.get("flurnummer"),
                               "gemarkung": t.get("gemarkung_name") or t.get("gemarkungsnummer")}
                              for t in f.treffer[:je_gruppe]]
        erg["mehr"]["flurstuecke"] = max(0, len(f.treffer) - je_gruppe)

    # Dokumente: Volltext im erkannten Text (#308) – erst ab 3 Zeichen, sonst trifft fast alles
    if len(text) >= 3:
        from .dokumente import suche as dokumentsuche

        try:
            d = dokumentsuche(db, text, je_gruppe)
            erg["dokumente"] = [{"id": t["id"], "titel": t["titel"] or t["dateiname"], "art": t["art"],
                                 "vertragsnummer": t["vertragsnummer"], "auszug": t["auszug"]} for t in d["treffer"]]
            erg["mehr"]["dokumente"] = max(0, d["gesamt"] - je_gruppe)
        except Exception:  # noqa: BLE001 – Datenbank ohne Volltext (vor Migration 0007)
            pass
    return erg
