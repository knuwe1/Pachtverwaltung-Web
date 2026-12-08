"""
Versionierte Migrationen statt Schemaänderungen zur Laufzeit (Konzept Kap. 5, #271).

- Migrationen liegen nummeriert in `server/migrationen/`: `NNNN_name.sql` (reines SQL) oder `NNNN_name.py`
  (Funktion `ausfuehren(config, conn, repo)`, nur für den Ausgangsstand).
- Eingespielte Migrationen stehen mit Prüfsumme in `pacht_migration.angewendet`. Wird eine eingespielte Datei
  nachträglich geändert, bricht der Lauf ab.
- Das Schema des Kerns (`pacht`, ALKIS in `public`) wird nur **erweitert**: Die Fachdienste aus `pachtkern` arbeiten
  darauf, auch im Plugin mit seiner eigenen Datenbank. `pruefe_erweiternd` lehnt dort Löschen, Umbenennen und
  Typänderungen ab, solange eine Datei nicht ausdrücklich als `-- art: contract` gekennzeichnet ist (nur zusammen mit
  einer passenden Fassung des Kerns). Eigene Schemas der Web-Anwendung (`pacht_job`, `pacht_migration` …) sind frei
  (#426: getrennte Datenbanken, kein Parallelbetrieb mehr).
- Nach jedem Lauf werden die Rechte erneuert (09_rechte_arbeitsplatz.sql aus dem Kern, `pachtkern.schema`, setzt auch
  die Versionsmarken der Fachdienste) und die technischen Benutzer berechtigt.

    python -m pachtserver.migration status   [--mandant KENNUNG]
    python -m pachtserver.migration hochziehen [--mandant KENNUNG]      # ohne --mandant: alle Mandanten

Läuft mit Eigentümer-Zugangsdaten (PACHT_ADMIN_USER / PACHT_ADMIN_PASSWORT), Mandanten aus der Steuerdatenbank.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import psycopg2
from psycopg2 import sql

from pachtkern import schema as kernschema
from pachtkern.db import DbConfig

_HIER = Path(__file__).resolve()
VERZEICHNIS = Path(os.environ.get("PACHT_MIGRATIONEN", _HIER.parents[1] / "migrationen"))


class Ausgangsstand:
    """Die Pfade, die die Basis-Migration 0001 unter `repo` erwartet (`db/init`, `scripts/db_update.py`), aus dem
    Kern-Paket (#426). 0001 ist eingespielt und damit unveränderlich – sie bekommt dieses Objekt statt der
    früheren Repository-Wurzel."""

    PFADE = {("db", "init"): kernschema.INIT, ("scripts", "db_update.py"): Path(kernschema.aktualisieren.__file__)}

    def __init__(self, teile: tuple[str, ...] = ()):
        self.teile = teile

    def __truediv__(self, teil: str):
        teile = (*self.teile, teil)
        return self.PFADE.get(teile) or Ausgangsstand(teile)


#: an die Python-Migration übergeben (Parameter `repo`)
REPO = Ausgangsstand()
DATEINAME = re.compile(r"^(\d{4})_([a-z0-9_]+)\.(sql|py)$")
#: im Schema des Kerns verboten (Konzept Kap. 5, #426): Löschen, Umbenennen, Typ ändern, Leeren
VERBOTEN = re.compile(r"\b(DROP\s+(TABLE|COLUMN|SCHEMA)|RENAME\b|ALTER\s+COLUMN\s+\w+\s+(SET\s+DATA\s+)?TYPE|TRUNCATE)\b",
                      re.I)
SPERRE = 7_271_001  # Advisory Lock: nur ein Migrationslauf je Datenbank

STEUER_SQL = """
CREATE SCHEMA IF NOT EXISTS pacht_migration;
CREATE TABLE IF NOT EXISTS pacht_migration.angewendet (
    nummer          integer PRIMARY KEY,
    name            text NOT NULL,
    pruefsumme      text NOT NULL,
    angewendet_am   timestamptz NOT NULL DEFAULT now(),
    angewendet_von  text NOT NULL DEFAULT session_user
);
COMMENT ON TABLE pacht_migration.angewendet IS 'Eingespielte Migrationen der Web-Anwendung (server/migrationen)';
"""


class MigrationsFehler(Exception):
    pass


@dataclass(frozen=True)
class Migration:
    nummer: int
    name: str
    pfad: Path
    art: str  # "sql" | "py"

    @property
    def text(self) -> str:
        return self.pfad.read_text(encoding="utf-8")

    @property
    def pruefsumme(self) -> str:
        return hashlib.sha256(self.pfad.read_bytes()).hexdigest()


def migrationen(verzeichnis: Path = VERZEICHNIS) -> list[Migration]:
    erg = []
    for pfad in sorted(verzeichnis.iterdir()):
        m = DATEINAME.match(pfad.name)
        if m:
            erg.append(Migration(int(m.group(1)), m.group(2), pfad, m.group(3)))
    nummern = [m.nummer for m in erg]
    if nummern != list(range(1, len(erg) + 1)):
        raise MigrationsFehler(f"Migrationen müssen lückenlos ab 0001 nummeriert sein: {nummern}")
    return erg


#: Schemas des Kerns – Objekte ohne Schemaangabe liegen im Suchpfad (public) und zählen dazu
KERN_SCHEMA = re.compile(r"\b(pacht|public)\.", re.I)
QUALIFIZIERT = re.compile(r"\b[a-z_][a-z0-9_]*\.[a-z_]", re.I)


def _anweisung(text: str, pos: int) -> str:
    """Die Anweisung um `pos` (von Semikolon zu Semikolon – grob, aber im Zweifel strenger)."""
    anfang = text.rfind(";", 0, pos) + 1
    ende = text.find(";", pos)
    return text[anfang:ende if ende >= 0 else len(text)]


def pruefe_erweiternd(m: Migration) -> list[str]:
    """Verstöße gegen „Schema des Kerns nur erweitern“ (leer = in Ordnung). Kommentare zählen nicht."""
    if m.art != "sql" or re.search(r"^--\s*art:\s*contract\b", m.text, re.M | re.I):
        return []
    ohne_kommentare = re.sub(r"--[^\n]*", "", m.text)
    verstoesse = []
    for t in VERBOTEN.finditer(ohne_kommentare):
        anweisung = _anweisung(ohne_kommentare, t.start())
        if KERN_SCHEMA.search(anweisung) or not QUALIFIZIERT.search(anweisung):
            verstoesse.append(f"{m.pfad.name}: „{t.group(0)}“ ist im Schema des Kerns nicht erlaubt")
    return verstoesse


def _verbinden(cfg: DbConfig):
    conn = psycopg2.connect(**cfg.verbindungsparameter(connect_timeout=10, application_name="Pachtverwaltung Migration"))
    conn.autocommit = False
    return conn


def angewendet(conn) -> dict[int, str]:
    with conn.cursor() as cur:
        cur.execute("SELECT to_regclass('pacht_migration.angewendet') IS NOT NULL;")
        if not cur.fetchone()[0]:
            return {}
        cur.execute("SELECT nummer, pruefsumme FROM pacht_migration.angewendet;")
        return dict(cur.fetchall())


def status(cfg: DbConfig) -> list[tuple[Migration, str]]:
    """Je Migration: „eingespielt“, „offen“ oder „GEÄNDERT“."""
    conn = _verbinden(cfg)
    try:
        bereits = angewendet(conn)
    finally:
        conn.close()
    return [(m, "offen" if m.nummer not in bereits else
             "eingespielt" if bereits[m.nummer] == m.pruefsumme else "GEÄNDERT") for m in migrationen()]


def _modul(m: Migration):
    spec = importlib.util.spec_from_file_location(f"migration_{m.nummer:04d}", m.pfad)
    modul = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modul)
    return modul


#: technische Login-Benutzer (Umgebungsvariable) → Gruppenrolle in jeder Mandanten-Datenbank. Die Web-Anwendung prüft
#: die Rechte ihrer Benutzer selbst und pflegt auch geschützte Einstellungen und Kataloge (Core #9): pacht_verwaltung
BENUTZER_ROLLEN = (("PACHT_APP_DB_USER", "pacht_verwaltung"), ("PACHT_AUSWERTUNG_DB_USER", "pacht_auswertung"),
                   ("PACHT_BESTAND_DB_USER", "pacht_bestand"))

#: Bestandsaufgaben des Workers (#367): Datenrechte der Arbeitsplätze, dazu Tabellen leeren und Vorgänge aus einer
#: Sicherung schreiben (die Schutzfunktion lässt das nur im Pflegemodus zu). Keine Schemarechte.
BESTAND_RECHTE = """
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'pacht_bestand') THEN
        CREATE ROLE pacht_bestand NOLOGIN;
    END IF;
    -- Sicherung einspielen schreibt auch Kataloge (Ersteller, Aktionsarten; Core #9). Die Rolle fehlt in Datenbanken
    -- vor Migration 0025, wenn einrichten-demo bzw. mandant-anlegen vor „migration hochziehen“ läuft; dann vergibt
    -- sie der nächste Lauf von _rechte_erneuern.
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'pacht_verwaltung') THEN
        GRANT pacht_verwaltung TO pacht_bestand;
    END IF;
END $$;
GRANT TRUNCATE ON ALL TABLES IN SCHEMA pacht TO pacht_bestand;
GRANT INSERT, DELETE ON pacht.vorgang, pacht.vorgang_aktion TO pacht_bestand;
GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA pacht TO pacht_bestand;
-- ALKIS-Import (#369): den ALKIS-Bestand (public.ax_*) ersetzen
DO $$
DECLARE
    t record;
BEGIN
    FOR t IN SELECT c.oid::regclass AS name, c.relkind FROM pg_class c
             WHERE c.relnamespace = 'public'::regnamespace AND c.relname LIKE 'ax\\_%' AND c.relkind IN ('r', 'S') LOOP
        IF t.relkind = 'r' THEN
            EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE, TRUNCATE ON %s TO pacht_bestand', t.name);
        ELSE
            EXECUTE format('GRANT USAGE, SELECT, UPDATE ON SEQUENCE %s TO pacht_bestand', t.name);
        END IF;
    END LOOP;
END $$;
"""


#: Eigene SQL-Auswertungen (Web #18): pacht_auswertung liest keine Bankdaten und keine Dateiinhalte. Nach dem
#: allgemeinen GRANT SELECT bekommt jede Tabelle und Sicht im Schema pacht mit solchen Spalten nur noch Spaltenrechte
#: auf die übrigen – auch neue Spalten und Sichten (läuft bei jeder Migration).
AUSWERTUNG_SPALTEN = """
DO $$
DECLARE
    t RECORD;
    spalten TEXT;
    gesperrt TEXT[] := ARRAY['iban', 'sepa_mandat_ref', 'kassenzeichen_hkr'];
BEGIN
    FOR t IN SELECT c.oid, c.oid::regclass AS name FROM pg_class c
             WHERE c.relnamespace = 'pacht'::regnamespace AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
               AND EXISTS (SELECT 1 FROM pg_attribute a WHERE a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
                           AND (a.atttypid = 'bytea'::regtype OR a.attname = ANY (gesperrt))) LOOP
        SELECT string_agg(quote_ident(a.attname), ', ' ORDER BY a.attnum) INTO spalten FROM pg_attribute a
        WHERE a.attrelid = t.oid AND a.attnum > 0 AND NOT a.attisdropped
          AND a.atttypid <> 'bytea'::regtype AND NOT a.attname = ANY (gesperrt);
        EXECUTE format('REVOKE SELECT ON %s FROM pacht_auswertung', t.name);
        IF spalten IS NOT NULL THEN
            EXECUTE format('GRANT SELECT (%s) ON %s TO pacht_auswertung', spalten, t.name);
        END IF;
    END LOOP;
END $$;
"""


def _rechte_erneuern(conn) -> None:
    """09_rechte_arbeitsplatz.sql (Rechte, Versionsmarken) und die technischen Benutzer der Web-Anwendung."""
    with conn.cursor() as cur:
        cur.execute(kernschema.RECHTE_SQL.read_text(encoding="utf-8"))
        cur.execute("SELECT 1 FROM pg_roles WHERE rolname = 'pacht_auswertung';")
        if not cur.fetchone():
            cur.execute("CREATE ROLE pacht_auswertung NOLOGIN;")
        cur.execute("GRANT USAGE ON SCHEMA pacht, public TO pacht_auswertung; "
                    "GRANT SELECT ON ALL TABLES IN SCHEMA pacht, public TO pacht_auswertung;")
        cur.execute(AUSWERTUNG_SPALTEN)
        # Funktionen sind nicht mehr für PUBLIC ausführbar (Core #9); Ansichten rufen welche auf. Ausgenommen sind die
        # mit Eigentümerrechten (SECURITY DEFINER) – sie schreiben ins Vorgangsprotokoll.
        cur.execute("""
            GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA pacht TO pacht_auswertung;
            DO $$
            DECLARE
                f regprocedure;
            BEGIN
                FOR f IN SELECT p.oid::regprocedure FROM pg_proc p
                         WHERE p.pronamespace = 'pacht'::regnamespace AND p.prosecdef LOOP
                    EXECUTE format('REVOKE EXECUTE ON FUNCTION %s FROM pacht_auswertung', f);
                END LOOP;
            END $$;""")
        cur.execute(BESTAND_RECHTE)
        # Stand des Datenbankschemas lesen dürfen („Über die Pachtverwaltung“, #409) – nur die Liste, keine Schemarechte
        cur.execute("GRANT USAGE ON SCHEMA pacht_migration TO pacht_lesen; "
                    "GRANT SELECT ON pacht_migration.angewendet TO pacht_lesen;")
        for variable, rolle in BENUTZER_ROLLEN:
            benutzer = os.environ.get(variable, "")
            if benutzer:
                cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s;", (benutzer,))
                if cur.fetchone():
                    cur.execute(sql.SQL("GRANT {} TO {};").format(sql.Identifier(rolle), sql.Identifier(benutzer)))
        # Zugriffsprotokoll (#44, Migration 0021): der gemeinsame technische Benutzer; eigene Benutzer je Kommune
        # berechtigt „mandant-anlegen“
        app = os.environ.get("PACHT_APP_DB_USER", "")
        cur.execute("SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'pacht_protokoll'), "
                    "EXISTS (SELECT 1 FROM pg_roles WHERE rolname = %s);", (app,))
        if all(cur.fetchone()):
            cur.execute(sql.SQL("GRANT pacht_protokoll TO {};").format(sql.Identifier(app)))
        # Eigene technische Benutzer je Kommune („mandant-anlegen“) erkennt man an pacht_protokoll: auch pacht_verwaltung
        cur.execute("""
            DO $$
            DECLARE
                r name;
            BEGIN
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'pacht_protokoll') THEN
                    FOR r IN SELECT m.rolname FROM pg_auth_members a JOIN pg_roles g ON g.oid = a.roleid
                             JOIN pg_roles m ON m.oid = a.member
                             WHERE g.rolname = 'pacht_protokoll' AND m.rolcanlogin LOOP
                        EXECUTE format('GRANT pacht_verwaltung TO %I', r);
                    END LOOP;
                END IF;
            END $$;""")
    conn.commit()


def hochziehen(cfg: DbConfig, ausgabe: Callable[[str], None] = print) -> list[str]:
    """Spielt alle offenen Migrationen ein (je Migration eine Transaktion) und liefert ihre Namen."""
    liste = migrationen()
    verstoesse = [v for m in liste for v in pruefe_erweiternd(m)]
    if verstoesse:
        raise MigrationsFehler("\n".join(verstoesse))
    conn = _verbinden(cfg)
    erledigt: list[str] = []
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT pg_advisory_lock(%s);", (SPERRE,))
            cur.execute(STEUER_SQL)
        conn.commit()
        bereits = angewendet(conn)
        for m in liste:
            if m.nummer in bereits:
                if bereits[m.nummer] != m.pruefsumme:
                    raise MigrationsFehler(f"{m.pfad.name} wurde nach dem Einspielen geändert – "
                                           "eingespielte Migrationen sind unveränderlich, bitte eine neue anlegen.")
                continue
            ausgabe(f"  → {m.pfad.name}")
            if m.art == "sql":
                with conn.cursor() as cur:
                    cur.execute(m.text)
            else:
                _modul(m).ausfuehren(cfg, conn, REPO)
            with conn.cursor() as cur:
                cur.execute("INSERT INTO pacht_migration.angewendet (nummer, name, pruefsumme) VALUES (%s, %s, %s);",
                            (m.nummer, m.name, m.pruefsumme))
            conn.commit()
            erledigt.append(m.pfad.name)
        _rechte_erneuern(conn)
    except Exception:
        conn.rollback()
        raise
    finally:
        with conn.cursor() as cur:
            cur.execute("SELECT pg_advisory_unlock(%s);", (SPERRE,))
        conn.commit()
        conn.close()
    return erledigt


# --- Kommandozeile --------------------------------------------------------------------------------------------
def _ziele(kennung: str | None) -> list[tuple[str, DbConfig]]:
    from .mandanten import Mandantenverzeichnis, tls_vorgabe

    host, port, db = (os.environ["PACHT_STEUER_HOST"], int(os.environ.get("PACHT_STEUER_PORT", "5432")),
                      os.environ.get("PACHT_STEUER_DB", "pacht_steuerung"))
    from .config import wert
    user, pw = wert("PACHT_ADMIN_USER", None), wert("PACHT_ADMIN_PASSWORT", None)
    if not (user and pw):
        raise SystemExit("PACHT_ADMIN_USER und PACHT_ADMIN_PASSWORT (oder …_FILE) fehlen.")
    steuer = psycopg2.extensions.make_dsn(host=host, port=port, dbname=db, user=user, password=pw, **tls_vorgabe())
    mandanten = Mandantenverzeichnis(steuer, user, pw).alle()
    if kennung:
        if kennung not in mandanten:
            sys.exit(f"Mandant {kennung} ist nicht bekannt.")
        mandanten = {kennung: mandanten[kennung]}
    return [(k, m.config(user, pw)) for k, m in mandanten.items()]


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="pachtserver.migration", description="Migrationen der Mandanten-Datenbanken")
    p.add_argument("befehl", choices=["status", "hochziehen"])
    p.add_argument("--mandant", help="nur diesen Mandanten (sonst alle)")
    a = p.parse_args(argv)
    fehler = 0
    for kennung, cfg in _ziele(a.mandant):
        print(f"{kennung} ({cfg.database}@{cfg.host}:{cfg.port})")
        try:
            if a.befehl == "status":
                for m, zustand in status(cfg):
                    print(f"  {m.pfad.name:<40} {zustand}")
            else:
                erledigt = hochziehen(cfg)
                print(f"  {len(erledigt)} Migration(en) eingespielt, Rechte erneuert.")
        except (MigrationsFehler, psycopg2.Error) as exc:
            fehler += 1
            print(f"  FEHLER: {exc}", file=sys.stderr)
    sys.exit(1 if fehler else 0)


if __name__ == "__main__":
    main()
