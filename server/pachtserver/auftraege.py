"""
Hintergrundaufgaben (Konzept Kap. 10, #272): Aufträge in der Datenbank der Kommune (pacht_job.auftrag), ausgeführt
vom Worker (pachtserver.worker) im Namen der Person, die den Auftrag erteilt hat.

Eine Aufgabe ist eine Funktion `(db, parameter, fortschritt) -> dict` und wird mit `@aufgabe` registriert.
`fortschritt(i, n, text)` folgt der Konvention der Fachdienste in core/ (vertragsscan, ordner_import …): Rückgabe
False heißt abbrechen.
"""
from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from psycopg2.extras import Json, RealDictCursor

from .transaktion import TransaktionsDB

Fortschritt = Callable[[int, int, str], bool]
ENDE = ("fertig", "fehler", "abgebrochen")


class Abgebrochen(Exception):
    """Der Auftrag wurde auf Wunsch abgebrochen; seine Änderungen werden verworfen."""


@dataclass(frozen=True)
class Aufgabe:
    art: str
    titel: str
    recht: str
    ausfuehren: Callable[[TransaktionsDB, dict, Fortschritt], dict]
    #: False: braucht Parameter aus einer Ansicht (z. B. eine hochgeladene Datei) – nicht in der Liste zum Starten
    #: und nicht über den allgemeinen Endpunkt startbar
    direkt: bool = True
    #: Parameter, die der allgemeine Endpunkt annimmt (Name → Typ); dazu immer „grund“ (Web #10)
    parameter: dict[str, type | tuple[type, ...]] = field(default_factory=dict)


AUFGABEN: dict[str, Aufgabe] = {}
#: gilt für jede Aufgabe: Begründung für den Vorgang (Worker → Transaktion)
ALLGEMEINE_PARAMETER: dict[str, type | tuple[type, ...]] = {"grund": str}


def aufgabe(art: str, titel: str, recht: str, nur_entwicklung: bool = False, direkt: bool = True,
            parameter: dict[str, type | tuple[type, ...]] | None = None):
    def registrieren(funktion):
        if not nur_entwicklung or os.environ.get("PACHT_UMGEBUNG", "betrieb") in ("entwicklung", "test"):
            AUFGABEN[art] = Aufgabe(art, titel, recht, funktion, direkt, dict(parameter or {}))
        return funktion
    return registrieren


def parameter_pruefen(a: Aufgabe, parameter: dict) -> None:
    """Nur bekannte Parameter mit passendem Typ (ValueError mit verständlicher Meldung)."""
    if not isinstance(parameter, dict):
        raise ValueError("Die Parameter müssen ein Objekt sein.")
    erlaubt = {**ALLGEMEINE_PARAMETER, **a.parameter}
    fremd = sorted(set(parameter) - set(erlaubt))
    if fremd:
        raise ValueError(f"Unbekannte Parameter für „{a.titel}“: {', '.join(fremd)}.")
    for k, w in parameter.items():
        typ = erlaubt[k]
        typen = typ if isinstance(typ, tuple) else (typ,)
        if w is not None and (not isinstance(w, typen) or (isinstance(w, bool) and bool not in typen)):
            raise ValueError(f"Ungültiger Wert für „{k}“.")


# --- Aufgaben ---------------------------------------------------------------------------------------------------
@aufgabe("integritaet_pruefen", "Integrität der Vorgänge prüfen", "vorgaenge_pruefen", parameter={"versiegeln": bool})
def integritaet_pruefen(db: TransaktionsDB, parameter: dict, fortschritt: Fortschritt) -> dict:
    """Prüfsummenkette der Vorgänge nachrechnen (Fachdienst des Kerns), auf Wunsch vorher versiegeln.

    Anker (Pachtverwaltung-Core #8): Anzahl und letzte Prüfsumme der vorigen erfolgreichen Prüfung müssen unverändert in
    der Kette stehen – sonst wurde sie gekürzt oder neu aufgebaut. Der Anker kommt aus der Steuerdatenbank (Web #18,
    nur anfügbar, außerhalb der Datenbank der Kommune; nach einer Wiederherstellung deren Stand), ohne sie aus der
    vorigen Prüfung in der Auftragsverwaltung. Der neue Stand geht dorthin und ins Betriebsprotokoll (`anker`)."""
    from pachtkern.vorgang import VorgangService

    if fortschritt(0, 2, "Prüfsummen werden nachgerechnet …") is False:
        raise Abgebrochen
    ablage = getattr(db, "pruefspur", None)
    extern = ablage.letzter() if ablage is not None else None
    if extern is not None:
        anker = {"anzahl": extern["anzahl"], "letzte": extern["letzte"]}
    else:
        with db.get_cursor() as cur:
            cur.execute("SELECT ergebnis FROM pacht_job.auftrag WHERE art = 'integritaet_pruefen' AND status = 'fertig' "
                        "AND (ergebnis->>'ok')::boolean ORDER BY id DESC LIMIT 1;")
            vorige = (cur.fetchone() or {}).get("ergebnis") or {}
        anker = {"anzahl": vorige.get("versiegelt"), "letzte": vorige.get("letzte_pruefsumme")}
    erg = VorgangService(db).integritaet(versiegeln=bool(parameter.get("versiegeln", True)), anker=anker)
    logging.getLogger("pachtserver.integritaet").info(
        "Integrität der Vorgänge geprüft", extra={"anker": f"{erg['anzahl']}:{erg['letzte'] or ''}",
                                                 "status": "ok" if erg["ok"] else "befunde"})
    if erg["ok"] and ablage is not None:
        ablage.festhalten("pruefung", db.benutzer.kennung, erg["anzahl"], erg["letzte"])
    fortschritt(2, 2, "fertig")
    return {"ok": erg["ok"], "versiegelt": erg["anzahl"], "offen": erg["offen"], "letzte_pruefsumme": erg["letzte"],
            "anker_quelle": "steuerdatenbank" if extern is not None else "auftraege",
            "befunde": [{k: v for k, v in b.items()} for b in erg["befunde"][:200]],
            "befunde_anzahl": len(erg["befunde"])}


@aufgabe("probelauf", "Probelauf (zählt in Schritten)", "lesen", nur_entwicklung=True,
         parameter={"schritte": int, "pause": (int, float), "fehler_bei": int})
def probelauf(db: TransaktionsDB, parameter: dict, fortschritt: Fortschritt) -> dict:
    """Zum Ausprobieren von Fortschritt, Abbrechen und Fehlern – nur in Entwicklung und Test, begrenzt auf
    100 Schritte und 0,5 s Pause, damit niemand den Worker damit blockiert (Web #10)."""
    schritte = max(0, min(int(parameter.get("schritte", 10)), 100))
    pause = max(0.0, min(float(parameter.get("pause", 0.2)), 0.5))
    for i in range(schritte):
        if fortschritt(i, schritte, f"Schritt {i + 1} von {schritte}") is False:
            raise Abgebrochen
        if parameter.get("fehler_bei") == i:
            raise ValueError(f"absichtlicher Fehler in Schritt {i + 1}")
        time.sleep(pause)
    fortschritt(schritte, schritte, "fertig")
    return {"schritte": schritte}


# --- Ablage -----------------------------------------------------------------------------------------------------
SPALTEN = ("id, art, parameter, status, fortschritt_i, fortschritt_n, fortschritt_text, ergebnis, fehler, abbrechen, "
           "angelegt_kennung, angelegt_akteur, angelegt_am, begonnen_am, beendet_am, ausgeblendet_am")


def anlegen(db: TransaktionsDB, art: str, parameter: dict) -> dict:
    b = db.benutzer
    with db.get_cursor() as cur:
        cur.execute(f"""INSERT INTO pacht_job.auftrag (art, parameter, angelegt_kennung, angelegt_akteur, angelegt_rollen)
                        VALUES (%s, %s, %s, %s, %s) RETURNING {SPALTEN};""",
                    (art, Json(parameter), b.kennung, b.akteur, sorted(b.rollen)))
        return dict(cur.fetchone())


def lesen(db: TransaktionsDB, auftrag_id: int, kennung: str) -> dict | None:
    with db.get_cursor() as cur:
        cur.execute(f"SELECT {SPALTEN} FROM pacht_job.auftrag WHERE id = %s AND angelegt_kennung = %s;",
                    (auftrag_id, kennung))
        r = cur.fetchone()
        return dict(r) if r else None


AUSGEBLENDETE = {"alle": "", "ohne": " AND ausgeblendet_am IS NULL", "nur": " AND ausgeblendet_am IS NOT NULL"}


def liste(db: TransaktionsDB, kennung: str, anzahl: int = 20, ausgeblendete: str = "alle") -> list[dict]:
    """Die eigenen Aufträge, neueste zuerst; `ausgeblendete`: alle, ohne (Startseite) oder nur die ausgeblendeten."""
    with db.get_cursor() as cur:
        cur.execute(f"SELECT {SPALTEN} FROM pacht_job.auftrag WHERE angelegt_kennung = %s{AUSGEBLENDETE[ausgeblendete]} "
                    "ORDER BY id DESC LIMIT %s;", (kennung, anzahl))
        return [dict(r) for r in cur.fetchall()]


def anzahl_ausgeblendet(db: TransaktionsDB, kennung: str) -> int:
    with db.get_cursor() as cur:
        cur.execute("SELECT count(*) AS n FROM pacht_job.auftrag WHERE angelegt_kennung = %s "
                    "AND ausgeblendet_am IS NOT NULL;", (kennung,))
        return int(cur.fetchone()["n"])


def ausblenden(db: TransaktionsDB, auftrag_id: int, kennung: str, aus: bool = True) -> dict | None:
    """Meldung aus- bzw. wieder einblenden – nur beendete Aufträge (laufende lassen sich abbrechen)."""
    with db.get_cursor() as cur:
        cur.execute(f"""UPDATE pacht_job.auftrag SET ausgeblendet_am = CASE WHEN %s THEN now() END
                        WHERE id = %s AND angelegt_kennung = %s AND status IN %s RETURNING {SPALTEN};""",
                    (aus, auftrag_id, kennung, ENDE))
        r = cur.fetchone()
        return dict(r) if r else None


def erledigte_ausblenden(db: TransaktionsDB, kennung: str) -> int:
    """Alle fertigen und abgebrochenen Meldungen ausblenden; Fehler bleiben stehen, bis sie einzeln gesehen sind."""
    with db.get_cursor() as cur:
        cur.execute("UPDATE pacht_job.auftrag SET ausgeblendet_am = now() WHERE angelegt_kennung = %s "
                    "AND status IN ('fertig', 'abgebrochen') AND ausgeblendet_am IS NULL;", (kennung,))
        return cur.rowcount


def abbrechen(db: TransaktionsDB, auftrag_id: int, kennung: str) -> dict | None:
    """Wartende Aufträge sofort abbrechen, laufende beim nächsten Fortschritt."""
    with db.get_cursor() as cur:
        cur.execute(f"""UPDATE pacht_job.auftrag
                        SET abbrechen = true,
                            status = CASE WHEN status = 'wartend' THEN 'abgebrochen' ELSE status END,
                            beendet_am = CASE WHEN status = 'wartend' THEN now() ELSE beendet_am END
                        WHERE id = %s AND angelegt_kennung = %s RETURNING {SPALTEN};""", (auftrag_id, kennung))
        r = cur.fetchone()
        return dict(r) if r else None


def zustand_lesen(conn, auftrag_id: int) -> dict:
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(f"SELECT {SPALTEN} FROM pacht_job.auftrag WHERE id = %s;", (auftrag_id,))
        return dict(cur.fetchone())


def oeffentlich(a: dict) -> dict[str, Any]:
    """Darstellung für die API (Titel der Aufgabe ergänzt)."""
    aufgabe_ = AUFGABEN.get(a["art"])
    parameter = {k: v for k, v in (a.get("parameter") or {}).items() if k != "passwort"}  # nie ausgeben (#371)
    return dict(a, titel=aufgabe_.titel if aufgabe_ else a["art"], parameter=parameter)
