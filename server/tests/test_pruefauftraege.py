"""
Prüfaufträge vor Phase 1 (#274) – als Messversuche in einer frischen Datenbank (Migrationen + Demobestand), die danach
gelöscht wird. Ergebnisse: Kapitel 9.4 der Dokumentation (kern/docs/09-nachweise.md)
"""
import os
import uuid

import psycopg2
import pytest
from psycopg2.extras import RealDictCursor
from psycopg2.pool import ThreadedConnectionPool

from pachtkern import schema as kernschema
from pachtserver import migration
from pachtserver.transaktion import Benutzer, transaktion

from test_migration import ADMIN, HOST, _ausfuehren, admin_cfg

pytestmark = pytest.mark.skipif(not (ADMIN and HOST), reason="keine Eigentümer-Zugangsdaten (PACHT_ADMIN_*)")


@pytest.fixture(scope="module")
def cfg():
    name = f"pacht_pruef_{uuid.uuid4().hex[:8]}"
    _ausfuehren(admin_cfg("postgres"), f'CREATE DATABASE "{name}";')
    c = admin_cfg(name)
    try:
        migration.hochziehen(c, ausgabe=lambda _t: None)
        _ausfuehren(c, kernschema.DEMODATEN.read_text(encoding="utf-8"))
        yield c
    finally:
        _ausfuehren(admin_cfg("postgres"), "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s;",
                    name)
        _ausfuehren(admin_cfg("postgres"), f'DROP DATABASE IF EXISTS "{name}";')


def verbinden(c):
    return psycopg2.connect(host=c.host, port=c.port, dbname=c.database, user=c.user, password=c.password,
                            cursor_factory=RealDictCursor)


def xmin(conn, tabelle: str, zeile_id: int) -> str:
    with conn.cursor() as cur:
        cur.execute(f"SELECT xmin::text AS x FROM {tabelle} WHERE id = %s;", (zeile_id,))
        x = cur.fetchone()["x"]
    conn.rollback()
    return x


def erster(conn, sql: str) -> int:
    with conn.cursor() as cur:
        cur.execute(sql)
        r = cur.fetchone()
    conn.rollback()
    return list(r.values())[0]


# --- 1. xmin als Versionskennung ----------------------------------------------------------------------------------
def test_xmin_stabil_beim_lesen_neu_beim_aendern(cfg):
    a = verbinden(cfg)
    vid = erster(a, "SELECT min(id) FROM pacht.vertrag;")
    x1 = xmin(a, "pacht.vertrag", vid)
    assert xmin(a, "pacht.vertrag", vid) == x1, "Lesen ändert nichts"
    with a.cursor() as cur:
        cur.execute("UPDATE pacht.vertrag SET aktenzeichen = 'AZ-PRUEF-1' WHERE id = %s;", (vid,))
    a.commit()
    assert xmin(a, "pacht.vertrag", vid) != x1
    a.close()


def test_bedingtes_speichern_erkennt_fremde_aenderung(cfg):
    """Optimistische Sperre: Speichern nur, wenn xmin noch dem gelesenen Stand entspricht."""
    a, b = verbinden(cfg), verbinden(cfg)
    vid = erster(a, "SELECT min(id) FROM pacht.vertrag;")
    gelesen = xmin(a, "pacht.vertrag", vid)
    with b.cursor() as cur:  # jemand anderes (z. B. das Plugin) speichert dazwischen
        cur.execute("UPDATE pacht.vertrag SET aktenzeichen = 'AZ-PRUEF-B' WHERE id = %s;", (vid,))
    b.commit()
    with a.cursor() as cur:
        cur.execute("UPDATE pacht.vertrag SET aktenzeichen = 'AZ-PRUEF-A' WHERE id = %s AND xmin = %s::xid;",
                    (vid, gelesen))
        assert cur.rowcount == 0, "veralteter Stand darf nicht überschreiben"
    a.rollback()
    aktuell = xmin(a, "pacht.vertrag", vid)
    with a.cursor() as cur:
        cur.execute("UPDATE pacht.vertrag SET aktenzeichen = 'AZ-PRUEF-A' WHERE id = %s AND xmin = %s::xid;",
                    (vid, aktuell))
        assert cur.rowcount == 1
    a.commit()
    a.close()
    b.close()


def test_leere_aenderung_aendert_xmin(cfg):
    """Auch ein UPDATE ohne inhaltliche Änderung erzeugt eine neue Zeilenversion → die API darf nur geänderte Felder
    schreiben, sonst entstehen Schein-Konflikte."""
    a = verbinden(cfg)
    vid = erster(a, "SELECT min(id) FROM pacht.vertrag;")
    x1 = xmin(a, "pacht.vertrag", vid)
    with a.cursor() as cur:
        cur.execute("UPDATE pacht.vertrag SET status = status WHERE id = %s;", (vid,))
    a.commit()
    assert xmin(a, "pacht.vertrag", vid) != x1
    a.close()


def test_folgeaenderungen_durch_trigger(cfg):
    """Geometrie einer Pachtfläche ändern: die Fläche bekommt eine neue Version, ihr Vertrag und der Pächter nicht.
    (Trigger rechnen Fläche, Pachtzins und Flurstücksbezüge – nur in der Fläche selbst bzw. in Nebentabellen.)"""
    a = verbinden(cfg)
    with a.cursor() as cur:
        cur.execute("SELECT pf.id AS fid, v.id AS vid, v.paechter_id AS pid FROM pacht.pacht_flaeche pf "
                    "JOIN pacht.vertrag v ON v.id = pf.vertrag_id WHERE pf.aktiv ORDER BY pf.id LIMIT 1;")
        r = cur.fetchone()
    a.rollback()
    vorher = {t: xmin(a, t, i) for t, i in (("pacht.pacht_flaeche", r["fid"]), ("pacht.vertrag", r["vid"]),
                                            ("pacht.partei", r["pid"]))}
    with a.cursor() as cur:
        cur.execute("UPDATE pacht.pacht_flaeche SET geom = ST_Multi(ST_Buffer(geom, -0.5)) WHERE id = %s;", (r["fid"],))
    a.commit()
    nachher = {t: xmin(a, t, i) for t, i in (("pacht.pacht_flaeche", r["fid"]), ("pacht.vertrag", r["vid"]),
                                             ("pacht.partei", r["pid"]))}
    a.close()
    assert nachher["pacht.pacht_flaeche"] != vorher["pacht.pacht_flaeche"]
    assert nachher["pacht.vertrag"] == vorher["pacht.vertrag"], "Vertrag bleibt unberührt – kein Schein-Konflikt"
    assert nachher["pacht.partei"] == vorher["pacht.partei"]


def test_xmin_bleibt_nach_vacuum_freeze(cfg):
    """Einfrieren alter Zeilenversionen (Autovacuum gegen Transaktionsnummern-Überlauf) ändert den lesbaren xmin nicht."""
    a = verbinden(cfg)
    vid = erster(a, "SELECT min(id) FROM pacht.vertrag;")
    x1 = xmin(a, "pacht.vertrag", vid)
    a.autocommit = True
    with a.cursor() as cur:
        cur.execute("VACUUM (FREEZE) pacht.vertrag;")
    a.autocommit = False
    assert xmin(a, "pacht.vertrag", vid) == x1
    a.close()


# --- 2. Geschäftsvorfall über mehrere Transaktionen --------------------------------------------------------------
def test_geschaeftsvorfall_ueber_mehrere_anfragen(cfg):
    pool = ThreadedConnectionPool(1, 2, host=cfg.host, port=cfg.port, dbname=cfg.database, user=cfg.user,
                                  password=cfg.password)
    anna = Benutzer("a.muster", "Anna Muster")
    try:
        with transaktion(pool, cfg, anna) as db:
            gv = db.neuer_geschaeftsvorfall()
        assert gv < 0
        ids = []
        for schritt in ("Schritt 1", "Schritt 2"):  # zwei getrennte Anfragen eines Assistenten
            with transaktion(pool, cfg, anna, geschaeftsvorfall=gv) as db, db.get_cursor() as cur:
                cur.execute("UPDATE pacht.partei SET telefon = %s WHERE id = (SELECT min(id) FROM pacht.partei) "
                            "RETURNING id;", (schritt,))
                ids.append(cur.fetchone()["id"])
        with transaktion(pool, cfg, anna) as db, db.get_cursor() as cur:  # ohne Kennung: wie bisher
            cur.execute("UPDATE pacht.partei SET telefon = 'ohne' WHERE id = %s;", (ids[0],))
            cur.execute("SELECT txid_current() AS t;")
            txid = cur.fetchone()["t"]
        with transaktion(pool, cfg, anna) as db, db.get_cursor() as cur:
            cur.execute("""SELECT a.geschaeftsvorfall AS gv, count(*) AS n FROM pacht.vorgang_aktion a
                           JOIN pacht.vorgang v ON v.id = a.vorgang_id
                           WHERE v.objekt_art = 'PAECHTER' AND v.objekt_schluessel = %s AND a.akteur LIKE 'Anna%%'
                           GROUP BY 1;""", (str(ids[0]),))
            faelle = {r["gv"]: r["n"] for r in cur.fetchall()}
            # eine positive Kennung von außen wird ignoriert (kein Zusammenfallen mit Transaktionsnummern)
            cur.execute("SELECT set_config('pacht.geschaeftsvorfall', '42', true);")
            cur.execute("UPDATE pacht.partei SET telefon = 'positiv' WHERE id = %s;", (ids[0],))
            cur.execute("SELECT max(geschaeftsvorfall) = txid_current() AS ok FROM pacht.vorgang_aktion "
                        "WHERE akteur LIKE 'Anna%%';")
            assert cur.fetchone()["ok"]
            cur.execute("SELECT pacht.fn_vorgang_versiegeln();")
            cur.execute("SELECT count(*) AS n FROM pacht.fn_vorgang_pruefen();")
            assert cur.fetchone()["n"] == 0, "Prüfsummenkette bleibt gültig"
        assert set(faelle) == {gv, txid} and faelle[gv] >= 2, faelle
        with pytest.raises(ValueError):
            with transaktion(pool, cfg, anna, geschaeftsvorfall=5):
                pass
    finally:
        pool.closeall()
