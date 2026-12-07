"""
Eine Anfrage = eine Transaktion auf der Datenbank des Mandanten (Konzept Kap. 4 und 6, #269).

`TransaktionsDB` bietet den Fachdiensten aus `core/` dieselbe Schnittstelle wie der `DatabaseManager` des Plugins
(`get_cursor`, `sitzung`, `config`), arbeitet aber auf **einer** Verbindung in **einer** Transaktion:

- Akteur, Quelle und Begründung für die Vorgänge werden per `set_config(…, true)` nur für diese Transaktion gesetzt.
  So können sie im Verbindungspool nicht in die Anfrage eines anderen Benutzers durchsickern (das Plugin setzt sie
  sitzungsweit, `core/db.py`).
- Jeder `get_cursor`-Block läuft in einem Savepoint. Ein Fehler darin macht wie im Plugin nur diesen Block rückgängig;
  die Transaktion bleibt nutzbar.
- Am Ende der Anfrage wird alles gemeinsam bestätigt oder verworfen.
"""
from __future__ import annotations

import itertools
import logging
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Iterator

from psycopg2.extras import RealDictCursor

from pachtkern.db import DbConfig

ANWENDUNG = "Pachtverwaltung Web"
#: Sitzungsvariablen, die die Trigger der Vorgänge lesen (pachtkern/schema/init/22_vorgang.sql)
BEARBEITER, QUELLE, GRUND = "pacht.bearbeiter", "pacht.quelle", "pacht.aenderungsgrund"
#: Kennung eines Geschäftsvorfalls über mehrere Anfragen (negativ, Migration 0004, #274)
GESCHAEFTSVORFALL = "pacht.geschaeftsvorfall"


@dataclass(frozen=True)
class Benutzer:
    kennung: str
    name: str
    rollen: frozenset[str] = field(default_factory=frozenset)
    #: unveränderliche Konto-ID des Anmeldedienstes (Claim sub); leer bei Hintergrundaufgaben und Werkzeugen
    sub: str = ""
    #: Ablauf des Zugriffstokens (Unix-Zeit, Claim exp); 0 = ohne Token. Lange Ströme enden spätestens dann (Web #18).
    gueltig_bis: float = 0.0

    @property
    def akteur(self) -> str:
        """So erscheint die Person in den Vorgängen."""
        return f"{self.name} ({self.kennung})" if self.name and self.name != self.kennung else self.kennung


class TransaktionsDB:
    """Ersatz für `DatabaseManager` innerhalb einer Anfrage (siehe Modulbeschreibung)."""

    _zaehler = itertools.count(1)

    def __init__(self, conn, config: DbConfig, benutzer: Benutzer, quelle: str, grund: str | None = None,
                 geschaeftsvorfall: int | None = None):
        self._conn = conn
        self.config = config
        self.benutzer = benutzer
        if geschaeftsvorfall is not None and geschaeftsvorfall >= 0:
            raise ValueError("Geschäftsvorfälle der Web-Anwendung sind negativ (neuer_geschaeftsvorfall).")
        self._basis = {BEARBEITER: benutzer.akteur, QUELLE: quelle, GRUND: (grund or "").strip(),
                       GESCHAEFTSVORFALL: "" if geschaeftsvorfall is None else str(geschaeftsvorfall)}
        self._sitzung: list[dict[str, str]] = []
        self._nach_commit: list = []

    def nach_commit(self, aufgabe) -> None:
        """Erst ausführen, wenn die Transaktion bestätigt ist – z. B. Dateien löschen, deren Zeilen in dieser
        Transaktion gelöscht werden (bei Rollback bleiben sie)."""
        self._nach_commit.append(aufgabe)

    @property
    def grund(self) -> str:
        """Begründung der Anfrage (Kopf X-Pacht-Begruendung), für Fachdienste mit eigenem Parameter `grund`."""
        return self._basis[GRUND]

    # --- Schnittstelle der Fachdienste ------------------------------------------------------------------------
    @contextmanager
    def sitzung(self, grund: str | None = None, quelle: str | None = None):
        """Wie `DatabaseManager.sitzung`: Begründung bzw. Quelle für die Änderungen im Block; innere gehen vor."""
        werte = {}
        if grund and grund.strip():
            werte[GRUND] = grund.strip()
        if quelle:
            # Fachdienste setzen eigene Quellen („Pächter löschen“). Im Web bleibt die Herkunft erkennbar
            # („Web – Pächter löschen“) – sonst griffe auch die Begründungspflicht für Web-Quellen nicht (#303).
            basis = self._basis[QUELLE]
            werte[QUELLE] = quelle if quelle.startswith(basis) else f"{basis} – {quelle}"
        self._sitzung.append(werte)
        try:
            yield self
        finally:
            self._sitzung.pop()

    @contextmanager
    def get_cursor(self, commit: bool = False) -> Iterator:
        """Cursor auf der Transaktion der Anfrage. `commit` bestätigt nicht sofort; bestätigt wird am Ende der
        Anfrage. Der Block läuft in einem Savepoint (Fehler → nur dieser Block wird zurückgenommen)."""
        sp = f"sp_{next(self._zaehler)}"
        with self._conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(f"SAVEPOINT {sp};")
            try:
                self._setze_sitzungswerte(cur)
                yield cur
            except Exception:
                cur.execute(f"ROLLBACK TO SAVEPOINT {sp};")
                raise
            else:
                cur.execute(f"RELEASE SAVEPOINT {sp};")

    def neuer_geschaeftsvorfall(self) -> int:
        """Kennung für einen Geschäftsvorfall über mehrere Anfragen (Assistenten); bei jeder Anfrage mitgeben."""
        with self.get_cursor() as cur:
            cur.execute("SELECT -nextval('pacht.geschaeftsvorfall_web_seq') AS gv;")
            return int(cur.fetchone()["gv"])

    def geschaeftsvorfall_passt(self) -> bool:
        """Web #18: der mitgegebene Geschäftsvorfall muss schon ausgegeben sein (neuer_geschaeftsvorfall) und darf
        noch keine Einträge einer anderen Person tragen – so lassen sich keine fremden Vorgänge anhängen."""
        text = self._basis[GESCHAEFTSVORFALL]
        if not text:
            return True
        gv, kennung = int(text), self.benutzer.kennung
        with self.get_cursor() as cur:
            cur.execute("""
                SELECT COALESCE(pg_sequence_last_value('pacht.geschaeftsvorfall_web_seq'), 0) >= %s AS ausgegeben,
                       EXISTS (SELECT 1 FROM pacht.vorgang_aktion
                               WHERE geschaeftsvorfall = %s AND akteur <> %s AND right(akteur, %s) <> %s) AS fremd;""",
                        (-gv, gv, kennung, len(kennung) + 2, f"({kennung})"))
            r = cur.fetchone()
        return bool(r["ausgegeben"]) and not r["fremd"]

    def test_connection(self) -> tuple[bool, str]:
        with self.get_cursor() as cur:
            cur.execute("SELECT PostGIS_Lib_Version() AS v;")
            return True, f"Verbunden mit {self.config.database} (PostGIS {cur.fetchone()['v']})"

    # --- intern -----------------------------------------------------------------------------------------------
    def _werte(self) -> dict[str, str]:
        werte = dict(self._basis)
        for w in self._sitzung:
            werte.update(w)
        return werte

    def _setze_sitzungswerte(self, cur) -> None:
        # immer alle drei setzen – sonst bliebe ein Grund aus einem früheren sitzung()-Block in der Transaktion stehen
        for name, wert in self._werte().items():
            cur.execute("SELECT set_config(%s, %s, true);", (name, wert))


@contextmanager
def transaktion(pool, config: DbConfig, benutzer: Benutzer, quelle: str = "Web",
                grund: str | None = None, geschaeftsvorfall: int | None = None) -> Iterator[TransaktionsDB]:
    """Verbindung aus dem Pool, eine Transaktion, am Ende bestätigen oder verwerfen und zurückgeben."""
    conn = pool.getconn()
    ok = False
    try:
        conn.autocommit = False
        with conn.cursor() as cur:
            cur.execute("SELECT set_config('application_name', %s, true);", (ANWENDUNG,))
        db = TransaktionsDB(conn, config, benutzer, quelle, grund, geschaeftsvorfall)
        yield db
        conn.commit()
        ok = True
        for aufgabe in db._nach_commit:
            try:
                aufgabe()
            except Exception:  # noqa: BLE001 – die Daten sind gespeichert; Aufräumen darf nicht scheitern lassen
                logging.getLogger("pachtserver").exception("Aufgabe nach dem Bestätigen fehlgeschlagen")
    finally:
        if not ok:
            conn.rollback()
        pool.putconn(conn)
