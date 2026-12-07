"""TLS zu den Mandanten-Datenbanken (Sicherheit #42)."""
import logging
import os

import psycopg2
import pytest

from pachtserver.mandanten import Mandant, Mandantenverzeichnis, tls_geprueft

STEUER_DSN = os.environ.get("PACHT_STEUER_DSN", "")


def test_vorgabe_und_einstellung_je_mandant(monkeypatch):
    monkeypatch.setenv("PACHT_DB_SSLMODE", "verify-full")
    monkeypatch.setenv("PACHT_DB_SSLROOTCERT", "/etc/pacht/ca.pem")
    m = Mandant("aort", "A-Ort", "db.example", 5432, "pacht_aort")
    c = m.config("app", "geheim")
    assert (c.sslmode, c.sslrootcert) == ("verify-full", "/etc/pacht/ca.pem") and tls_geprueft(c)
    p = c.verbindungsparameter(connect_timeout=5)
    assert p["sslmode"] == "verify-full" and p["sslrootcert"] == "/etc/pacht/ca.pem"
    eigen = Mandant("bort", "B-Ort", "db2.example", 5432, "pacht_bort",
                    einstellungen={"db_sslmode": "require", "db_sslrootcert": "/etc/pacht/b.pem"})
    c = eigen.config("app", "geheim")
    assert (c.sslmode, c.sslrootcert) == ("require", "/etc/pacht/b.pem") and not tls_geprueft(c)


def test_pgsslmode_zaehlt(monkeypatch):
    monkeypatch.delenv("PACHT_DB_SSLMODE", raising=False)
    monkeypatch.setenv("PGSSLMODE", "verify-ca")
    assert tls_geprueft(Mandant("aort", "A-Ort", "h", 5432, "d").config("u", "p"))
    monkeypatch.delenv("PGSSLMODE")
    assert not tls_geprueft(Mandant("aort", "A-Ort", "h", 5432, "d").config("u", "p"))


def test_warnung_im_betrieb_ohne_geprueftes_tls(monkeypatch, caplog):
    monkeypatch.setenv("PACHT_UMGEBUNG", "betrieb")
    monkeypatch.delenv("PACHT_DB_SSLMODE", raising=False)
    monkeypatch.delenv("PGSSLMODE", raising=False)
    v = Mandantenverzeichnis("", "app", "geheim")
    m = Mandant("aort", "A-Ort", "localhost", 1, "d")
    with caplog.at_level(logging.WARNING, logger="pachtserver"):
        v.pool(m).closeall()  # minconn 0: verbindet noch nicht
    assert any("ohne geprüftes TLS" in r.getMessage() and r.mandant == "aort" for r in caplog.records)


@pytest.mark.skipif(not STEUER_DSN, reason="keine Demo-Umgebung (PACHT_STEUER_DSN)")
def test_sslmode_erreicht_die_verbindung(monkeypatch):
    """Die Demo-Datenbank spricht kein TLS: mit sslmode=require muss der Verbindungsaufbau scheitern – Beweis, dass die
    Einstellung bei libpq ankommt (Pools, Live, Auswertung und Migration nutzen dieselben Parameter)."""
    v = Mandantenverzeichnis(STEUER_DSN, os.environ["PACHT_APP_DB_USER"], os.environ["PACHT_APP_DB_PASSWORT"])
    m = v.mandant("musterstadt")
    assert m is not None
    ohne = v.config(m)
    psycopg2.connect(**ohne.verbindungsparameter(connect_timeout=5)).close()
    streng = Mandant(m.kennung, m.name, m.db_host, m.db_port, m.db_name, einstellungen={"db_sslmode": "require"})
    with pytest.raises(psycopg2.OperationalError, match="SSL"):
        psycopg2.connect(**streng.config(ohne.user, ohne.password).verbindungsparameter(connect_timeout=5))
    v.schliessen()


def test_vorgabe_fuer_verwaltung_und_migration(monkeypatch):
    """Verbindungen als Eigentümer (Verwaltung, Migration) übernehmen die Vorgabe; leer bleibt libpq zuständig."""
    from pachtserver.mandanten import tls_vorgabe

    monkeypatch.delenv("PACHT_DB_SSLMODE", raising=False)
    monkeypatch.delenv("PACHT_DB_SSLROOTCERT", raising=False)
    assert tls_vorgabe() == {}
    monkeypatch.setenv("PACHT_DB_SSLMODE", "verify-full")
    assert tls_vorgabe() == {"sslmode": "verify-full"}
    monkeypatch.setenv("PACHT_DB_SSLROOTCERT", "/etc/pacht/ca.pem")
    dsn = psycopg2.extensions.make_dsn(host="h", dbname="d", user="u", password="mit leer", **tls_vorgabe())
    teile = psycopg2.extensions.parse_dsn(dsn)
    assert teile["sslmode"] == "verify-full" and teile["sslrootcert"] == "/etc/pacht/ca.pem"
    assert teile["password"] == "mit leer"
