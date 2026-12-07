"""
Wegwerf-Mandant für Schreibtests (Phase 2, #302): frische Datenbank (Migrationen + Demobestand Musterstadt), kurz als
Mandant in der Steuerdatenbank eingetragen (Anmeldung wie Musterstadt), danach vollständig gelöscht.

Schreibtests erzeugen Vorgangseinträge, die die Prüfkette dauerhaft behält – auf der Demo-Datenbank blieben sie für
immer. Deshalb schreiben Tests nur hier.

    with wegwerf_mandant() as (kennung, cfg): …                       # in pytest
    python tests/wegwerf.py anlegen e2e-schreiben | entfernen e2e-schreiben   # für die Oberflächentests
"""
from __future__ import annotations

import os
import sys
import uuid
from contextlib import contextmanager
from pathlib import Path

import psycopg2

sys.path.insert(0, str(Path(__file__).resolve().parent))

from pachtkern.db import DbConfig  # noqa: E402
from pachtkern import schema as kernschema
from pachtserver import migration  # noqa: E402

ADMIN = os.environ.get("PACHT_ADMIN_USER", "")
HOST = os.environ.get("PACHT_STEUER_HOST", "")
PORT = int(os.environ.get("PACHT_STEUER_PORT", "5432"))
STEUER_DB = os.environ.get("PACHT_STEUER_DB", "pacht_steuerung")
VORHANDEN = bool(ADMIN and HOST)


def _admin(db: str):
    conn = psycopg2.connect(host=HOST, port=PORT, dbname=db, user=ADMIN, password=os.environ["PACHT_ADMIN_PASSWORT"])
    conn.autocommit = True
    return conn


def _datenbank(kennung: str) -> str:
    return "pacht_wegwerf_" + kennung.replace("-", "_")


def anlegen(kennung: str) -> DbConfig:
    name = _datenbank(kennung)
    entfernen(kennung)
    with _admin("postgres").cursor() as cur:
        cur.execute(f'CREATE DATABASE "{name}";')
    cfg = DbConfig(host=HOST, port=PORT, database=name, user=ADMIN, password=os.environ["PACHT_ADMIN_PASSWORT"])
    migration.hochziehen(cfg, ausgabe=lambda _t: None)
    conn = _admin(name)
    with conn.cursor() as cur:
        cur.execute(kernschema.DEMODATEN.read_text(encoding="utf-8"))
        # technischer Benutzer der API und Auswertungsbenutzer wie bei „mandant-anlegen“
        for variable, rolle in migration.BENUTZER_ROLLEN:
            benutzer = os.environ.get(variable, "")
            if benutzer:
                cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s;", (benutzer,))
                if cur.fetchone():
                    cur.execute(f'GRANT {rolle} TO "{benutzer}";')
    conn.close()
    with _admin(STEUER_DB).cursor() as cur:
        # Demo-Konten mitbenutzen: gilt nur in Entwicklung und Test, nie im Betrieb (Sicherheit #13)
        cur.execute("INSERT INTO mandant (kennung, name, db_host, db_port, db_name, anmeldebereich, einstellungen) "
                    "VALUES (%s, %s, %s, %s, %s, 'musterstadt', '{\"anmeldebereich_mitnutzen\": true}');",
                    (kennung, f"Test {kennung}", HOST, PORT, name))
    return cfg


def einstellungen_setzen(kennung: str, einstellungen: dict) -> None:
    """Einstellungen des Mandanten in der Steuerdatenbank, z. B. {"eingangsordner": "/pfad"}."""
    import json

    with _admin(STEUER_DB).cursor() as cur:
        cur.execute("UPDATE mandant SET einstellungen = '{\"anmeldebereich_mitnutzen\": true}'::jsonb || %s::jsonb "
                    "WHERE kennung = %s;", (json.dumps(einstellungen), kennung))


def entfernen(kennung: str) -> None:
    name = _datenbank(kennung)
    with _admin(STEUER_DB).cursor() as cur:
        cur.execute("DELETE FROM mandant WHERE kennung = %s;", (kennung,))
    with _admin("postgres").cursor() as cur:
        cur.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s;", (name,))
        cur.execute(f'DROP DATABASE IF EXISTS "{name}";')
        # eigener technischer Benutzer, falls „mandant-anlegen“ ihn angelegt hat (#43)
        cur.execute(f'DROP ROLE IF EXISTS "pacht_app_{kennung.replace("-", "_")}";')


@contextmanager
def wegwerf_mandant(praefix: str = "test"):
    kennung = f"{praefix}-{uuid.uuid4().hex[:6]}"
    cfg = anlegen(kennung)
    try:
        yield kennung, cfg
    finally:
        entfernen(kennung)


if __name__ == "__main__":
    befehl, kennung = sys.argv[1], sys.argv[2]
    if befehl == "anlegen":
        anlegen(kennung)
        print(f"Wegwerf-Mandant {kennung} angelegt.")
    else:
        entfernen(kennung)
        print(f"Wegwerf-Mandant {kennung} entfernt.")
