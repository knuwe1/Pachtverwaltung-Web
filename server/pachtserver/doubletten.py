"""
Pächter-Doubletten (Phase 2.3, #304) über den Fachdienst des Plugins (core/paechter_doubletten.py, #254):

- **Suchlauf** als Hintergrundaufgabe „paechter_doubletten“; das Ergebnis bleibt am Auftrag.
- **Arbeitsliste** für alle mit Recht `bearbeiten`: das Ergebnis des jüngsten Suchlaufs der Kommune, laufend
  bereinigt – Paare mit gelöschten Pächtern und als „keine Doublette“ markierte fallen heraus.
- **Vergleich, Vorschau, Vereinigen, keine Doublette** wie im Dialog des Plugins; Begründung aus der Anfrage.
  Bankverbindung nur mit Recht `bankverbindung_sehen` (sonst weder angezeigt noch übernommen).
"""
from __future__ import annotations

from typing import Any

from pachtkern import paechter_doubletten as pd

from . import auftraege, listen, schreiben
from .bankdaten import BANK
from .paechter import BegruendungFehlt

ART = "paechter_doubletten"


def _kurz(p: dict) -> dict:
    return {"id": p["id"], "name": p["name"], "partei_nr": p.get("partei_nr"), "ort": p.get("ort"),
            "aktiv": p.get("aktiv", True), "vertraege": p.get("vertraege", 0)}


@auftraege.aufgabe(ART, "Pächter-Doubletten suchen", "bearbeiten",
                   parameter={"schwelle": (int, float), "nur_aktive": bool})
def suchlauf(db, parameter: dict, fortschritt: auftraege.Fortschritt) -> dict:
    if fortschritt(0, 2, "Pächter werden verglichen …") is False:
        raise auftraege.Abgebrochen
    schwelle = max(0.5, min(float(parameter.get("schwelle", pd.SCHWELLE)), 1.0))  # sonst fast alle Paare
    kandidaten = pd.PaechterDoublettenService(db).suchen(schwelle, bool(parameter.get("nur_aktive", False)))
    fortschritt(2, 2, f"{len(kandidaten)} mögliche Doubletten")
    return {"schwelle": schwelle, "anzahl": len(kandidaten),
            "kandidaten": [{"a": _kurz(k.a), "b": _kurz(k.b), "aehnlichkeit": k.aehnlichkeit, "gruende": k.gruende}
                           for k in kandidaten]}


def arbeitsliste(db) -> dict[str, Any]:
    with db.get_cursor() as cur:
        cur.execute("SELECT id, status, ergebnis, angelegt_akteur, beendet_am, angelegt_am FROM pacht_job.auftrag "
                    "WHERE art = %s ORDER BY id DESC LIMIT 1;", (ART,))
        letzter = cur.fetchone()
        cur.execute("SELECT id, aktiv FROM pacht.partei;")
        vorhanden = {r["id"]: r["aktiv"] for r in cur.fetchall()}
    if not letzter:
        return {"stand": None, "laeuft": False, "kandidaten": []}
    if letzter["status"] != "fertig":
        laeuft = letzter["status"] in ("wartend", "laeuft")
        # bis der neue Lauf fertig ist, gilt das Ergebnis des letzten erfolgreichen
        with db.get_cursor() as cur:
            cur.execute("SELECT id, ergebnis, angelegt_akteur, beendet_am FROM pacht_job.auftrag "
                        "WHERE art = %s AND status = 'fertig' ORDER BY id DESC LIMIT 1;", (ART,))
            fertig = cur.fetchone()
        if not fertig:
            return {"stand": None, "laeuft": laeuft, "auftrag_id": letzter["id"], "kandidaten": []}
        letzter = dict(fertig, laeuft=laeuft, auftrag_id=letzter["id"])
    ausgeschlossen = pd.PaechterDoublettenService(db).keine_doubletten()
    # seit dem Suchlauf vereinigte Quell-Pächter (deaktiviert statt gelöscht) – laut Vorgang „Pächter vereinigt“
    with db.get_cursor() as cur:
        cur.execute("""SELECT DISTINCT q::int AS id FROM pacht.vorgang_aktion a,
                              jsonb_array_elements_text(a.details -> 'quell_ids') q
                       WHERE a.aktion = 'PAECHTER_VEREINIGT' AND a.zeitpunkt >= %s;""", (letzter["beendet_am"],))
        aufgegangen = {r["id"] for r in cur.fetchall()}
    kandidaten = []
    for k in (letzter["ergebnis"] or {}).get("kandidaten", []):
        a, b = k["a"]["id"], k["b"]["id"]
        if (a in vorhanden and b in vorhanden and (min(a, b), max(a, b)) not in ausgeschlossen
                and not {a, b} & aufgegangen):
            k["a"]["aktiv"], k["b"]["aktiv"] = vorhanden[a], vorhanden[b]
            kandidaten.append(k)
    return {"stand": letzter["beendet_am"], "von": letzter["angelegt_akteur"], "laeuft": letzter.get("laeuft", False),
            "auftrag_id": letzter.get("auftrag_id", letzter["id"]), "kandidaten": kandidaten,
            "erledigt": len((letzter["ergebnis"] or {}).get("kandidaten", [])) - len(kandidaten)}


def vergleich(db, ids: list[int], bank: bool) -> dict[str, Any]:
    svc = pd.PaechterDoublettenService(db)
    parteien = svc.parteien(sorted(set(ids)))
    if len(parteien) < 2:
        raise listen.HTTPException(404, "Mindestens einer der Pächter existiert nicht mehr.")
    felder = [(k, t) for k, t in pd.FELDER if bank or k not in BANK]
    ziel = svc.vorschlag_ziel(parteien)
    quellen = [p for p in parteien if p["id"] != ziel]
    vorschlag = svc.werte_vorschlag(next(p for p in parteien if p["id"] == ziel), quellen)
    return {"felder": [{"name": k, "titel": t} for k, t in felder],
            "parteien": [{**_kurz(p), **{k: p.get(k) for k, _t in felder}} for p in parteien],
            "ziel_vorschlag": ziel, "werte_vorschlag": {k: vorschlag.get(k, "") for k, _t in felder},
            "begruendung_pflicht": svc._grund_pflicht()}


def vorschau(db, ziel: int, quellen: list[int]) -> dict[str, Any]:
    return pd.PaechterDoublettenService(db).vorschau(ziel, quellen)


def keine_doublette(db, a: int, b: int) -> None:
    try:
        pd.PaechterDoublettenService(db).keine_doublette(a, b, db.benutzer.akteur)
    except ValueError as exc:
        raise schreiben.Unzulaessig(str(exc)) from exc


def vereinigen(db, ziel: int, quellen: list[int], werte: dict, behandlung: str, bank: bool) -> dict[str, Any]:
    werte = {k: v for k, v in (werte or {}).items() if bank or k not in BANK}
    try:
        return pd.PaechterDoublettenService(db).vereinigen(ziel, quellen, werte, behandlung.upper(), db.grund,
                                                           db.benutzer.akteur)
    except ValueError as exc:
        if "Begründung" in str(exc):
            raise BegruendungFehlt(str(exc)) from exc
        raise schreiben.Unzulaessig(str(exc)) from exc
