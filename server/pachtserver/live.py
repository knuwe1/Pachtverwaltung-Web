"""
Live-Aktualisierung (Phase 1.7, #289): Meldungen der Datenbank (NOTIFY „pacht_aenderung“, Migration 0005) an die
Oberflächen weiterleiten (Server-Sent Events).

- Je Mandant und API-Prozess **eine** eigene Verbindung (nicht aus dem Pool) mit LISTEN, in einem Hintergrund-Thread.
  Sie entsteht beim ersten Abonnenten und bleibt bestehen.
- Jeder Ereignisstrom bekommt eine eigene Warteschlange; der Thread verteilt jede Meldung an alle.
- Bricht die Verbindung ab, verbindet der Thread neu (Wartezeit wächst bis 30 s) und sendet danach „neu_laden“ –
  Meldungen in der Lücke wären sonst verloren, die Oberflächen laden deshalb einmal alles neu.
- Ereignisarten: „aenderung“, „neu_laden“ und „bearbeitung“ (wird gerade bearbeitet, Kanal pacht_bearbeitung, #302).
"""
from __future__ import annotations

import asyncio
import json
import logging
import select
import threading
import time
from typing import Callable

import psycopg2

from .mandanten import DbConfig
from .protokoll import fehlertext

KANAL = "pacht_aenderung"
#: Hinweis „wird gerade bearbeitet“ (Phase 2.1, #302): {objekt: {art, schluessel}, person: {kennung, name}, aktiv}
KANAL_BEARBEITUNG = "pacht_bearbeitung"
log = logging.getLogger(__name__)


class Abonnent:
    def __init__(self, schleife: asyncio.AbstractEventLoop):
        self.schleife = schleife
        self.schlange: asyncio.Queue[dict] = asyncio.Queue(maxsize=200)

    def zustellen(self, ereignis: dict) -> None:
        def rein():
            if self.schlange.full():  # langsamer Leser: alte Meldungen verwerfen, einmal alles neu laden lassen
                while not self.schlange.empty():
                    self.schlange.get_nowait()
                self.schlange.put_nowait({"art": "neu_laden"})
            else:
                self.schlange.put_nowait(ereignis)
        try:
            self.schleife.call_soon_threadsafe(rein)
        except RuntimeError:  # Ereignisschleife schon beendet
            pass


class Lauscher(threading.Thread):
    """LISTEN-Verbindung zu einer Mandanten-Datenbank."""

    def __init__(self, kennung: str, verbinden: Callable[[], "psycopg2.extensions.connection"]):
        super().__init__(name=f"live-{kennung}", daemon=True)
        self.kennung = kennung
        self._verbinden = verbinden
        self._abonnenten: set[Abonnent] = set()
        self._sperre = threading.Lock()
        self._stopp = threading.Event()
        self.verbunden = threading.Event()

    def anmelden(self, a: Abonnent) -> None:
        with self._sperre:
            self._abonnenten.add(a)

    def abmelden(self, a: Abonnent) -> None:
        with self._sperre:
            self._abonnenten.discard(a)

    @property
    def anzahl(self) -> int:
        return len(self._abonnenten)

    def verteilen(self, ereignis: dict) -> None:
        with self._sperre:
            liste = list(self._abonnenten)
        for a in liste:
            a.zustellen(ereignis)

    def stoppen(self) -> None:
        self._stopp.set()

    def run(self) -> None:
        warten, erstes = 1.0, True
        while not self._stopp.is_set():
            conn = None
            try:
                conn = self._verbinden()
                conn.autocommit = True
                with conn.cursor() as cur:
                    cur.execute(f"LISTEN {KANAL}; LISTEN {KANAL_BEARBEITUNG};")
                self.verbunden.set()
                if not erstes:
                    self.verteilen({"art": "neu_laden"})
                erstes, warten = False, 1.0
                while not self._stopp.is_set():
                    if select.select([conn], [], [], 1.0)[0]:
                        conn.poll()
                        while conn.notifies:
                            n = conn.notifies.pop(0)
                            try:
                                daten = json.loads(n.payload)
                            except ValueError:
                                continue
                            art = "bearbeitung" if n.channel == KANAL_BEARBEITUNG else "aenderung"
                            self.verteilen({**daten, "art": art})
            except psycopg2.Error as exc:
                self.verbunden.clear()
                log.warning("Live-Verbindung unterbrochen", extra={"mandant": self.kennung, "fehler": fehlertext(exc)})
                self._stopp.wait(warten)
                warten = min(warten * 2, 30.0)
            finally:
                if conn is not None:
                    try:
                        conn.close()
                    except psycopg2.Error:
                        pass


class Live:
    """Lauscher je Mandant (lazy), für die ganze API-Instanz."""

    def __init__(self, konfig: Callable[[str], DbConfig]):
        self._konfig = konfig
        self._lauscher: dict[str, Lauscher] = {}
        self._sperre = threading.Lock()

    def lauscher(self, kennung: str) -> Lauscher:
        with self._sperre:
            l = self._lauscher.get(kennung)
            if l is None or not l.is_alive():
                c = self._konfig(kennung)

                def verbinden(c=c):
                    return psycopg2.connect(**c.verbindungsparameter(connect_timeout=10,
                                                                     application_name="Pachtverwaltung Live"))
                l = Lauscher(kennung, verbinden)
                l.start()
                self._lauscher[kennung] = l
            return l

    def schliessen(self) -> None:
        with self._sperre:
            for l in self._lauscher.values():
                l.stoppen()
            self._lauscher.clear()


async def strom(lauscher: Lauscher, herzschlag: float = 25.0, hoechstens: int = 0, bis: float = 0.0):
    """SSE-Text: Ereignisse als „data:“, dazwischen Kommentare als Herzschlag (hält Proxys offen).
    `hoechstens` > 0 beendet nach so vielen Ereignissen (für Tests). `bis` (Unix-Zeit, 0 = offen): dann endet der
    Strom mit dem Ereignis {"art": "erneuern"} – der Client verbindet sich mit frischem Token neu, und Anmeldung und
    Rechte werden erneut geprüft (Web #18)."""
    a = Abonnent(asyncio.get_running_loop())
    lauscher.anmelden(a)
    try:
        yield ": verbunden\n\n"
        gesendet = 0
        while True:
            rest = bis - time.time() if bis else herzschlag
            if rest <= 0:
                yield 'data: {"art": "erneuern"}\n\n'
                return
            try:
                e = await asyncio.wait_for(a.schlange.get(), timeout=min(herzschlag, rest))
            except asyncio.TimeoutError:
                if not bis or time.time() < bis:
                    yield f": {int(time.time())}\n\n"
                continue
            yield f"data: {json.dumps(e, ensure_ascii=False)}\n\n"
            gesendet += 1
            if hoechstens and gesendet >= hoechstens:
                return
    finally:
        lauscher.abmelden(a)
