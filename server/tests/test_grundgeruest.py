"""Tests zum Grundgerüst (#268). Laufen ohne Datenbank und ohne QGIS."""
from fastapi.testclient import TestClient

import pachtkern

from pachtserver import __version__
from pachtserver.config import Einstellungen
from pachtserver.main import create_app

OHNE_DB = Einstellungen(steuer_dsn="", app_db_user="", app_db_passwort="", umgebung="test")


def test_gesundheit():
    r = TestClient(create_app(OHNE_DB)).get("/api/gesundheit")
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "version": __version__, "umgebung": "test"}


def test_im_betrieb_wenig_preisgeben():
    """Sicherheit #15: im Betrieb keine Schnittstellenbeschreibung, keine Version, keine Fehlereinzelheiten."""
    betrieb = Einstellungen(steuer_dsn="host=steuer.invalid user=geheim dbname=x connect_timeout=1",
                            app_db_user="", app_db_passwort="", umgebung="betrieb")
    c = TestClient(create_app(betrieb))
    for pfad in ("/docs", "/redoc", "/openapi.json"):
        assert c.get(pfad).status_code == 404, pfad
    assert c.get("/api/gesundheit").json() == {"status": "ok"}
    r = c.get("/api/bereit")
    assert r.status_code == 503
    assert r.json() == {"bereit": False, "steuerung": "Steuerdatenbank nicht erreichbar"}
    test = TestClient(create_app(OHNE_DB))
    assert test.get("/openapi.json").status_code == 200


def test_eigene_version():
    """Die Web-Anwendung hat ihre eigene Version (#426), unabhängig vom Plugin; der Kern ebenso."""
    import tomllib
    from pathlib import Path

    projekt = tomllib.loads((Path(__file__).resolve().parents[1] / "pyproject.toml").read_text(encoding="utf-8"))
    assert projekt["tool"]["setuptools"]["dynamic"]["version"] == {"attr": "pachtserver.__version__"}
    assert __version__.count(".") == 2 and __version__ != "0.1.0"
    assert pachtkern.__version__.count(".") == 2


def test_bereit_ohne_steuerdatenbank_503():
    r = TestClient(create_app(OHNE_DB)).get("/api/bereit")
    assert r.status_code == 503
    assert r.json()["bereit"] is False
    assert "PACHT_STEUER_DSN" in r.json()["steuerung"]


def test_transaktion_endet_vor_der_antwort():
    """Abhängigkeiten mit yield (Transaktion: COMMIT im Abschluss) laufen vor dem Senden der Antwort zu Ende.

    Mit dem Standard (scope="request") käme 202 „Auftrag angelegt“ vor dem COMMIT beim Client an; die sofort folgende
    Abfrage des Verlaufs fand den Auftrag nicht (404) – in der CI sporadisch, im Betrieb ebenso möglich."""
    import inspect

    from fastapi.routing import APIRoute

    def generatoren(dep, pfad):
        for d in dep.dependencies:
            if inspect.isgeneratorfunction(d.call) or inspect.isasyncgenfunction(d.call):
                yield pfad, d.call.__name__, d.scope
            yield from generatoren(d, pfad)

    falsch = [g for r in create_app(OHNE_DB).routes if isinstance(r, APIRoute)
              for g in generatoren(r.dependant, r.path) if g[2] != "function"]
    assert not falsch, falsch[:5]
