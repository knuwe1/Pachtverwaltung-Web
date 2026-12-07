"""
Protokolle der API und des Workers (Sicherheitsprüfung 12/2026, #40): strukturiert und ohne personenbezogene Daten.

- Eine JSON-Zeile je Eintrag (Zeit, Ebene, Logger, Meldung und Felder wie Mandant, Anfrage, Route, Status, Dauer).
- Datenbankfehler nur mit SQLSTATE, Constraint, Tabelle und Spalte – nie mit Meldungstext, DETAIL oder HINT: dort stehen
  Feldwerte (Namen, IBAN, Suchbegriffe).
- Ausnahmen mit Typ und Aufrufstelle (Datei, Zeile, Funktion), ohne die Werte lokaler Variablen.
- Zugriffe mit der Routen-Vorlage (`/api/m/{mandant}/paechter/{paechter_id}`) statt der aufgerufenen Adresse; Suchbegriffe
  und Kennungen aus Pfad und Abfrage landen so nicht im Protokoll. Das Zugriffsprotokoll von uvicorn ist abgeschaltet.
- Jede Anfrage hat eine Kennung (`X-Request-ID` übernommen oder erzeugt); sie steht in der Antwort und in Fehlermeldungen,
  damit die Betreuung den Eintrag findet.

`PACHT_PROTOKOLL_FORMAT=text` schreibt dieselben Angaben als lesbare Zeile (Entwicklung).
"""
from __future__ import annotations

import contextvars
import json
import logging
import os
import re
import sys
import time
import traceback
import uuid
from datetime import datetime, timezone

#: Kennung der laufenden Anfrage (für alle Einträge, die während der Anfrage entstehen)
ANFRAGE: contextvars.ContextVar[str | None] = contextvars.ContextVar("pacht_anfrage", default=None)
#: zulässige übernommene Anfrage-Kennung (sonst neu erzeugt)
_ANFRAGE_MUSTER = re.compile(r"^[A-Za-z0-9._-]{8,64}$")
#: zusätzliche Felder, die ein Eintrag über `extra=` mitbringen darf
FELDER = ("mandant", "anfrage", "methode", "route", "status", "dauer_ms", "auftrag", "art", "fehler", "anker")
_eingerichtet = False


def fehlertext(exc: BaseException) -> str:
    """Beschreibung eines Fehlers ohne Inhalte: bei Datenbankfehlern nur Art, SQLSTATE und betroffene Objekte."""
    try:
        import psycopg2
    except ImportError:  # pragma: no cover
        psycopg2 = None
    if psycopg2 is not None and isinstance(exc, psycopg2.Error):
        teile = [type(exc).__name__]
        if getattr(exc, "pgcode", None):
            teile.append(f"SQLSTATE {exc.pgcode}")
        diag = getattr(exc, "diag", None)
        for feld, name in (("constraint_name", "constraint"), ("table_name", "tabelle"), ("column_name", "spalte")):
            wert = getattr(diag, feld, None) if diag is not None else None
            if wert:
                teile.append(f"{name}={wert}")
        return " ".join(teile)
    if isinstance(exc, OSError):
        return f"{type(exc).__name__} errno={exc.errno}"
    return type(exc).__name__


def _aufrufstellen(exc: BaseException) -> list[str]:
    """Kette der Ausnahmen (Ursache zuerst nicht nötig): je Ausnahme Art und die letzten Aufrufstellen."""
    erg, gesehen = [], set()
    while exc is not None and id(exc) not in gesehen:
        gesehen.add(id(exc))
        stellen = [f"{os.path.basename(f.filename)}:{f.lineno} {f.name}" for f in traceback.extract_tb(exc.__traceback__)]
        erg.append(f"{fehlertext(exc)} @ " + " > ".join(stellen[-8:]))
        exc = exc.__cause__ or exc.__context__
    return erg


class Format(logging.Formatter):
    def __init__(self, json_zeilen: bool = True):
        super().__init__()
        self.json_zeilen = json_zeilen

    def format(self, record: logging.LogRecord) -> str:
        eintrag = {"zeit": datetime.fromtimestamp(record.created, timezone.utc).isoformat(timespec="milliseconds"),
                   "ebene": record.levelname, "logger": record.name, "meldung": record.getMessage()}
        anfrage = getattr(record, "anfrage", None) or ANFRAGE.get()
        if anfrage:
            eintrag["anfrage"] = anfrage
        for feld in FELDER:
            if feld != "anfrage" and getattr(record, feld, None) is not None:
                eintrag[feld] = getattr(record, feld)
        if record.exc_info and record.exc_info[1] is not None:
            eintrag["ausnahme"] = _aufrufstellen(record.exc_info[1])
        if self.json_zeilen:
            return json.dumps(eintrag, ensure_ascii=False, default=str)
        rest = " ".join(f"{k}={v}" for k, v in eintrag.items() if k not in ("zeit", "ebene", "logger", "meldung"))
        return f"{eintrag['zeit']} {eintrag['ebene']:7} {eintrag['logger']}: {eintrag['meldung']}" + (f" [{rest}]" if rest else "")


def einrichten() -> None:
    """Protokollierung des Prozesses einrichten (API und Worker); mehrfacher Aufruf ändert nichts."""
    global _eingerichtet
    if _eingerichtet:
        return
    _eingerichtet = True
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(Format(os.environ.get("PACHT_PROTOKOLL_FORMAT", "json") != "text"))
    wurzel = logging.getLogger()
    # vorhandene Handler bleiben (z. B. die Aufzeichnung in Tests); unter uvicorn hat die Wurzel keine eigenen
    wurzel.handlers = [h for h in wurzel.handlers if not isinstance(h.formatter, Format)] + [handler]
    wurzel.setLevel(os.environ.get("PACHT_PROTOKOLL_EBENE", "INFO").upper())
    # uvicorn: eigene Handler weg (sonst Freitext mit vollständigen Tracebacks), Zugriffsprotokoll durch das eigene ersetzt
    for name in ("uvicorn", "uvicorn.error"):
        lg = logging.getLogger(name)
        lg.handlers, lg.propagate = [], True
    zugriff = logging.getLogger("uvicorn.access")
    zugriff.handlers, zugriff.propagate, zugriff.disabled = [], False, True


def anfrage_kennung(vorgabe: str | None) -> str:
    return vorgabe if vorgabe and _ANFRAGE_MUSTER.match(vorgabe) else uuid.uuid4().hex


class Zugriffsprotokoll:
    """ASGI-Middleware: Anfrage-Kennung setzen und je Anfrage eine Zeile mit Routen-Vorlage, Status und Dauer schreiben."""

    def __init__(self, app):
        self.app = app
        self.log = logging.getLogger("pachtserver.zugriff")

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        kopf = dict(scope.get("headers") or [])
        kennung = anfrage_kennung((kopf.get(b"x-request-id") or b"").decode("latin-1"))
        token = ANFRAGE.set(kennung)
        beginn, status = time.monotonic(), [500]

        async def senden(nachricht):
            if nachricht["type"] == "http.response.start":
                status[0] = nachricht["status"]
                nachricht["headers"] = list(nachricht.get("headers", [])) + [(b"x-request-id", kennung.encode())]
            await send(nachricht)

        try:
            await self.app(scope, receive, senden)
        finally:
            route = scope.get("route")
            vorlage = getattr(route, "path", None) or "(unbekannt)"
            mandant = (scope.get("path_params") or {}).get("mandant")
            # Lebens- und Bereitschaftsprüfungen (Healthchecks) nur auf DEBUG – sonst füllen sie das Protokoll
            ebene = (logging.WARNING if status[0] >= 500 else
                     logging.DEBUG if vorlage in ("/api/gesundheit", "/api/bereit", "/metrics") else logging.INFO)
            dauer = time.monotonic() - beginn
            self.log.log(ebene, "Anfrage", extra={"methode": scope.get("method"), "route": vorlage, "status": status[0],
                                                  "dauer_ms": round(dauer * 1000), "mandant": mandant,
                                                  "anfrage": kennung})
            # Kennzahlen (#46): nur Routen-Vorlage, Methode und Status – keine Kennungen aus Pfad oder Abfrage
            from . import kennzahlen
            kennzahlen.anfrage(scope.get("method") or "", vorlage, status[0], dauer)
            ANFRAGE.reset(token)
