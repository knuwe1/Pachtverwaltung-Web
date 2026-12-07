"""Große Dateien in der Zwischenablage: in Teilen, damit Sicherungen über 256 MB gehen (vorher „invalid memory alloc
request size 1073741824“)."""
import dataclasses
import hashlib
import os
from contextlib import contextmanager
from pathlib import Path

import psycopg2
import pytest
from psycopg2.extras import RealDictCursor

from pachtserver import zwischenablage

import wegwerf

pytestmark = pytest.mark.skipif(not wegwerf.VORHANDEN, reason="keine Eigentümer-Zugangsdaten (PACHT_ADMIN_*)")


class Db:
    """Wie die Transaktion einer Anfrage: get_cursor() auf einer Verbindung des technischen Benutzers."""

    def __init__(self, cfg):
        self.conn = psycopg2.connect(host=cfg.host, port=cfg.port, dbname=cfg.database, user=cfg.user,
                                     password=cfg.password)
        self.conn.autocommit = True

    @contextmanager
    def get_cursor(self, commit=False):
        with self.conn.cursor(cursor_factory=RealDictCursor) as cur:
            yield cur


@pytest.fixture(scope="module")
def db():
    with wegwerf.wegwerf_mandant() as (_, cfg):
        app = dataclasses.replace(cfg, user=os.environ["PACHT_APP_DB_USER"],
                                  password=os.environ["PACHT_APP_DB_PASSWORT"])
        d = Db(app)
        yield d
        d.conn.close()


def test_datei_ueber_256_mb(db, tmp_path):
    daten = os.urandom(1024 * 1024) * 260  # als ein Wert scheiterte das an der Grenze von PostgreSQL
    datei_id = zwischenablage.ablegen(db, "Sicherung.gpkg", daten, "m.muster")
    with db.get_cursor() as cur:
        cur.execute("SELECT groesse, inhalt IS NULL AS leer, (SELECT count(*) FROM pacht_job.datei_teil "
                    "WHERE datei_id = %s) AS teile FROM pacht_job.datei WHERE id = %s;", (datei_id, datei_id))
        assert dict(cur.fetchone()) == {"groesse": len(daten), "leer": True, "teile": 17}
    r = zwischenablage.lesen(db, datei_id, "m.muster")
    assert r["dateiname"] == "Sicherung.gpkg"
    assert hashlib.sha256(r["inhalt"]).digest() == hashlib.sha256(daten).digest()
    del r
    assert zwischenablage.lesen(db, datei_id, "a.andere") is None  # nur die eigene Datei
    # aus einer Datei auf der Platte (Sicherung, ohne sie ganz in den Speicher zu laden)
    pfad = Path(tmp_path) / "s.gpkg"
    pfad.write_bytes(daten[: zwischenablage.TEIL * 2 + 5])
    pid = zwischenablage.ablegen(db, "s.gpkg", pfad, "m.muster")
    assert zwischenablage.lesen(db, pid, "m.muster")["inhalt"] == pfad.read_bytes()
    # Aufräumen nach 7 Tagen löscht die Teile mit
    with db.get_cursor() as cur:
        cur.execute("DELETE FROM pacht_job.datei WHERE id IN (%s, %s);", (datei_id, pid))
        cur.execute("SELECT count(*) AS n FROM pacht_job.datei_teil WHERE datei_id IN (%s, %s);", (datei_id, pid))
        assert cur.fetchone()["n"] == 0


def test_kleine_leere_und_aeltere_dateien(db):
    leer = zwischenablage.ablegen(db, "leer.zip", b"", "m.muster")
    assert zwischenablage.lesen(db, leer, "m.muster")["inhalt"] == b""
    with db.get_cursor() as cur:  # Eintrag von vor der Umstellung: Inhalt in pacht_job.datei
        cur.execute("INSERT INTO pacht_job.datei (dateiname, inhalt, groesse, angelegt_kennung) "
                    "VALUES ('alt.zip', 'PK-alt', 6, 'm.muster') RETURNING id;")
        alt = cur.fetchone()["id"]
    assert zwischenablage.lesen(db, alt, "m.muster")["inhalt"] == b"PK-alt"
    assert zwischenablage.lesen(db, 0, "m.muster") is None
