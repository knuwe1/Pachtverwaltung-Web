"""
Aufgaben lesen (Phase 1.6, #288): Arbeitskorb und Aufgabenliste aus dem AufgabenService des Plugins.

- „Meine“ Aufgaben: Zuständig ist der Bearbeiter (Stammdaten „Ersteller“), dessen Anmeldename zur angemeldeten
  Person passt – wie im Plugin der Windows-/Datenbank-Anmeldename (AufgabenService.ich).
- Arbeitskorb = fällige Aufgaben (Anzeigebeginn erreicht, wie Tab „Aufgaben“ des Plugins), meine zuerst.
"""
from __future__ import annotations

from datetime import date
from typing import Any

from pachtkern.aufgaben import PRIORITAET_TEXT, STATUS_TEXT, AufgabenService
from pachtkern.vertrag_sortierung import _wort

from . import listen

ANSICHTEN = {"faellig": "fällige", "meine": "meine offenen", "offen": "alle offenen", "abgeschlossen": "abgeschlossene"}
SPALTEN = ("faellig", "titel", "zustaendig", "status", "prioritaet", "vertragsnummer", "kategorie", "erledigt_am")


def _aufbereiten(a: dict, heute: date) -> dict:
    a["status_text"] = STATUS_TEXT.get(a["status"], a["status"])
    a["prioritaet_text"] = PRIORITAET_TEXT.get(a["prioritaet"], a["prioritaet"])
    a["ueberfaellig"] = bool(a.get("faellig") and a["faellig"] < heute and not a.get("erledigt_am"))
    a.pop("abfrage", None)
    return a


def liste(db, kennung: str, ansicht: str = "faellig", suche: str = "", sortierung: str = "faellig", seite: int = 1,
          groesse: int = listen.GROESSE_STANDARD) -> dict[str, Any]:
    if ansicht not in ANSICHTEN:
        raise listen.HTTPException(400, f"Unbekannte Ansicht „{ansicht}“.")
    svc = AufgabenService(db)
    ich = svc.ich(kennung)
    if ansicht == "faellig":
        aufgaben = svc.list_faellig()
        aufgaben.sort(key=lambda a: 0 if ich and a.get("zustaendig") == ich else 1)  # meine zuerst, sonst stabil
    elif ansicht == "meine":
        aufgaben = svc.liste(zustaendig=ich) if ich else []
    elif ansicht == "offen":
        aufgaben = svc.liste()
    else:
        aufgaben = svc.liste(nur_abgeschlossene=True)
    begriffe = [_wort(t) for t in suche.split() if t.strip()]
    if begriffe:
        def text(a):
            return " ".join(_wort(str(a.get(f) or "")) for f in ("titel", "beschreibung", "kategorie", "zustaendig",
                                                                   "vertragsnummer", "paechter_name"))
        aufgaben = [a for a in aufgaben if all(b in text(a) for b in begriffe)]
    heute = date.today()
    aufgaben = [_aufbereiten(a, heute) for a in aufgaben]
    if sortierung not in ("", "faellig"):
        aufgaben = listen.sortiere(aufgaben, sortierung, SPALTEN)
    erg = listen.seite(aufgaben, seite, groesse, sortierung or "faellig")
    erg["ich"] = ich
    return erg


def detail(db, aufgabe_id: int) -> dict[str, Any]:
    svc = AufgabenService(db)
    a = svc.get(aufgabe_id)
    if a is None:
        raise listen.HTTPException(404, "Aufgabe nicht gefunden.")
    a = _aufbereiten(a, date.today())
    a["objekte"] = svc.objekte(aufgabe_id)
    a["notizen"] = svc.notizen(aufgabe_id)
    with db.get_cursor() as cur:  # Prüfliste der Dokumentprüfung (#309) an dieser Aufgabe?
        cur.execute("SELECT to_regclass('pacht.aufgabe_pruefliste') IS NOT NULL AS da;")
        if cur.fetchone()["da"]:
            cur.execute("SELECT 1 FROM pacht.aufgabe_pruefliste WHERE aufgabe_id = %s;", (aufgabe_id,))
            a["pruefliste"] = cur.fetchone() is not None
        else:
            a["pruefliste"] = False
    return a


# --- Bearbeiten (Phase 2.6, #307) -------------------------------------------------------------------------------
import json  # noqa: E402

from pachtkern import aufgaben as ka  # noqa: E402

from . import schreiben  # noqa: E402

FELDER = ("titel", "beschreibung", "kategorie", "prioritaet", "status", "zustaendig", "vertrag_id", "bezug",
          "faellig_am", "versatz_monate", "vorlauf_tage", "wiederholung", "wiederholung_jahre")


def _unzulaessig(exc: ValueError):
    return schreiben.Unzulaessig(str(exc))


def _datum(w):
    if w in (None, "") or isinstance(w, date):
        return w or None
    try:
        return date.fromisoformat(str(w)[:10])
    except ValueError as exc:
        raise schreiben.Unzulaessig(f"Ungültiges Datum „{w}“.") from exc


def vorgaben(db) -> dict[str, Any]:
    """Auswahlwerte für Formular und Kriterien-Baukasten (wie Aufgabendialog und Kriterien-Dialog des Plugins)."""
    from pachtkern import aufgaben_abfrage as aa

    svc = AufgabenService(db)
    e = svc.einstellungen()
    auswahl_cache: dict[str, list] = {}

    def auswahl(quelle):
        if quelle not in auswahl_cache:
            auswahl_cache[quelle] = [{"code": c, "titel": t} for c, t in aa.auswahlwerte(db, quelle)]
        return auswahl_cache[quelle]

    return {
        "vorschlaege": e["vorschlaege"], "kategorien": e["kategorien"], "vorlauf_tage": e["vorlauf_tage"],
        "bearbeiter": [{"name": b["name"], "anmeldename": b.get("anmeldename")} for b in svc.bearbeiter()],
        "prioritaeten": [{"code": k, "titel": v} for k, v in ka.PRIORITAET_TEXT.items()],
        "status": [{"code": k, "titel": ka.STATUS_TEXT[k]} for k in ka.LAUFEND],
        "bezug": [{"code": k, "titel": v} for k, v in ka.BEZUG_TEXT.items()],
        "wiederholung": [{"code": k, "titel": v} for k, v in ka.WIEDERHOLUNG_TEXT.items()],
        "objektarten": [{"code": k, "titel": v} for k, v in ka.OBJEKT_TEXT.items()],
        "kriterien": {art: [{"code": f.code, "titel": f.titel, "typ": f.typ, "hinweis": f.hinweis,
                             "ops": [{"code": c, "titel": t} for c, t in aa.OPS[f.typ].items()],
                             "auswahl": auswahl(f.auswahl) if f.auswahl else None}
                            for f in o.felder] for art, o in aa.FELDER.items()},
        "ohne_wert": sorted(aa.OHNE_WERT),
    }


def anlegen(db, daten: dict, objekte: dict | None = None, abfrage: dict | None = None) -> int:
    fremd = sorted(set(daten) - set(FELDER))
    if fremd:
        raise schreiben.Unzulaessig(f"Unbekannte Felder: {', '.join(fremd)}.")
    svc = AufgabenService(db)
    try:
        neu = svc.speichern({**daten, "faellig_am": _datum(daten.get("faellig_am"))}, db.benutzer.akteur)
        if objekte and objekte.get("ids"):
            svc.objekte_hinzufuegen(neu, objekte["art"], [int(i) for i in objekte["ids"]])
        if abfrage:
            kriterien_setzen(db, neu, abfrage)
    except ValueError as exc:
        raise _unzulaessig(exc) from exc
    return neu


def aendern(db, aufgabe_id: int, version: str, aenderungen: dict, basis: dict) -> dict[str, Any]:
    try:
        aktuell, jetzt, geaendert = schreiben.sperren_und_pruefen(db, "pacht.aufgabe", aufgabe_id, version, aenderungen,
                                                                  basis, FELDER)
    except KeyError as exc:
        raise listen.HTTPException(404, "Aufgabe nicht gefunden.") from exc
    if not geaendert:
        return {"version": jetzt, "geaendert": []}
    daten = {**aktuell, **geaendert, "id": aufgabe_id}
    daten["faellig_am"] = _datum(daten.get("faellig_am"))
    try:
        AufgabenService(db).speichern(daten, db.benutzer.akteur)
    except ValueError as exc:
        raise _unzulaessig(exc) from exc
    return {"version": schreiben.version_von(db, "pacht.aufgabe", aufgabe_id), "geaendert": sorted(geaendert)}


def aktion(db, aufgabe_id: int, art: str, notiz: str = "", datum: str | None = None) -> dict[str, Any]:
    """erledigen | verwerfen | wieder_oeffnen | wiedervorlage | loeschen."""
    svc = AufgabenService(db)
    if svc.get(aufgabe_id) is None:
        raise listen.HTTPException(404, "Aufgabe nicht gefunden.")
    try:
        if art == "erledigen":
            return {"folgeaufgabe": svc.erledigen(aufgabe_id, notiz, db.benutzer.akteur)}
        if art == "verwerfen":
            svc.verwerfen(aufgabe_id, notiz, db.benutzer.akteur)
        elif art == "wieder_oeffnen":
            svc.wieder_oeffnen(aufgabe_id, db.benutzer.akteur)
        elif art == "wiedervorlage":
            svc.wiedervorlage(aufgabe_id, _datum(datum))
        elif art == "loeschen":
            svc.loeschen(aufgabe_id)
        else:
            raise schreiben.Unzulaessig("Unbekannte Aktion.")
    except ValueError as exc:
        raise _unzulaessig(exc) from exc
    return {}


def notiz(db, aufgabe_id: int, text: str) -> int:
    try:
        return AufgabenService(db).notiz_hinzufuegen(aufgabe_id, text, db.benutzer.akteur)
    except ValueError as exc:
        raise _unzulaessig(exc) from exc


def _objekt_der_aufgabe(db, aufgabe_id: int, objekt_id: int) -> None:
    with db.get_cursor() as cur:
        cur.execute("SELECT 1 FROM pacht.aufgabe_objekt WHERE id = %s AND aufgabe_id = %s;", (objekt_id, aufgabe_id))
        if not cur.fetchone():
            raise listen.HTTPException(404, "Der Eintrag steht nicht in dieser Liste.")


def objekt_aendern(db, aufgabe_id: int, objekt_id: int, erledigt: bool | None, notiz_text: str | None,
                   entfernen: bool) -> None:
    _objekt_der_aufgabe(db, aufgabe_id, objekt_id)
    svc = AufgabenService(db)
    try:
        if entfernen:
            svc.objekt_entfernen(objekt_id)
        elif erledigt is not None:
            svc.objekt_abhaken(objekt_id, erledigt, notiz_text, db.benutzer.akteur)
        elif notiz_text is not None:
            svc.objekt_notiz(objekt_id, notiz_text)
    except ValueError as exc:
        raise _unzulaessig(exc) from exc


def objekte_hinzufuegen(db, aufgabe_id: int, art: str, ids: list[int]) -> int:
    try:
        return AufgabenService(db).objekte_hinzufuegen(aufgabe_id, art, [int(i) for i in ids])
    except ValueError as exc:
        raise _unzulaessig(exc) from exc


def kriterien_pruefen(db, abfrage: dict) -> dict[str, Any]:
    """Treffer einer Abfrage (Kriterien-Baukasten) vorab: Anzahl, die ersten 20 mit Bezeichnung, Beschreibung."""
    from pachtkern import aufgaben_abfrage as aa

    try:
        ids = aa.ermitteln(db, abfrage)
        text = aa.abfrage_text(abfrage, aa.namen_aus_db(db))
    except (ValueError, KeyError) as exc:
        raise schreiben.Unzulaessig(f"Die Kriterien sind unvollständig: {exc}") from exc
    vorschau = AufgabenService(db).objekt_vorschau(abfrage["objekt"], ids[:20]) if ids else []
    return {"anzahl": len(ids), "beschreibung": text, "vorschau": [{"id": i, "text": t} for i, t in vorschau]}


def kriterien_setzen(db, aufgabe_id: int, abfrage: dict | None) -> int:
    """Abfrage an der Aufgabe speichern und die Liste ermitteln (vorhandene Einträge bleiben)."""
    svc = AufgabenService(db)
    try:
        if not abfrage:
            svc.abfrage_setzen(aufgabe_id, None)
            return 0
        kriterien_pruefen(db, abfrage)
        svc.abfrage_setzen(aufgabe_id, abfrage, ermittelt=False)
        return svc.liste_ermitteln(aufgabe_id)
    except ValueError as exc:
        raise _unzulaessig(exc) from exc


def detail_mit_version(db, aufgabe_id: int) -> dict[str, Any]:
    from pachtkern import aufgaben_abfrage as aa

    a = detail(db, aufgabe_id)
    a["version"] = schreiben.version_von(db, "pacht.aufgabe", aufgabe_id)
    roh = AufgabenService(db).get(aufgabe_id).get("abfrage")
    a["abfrage"] = json.loads(roh) if isinstance(roh, str) else roh
    a["abfrage_text"] = aa.abfrage_text(a["abfrage"], aa.namen_aus_db(db)) if a["abfrage"] else ""
    return a
