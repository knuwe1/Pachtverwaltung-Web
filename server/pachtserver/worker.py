"""
Worker für Hintergrundaufgaben (Konzept Kap. 10, #272):  python -m pachtserver.worker

- holt wartende Aufträge aller Kommunen (FOR UPDATE SKIP LOCKED – mehrere Worker stören sich nicht),
- führt sie im Namen der Person aus, die den Auftrag erteilt hat (Vorgänge: Akteur und Quelle „Web-Hintergrund“),
- schreibt Fortschritt und Herzschlag über eine eigene Verbindung (sofort sichtbar), die Arbeit selbst läuft in einer
  Transaktion: Abbruch oder Fehler verwerfen sie vollständig,
- erklärt Aufträge, deren Worker ohne Herzschlag verschwunden ist, als abgebrochen mit Fehler.

Je Kommune ein eigener Thread (#11, #48): ein langer Auftrag einer Kommune hält die anderen nicht auf. Welche Kommunen
ein Worker übernimmt, legen `PACHT_WORKER_MANDANTEN` (nur diese, durch Komma getrennt) und `PACHT_WORKER_AUSSER` (alle
außer diesen) fest – so bekommt eine große Kommune eigene Worker (z. B. eigenes Deployment im Helm-Chart), die übrigen
teilen sich einen. Mehrere Worker für dieselbe Kommune stören sich nicht (SKIP LOCKED).
"""
from __future__ import annotations

import json
import logging
import os
import signal
import socket
import threading
import time

import psycopg2
from psycopg2.extras import Json, RealDictCursor
from psycopg2.pool import SimpleConnectionPool

from . import auftraege
from . import zugriffsprotokoll
from . import doubletten  # noqa: F401 – registriert die Aufgabe „paechter_doubletten“
from . import dokumente  # noqa: F401 – registriert „dokumente_erschliessen“
from . import vertragsscan  # registriert „vertragsscan_analysieren“, räumt die Zwischenablage auf
from . import dokumentenordner  # registriert „dokumentenordner_…“, plant den Eingangsordner
from . import dokumentpruefung  # noqa: F401 – registriert „dokumente_pruefen“
from . import gliederung_pruefung  # noqa: F401 – registriert „gliederung_pruefen“
from . import serien_lageplaene  # noqa: F401 – registriert „serien_lageplaene“
from . import sicherung  # noqa: F401 – registriert „sicherung_erstellen“, „sicherung_einspielen“
from . import excel_import  # noqa: F401 – registriert „excel_pruefen“, „excel_import“, „excel_import_ersetzen“
from . import alkis_import  # noqa: F401 – registriert „alkis_pruefen“, „alkis_import“
from . import protokoll
from .protokoll import fehlertext
from . import aussendienst  # noqa: F401 – registriert „aussendienst_paket“
from . import paechter_paket  # noqa: F401 – registriert „paechter_paket“
from . import statistik  # sichert monatlich die Kennzahlen (#374)
from . import statistik_bericht  # noqa: F401 – registriert „statistik_bericht“
from .config import Einstellungen, wert
from .mandanten import Mandant, Mandantenverzeichnis
from .rechte import hat_recht
from .transaktion import Benutzer, transaktion

log = logging.getLogger("pachtserver.worker")

QUELLE = "Web-Hintergrund"
#: so lange darf ein laufender Auftrag ohne Herzschlag bleiben, bevor er als unterbrochen gilt
HERZSCHLAG_FRIST_S = 600
HERZSCHLAG_ALLE_S = 30
#: so oft prüft der Worker je Kommune, ob der Stichtag des Monats schon gespeichert ist (Sekunden)
STICHTAG_PRUEFEN_S = 3600
#: so oft löscht der Worker je Kommune Einträge des Zugriffsprotokolls nach Ablauf der Frist (#44)
ZUGRIFFE_BEREINIGEN_S = 86400
#: höchstens so lange (Minuten) darf ein Auftrag laufen (#11): danach bricht er an der nächsten Fortschrittsmeldung ab,
#: einzelne Datenbankbefehle beendet statement_timeout – sonst hielte ein Auftrag den Thread seiner Kommune unbegrenzt
AUFTRAG_MAX_MIN = 120


def _zeitlimit_s() -> float:
    try:
        minuten = float(wert("PACHT_AUFTRAG_MAX_MIN", str(AUFTRAG_MAX_MIN)) or AUFTRAG_MAX_MIN)
    except ValueError:
        minuten = AUFTRAG_MAX_MIN
    return max(minuten, 1.0) * 60


def _json(obj) -> Json:
    return Json(obj, dumps=lambda o: json.dumps(o, default=str, ensure_ascii=False))


class Worker:
    def __init__(self, verzeichnis: Mandantenverzeichnis, name: str | None = None, frist_s: int = HERZSCHLAG_FRIST_S,
                 nur: frozenset[str] | None = None, ausser: frozenset[str] = frozenset(),
                 zeitlimit_s: float | None = None):
        self.verzeichnis = verzeichnis
        #: höchste Laufzeit eines Auftrags (PACHT_AUFTRAG_MAX_MIN, Vorgabe 120 Minuten)
        self.zeitlimit_s = zeitlimit_s if zeitlimit_s is not None else _zeitlimit_s()
        self.name = name or f"{socket.gethostname()}:{os.getpid()}"
        self.frist_s = frist_s
        #: nur diese Kommunen (None: alle) – ohne die in `ausser`
        self.nur, self.ausser = nur, ausser
        self._stichtag_geprueft: dict[str, float] = {}
        self._zugriffe_bereinigt: dict[str, float] = {}

    # --- Ablauf -------------------------------------------------------------------------------------------------
    def zustaendig(self, kennung: str) -> bool:
        return (self.nur is None or kennung in self.nur) and kennung not in self.ausser

    def _mandanten(self) -> list[Mandant]:
        return [m for m in self.verzeichnis.alle().values() if self.zustaendig(m.kennung)]

    def schritt(self, m: Mandant) -> bool:
        """Für eine Kommune planen und höchstens einen wartenden Auftrag ausführen; True, wenn einer lief."""
        try:
            self._eingang_planen(m)
            self._stichtag_planen(m)
            self._zugriffe_bereinigen(m)
            auftrag = self._naechster(m)
            if auftrag:
                self.ausfuehren(m, auftrag)
                return True
        except psycopg2.Error as exc:  # eine nicht erreichbare Kommune hält die anderen nicht auf
            log.warning("Kommune nicht erreichbar", extra={"mandant": m.kennung, "fehler": fehlertext(exc)})
            self.verzeichnis.verwerfen(m.kennung)
        return False

    def einmal(self) -> int:
        """Je Kommune höchstens einen wartenden Auftrag ausführen (nacheinander); liefert die Zahl der Aufträge."""
        return sum(self.schritt(m) for m in self._mandanten())

    def laufen(self, pause_s: float = 1.0, pruefen_s: float = 30.0) -> None:
        """Je zuständige Kommune ein Thread; neue Kommunen kommen nach spätestens `pruefen_s` dazu, entfernte oder
        deaktivierte beenden ihren Thread selbst."""
        log.info("Worker %s bereit", self.name, extra={"mandant": ",".join(sorted(self.nur)) if self.nur else None})
        threads: dict[str, threading.Thread] = {}
        while True:
            try:
                for m in self._mandanten():
                    t = threads.get(m.kennung)
                    if t is None or not t.is_alive():
                        t = threading.Thread(target=self._kommune_laufen, args=(m.kennung, pause_s),
                                             name=f"worker-{m.kennung}", daemon=True)
                        t.start()
                        threads[m.kennung] = t
            except Exception as exc:  # noqa: BLE001 – z. B. Steuerdatenbank kurz nicht erreichbar
                log.error("Fehler im Worker", exc_info=exc)
            time.sleep(pruefen_s)

    def _kommune_laufen(self, kennung: str, pause_s: float) -> None:
        while True:
            try:
                m = self.verzeichnis.mandant(kennung)  # aktuelle Einstellungen der Kommune
                if m is None or not self.zustaendig(kennung):
                    log.info("Kommune nicht mehr aktiv – Thread beendet", extra={"mandant": kennung})
                    return
                if not self.schritt(m):
                    time.sleep(pause_s)
            except Exception as exc:  # noqa: BLE001 – der Thread läuft weiter, z. B. nach Datenbank-Neustart
                log.error("Fehler im Worker", exc_info=exc, extra={"mandant": kennung})
                time.sleep(5)

    # --- Warteschlange ------------------------------------------------------------------------------------------
    def _verbindung(self, m: Mandant):
        pool = self.verzeichnis.pool(m)
        conn = pool.getconn()
        conn.autocommit = True
        return pool, conn

    def aufraeumen(self, m: Mandant) -> int:
        """Laufende Aufträge ohne Herzschlag (Worker abgestürzt) als Fehler beenden; liefert ihre Zahl."""
        pool, conn = self._verbindung(m)
        try:
            with conn.cursor() as cur:
                cur.execute("""UPDATE pacht_job.auftrag SET status = 'fehler', beendet_am = now(),
                                   fehler = 'Der Auftrag wurde unterbrochen (Worker nicht mehr erreichbar).'
                               WHERE status = 'laeuft' AND herzschlag < now() - make_interval(secs => %s);""",
                            (self.frist_s,))
                anzahl = cur.rowcount
            try:  # liegengebliebene Dateien der Zwischenablage (Vertragsscan, #309)
                vertragsscan.aufraeumen(conn)
            except Exception:  # noqa: BLE001 – Datenbank vor Migration 0008
                conn.rollback()
            return anzahl
        finally:
            conn.autocommit = False
            pool.putconn(conn)

    def _eingang_planen(self, m: Mandant) -> None:
        """Eingangsordner der Kommune regelmäßig verarbeiten (#309), wenn ein Takt eingestellt ist."""
        if not (m.einstellungen or {}).get("eingangsordner_takt_minuten"):
            return
        pool, conn = self._verbindung(m)
        try:
            dokumentenordner.automatisch_planen(conn, m.einstellungen)
        finally:
            conn.autocommit = False
            pool.putconn(conn)

    def _stichtag_planen(self, m: Mandant) -> None:
        """Einmal im Monat die Kennzahlen als Stichtag speichern (#374) – wie das Plugin beim Start."""
        if (m.einstellungen or {}).get("statistik_stichtag_monatlich") is False:  # z. B. Pilotkopie
            return
        if time.monotonic() - self._stichtag_geprueft.get(m.kennung, -STICHTAG_PRUEFEN_S) < STICHTAG_PRUEFEN_S:
            return
        self._stichtag_geprueft[m.kennung] = time.monotonic()
        pool, conn = self._verbindung(m)
        try:
            if statistik.monatlich_sichern(conn):
                log.info("Kennzahlen des Monats als Stichtag gespeichert", extra={"mandant": m.kennung})
        except psycopg2.Error as exc:  # z. B. Datenbank ohne Statistiktabellen – nicht den Worker aufhalten
            log.warning("Stichtag nicht gespeichert", extra={"mandant": m.kennung, "fehler": fehlertext(exc)})
        finally:
            conn.autocommit = False
            pool.putconn(conn)

    def _zugriffe_bereinigen(self, m: Mandant) -> None:
        """Einmal am Tag: Einträge des Zugriffsprotokolls nach der Aufbewahrungsfrist der Kommune löschen (#44)."""
        if time.monotonic() - self._zugriffe_bereinigt.get(m.kennung, -ZUGRIFFE_BEREINIGEN_S) < ZUGRIFFE_BEREINIGEN_S:
            return
        self._zugriffe_bereinigt[m.kennung] = time.monotonic()
        pool, conn = self._verbindung(m)
        try:
            anzahl = zugriffsprotokoll.bereinigen(conn, m.einstellungen)
            if anzahl:
                log.info("Zugriffsprotokoll bereinigt (%s Einträge nach Ablauf der Frist gelöscht)", anzahl,
                         extra={"mandant": m.kennung})
        except psycopg2.Error as exc:  # z. B. Datenbank vor Migration 0021
            log.warning("Zugriffsprotokoll nicht bereinigt", extra={"mandant": m.kennung, "fehler": fehlertext(exc)})
        finally:
            conn.autocommit = False
            pool.putconn(conn)

    def _naechster(self, m: Mandant) -> dict | None:
        self.aufraeumen(m)
        pool, conn = self._verbindung(m)
        try:
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute("""UPDATE pacht_job.auftrag SET status = 'laeuft', begonnen_am = now(), herzschlag = now(),
                                   worker = %s
                               WHERE id = (SELECT id FROM pacht_job.auftrag WHERE status = 'wartend' AND NOT abbrechen
                                           ORDER BY id FOR UPDATE SKIP LOCKED LIMIT 1)
                               RETURNING *;""", (self.name,))
                r = cur.fetchone()
                return dict(r) if r else None
        finally:
            conn.autocommit = False
            pool.putconn(conn)

    # --- Ausführung ---------------------------------------------------------------------------------------------
    def _arbeitszugang(self, m: Mandant, aufgabe, pool):
        """Verbindung für die Arbeit eines Auftrags: der technische Benutzer der Anwendung – für Bestandsaufgaben
        (Recht „bestand_verwalten“: Sicherung wiederherstellen, ersetzende Importe) ein eigener Benutzer mit der Rolle
        pacht_bestand (#367). Dessen Zugangsdaten kennt nur der Worker. -> (Pool, DbConfig, eigener Pool?)"""
        if aufgabe.recht != "bestand_verwalten":
            return pool, self.verzeichnis.config(m), False
        user, passwort = wert("PACHT_BESTAND_DB_USER"), wert("PACHT_BESTAND_DB_PASSWORT")
        if not (user and passwort):
            raise PermissionError("Für Bestandsaufgaben ist kein Datenbankzugang eingerichtet "
                                  "(PACHT_BESTAND_DB_USER / PACHT_BESTAND_DB_PASSWORT am Worker).")
        cfg = m.config(user, passwort)
        eigen = SimpleConnectionPool(1, 1, **cfg.verbindungsparameter(application_name="Pachtverwaltung Bestand"))
        return eigen, cfg, True

    def ausfuehren(self, m: Mandant, auftrag: dict) -> str:
        pool, status_conn = self._verbindung(m)
        stopp = threading.Event()
        sperre = threading.Lock()

        def schreibe(sql: str, *werte):
            with sperre, status_conn.cursor() as cur:
                cur.execute(sql, werte)
                return cur.fetchone() if cur.description else None

        def herzschlag():
            while not stopp.wait(HERZSCHLAG_ALLE_S):
                schreibe("UPDATE pacht_job.auftrag SET herzschlag = now() WHERE id = %s;", auftrag["id"])

        zuletzt = [0.0]
        beginn = time.monotonic()
        frist = beginn + self.zeitlimit_s

        def fortschritt(i: int, n: int, text: str = "") -> bool:
            jetzt = time.monotonic()
            if jetzt > frist:
                return False  # Zeitlimit: wie ein Abbruch, die Meldung setzt der Worker
            if jetzt - zuletzt[0] < 0.25 and i < n:
                return True  # nicht bei jedem Schritt schreiben
            zuletzt[0] = jetzt
            r = schreibe("UPDATE pacht_job.auftrag SET fortschritt_i = %s, fortschritt_n = %s, fortschritt_text = %s, "
                         "herzschlag = now() WHERE id = %s RETURNING abbrechen;", int(i), int(n), text or "",
                         auftrag["id"])
            return not (r and r[0])

        aufgabe = auftraege.AUFGABEN.get(auftrag["art"])
        kennung, akteur = auftrag["angelegt_kennung"], auftrag["angelegt_akteur"]
        name = akteur[:-len(f" ({kennung})")] if akteur.endswith(f" ({kennung})") else akteur
        benutzer = Benutzer(kennung, name, frozenset(auftrag["angelegt_rollen"] or ()))
        takt = threading.Thread(target=herzschlag, daemon=True)
        takt.start()
        fehler_exc = None
        try:
            if aufgabe is None:
                raise ValueError(f"Unbekannte Aufgabe „{auftrag['art']}“.")
            if not hat_recht(benutzer.rollen, aufgabe.recht):
                raise PermissionError("Für diese Aufgabe fehlt das Recht.")
            parameter = auftrag["parameter"] or {}
            arbeit_pool, cfg, eigener = self._arbeitszugang(m, aufgabe, pool)
            try:
                with transaktion(arbeit_pool, cfg, benutzer, QUELLE, parameter.get("grund")) as db:
                    db.mandant_einstellungen = m.einstellungen  # z. B. Eingangsordner (#309) – nie aus den Parametern
                    db.auftrag_id = auftrag["id"]
                    db.pruefspur = self.verzeichnis.pruefspur(m.kennung)  # Anker außerhalb der Datenbank (Web #18)
                    with db.get_cursor() as cur:  # gilt bis zum Ende der Transaktion, auch für lange Einzelbefehle
                        cur.execute("SELECT set_config('statement_timeout', %s, true);",
                                    (str(max(int((frist - time.monotonic()) * 1000), 1000)),))
                    ergebnis = aufgabe.ausfuehren(db, parameter, fortschritt)
            finally:
                if eigener:
                    arbeit_pool.closeall()
            status, felder = "fertig", (_json(ergebnis), None)
        except auftraege.Abgebrochen:
            status, felder = "abgebrochen", (None, None)
        except Exception as exc:  # noqa: BLE001 – Fehler gehört in den Auftrag, der Worker läuft weiter
            status, felder = "fehler", (None, str(exc).strip().splitlines()[0] if str(exc).strip() else type(exc).__name__)
            fehler_exc = exc
        finally:
            stopp.set()
            takt.join(timeout=5)
        if status in ("abgebrochen", "fehler") and time.monotonic() > frist:
            status, felder = "fehler", (None, f"Zeitlimit von {self.zeitlimit_s / 60:g} Minuten überschritten – "
                                              "Auftrag abgebrochen, keine Änderungen gespeichert.")
        # Protokoll ohne Parameter und Ergebnis (die können Personendaten enthalten), Fehler ohne Meldungstext (#40)
        log.log(logging.WARNING if fehler_exc else logging.INFO, "Auftrag beendet", exc_info=fehler_exc,
                extra={"mandant": m.kennung, "auftrag": auftrag["id"], "art": auftrag["art"], "status": status,
                       "dauer_ms": round((time.monotonic() - beginn) * 1000)})
        try:
            # Passwörter (z. B. gemeinsames Passwort der Pächter-Pakete, #371) bleiben nie in den Parametern stehen
            schreibe("UPDATE pacht_job.auftrag SET status = %s, ergebnis = %s, fehler = %s, beendet_am = now(), "
                     "herzschlag = now(), parameter = parameter - 'passwort' WHERE id = %s;", status, *felder,
                     auftrag["id"])
        finally:
            status_conn.autocommit = False
            pool.putconn(status_conn)
        return status


def _beenden(signum, _frame) -> None:
    """SIGTERM (docker stop, Kubernetes): sofort beenden. Als PID 1 im Container ignorierte Python das Signal sonst und
    würde erst nach der Frist hart beendet. Ein laufender Auftrag wird verworfen (Transaktion), der nächste Worker
    erklärt ihn nach Ablauf des Herzschlags als unterbrochen."""
    log.info("Worker beendet (Signal %s)", signum)
    raise SystemExit(0)


def main() -> None:
    protokoll.einrichten()
    signal.signal(signal.SIGTERM, _beenden)
    e = Einstellungen.aus_umgebung()
    nur = liste(os.environ.get("PACHT_WORKER_MANDANTEN", ""))
    Worker(Mandantenverzeichnis(e.steuer_dsn, e.app_db_user, e.app_db_passwort), nur=nur or None,
           ausser=liste(os.environ.get("PACHT_WORKER_AUSSER", ""))).laufen()


def liste(wert_text: str) -> frozenset[str]:
    return frozenset(k.strip() for k in wert_text.split(",") if k.strip())


if __name__ == "__main__":
    main()
