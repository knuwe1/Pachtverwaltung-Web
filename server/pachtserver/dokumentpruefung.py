"""
Dokumentprüfung im Web (Phase 2.8, #309) über den Fachdienst des Plugins (core/dokument_pruefung.py): die abgelegten
Vertragsscans und sonstigen Dokumente noch einmal lesen und mit ihrem Vertrag vergleichen.

- Prüfen läuft als Hintergrundaufgabe `dokumente_pruefen` (alle Verträge oder einer). Das Ergebnis wird – wie
  „Als Aufgabe speichern“ im Plugin – sofort als **Prüfliste an einer neuen Aufgabe** gespeichert
  (pacht.aufgabe_pruefliste) und ist damit eine Arbeitsliste für alle; Plugin und Web lesen dieselbe Liste.
- Beim Öffnen wird die Liste gegen den aktuellen Stand neu bewertet (nur Datenbank, ohne die PDFs erneut zu lesen).
- Haken, Notiz und Korrekturen (neu zuordnen, Art ändern, Pächter des Vertrags ändern, einzeln neu lesen) ändern je
  nur **einen Eintrag** der gespeicherten Liste unter Zeilensperre – parallel Arbeitende überschreiben sich nicht.
"""
from __future__ import annotations

import json
import os
from datetime import date, datetime
from typing import Any

from psycopg2.extras import Json

from pachtkern import aufgaben as au
from pachtkern import dokument_pruefung as dp
from pachtkern import ordner_import as oi
from pachtkern.aufgaben import AufgabenService
from pachtkern.dokumente import DokumentService
from pachtkern.vertragsscan import VertragsscanService

from . import auftraege, listen, schreiben
from .dokumente import WebStammdaten, _inhalt_lesen

ART = "dokumente_pruefen"


class _Dokumente(DokumentService):
    """Inhalt über die Pfadzuordnung des Servers lesen (Dateiablage mit Pfaden der Arbeitsplätze)."""

    def __init__(self, db, zuordnung: str):
        super().__init__(db, WebStammdaten(db, zuordnung))
        self._zuordnung = zuordnung

    def read_inhalt(self, dokument_id: int) -> bytes:
        return _inhalt_lesen(self.db, dokument_id, self._zuordnung)


def _dienst(db) -> dp.DokumentPruefungService:
    dokumente = _Dokumente(db, os.environ.get("PACHT_ABLAGE_ZUORDNUNG", ""))
    ordner = oi.OrdnerImportService(db, dokumente, VertragsscanService(db, dokumente))
    return dp.DokumentPruefungService(db, dokumente, ordner)


def _zahlen(befunde) -> dict[str, int]:
    return {s: sum(1 for b in befunde if b.status == s) for s in dp.STATUS_TEXT}


# --- Prüfen (Hintergrundaufgabe) -------------------------------------------------------------------------------------
@auftraege.aufgabe(ART, "Dokumente der Verträge prüfen", "bearbeiten", parameter={"vertragsnummer": str})
def pruefen(db, parameter: dict, fortschritt: auftraege.Fortschritt) -> dict:
    """Alle Verträge oder `parameter.vertragsnummer`; legt eine Aufgabe mit der Prüfliste an."""
    svc = _dienst(db)
    umfang = None
    if parameter.get("vertragsnummer"):
        with db.get_cursor() as cur:
            cur.execute("SELECT id, vertragsnummer FROM pacht.vertrag WHERE vertragsnummer = %s;",
                        (parameter["vertragsnummer"],))
            v = cur.fetchone()
        if not v:
            raise ValueError("Den Vertrag gibt es nicht.")
        umfang = {"vertrag_id": v["id"], "vertragsnummer": v["vertragsnummer"]}
    befunde, abgebrochen = svc.pruefen([umfang["vertrag_id"]] if umfang else None, fortschritt, ocr=True)
    if abgebrochen:
        raise auftraege.Abgebrochen
    if not befunde:
        return {"aufgabe_id": None, "anzahl": 0, "zahlen": _zahlen([])}
    n = _zahlen(befunde)
    text = f"Vertrag {umfang['vertragsnummer']}" if umfang else "alle Verträge"
    aufgabe_id = AufgabenService(db).speichern({
        "titel": f"Dokumentprüfung vom {date.today():%d.%m.%Y}" + (f" – {umfang['vertragsnummer']}" if umfang else ""),
        "beschreibung": f"Prüfliste der Vertragsdokumente ({text}): {len(befunde)} Dokument(e), "
                        f"{n[dp.ABWEICHUNG]} mit Abweichung, {n[dp.UNKLAR]} unklar, {n[dp.NICHT_PRUEFBAR]} nicht prüfbar.",
        "bezug": au.OHNE, "vertrag_id": umfang["vertrag_id"] if umfang else None,
    }, db.benutzer.akteur)
    svc.pruefliste_speichern(aufgabe_id, svc.snapshot(befunde, umfang), db.benutzer.akteur)
    return {"aufgabe_id": aufgabe_id, "anzahl": len(befunde), "zahlen": n}


# --- Lesen ----------------------------------------------------------------------------------------------------------
def uebersicht(db, mit_abgeschlossenen: bool) -> list[dict[str, Any]]:
    return [{k: (v.isoformat() if isinstance(v, (date, datetime)) else v) for k, v in r.items()}
            for r in _dienst(db).prueflisten(mit_abgeschlossenen)]


def _befund_json(b: dp.Befund) -> dict[str, Any]:
    d = b.dokument
    return {
        "dokument_id": d["id"], "titel": d.get("titel"), "dateiname": d.get("dateiname"), "art": d.get("art"),
        "art_text": dp.ART_NAME.get(d.get("art"), d.get("art")), "version": d.get("version"),
        "ist_aktiv": d.get("ist_aktiv"), "vertragsnummer": d.get("vertragsnummer"),
        "paechter_name": d.get("paechter_name"), "status": b.status, "status_text": dp.STATUS_TEXT[b.status],
        "art_erkannt": oi.ART_TEXT.get(b.art_erkannt) if b.art_erkannt else None,
        "paechter_erkannt": b.paechter_text, "flurstueck_erkannt": b.flurstueck_text,
        "abweichungen": b.abweichungen, "hinweise": b.hinweise,
        "vorschlag": {"text": b.vorschlag_text, "vertragsnummer": b.vorschlag_nummer or None, "art": b.vorschlag_art,
                      "art_text": dp.ART_NAME.get(b.vorschlag_art) if b.vorschlag_art else None,
                      "paechter_id": b.vorschlag_paechter_id, "paechter_neu": bool(b.vorschlag_paechter_neu),
                      "paechter_name": b.vorschlag_paechter_name or None} if b.hat_vorschlag else None,
        "erledigt": b.erledigt, "notiz": b.notiz, "verlauf": b.verlauf,
    }


def lesen(db, aufgabe_id: int) -> dict[str, Any]:
    svc = _dienst(db)
    info = svc.pruefliste_laden(aufgabe_id)
    if info is None:
        raise listen.HTTPException(404, "An dieser Aufgabe ist keine Prüfliste gespeichert.")
    befunde, entfallen = svc.aus_snapshot(info["daten"])
    daten = info["daten"]
    return {
        "aufgabe_id": aufgabe_id, "titel": info["titel"], "status": info["status"],
        "abgeschlossen": info["erledigt_am"] is not None, "geprueft_am": daten.get("geprueft_am"),
        "umfang": daten.get("umfang"), "gespeichert_am": info["gespeichert_am"].isoformat(),
        "gespeichert_von": info["gespeichert_von"], "zahlen": _zahlen(befunde),
        "offen": sum(1 for b in befunde if not b.erledigt),
        "befunde": [_befund_json(b) for b in befunde],
        "entfallen": [{"dokument_id": e["dokument_id"], "titel": e.get("titel"),
                       "vertragsnummer": e.get("vertragsnummer")} for e in entfallen],
    }


# --- Bearbeiten -----------------------------------------------------------------------------------------------------
def _eintrag(db, aufgabe_id: int, dokument_id: int, aendern) -> None:
    """Einen Eintrag der gespeicherten Liste ändern – unter Zeilensperre, die übrigen bleiben, wie sie sind."""
    with db.get_cursor() as cur:
        cur.execute("SELECT l.daten, a.erledigt_am FROM pacht.aufgabe_pruefliste l JOIN pacht.aufgabe a "
                    "ON a.id = l.aufgabe_id WHERE l.aufgabe_id = %s FOR UPDATE OF l;", (aufgabe_id,))
        r = cur.fetchone()
        if not r:
            raise listen.HTTPException(404, "An dieser Aufgabe ist keine Prüfliste gespeichert.")
        if r["erledigt_am"]:
            raise schreiben.Unzulaessig("Die Aufgabe ist abgeschlossen – die Prüfliste lässt sich nicht mehr ändern.")
        daten = r["daten"] if isinstance(r["daten"], dict) else json.loads(r["daten"])
        e = next((x for x in daten.get("befunde") or [] if int(x["dokument_id"]) == dokument_id), None)
        if e is None:
            raise listen.HTTPException(404, "Das Dokument steht nicht in dieser Prüfliste.")
        aendern(e)
        cur.execute("UPDATE pacht.aufgabe_pruefliste SET daten = %s, gespeichert_am = now(), gespeichert_von = %s "
                    "WHERE aufgabe_id = %s;", (Json(daten), db.benutzer.akteur, aufgabe_id))


def _vermerken(e: dict, text: str, akteur: str) -> None:
    e.setdefault("verlauf", []).append(f"{datetime.now():%d.%m.%Y %H:%M} {akteur}: {text}")


def markieren(db, aufgabe_id: int, dokument_id: int, erledigt: bool | None, notiz: str | None) -> dict[str, Any]:
    def aendern(e):
        if erledigt is not None:
            e["erledigt"] = bool(erledigt)
        if notiz is not None:
            e["notiz"] = notiz.strip()[:2000]
    _eintrag(db, aufgabe_id, dokument_id, aendern)
    return lesen(db, aufgabe_id)


def _vertrag_id(db, nummer: str) -> int:
    with db.get_cursor() as cur:
        cur.execute("SELECT id FROM pacht.vertrag WHERE vertragsnummer = %s;", (nummer,))
        r = cur.fetchone()
    if not r:
        raise schreiben.Unzulaessig(f"Den Vertrag {nummer} gibt es nicht.")
    return r["id"]


def korrigieren(db, aufgabe_id: int, dokument_id: int, aktion: str, daten: dict) -> dict[str, Any]:
    """`zuordnen` {vertragsnummer}, `art` {art}, `paechter` {paechter_id | neu: true}, `neu_lesen`."""
    from .paechter import BegruendungFehlt

    svc, akteur = _dienst(db), db.benutzer.akteur
    lesen(db, aufgabe_id)  # gibt es die Liste?
    try:
        if aktion == "zuordnen":
            r = svc.neu_zuordnen(dokument_id, _vertrag_id(db, str(daten.get("vertragsnummer") or "").strip()), akteur)
            text = f"neu zugeordnet: {r['von']} → {r['nach']}"
        elif aktion == "art":
            r = svc.art_aendern(dokument_id, str(daten.get("art") or ""), akteur)
            text = f"Art geändert: {r['von']} → {r['nach']}"
        elif aktion == "paechter":
            b = next((x for x in svc.aus_snapshot(svc.pruefliste_laden(aufgabe_id)["daten"])[0]
                      if x.dokument["id"] == dokument_id), None)
            if b is None:
                raise listen.HTTPException(404, "Das Dokument steht nicht in dieser Prüfliste.")
            if daten.get("neu"):
                if not b.vorschlag_paechter_neu:
                    raise schreiben.Unzulaessig("Für dieses Dokument ist kein neuer Pächter vorgeschlagen.")
                r = svc.paechter_aendern(b.dokument["vertrag_id"], neuer_paechter=b.vorschlag_paechter_neu,
                                         bearbeiter=akteur, dokument_id=dokument_id)
            else:
                r = svc.paechter_aendern(b.dokument["vertrag_id"], paechter_id=int(daten.get("paechter_id") or 0),
                                         bearbeiter=akteur, dokument_id=dokument_id)
            text = f"Pächter des Vertrags {r['vertrag']} geändert: {r['von']} → {r['nach']}" + (
                f" (neu angelegt, {r['partei_nr']})" if r["neu"] else "")
        elif aktion == "neu_lesen":
            b = svc.pruefe_dokument(dokument_id, ocr=True)
            if b is None:
                raise listen.HTTPException(404, "Das Dokument gibt es nicht mehr.")
            neu_erkannt = dp._json(b.erkannt)

            def aendern(e):
                e["erkannt"] = neu_erkannt
                _vermerken(e, "erneut gelesen", akteur)
            _eintrag(db, aufgabe_id, dokument_id, aendern)
            return lesen(db, aufgabe_id)
        else:
            raise listen.HTTPException(404, "Unbekannte Aktion.")
    except ValueError as exc:
        if "Begründung" in str(exc):
            raise BegruendungFehlt(str(exc)) from exc
        raise schreiben.Unzulaessig(str(exc)) from exc
    _eintrag(db, aufgabe_id, dokument_id, lambda e: _vermerken(e, text, akteur))
    return lesen(db, aufgabe_id)


def paechter_kandidaten(db, aufgabe_id: int, dokument_id: int) -> list[dict[str, Any]]:
    """Pächter des Bestands, die zum im Dokument benannten passen (Auswahl „Pächter des Vertrags ändern“)."""
    svc = _dienst(db)
    info = svc.pruefliste_laden(aufgabe_id)
    if info is None:
        raise listen.HTTPException(404, "An dieser Aufgabe ist keine Prüfliste gespeichert.")
    b = next((x for x in svc.aus_snapshot(info["daten"])[0] if x.dokument["id"] == dokument_id), None)
    if b is None:
        raise listen.HTTPException(404, "Das Dokument steht nicht in dieser Prüfliste.")
    aus = []
    for score, k in svc.paechter_kandidaten(b)[:10]:
        if "partei_nr" not in k:  # nur die ID aus dem Erkannten
            with db.get_cursor() as cur:
                cur.execute("SELECT id, partei_nr, nachname_oder_firma, vorname, ort FROM pacht.partei WHERE id = %s;",
                            (k["id"],))
                k = dict(cur.fetchone() or {"id": k["id"], "partei_nr": "", "nachname_oder_firma": "?"})
        aus.append({"id": k["id"], "aehnlichkeit": round(score, 2), "partei_nr": k.get("partei_nr"),
                    "name": ", ".join(t for t in (k.get("nachname_oder_firma"), k.get("vorname")) if t),
                    "ort": k.get("ort")})
    return aus
