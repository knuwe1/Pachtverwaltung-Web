"""Migrationen (#271). Die Datenbank-Tests brauchen Eigentümer-Zugangsdaten (PACHT_ADMIN_*), wie make web-test und CI."""
import os
import uuid
from pathlib import Path

import psycopg2
import pytest

from pachtkern.db import DbConfig
from pachtkern.dokumente import StammdatenService
from pachtkern.vorgang import VorgangService
from pachtserver import migration
from pachtserver.mandanten import Mandantenverzeichnis
from pachtserver.transaktion import Benutzer, transaktion


def test_migrationen_lueckenlos_und_nur_erweiternd():
    liste = migration.migrationen()
    assert [m.nummer for m in liste] == list(range(1, len(liste) + 1))
    assert liste[0].art == "py" and all(m.art == "sql" for m in liste[1:]), "nur der Ausgangsstand ist Python"
    assert [v for m in liste for v in migration.pruefe_erweiternd(m)] == []


@pytest.mark.parametrize("sql, erlaubt", [
    ("CREATE TABLE pacht.x (a int);", True),
    ("ALTER TABLE pacht.vertrag ADD COLUMN neu text;", True),
    ("DROP TRIGGER IF EXISTS t ON pacht.x; CREATE OR REPLACE VIEW pacht.v AS SELECT 1;", True),
    ("-- DROP TABLE nur im Kommentar\nSELECT 1;", True),
    ("DROP TABLE pacht.vertrag;", False),
    ("ALTER TABLE pacht.vertrag DROP COLUMN bemerkung;", False),
    ("ALTER TABLE pacht.vertrag RENAME TO vertraege;", False),
    ("ALTER TABLE pacht.vertrag ALTER COLUMN status TYPE text;", False),
    ("TRUNCATE pacht.vertrag;", False),
    ("-- art: contract\nDROP TABLE pacht.alt;", True),
    # Schema des Kerns nur erweitern, eigene Schemas der Web-Anwendung frei (#426)
    ("DROP TABLE alt;", False),
    ("TRUNCATE public.ax_flurstueck;", False),
    ("ALTER TABLE pacht_job.auftrag DROP COLUMN alt;", True),
    ("DROP TABLE pacht_job.alt; ALTER TABLE pacht_job.auftrag RENAME COLUMN a TO b;", True),
    ("DROP TABLE pacht_job.alt; DROP TABLE pacht.vertrag;", False),
])
def test_nur_erweitern(tmp_path: Path, sql, erlaubt):
    pfad = tmp_path / "0003_test.sql"
    pfad.write_text(sql)
    assert (migration.pruefe_erweiternd(migration.Migration(3, "test", pfad, "sql")) == []) is erlaubt


ADMIN = os.environ.get("PACHT_ADMIN_USER", "")
HOST = os.environ.get("PACHT_STEUER_HOST", "")
mit_db = pytest.mark.skipif(not (ADMIN and HOST), reason="keine Eigentümer-Zugangsdaten (PACHT_ADMIN_*)")


def admin_cfg(datenbank: str) -> DbConfig:
    return DbConfig(host=HOST, port=int(os.environ.get("PACHT_STEUER_PORT", "5432")), database=datenbank,
                    user=ADMIN, password=os.environ["PACHT_ADMIN_PASSWORT"])


def _ausfuehren(cfg: DbConfig, befehl: str, *werte):
    conn = psycopg2.connect(host=cfg.host, port=cfg.port, dbname=cfg.database, user=cfg.user, password=cfg.password)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute(befehl, werte or None)  # ohne Werte keine %-Auswertung (SQL-Skripte enthalten %)
        erg = cur.fetchall() if cur.description else None
    conn.close()
    return erg


@pytest.fixture
def leere_datenbank():
    name = f"pacht_migtest_{uuid.uuid4().hex[:8]}"
    _ausfuehren(admin_cfg("postgres"), f'CREATE DATABASE "{name}";')
    try:
        yield admin_cfg(name)
    finally:
        _ausfuehren(admin_cfg("postgres"), "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s;",
                    name)
        _ausfuehren(admin_cfg("postgres"), f'DROP DATABASE IF EXISTS "{name}";')


@mit_db
def test_neue_kommune_von_null(leere_datenbank):
    """Leere Datenbank → vollständiges Schema ohne Demodaten, Rechte und Versionsmarken; zweiter Lauf ändert nichts."""
    cfg = leere_datenbank
    erledigt = migration.hochziehen(cfg, ausgabe=lambda _t: None)
    assert erledigt == [m.pfad.name for m in migration.migrationen()]
    abfrage = """SELECT (SELECT count(*) FROM pacht.vertrag), (SELECT count(*) FROM public.ax_flurstueck),
                        to_regclass('pacht.benutzer_einstellung') IS NOT NULL,
                        (SELECT count(*) FROM pacht.einstellung WHERE schluessel LIKE 'schema.%%'),
                        has_table_privilege('pacht_arbeitsplatz', 'pacht.benutzer_einstellung', 'INSERT'),
                        has_table_privilege('pacht_auswertung', 'pacht.vertrag', 'SELECT'),
                        has_table_privilege('pacht_auswertung', 'pacht.vertrag', 'UPDATE')"""
    vertraege, flurstuecke, einstellung, marken, arbeitsplatz_darf, auswertung_liest, auswertung_schreibt = \
        _ausfuehren(cfg, abfrage)[0]
    assert (vertraege, flurstuecke) == (0, 0), "keine Demodaten in einer echten Kommune"
    assert einstellung and marken >= 2
    assert arbeitsplatz_darf and auswertung_liest and not auswertung_schreibt
    assert migration.hochziehen(cfg, ausgabe=lambda _t: None) == []
    assert {z for _, z in migration.status(cfg)} == {"eingespielt"}


@mit_db
def test_geaenderte_migration_bricht_ab(leere_datenbank):
    cfg = leere_datenbank
    migration.hochziehen(cfg, ausgabe=lambda _t: None)
    _ausfuehren(cfg, "UPDATE pacht_migration.angewendet SET pruefsumme = 'manipuliert' WHERE nummer = 2;")
    assert dict((m.nummer, z) for m, z in migration.status(cfg))[2] == "GEÄNDERT"
    with pytest.raises(migration.MigrationsFehler, match="nach dem Einspielen geändert"):
        migration.hochziehen(cfg, ausgabe=lambda _t: None)


@mit_db
def test_demo_datenbank_aktuell():
    assert {z for _, z in migration.status(admin_cfg("kommunal_pacht"))} == {"eingespielt"}


@mit_db
def test_plugin_dienste_sehen_aktuelles_schema():
    """Parallelbetrieb: Nach der Migration verlangen die Fachdienste des Plugins kein Datenbank-Update –
    auch nicht mit dem technischen Benutzer ohne Eigentümerrechte."""
    v = Mandantenverzeichnis(os.environ["PACHT_STEUER_DSN"], os.environ["PACHT_APP_DB_USER"],
                             os.environ["PACHT_APP_DB_PASSWORT"])
    try:
        m = v.mandant("musterstadt")
        with transaktion(v.pool(m), v.config(m), Benutzer("test", "Test"), "Web") as db:
            assert StammdatenService(db).schema_aktuell()
            StammdatenService(db).ensure_schema()
            VorgangService(db).ensure_schema()
    finally:
        v.schliessen()


@mit_db
def test_rollen_abgestuft():
    """Core #9: Rollen lesen < Arbeitsplatz < Verwaltung; der technische Benutzer der Web-Anwendung pflegt auch geschützte
    Einstellungen (Dokumentablage, plugin.modus) und Kataloge – er hat pacht_verwaltung."""
    app = os.environ["PACHT_APP_DB_USER"]
    erg = _ausfuehren(admin_cfg("kommunal_pacht"),
                      "SELECT pg_has_role(%s, 'pacht_verwaltung', 'MEMBER'), pg_has_role(%s, 'pacht_lesen', 'MEMBER'), "
                      "has_table_privilege('pacht_arbeitsplatz', 'pacht.vorgang_aktionsart', 'UPDATE'), "
                      "has_table_privilege('pacht_lesen', 'pacht_migration.angewendet', 'SELECT'), "
                      "EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = 'trg_einstellung_schutz'), "
                      "pg_has_role('pacht_bestand', 'pacht_verwaltung', 'MEMBER');", app, app)[0]
    assert erg == (True, True, False, True, True, True), "Sicherung einspielen schreibt auch Ersteller"
