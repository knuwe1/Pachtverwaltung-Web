"""
Schreiben mit Konfliktschutz (Phase 2.1, #302; Konzept Kap. 7, Prüfauftrag #274).

- **Versionskennung** ist die Systemspalte `xmin` der Zeile. Sie ändert sich bei jeder Änderung, auch aus dem Plugin.
- Gespeichert werden **nur geänderte Felder**: Eine Änderung ohne neuen Inhalt würde sonst einen neuen Stand
  erzeugen und anderen Schein-Konflikte bescheren.
- **Konflikt nur, wenn es wirklich einer ist:** Hat sich die Zeile seit dem Laden geändert, vergleicht der Server
  die Felder, die die Person ändern will, mit dem Stand beim Laden (`basis`). Sind diese Felder unverändert, wird
  übernommen (andere Felder hat jemand anderes geändert). Sonst 409 mit beiden Werten je Feld – die Oberfläche zeigt
  die Konfliktansicht und die Person entscheidet je Feld.
- Die Zeile wird für die Prüfung gesperrt (`FOR UPDATE`); zwischen Prüfen und Schreiben kann niemand dazwischen.
"""
from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal
from typing import Any, Iterable

from psycopg2 import sql

BEGRUENDUNG_FEHLT = "PB001"  # Migration 0006


class Konflikt(Exception):
    """Gleichzeitige Änderung derselben Felder."""

    def __init__(self, version: str, konflikte: list[dict], aktuell: dict):
        super().__init__("Der Datensatz wurde inzwischen geändert.")
        self.version, self.konflikte, self.aktuell = version, konflikte, aktuell


class Unzulaessig(ValueError):
    """Feld darf nicht (oder nicht von dieser Person) geändert werden."""


def technischer_fehler(text: str, exc: BaseException) -> Unzulaessig:
    """Meldung für den Client ohne den Rohtext der Ausnahme (Web #18): Datenbank- und Bibliotheksmeldungen können
    Feldwerte, Pfade oder Schemadetails enthalten. Einzelheiten (ohne Inhalte) gehen ins Protokoll, der Client erhält
    die Nummer der Anfrage. Ein Zeitlimit wird als solches genannt."""
    import logging

    import psycopg2.extensions

    from . import protokoll
    logging.getLogger("pachtserver").warning(text, exc_info=exc, extra={"fehler": protokoll.fehlertext(exc)})
    grund = " (Zeitlimit überschritten)" if isinstance(exc, psycopg2.extensions.QueryCanceledError) else ""
    anfrage = protokoll.ANFRAGE.get()
    return Unzulaessig(f"{text}{grund}." + (f" Einzelheiten im Protokoll (Anfrage {anfrage})." if anfrage else ""))


def _normal(w: Any) -> Any:
    """Vergleichbarer Wert: leer = None, Zahlen als Dezimalzahl, Datum als ISO-Text, Text getrimmt (bleibt Text –
    „01234“ ist nicht „1234“)."""
    if w is None or (isinstance(w, str) and w.strip() == ""):
        return None
    if isinstance(w, bool) or isinstance(w, str):
        return w.strip() if isinstance(w, str) else w
    if isinstance(w, (int, float, Decimal)):
        return Decimal(str(w)).normalize()
    if isinstance(w, (dt.date, dt.datetime)):
        return w.isoformat()
    return json.dumps(w, sort_keys=True, default=str)


def gleich(a: Any, b: Any) -> bool:
    na, nb = _normal(a), _normal(b)
    if isinstance(na, Decimal) != isinstance(nb, Decimal) and None not in (na, nb):
        try:  # Zahl aus der Datenbank gegen Zahl als Text aus einem Formular
            na, nb = (na if isinstance(na, Decimal) else Decimal(str(na).replace(",", ".")).normalize(),
                      nb if isinstance(nb, Decimal) else Decimal(str(nb).replace(",", ".")).normalize())
        except ArithmeticError:
            return False
    return na == nb


def lesen(db, tabelle: str, zeile_id: int, felder: Iterable[str]) -> tuple[dict, str] | None:
    """Felder und Versionskennung einer Zeile."""
    spalten = sql.SQL(", ").join(sql.Identifier(f) for f in felder)
    with db.get_cursor() as cur:
        cur.execute(sql.SQL("SELECT {}, xmin::text AS _version FROM {} WHERE id = %s;").format(
            spalten, sql.SQL(tabelle)), (zeile_id,))
        r = cur.fetchone()
    if not r:
        return None
    r = dict(r)
    return r, r.pop("_version")


def sperren_und_pruefen(db, tabelle: str, zeile_id: int, version: str, aenderungen: dict[str, Any],
                        basis: dict[str, Any], erlaubt: Iterable[str]) -> tuple[dict, str, dict]:
    """Zeile sperren (FOR UPDATE) und auf Konflikt prüfen – ohne zu schreiben. Ergebnis: aktueller Stand, dessen
    Version und die tatsächlich geänderten Felder. Für Fachdienste, die den ganzen Datensatz speichern
    (z. B. AufgabenService.speichern): Stand + Änderungen an den Dienst geben."""
    erlaubt = set(erlaubt)
    fremd = sorted(set(aenderungen) - erlaubt)
    if fremd:
        raise Unzulaessig(f"Diese Felder können hier nicht geändert werden: {', '.join(fremd)}.")
    if not aenderungen:
        raise Unzulaessig("Keine Änderungen übergeben.")
    spalten = sql.SQL(", ").join(sql.Identifier(f) for f in sorted(erlaubt))
    with db.get_cursor() as cur:
        cur.execute(sql.SQL("SELECT {}, xmin::text AS _version FROM {} WHERE id = %s FOR UPDATE;").format(
            spalten, sql.SQL(tabelle)), (zeile_id,))
        r = cur.fetchone()
    if not r:
        raise KeyError(zeile_id)
    aktuell = dict(r)
    jetzt = aktuell.pop("_version")
    if jetzt != version:
        konflikte = [{"feld": f, "ihr_wert": w, "basis": basis.get(f), "aktuell": aktuell[f]}
                     for f, w in aenderungen.items() if not gleich(aktuell[f], basis.get(f))
                     and not gleich(aktuell[f], w)]
        if konflikte:
            raise Konflikt(jetzt, konflikte, aktuell)
    geaendert = {f: (None if isinstance(w, str) and not w.strip() else w)
                 for f, w in aenderungen.items() if not gleich(aktuell[f], w)}
    return aktuell, jetzt, geaendert


def version_von(db, tabelle: str, zeile_id: int) -> str:
    with db.get_cursor() as cur:
        cur.execute(sql.SQL("SELECT xmin::text AS v FROM {} WHERE id = %s;").format(sql.SQL(tabelle)), (zeile_id,))
        return cur.fetchone()["v"]


def aendern(db, tabelle: str, zeile_id: int, version: str, aenderungen: dict[str, Any], basis: dict[str, Any],
            erlaubt: Iterable[str]) -> dict[str, Any]:
    """Ändert die Felder einer Zeile mit Konfliktschutz. Ergebnis: neue Version und tatsächlich geänderte Felder.
    `tabelle` ist ein fester Name aus dem Code (nie aus der Anfrage)."""
    _aktuell, jetzt, geaendert = sperren_und_pruefen(db, tabelle, zeile_id, version, aenderungen, basis, erlaubt)
    if not geaendert:
        return {"version": jetzt, "geaendert": []}
    zuweisung = sql.SQL(", ").join(sql.SQL("{} = %s").format(sql.Identifier(f)) for f in geaendert)
    with db.get_cursor() as cur:
        cur.execute(sql.SQL("UPDATE {} SET {} WHERE id = %s RETURNING xmin::text AS v;").format(
            sql.SQL(tabelle), zuweisung), (*geaendert.values(), zeile_id))
        return {"version": cur.fetchone()["v"], "geaendert": sorted(geaendert)}


def begruendung_fehlt(exc: BaseException) -> dict | None:
    """Fehler der Datenbank „Begründung vorgeschrieben“ (Migration 0006) → Angaben für die Oberfläche."""
    if getattr(exc, "pgcode", None) != BEGRUENDUNG_FEHLT:
        return None
    diag = getattr(exc, "diag", None)
    return {"detail": (diag.message_primary if diag else str(exc)).strip(), "begruendung_noetig": True,
            "aktion": diag.message_detail if diag else None, "aktion_text": diag.message_hint if diag else None}


def begruendung_pruefen(db, aktion: str) -> None:
    """Begründung laut Aktionskatalog vorgeschrieben, aber keine angegeben → 422 wie bei der Datenbank. Für Wege,
    auf denen die Datenbank selbst einen Standardtext einsetzt (Flächenprotokoll: „Geometrie geändert“)."""
    if (getattr(db, "grund", "") or "").strip():
        return
    with db.get_cursor() as cur:
        cur.execute("SELECT bezeichnung, begruendung FROM pacht.vorgang_aktionsart WHERE code = %s;", (aktion,))
        r = cur.fetchone()
    if r and r["begruendung"] == "PFLICHT":
        from .paechter import BegruendungFehlt
        raise BegruendungFehlt(f"Für „{r['bezeichnung']}“ ist eine Begründung vorgeschrieben.")
