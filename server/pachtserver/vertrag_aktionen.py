"""
Verträge kopieren, vervielfältigen und zusammenführen, Klon-Kennzeichen (Phase 2.5, #306) – über die Fachdienste
des Plugins (core/vertrag_kopie.py, core/zusammenfuehrung.py).

- Kopie (1 → 1): Pachtflächen umhängen (Folgevertrag), kopieren oder weglassen; Dokumente übertragen.
- Vervielfältigung (1 → n, höchstens 200): je neuer Vertrag ein Pächter, ohne Pachtflächen.
- Neue Verträge tragen das Kennzeichen „Klon – noch zu prüfen“ (Ⓚ); „Prüfung abgeschlossen“ nimmt es weg.
- Zusammenführen: Verträge desselben Pächters in einen Zielvertrag; die Quellverträge werden gelöscht.
  Lagepläne der Quellverträge in der Dateiablage werden über die Pfadzuordnung erst nach dem Bestätigen gelöscht.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from pachtkern import vertrag_kopie as vk
from pachtkern.zusammenfuehrung import ZusammenfuehrungService

from . import schreiben
from .paechter import BegruendungFehlt
from .vertraege import vertrag


def _fehler(exc: ValueError):
    if "Grund" in str(exc) or "Begründung" in str(exc):
        return BegruendungFehlt(str(exc))
    return schreiben.Unzulaessig(str(exc))


def kopie_vorgaben(db, nummer: str, anzahl: int = 1) -> dict[str, Any]:
    v = vertrag(db, nummer)
    svc = vk.VertragKopieService(db)
    u = svc.ursprung(v["id"])
    gewaehlt = set(svc.felder())
    return {"ursprung": {"vertragsnummer": u["vertragsnummer"], "paechter_id": u["paechter_id"],
                         "paechter_name": u["paechter_name"], "pachtbeginn": u["pachtbeginn"],
                         "lose": len(u["lose"]), "hat_vertragstext": u["hat_vertragstext"]},
            "felder": [{"code": f.code, "titel": f.titel, "hinweis": f.hinweis, "gewaehlt": f.code in gewaehlt}
                       for f in vk.FELDER],
            "flaechen": [{"code": k, "titel": t} for k, t in vk.FLAECHEN_TEXT.items()],
            "status": vk.STATUS, "dokumente": svc.dokumente(v["id"]),
            "nummern": svc.nummern(v["id"], max(1, min(int(anzahl), vk.MAX_VERTRAEGE))),
            "max": vk.MAX_VERTRAEGE}


def kopieren(db, nummer: str, neue: list[dict], felder: list[str], flaechen: str, status: str,
             pachtbeginn: str | None, pruefen: bool, dokument_arten: list[str]) -> list[str]:
    v = vertrag(db, nummer)
    try:
        beginn = date.fromisoformat(pachtbeginn) if pachtbeginn else None
    except ValueError as exc:
        raise schreiben.Unzulaessig("Ungültiges Datum.") from exc
    try:
        vk.VertragKopieService(db).erstellen(v["id"], neue, felder, flaechen, status, beginn, pruefen,
                                             db.benutzer.akteur, dokument_arten or None)
    except ValueError as exc:
        raise _fehler(exc) from exc
    return [str(n["vertragsnummer"]).strip() for n in neue]


def pruefung_abschliessen(db, nummer: str, erledigt: bool) -> None:
    v = vertrag(db, nummer)
    svc = vk.VertragKopieService(db)
    if v["id"] not in svc.kennzeichen():
        raise schreiben.Unzulaessig("Der Vertrag ist keine Kopie.")
    if erledigt:
        svc.pruefung_abschliessen([v["id"]], db.benutzer.akteur)
    else:
        svc.als_klon_markieren(v["id"])


def zusammenfuehren_vorgaben(db, nummer: str) -> dict[str, Any]:
    from pachtkern.dokumente import pachtzins_berechnet

    v = vertrag(db, nummer)
    kandidaten = ZusammenfuehrungService(db).kandidaten(v["paechter_id"])
    return {"ziel_id": v["id"], "kandidaten": kandidaten, "pachtzins_berechnet": pachtzins_berechnet(db)}


def _ids(db, ziel: str, quellen: list[str]) -> tuple[int, list[int]]:
    return vertrag(db, ziel)["id"], [vertrag(db, q)["id"] for q in quellen]


def zusammenfuehren_pruefen(db, ziel: str, quellen: list[str]) -> dict[str, Any]:
    from pachtkern.dokumente import pachtzins_berechnet

    svc = ZusammenfuehrungService(db)
    ziel_id, quell_ids = _ids(db, ziel, quellen)
    p = svc.pruefe(ziel_id, quell_ids)
    beteiligt = [k for k in svc.kandidaten(vertrag(db, ziel)["paechter_id"]) if k["id"] in [ziel_id] + quell_ids]
    optionen = svc.pauschal_optionen(beteiligt, pachtzins_berechnet(db))
    return {"fehler": p.fehler, "warnungen": p.warnungen,
            "pauschal": [{"titel": t, "wert": float(w) if w is not None else None} for t, w in optionen]}


def zusammenfuehren(db, ziel: str, quellen: list[str], pauschalpacht: float | None, zuordnung: str) -> dict[str, Any]:
    from .dokumente import WebStammdaten

    ziel_id, quell_ids = _ids(db, ziel, quellen)
    # Lagepläne der Quellverträge in der Dateiablage entfernt der Kern über WebStammdaten: nur unter der Freigabe
    # (Pfadzuordnung), erst nach dem Bestätigen (#6)
    try:
        erg = ZusammenfuehrungService(db, WebStammdaten(db, zuordnung)).fuehre_zusammen(
            ziel_id, quell_ids, Decimal(str(pauschalpacht)) if pauschalpacht is not None else None, db.benutzer.akteur)
    except ValueError as exc:
        raise _fehler(exc) from exc
    return erg
