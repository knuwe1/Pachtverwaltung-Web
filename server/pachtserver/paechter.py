"""
Pächter (Phase 1.4, #286): Liste und Detail aus den Fachdiensten des Plugins (PachtRepository, kennzahlen) – wie der
Navigator-Tab „Pächter“. Bankverbindung (IBAN, Kassenzeichen) nur mit dem Recht „bankverbindung_sehen“.
"""
from __future__ import annotations

from typing import Any

from pachtkern.kennzahlen import nutzungsart_summen
from pachtkern.repository import PachtRepository
from pachtkern.vertrag_sortierung import _wort

import re
from datetime import date

from . import listen, schreiben
from .bankdaten import BANK

ROLLEN = {"PAECHTER": "Pächter", "BEWIRTSCHAFTER": "Bewirtschafter", "VERPAECHTER": "Verpächter"}

#: Felder, die die Oberfläche ändern darf (Bankverbindung nur mit Recht bankverbindung_sehen)
AENDERBAR = ("rolle", "anrede", "nachname_oder_firma", "vorname", "betriebsnummer_lw", "strasse_hausnr", "plz", "ort",
             "telefon", "email")

#: Filter wie im Plugin (Issue #259): aktiv, aktiv ohne Vertrag, inaktiv, alle
FILTER = {
    "aktiv": ("aktive Pächter", lambda p: p["aktiv"]),
    "ohne_vertrag": ("aktive ohne Vertrag", lambda p: p["aktiv"] and not p["vertraege_anzahl"]),
    "inaktiv": ("inaktive Pächter", lambda p: not p["aktiv"]),
    "alle": ("alle Pächter", lambda p: True),
}
SPALTEN = ("name", "partei_nr", "ort", "rolle", "vertraege_anzahl", "aktiv", "betriebsnummer_lw")
#: Bankverbindung, die die Oberfläche mit Recht bankverbindung_sehen ändern darf (das SEPA-Mandat pflegt das Plugin)
BANK_AENDERBAR = ("iban", "kassenzeichen_hkr")
SUCHFELDER = ("nachname_oder_firma", "vorname", "partei_nr", "ort", "plz", "strasse_hausnr", "betriebsnummer_lw",
              "email", "telefon")


def _aufbereiten(p: dict, bank: bool) -> dict:
    p["name"] = p["nachname_oder_firma"] + (f", {p['vorname']}" if p.get("vorname") else "")
    p["bankverbindung_sichtbar"] = bank
    if not bank:
        for k in BANK:
            p.pop(k, None)
    return p


def liste(db, suche: str = "", filter_: str = "aktiv", sortierung: str = "name", seite: int = 1,
          groesse: int = listen.GROESSE_STANDARD, bank: bool = False, nur: set[int] | None = None) -> dict[str, Any]:
    """`nur`: nur diese Pächter (Ansicht, #372)."""
    if filter_ not in FILTER:
        raise listen.HTTPException(400, f"Unbekannter Filter „{filter_}“.")
    alle = PachtRepository(db).list_parteien(nur_aktive=False)
    begriffe = [_wort(t) for t in suche.split() if t.strip()]
    pruef = FILTER[filter_][1]
    treffer = []
    for p in alle:
        if not pruef(p) or (nur is not None and p["id"] not in nur):
            continue
        if begriffe:
            text = " ".join(_wort(p.get(f) or "") for f in SUCHFELDER)
            if not all(b in text for b in begriffe):
                continue
        treffer.append(_aufbereiten(p, bank))
    erg = listen.seite(listen.sortiere(treffer, sortierung, SPALTEN), seite, groesse, sortierung)
    erg["ungefiltert"] = len(alle)
    return erg


def detail(db, partei_id: int, bank: bool = False) -> dict[str, Any]:
    repo = PachtRepository(db)
    p = next((x for x in repo.list_parteien(nur_aktive=False) if x["id"] == partei_id), None)
    if p is None:
        raise listen.HTTPException(404, "Pächter nicht gefunden.")
    p = _aufbereiten(p, bank)
    p["version"] = schreiben.lesen(db, "pacht.partei", partei_id, ("id",))[1]
    vertraege = [v for v in repo.list_vertraege() if v["paechter_id"] == partei_id and v.get("ist_aktuelle_version")]
    p["vertraege"] = sorted(vertraege, key=lambda v: v["vertragsnummer"])
    ids = {v["id"] for v in vertraege}
    p["kennzahlen"] = nutzungsart_summen(repo.list_nutzungsart_flaechen(), ids) if ids else []
    p["summen"] = {"flaeche_ha": sum(float(v.get("gesamt_flaeche_ha") or 0) for v in vertraege),
                   "jahrespacht_eur": sum(float(v.get("jahrespacht_eur") or 0) for v in vertraege),
                   "vertraege_aktiv": sum(1 for v in vertraege if v["status"] == "AKTIV")}
    return p


def stammsatz(db, partei_id: int, bank: bool = False) -> dict[str, Any]:
    """Nur die Angaben des Pächters mit Version – als Antwort nach dem Speichern. (Das volle Detail rechnet Verträge
    und Flächen aller Verträge; das kostete unter Last bis zu 2 s, Lasttest #313.)"""
    with db.get_cursor() as cur:
        cur.execute("""SELECT id, partei_nr, rolle, anrede, nachname_oder_firma, vorname, betriebsnummer_lw,
                              strasse_hausnr, plz, ort, telefon, email, iban, kassenzeichen_hkr, aktiv,
                              xmin::text AS version
                       FROM pacht.partei WHERE id = %s;""", (partei_id,))
        r = cur.fetchone()
    if not r:
        raise listen.HTTPException(404, "Pächter nicht gefunden.")
    return _aufbereiten(dict(r), bank)


def iban_gueltig(iban: str) -> bool:
    """Prüfziffer nach ISO 13616 (Modulo 97)."""
    i = re.sub(r"\s", "", iban or "").upper()
    if not re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{11,30}", i):
        return False
    zahl = "".join(str(int(c, 36)) for c in i[4:] + i[:4])
    return int(zahl) % 97 == 1


def pruefen(daten: dict) -> None:
    """Prüfung vor dem Speichern (anlegen und ändern; nur übergebene Felder)."""
    if "nachname_oder_firma" in daten and not str(daten["nachname_oder_firma"] or "").strip():
        raise schreiben.Unzulaessig("Name bzw. Firma darf nicht leer sein.")
    if "rolle" in daten and daten["rolle"] not in ROLLEN:
        raise schreiben.Unzulaessig("Unbekannte Rolle.")
    if daten.get("iban") and str(daten["iban"]).strip() and not iban_gueltig(str(daten["iban"])):
        raise schreiben.Unzulaessig("Die IBAN ist ungültig (Prüfziffer stimmt nicht).")
    if daten.get("email") and str(daten["email"]).strip() and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+",
                                                                                 str(daten["email"]).strip()):
        raise schreiben.Unzulaessig("Die E-Mail-Adresse ist ungültig.")


def nummer_vorschlag(db) -> str:
    """Nächste freie Nummer nach dem Muster des Plugins: P-<Jahr>-<laufende Nummer, dreistellig>."""
    praefix = f"P-{date.today().year}-"
    with db.get_cursor() as cur:
        cur.execute("SELECT max(substring(partei_nr FROM %s)::int) AS n FROM pacht.partei WHERE partei_nr ~ %s;",
                    (f"^{re.escape(praefix)}(\\d+)$", f"^{re.escape(praefix)}\\d+$"))
        n = cur.fetchone()["n"] or 0
    return f"{praefix}{n + 1:03d}"


def aehnliche(db, daten: dict, ohne_id: int | None = None) -> list[dict[str, Any]]:
    """Mögliche Doubletten zu neuen Angaben – mit derselben Bewertung wie der Suchlauf des Plugins (#254)."""
    from pachtkern.paechter_doubletten import SCHWELLE, PaechterDoublettenService

    svc = PaechterDoublettenService(db)
    regeln = svc._regeln()
    neu = svc.merkmale(daten, regeln)
    erg = []
    for p in svc.parteien():
        if p["id"] == ohne_id:
            continue
        wert, gruende = svc.bewerten(neu, svc.merkmale(p, regeln))
        if wert >= SCHWELLE:
            erg.append({"id": p["id"], "name": p["name"], "partei_nr": p["partei_nr"], "ort": p.get("ort"),
                        "aktiv": p["aktiv"], "aehnlichkeit": wert, "gruende": gruende})
    return sorted(erg, key=lambda x: -x["aehnlichkeit"])[:10]


FELDER_NEU = ("partei_nr", "rolle", "anrede", "nachname_oder_firma", "vorname", "betriebsnummer_lw", "strasse_hausnr",
              "plz", "ort", "telefon", "email", "iban", "kassenzeichen_hkr")


def anlegen(db, daten: dict, bank: bool = False) -> int:
    fremd = sorted(set(daten) - set(FELDER_NEU))
    if fremd:
        raise schreiben.Unzulaessig(f"Unbekannte Felder: {', '.join(fremd)}.")
    if not bank and any(str(daten.get(k) or "").strip() for k in BANK):
        raise schreiben.Unzulaessig("Bankverbindung nur mit dem Recht „IBAN und Kassenzeichen sehen“.")
    werte = {k: (str(daten.get(k)).strip() or None) if daten.get(k) is not None else None for k in FELDER_NEU}
    werte["rolle"] = werte["rolle"] or "PAECHTER"
    if not werte["partei_nr"]:
        raise schreiben.Unzulaessig("Bitte eine Pächternummer angeben.")
    pruefen({**werte, "nachname_oder_firma": werte["nachname_oder_firma"] or ""})
    with db.get_cursor() as cur:
        cur.execute("SELECT 1 FROM pacht.partei WHERE partei_nr = %s;", (werte["partei_nr"],))
        if cur.fetchone():
            raise schreiben.Unzulaessig(f"Die Pächternummer {werte['partei_nr']} ist schon vergeben.")
    return PachtRepository(db).create_partei(werte)


def bezuege(db, ids: list[int]) -> list[dict[str, Any]]:
    from pachtkern.paechter_entfernen import PaechterEntfernenService

    return list(PaechterEntfernenService(db).bezuege(ids).values())


def entfernen(db, aktion: str, ids: list[int]) -> dict[str, Any]:
    """Deaktivieren, reaktivieren oder löschen (Fachdienst des Plugins, #259); Begründung aus der Anfrage."""
    from pachtkern.paechter_entfernen import PaechterEntfernenService

    svc = PaechterEntfernenService(db)
    try:
        if aktion == "deaktivieren":
            return {"geaendert": svc.deaktivieren(ids, db.grund, db.benutzer.akteur)}
        if aktion == "reaktivieren":
            return {"geaendert": svc.reaktivieren(ids, db.grund, db.benutzer.akteur)}
        if aktion == "loeschen":
            return svc.loeschen(ids, db.grund, db.benutzer.akteur)
    except ValueError as exc:
        if "Begründung" in str(exc):
            raise BegruendungFehlt(str(exc)) from exc
        raise schreiben.Unzulaessig(str(exc)) from exc
    raise schreiben.Unzulaessig("Unbekannte Aktion.")


class BegruendungFehlt(Exception):
    """Der Fachdienst verlangt eine Begründung (Aktionskatalog)."""


def aendern(db, partei_id: int, version: str, aenderungen: dict, basis: dict, bank: bool = False) -> dict[str, Any]:
    erlaubt = AENDERBAR + (BANK_AENDERBAR if bank else ())
    pruefen(aenderungen)
    try:
        return schreiben.aendern(db, "pacht.partei", partei_id, version, aenderungen, basis, erlaubt)
    except KeyError as exc:
        raise listen.HTTPException(404, "Pächter nicht gefunden.") from exc
