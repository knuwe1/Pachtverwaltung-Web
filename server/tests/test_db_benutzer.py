"""Eigener Datenbank-Benutzer je Kommune (Sicherheit #43)."""
import os
from pathlib import Path

import psycopg2
import pytest

from pachtserver.config import GeheimnisFehlt
from pachtserver.mandanten import Mandant, Mandantenverzeichnis, eigener_benutzer, mandanten_passwort

STEUER_DSN = os.environ.get("PACHT_STEUER_DSN", "")
demo = pytest.mark.skipif(not (STEUER_DSN and os.environ.get("PACHT_ADMIN_PASSWORT")),
                          reason="keine Demo-Umgebung (PACHT_STEUER_DSN, PACHT_ADMIN_PASSWORT)")


def test_passwort_abgeleitet_und_je_kommune_verschieden(monkeypatch):
    monkeypatch.delenv("PACHT_MANDANTEN_PASSWOERTER", raising=False)
    monkeypatch.delenv("PACHT_MANDANTEN_SCHLUESSEL_FILE", raising=False)
    monkeypatch.setenv("PACHT_MANDANTEN_SCHLUESSEL", "schluessel-1")
    a = mandanten_passwort("aort", eigener_benutzer("aort"))
    assert a == mandanten_passwort("aort", eigener_benutzer("aort")) and len(a) == 64
    assert a != mandanten_passwort("bort", eigener_benutzer("bort"))
    monkeypatch.setenv("PACHT_MANDANTEN_SCHLUESSEL", "schluessel-2")
    assert a != mandanten_passwort("aort", eigener_benutzer("aort"))
    assert eigener_benutzer("bad-ort") == "pacht_app_bad_ort"


def test_passwortdatei_geht_vor_und_ohne_schluessel_fehler(monkeypatch, tmp_path: Path):
    monkeypatch.delenv("PACHT_MANDANTEN_SCHLUESSEL", raising=False)
    monkeypatch.delenv("PACHT_MANDANTEN_SCHLUESSEL_FILE", raising=False)
    monkeypatch.setenv("PACHT_MANDANTEN_PASSWOERTER", str(tmp_path))
    (tmp_path / "aort").write_text("eigenes-passwort\n", encoding="utf-8")
    assert mandanten_passwort("aort", "pacht_app_aort") == "eigenes-passwort"
    with pytest.raises(GeheimnisFehlt):
        mandanten_passwort("bort", "pacht_app_bort")
    with pytest.raises(GeheimnisFehlt):  # kein Pfad aus der Kennung: „..“ passt nicht zum Muster
        mandanten_passwort("../aort", "x")


def test_verzeichnis_nimmt_den_eigenen_benutzer(monkeypatch):
    monkeypatch.delenv("PACHT_MANDANTEN_PASSWOERTER", raising=False)
    monkeypatch.setenv("PACHT_MANDANTEN_SCHLUESSEL", "s")
    v = Mandantenverzeichnis("", "pacht_app", "gemeinsam")
    eigen = Mandant("aort", "A-Ort", "h", 5432, "d", db_user="pacht_app_aort")
    assert v.config(eigen).user == "pacht_app_aort"
    assert v.config(eigen).password == mandanten_passwort("aort", "pacht_app_aort")
    alt = Mandant("bort", "B-Ort", "h", 5432, "d")
    assert (v.config(alt).user, v.config(alt).password) == ("pacht_app", "gemeinsam")
    assert eigen != Mandant("aort", "A-Ort", "h", 5432, "d")  # Wechsel des Benutzers erneuert den Pool


@demo
def test_demo_kommune_mit_eigenem_benutzer():
    v = Mandantenverzeichnis(STEUER_DSN, os.environ["PACHT_APP_DB_USER"], os.environ["PACHT_APP_DB_PASSWORT"])
    try:
        m = v.mandant("musterstadt")
        assert m is not None and m.db_user == "pacht_app_musterstadt"
        pool = v.pool(m)
        conn = pool.getconn()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT current_user, pg_has_role(current_user, 'pacht_arbeitsplatz', 'MEMBER');")
                assert cur.fetchone() == ("pacht_app_musterstadt", True)
            conn.rollback()
        finally:
            pool.putconn(conn)
        # CONNECT ist eingeschränkt: der gemeinsame Benutzer kommt nicht mehr in die Datenbank der Musterstadt
        gemeinsam = m.config(v.app_user, v.app_passwort)
        with pytest.raises(psycopg2.OperationalError, match="CONNECT|permission denied|Berechtigung"):
            psycopg2.connect(**gemeinsam.verbindungsparameter(connect_timeout=5))
    finally:
        v.schliessen()


@demo
def test_benutzer_kommt_nicht_in_fremde_datenbank():
    """Mandant mit eigenem Benutzer und eingeschränktem CONNECT: der Benutzer einer anderen Kommune scheitert schon an
    der Verbindung, der eigene kommt hinein."""
    import wegwerf
    from pachtserver import verwaltung

    kennung = "t43-" + os.urandom(3).hex()
    wegwerf.anlegen(kennung)
    try:
        verwaltung.mandant_anlegen(kennung, "Test 43", wegwerf.HOST, wegwerf.PORT, wegwerf._datenbank(kennung),
                                   connect_einschraenken=True)
        v = Mandantenverzeichnis(STEUER_DSN, os.environ["PACHT_APP_DB_USER"], os.environ["PACHT_APP_DB_PASSWORT"])
        try:
            eigen, muster = v.mandant(kennung), v.mandant("musterstadt")
            assert eigen.db_user == eigener_benutzer(kennung)
            psycopg2.connect(**v.config(eigen).verbindungsparameter(connect_timeout=5)).close()
            # Zugangsdaten der Musterstadt gegen die Datenbank der neuen Kommune – und umgekehrt
            fremd = v.config(muster)
            fremd = eigen.config(fremd.user, fremd.password)
            with pytest.raises(psycopg2.OperationalError, match="CONNECT|permission denied|Berechtigung"):
                psycopg2.connect(**fremd.verbindungsparameter(connect_timeout=5))
            umgekehrt = muster.config(v.config(eigen).user, v.config(eigen).password)
            with pytest.raises(psycopg2.OperationalError, match="CONNECT|permission denied|Berechtigung"):
                psycopg2.connect(**umgekehrt.verbindungsparameter(connect_timeout=5))
        finally:
            v.schliessen()
    finally:
        wegwerf.entfernen(kennung)
