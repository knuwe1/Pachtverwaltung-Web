"""
Mandanten (Konzept Kap. 4, #269): eine Datenbank je Kommune, verzeichnet in einer kleinen Steuerdatenbank.

Die Steuerdatenbank enthält keine Passwörter. Die API verbindet sich mit jeder Mandanten-Datenbank über einen eigenen
technischen Benutzer `pacht_app_<kennung>` in der Rolle `pacht_arbeitsplatz` (Sicherheit #43, Spalte `mandant.db_user`):
ein Fehler in der Mandantenauswahl oder ein bekannt gewordenes Passwort öffnet so nur eine Kommune. Die Passwörter
leiten API, Worker und Verwaltung aus einem Schlüssel ab (`PACHT_MANDANTEN_SCHLUESSEL`, besser `…_FILE`); eine Datei je
Kommune in `PACHT_MANDANTEN_PASSWOERTER` geht vor (Wechsel für eine einzelne Kommune). Ohne Eintrag in `db_user` gilt
der gemeinsame Benutzer aus PACHT_APP_DB_USER (Übergang; im Betrieb mit Warnung).
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import os
import re
import threading
import time
from dataclasses import dataclass, field

import psycopg2
import psycopg2.errors
from psycopg2.extras import RealDictCursor
from psycopg2.pool import PoolError, ThreadedConnectionPool

from pachtkern.db import DbConfig

from . import kennzahlen
from .config import GeheimnisFehlt, wert

KENNUNG = re.compile(r"^[a-z0-9][a-z0-9-]{1,40}$")

STEUER_SCHEMA = """
CREATE TABLE IF NOT EXISTS mandant (
    kennung         text PRIMARY KEY CHECK (kennung ~ '^[a-z0-9][a-z0-9-]{1,40}$'),
    name            text NOT NULL,
    db_host         text NOT NULL,
    db_port         integer NOT NULL DEFAULT 5432,
    db_name         text NOT NULL,
    anmeldebereich  text,
    db_user         text,
    einstellungen   jsonb NOT NULL DEFAULT '{}'::jsonb,
    aktiv           boolean NOT NULL DEFAULT true,
    erstellt_am     timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE mandant ADD COLUMN IF NOT EXISTS db_user text;
COMMENT ON TABLE mandant IS 'Kommunen der Pachtverwaltung: je Mandant eine eigene Datenbank (ohne Passwörter)';
COMMENT ON COLUMN mandant.db_user IS 'technischer Benutzer der API für diese Datenbank (leer: gemeinsamer Benutzer)';

-- Prüfspur-Anker (Web #18): Stand der Prüfsummenkette jeder Kommune außerhalb ihrer Datenbank, nur anfügbar.
-- anlass 'pruefung': erfolgreiche Integritätsprüfung; 'wiederherstellung': Sicherung eingespielt (Person, Grund,
-- SHA-256 der Datei, Stand vorher und nachher). Die nächste Prüfung vergleicht mit dem neuesten Anker.
CREATE TABLE IF NOT EXISTS pruefspur_anker (
    id          bigserial PRIMARY KEY,
    zeit        timestamptz NOT NULL DEFAULT now(),
    mandant     text NOT NULL,
    anlass      text NOT NULL CHECK (anlass IN ('pruefung', 'wiederherstellung')),
    kennung     text NOT NULL,
    anzahl      bigint,
    letzte      text,
    details     jsonb NOT NULL DEFAULT '{}'::jsonb
);
CREATE INDEX IF NOT EXISTS pruefspur_anker_mandant ON pruefspur_anker (mandant, id DESC);
COMMENT ON TABLE pruefspur_anker IS 'Stand der Prüfsummenketten der Vorgänge je Kommune, nur anfügbar (Web #18)';
CREATE OR REPLACE FUNCTION pruefspur_unveraenderlich() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Die Prüfspur-Anker lassen sich nicht ändern oder löschen (%).', TG_OP
        USING ERRCODE = 'insufficient_privilege';
END $$;
DROP TRIGGER IF EXISTS pruefspur_unveraenderlich ON pruefspur_anker;
CREATE TRIGGER pruefspur_unveraenderlich BEFORE UPDATE OR DELETE ON pruefspur_anker
    FOR EACH ROW EXECUTE FUNCTION pruefspur_unveraenderlich();
DROP TRIGGER IF EXISTS pruefspur_nicht_leeren ON pruefspur_anker;
CREATE TRIGGER pruefspur_nicht_leeren BEFORE TRUNCATE ON pruefspur_anker
    FOR EACH STATEMENT EXECUTE FUNCTION pruefspur_unveraenderlich();
"""
#: ein Anmeldebereich gehört genau einer Kommune – sonst gälten die Rollen einer Person in beiden (Sicherheit #13)
#: Ausnahme nur für Wegwerf-Mandanten der Tests außerhalb des Betriebs: Einstellung anmeldebereich_mitnutzen
STEUER_INDEX = ("CREATE UNIQUE INDEX IF NOT EXISTS mandant_anmeldebereich_eindeutig "
                "ON mandant ((coalesce(anmeldebereich, kennung))) "
                "WHERE NOT coalesce((einstellungen->>'anmeldebereich_mitnutzen')::boolean, false);")


class Ausgelastet(PoolError):
    """Alle Verbindungen zur Datenbank der Kommune sind länger als die Wartezeit belegt."""


class WartenderPool(ThreadedConnectionPool):
    """Pool, der bei voller Belegung wartet statt abzubrechen (ThreadedConnectionPool wirft sofort PoolError).
    Gefunden im Lasttest (#274): mehr gleichzeitige Anfragen als Verbindungen."""

    def __init__(self, minconn: int, maxconn: int, *args, wartezeit_s: float = 10.0, mandant: str | None = None,
                 **kwargs):
        super().__init__(minconn, maxconn, *args, **kwargs)
        self._frei = threading.BoundedSemaphore(maxconn)
        self.wartezeit_s = wartezeit_s
        #: Kennung der Kommune für die Kennzahlen (#46); ohne sie zählt der Pool nicht mit
        self.mandant = mandant
        if mandant:
            kennzahlen.POOL_GROESSE.labels(mandant).set(maxconn)

    def getconn(self, key=None):
        if not self._frei.acquire(timeout=self.wartezeit_s):
            if self.mandant:
                kennzahlen.POOL_AUSGELASTET.labels(self.mandant).inc()
            raise Ausgelastet("Die Datenbank ist ausgelastet – bitte gleich noch einmal versuchen.")
        try:
            conn = super().getconn(key)
        except Exception:
            self._frei.release()
            raise
        if self.mandant:
            kennzahlen.POOL_BELEGT.labels(self.mandant).inc()
        return conn

    def putconn(self, conn=None, key=None, close=False):
        try:
            super().putconn(conn, key, close)
        finally:
            self._frei.release()
            if self.mandant:
                kennzahlen.POOL_BELEGT.labels(self.mandant).dec()


@dataclass(frozen=True)
class Mandant:
    kennung: str
    name: str
    db_host: str
    db_port: int
    db_name: str
    anmeldebereich: str | None = None
    #: eigener technischer Benutzer der Kommune (#43); None: gemeinsamer Benutzer (Übergang)
    db_user: str | None = None
    #: Einstellungen je Mandant aus der Steuerdatenbank, z. B. {"hintergrund": [Luftbild-WMS …]}
    einstellungen: dict = field(default_factory=dict, compare=False)

    @property
    def bereich(self) -> str:
        """Anmeldebereich (Realm) der Kommune; ohne Eintrag gleich der Kennung."""
        return self.anmeldebereich or self.kennung

    def config(self, user: str, password: str) -> DbConfig:
        """Verbindungsdaten der Mandanten-Datenbank. TLS (#42): je Mandant `db_sslmode`/`db_sslrootcert` in den
        Einstellungen, sonst die Vorgabe PACHT_DB_SSLMODE/PACHT_DB_SSLROOTCERT (leer: libpq bzw. PGSSLMODE)."""
        e = self.einstellungen or {}
        return DbConfig(host=self.db_host, port=self.db_port, database=self.db_name, user=user, password=password,
                        sslmode=str(e.get("db_sslmode") or os.environ.get("PACHT_DB_SSLMODE", "")),
                        sslrootcert=str(e.get("db_sslrootcert") or os.environ.get("PACHT_DB_SSLROOTCERT", "")))


#: TLS-Modi, die das Zertifikat des Datenbankservers prüfen
TLS_GEPRUEFT = ("verify-ca", "verify-full")


def tls_geprueft(cfg: DbConfig) -> bool:
    return (cfg.sslmode or os.environ.get("PGSSLMODE", "")) in TLS_GEPRUEFT


def tls_vorgabe() -> dict[str, str]:
    """TLS-Vorgabe für Verbindungen ohne Mandant (Verwaltung, Migration): PACHT_DB_SSLMODE/PACHT_DB_SSLROOTCERT als
    libpq-Parameter; leer bleibt es bei libpq (PGSSLMODE/PGSSLROOTCERT) bzw. den Angaben in PACHT_STEUER_DSN."""
    werte = {"sslmode": os.environ.get("PACHT_DB_SSLMODE", ""), "sslrootcert": os.environ.get("PACHT_DB_SSLROOTCERT", "")}
    return {k: v for k, v in werte.items() if v}


def eigener_benutzer(kennung: str) -> str:
    """Name des technischen Benutzers einer Kommune (#43)."""
    return "pacht_app_" + kennung.replace("-", "_")


def mandanten_passwort(kennung: str, benutzer: str) -> str:
    """Passwort des eigenen technischen Benutzers: Datei `<PACHT_MANDANTEN_PASSWOERTER>/<kennung>`, sonst abgeleitet aus
    PACHT_MANDANTEN_SCHLUESSEL (HMAC-SHA256 über den Benutzernamen) – API, Worker und Verwaltung kommen ohne gemeinsame
    Passwortliste zum selben Wert. Fehlt beides: GeheimnisFehlt."""
    ordner = os.environ.get("PACHT_MANDANTEN_PASSWOERTER", "")
    if ordner and KENNUNG.match(kennung):
        datei = os.path.join(ordner, kennung)
        if os.path.isfile(datei):
            with open(datei, encoding="utf-8") as f:
                pw = f.read().rstrip("\r\n")
            if pw:
                return pw
    schluessel = wert("PACHT_MANDANTEN_SCHLUESSEL")
    if not schluessel:
        raise GeheimnisFehlt(f"Kein Passwort für den Datenbank-Benutzer der Kommune {kennung}: "
                             "PACHT_MANDANTEN_SCHLUESSEL (oder …_FILE) bzw. PACHT_MANDANTEN_PASSWOERTER fehlt.")
    return hmac.new(schluessel.encode(), f"pacht-db:{benutzer}".encode(), hashlib.sha256).hexdigest()


class Mandantenverzeichnis:
    """Liest die Mandanten aus der Steuerdatenbank (kurz zwischengespeichert) und hält je Mandant einen Pool."""

    def __init__(self, steuer_dsn: str, app_user: str, app_passwort: str, max_verbindungen: int = 10,
                 cache_sekunden: float = 30.0):
        self.steuer_dsn = steuer_dsn
        self.app_user, self.app_passwort = app_user, app_passwort
        self.max_verbindungen = max_verbindungen
        self.cache_sekunden = cache_sekunden
        self._cache: tuple[float, dict[str, Mandant]] | None = None
        self._pools: dict[str, tuple[Mandant, ThreadedConnectionPool]] = {}
        self._sperre = threading.Lock()

    def _steuer_passwort(self) -> dict[str, str]:
        """Steht im DSN kein Passwort, gilt das des technischen Benutzers (#47): so kann das Passwort aus einer
        Secret-Datei kommen (PACHT_APP_DB_PASSWORT_FILE) statt im DSN zu stehen."""
        try:
            hat_passwort = "password" in psycopg2.extensions.parse_dsn(self.steuer_dsn)
        except psycopg2.ProgrammingError:
            return {}
        return {} if hat_passwort or not self.app_passwort else {"password": self.app_passwort}

    def alle(self, frisch: bool = False) -> dict[str, Mandant]:
        """`frisch`: neu lesen, wenn der Stand älter als 2 s ist (Auswahl der Kommunen nach dem Anlegen)."""
        jetzt = time.monotonic()
        if self._cache and jetzt - self._cache[0] < (2.0 if frisch else self.cache_sekunden):
            return self._cache[1]
        conn = psycopg2.connect(self.steuer_dsn, connect_timeout=5, **self._steuer_passwort())
        try:
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                # db_user über to_jsonb: Steuerdatenbanken vor #43 (ohne die Spalte) bleiben lesbar
                cur.execute("SELECT kennung, name, db_host, db_port, db_name, anmeldebereich, einstellungen, "
                            "to_jsonb(mandant)->>'db_user' AS db_user FROM mandant WHERE aktiv ORDER BY name;")
                mandanten = {r["kennung"]: Mandant(**r) for r in cur.fetchall()}
        finally:
            conn.close()
        self._cache = (jetzt, mandanten)
        return mandanten

    def mandant(self, kennung: str) -> Mandant | None:
        if not KENNUNG.match(kennung or ""):
            return None
        m = self.alle().get(kennung)
        if m is None and self._cache and time.monotonic() - self._cache[0] > 2.0:
            self._cache = None  # neu angelegte Kommune sofort finden, nicht erst nach Ablauf des Zwischenspeichers
            m = self.alle().get(kennung)
        return m

    def bereich_eindeutig(self, m: Mandant, mitnutzen_erlaubt: bool = False) -> bool:
        """Darf die Kommune ihren Anmeldebereich nutzen? Ja, wenn kein anderer aktiver Mandant ihn nutzt; teilen ihn
        mehrere, nur die Kommune, deren Kennung so heißt wie der Bereich. Schützt auch Steuerdatenbanken, in denen der
        Index noch nicht angelegt werden konnte. `mitnutzen_erlaubt` (nur Entwicklung und Test): Wegwerf-Mandanten der
        Tests mit der Einstellung anmeldebereich_mitnutzen dürfen den Demo-Bereich mitbenutzen."""
        if m.kennung == m.bereich or (mitnutzen_erlaubt and m.einstellungen.get("anmeldebereich_mitnutzen") is True):
            return True
        return not any(o.kennung != m.kennung and o.bereich == m.bereich for o in self.alle().values())

    def config(self, m: Mandant) -> DbConfig:
        """Verbindungsdaten der Kommune: ihr eigener technischer Benutzer, sonst der gemeinsame (Übergang)."""
        if m.db_user:
            return m.config(m.db_user, mandanten_passwort(m.kennung, m.db_user))
        return m.config(self.app_user, self.app_passwort)

    def pool(self, m: Mandant) -> ThreadedConnectionPool:
        with self._sperre:
            vorhanden = self._pools.get(m.kennung)
            if vorhanden and vorhanden[0] == m:
                return vorhanden[1]
            if vorhanden:  # Verbindungsdaten geändert
                vorhanden[1].closeall()
            c = self.config(m)
            if os.environ.get("PACHT_UMGEBUNG", "betrieb") == "betrieb":
                log = logging.getLogger("pachtserver")
                if not tls_geprueft(c):
                    log.warning("Verbindung zur Datenbank ohne geprüftes TLS (sslmode verify-full empfohlen)",
                                extra={"mandant": m.kennung})
                if not m.db_user:
                    log.warning("Kommune nutzt den gemeinsamen Datenbank-Benutzer (eigenen Benutzer einrichten: "
                                "verwaltung mandant-anlegen mit PACHT_MANDANTEN_SCHLUESSEL)", extra={"mandant": m.kennung})
            pool = WartenderPool(0, self.max_verbindungen, mandant=m.kennung,
                                **c.verbindungsparameter(connect_timeout=5))
            self._pools[m.kennung] = (m, pool)
            return pool

    def verwerfen(self, kennung: str) -> None:
        """Pool einer Kommune schließen und das Verzeichnis neu lesen – nach Verbindungsfehlern, z. B. wenn die
        Datenbank entfernt oder neu angelegt wurde."""
        with self._sperre:
            vorhanden = self._pools.pop(kennung, None)
            self._cache = None
        if vorhanden:
            vorhanden[1].closeall()

    def pruefspur(self, kennung: str) -> "PruefspurAblage":
        return PruefspurAblage(self, kennung)

    def steuer_verbindung(self):
        return psycopg2.connect(self.steuer_dsn, connect_timeout=5, **self._steuer_passwort())

    def schliessen(self) -> None:
        with self._sperre:
            for _, pool in self._pools.values():
                pool.closeall()
            self._pools.clear()


class PruefspurAblage:
    """Anker der Prüfsummenkette einer Kommune in der Steuerdatenbank (Web #18). Fehlt die Tabelle oder das Recht
    (Steuerdatenbank noch nicht aktualisiert), wird gewarnt und ohne Anker weitergearbeitet."""

    def __init__(self, verzeichnis: Mandantenverzeichnis, mandant: str):
        self.verzeichnis, self.mandant = verzeichnis, mandant

    def _ausfuehren(self, befehl: str, werte: tuple, holen: bool = False):
        try:
            conn = self.verzeichnis.steuer_verbindung()
        except psycopg2.Error:
            logging.getLogger("pachtserver").warning("Prüfspur: Steuerdatenbank nicht erreichbar",
                                                     extra={"mandant": self.mandant})
            return None
        try:
            with conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute(befehl, werte)
                return cur.fetchone() if holen else True
        except (psycopg2.errors.UndefinedTable, psycopg2.errors.InsufficientPrivilege):
            logging.getLogger("pachtserver").warning("Prüfspur-Anker fehlen in der Steuerdatenbank (verwaltung "
                                                     "steuerung-einrichten und app-benutzer-einrichten ausführen)",
                                                     extra={"mandant": self.mandant})
            return None
        finally:
            conn.close()

    def letzter(self, hoechstens: int | None = None) -> dict | None:
        """Neuester Anker; mit `hoechstens` der neueste aus einer Prüfung mit höchstens so vielen Einträgen."""
        if hoechstens is None:
            return self._ausfuehren("SELECT anlass, anzahl, letzte, zeit FROM pruefspur_anker WHERE mandant = %s "
                                    "ORDER BY id DESC LIMIT 1;", (self.mandant,), holen=True)
        return self._ausfuehren("SELECT anlass, anzahl, letzte, zeit FROM pruefspur_anker WHERE mandant = %s "
                                "AND anlass = 'pruefung' AND anzahl <= %s ORDER BY id DESC LIMIT 1;",
                                (self.mandant, int(hoechstens)), holen=True)

    def festhalten(self, anlass: str, kennung: str, anzahl: int | None, letzte: str | None,
                   details: dict | None = None) -> bool:
        import json
        return bool(self._ausfuehren(
            "INSERT INTO pruefspur_anker (mandant, anlass, kennung, anzahl, letzte, details) "
            "VALUES (%s, %s, %s, %s, %s, %s::jsonb);",
            (self.mandant, anlass, kennung, anzahl, letzte, json.dumps(details or {}, ensure_ascii=False, default=str))))
