"""Protokolle ohne personenbezogene Daten (Sicherheit #40) – ohne Datenbank."""
import json
import logging

import psycopg2
from fastapi.testclient import TestClient

from pachtserver import protokoll
from pachtserver.config import Einstellungen
from pachtserver.main import create_app

OHNE_DB = Einstellungen(steuer_dsn="", app_db_user="", app_db_passwort="", umgebung="test")
GEHEIM = "DE89370400440532013000"


def _eintrag(exc: BaseException, meldung="Fehler") -> dict:
    try:
        raise exc
    except BaseException as e:  # noqa: BLE001
        record = logging.LogRecord("pachtserver", logging.ERROR, __file__, 1, meldung, (), (type(e), e, e.__traceback__))
    return json.loads(protokoll.Format().format(record))


def test_datenbankfehler_ohne_inhalt():
    exc = psycopg2.errors.UniqueViolation(
        f'duplicate key value violates unique constraint "partei_iban"\nDETAIL:  Key (iban)=({GEHEIM}) already exists.')
    assert protokoll.fehlertext(exc) == "UniqueViolation"
    e = _eintrag(exc)
    assert GEHEIM not in json.dumps(e) and e["ausnahme"][0].startswith("UniqueViolation @ ")
    assert "test_protokoll.py" in e["ausnahme"][0]


def test_andere_ausnahmen_ohne_meldungstext():
    e = _eintrag(ValueError(f"Pächter Müller, IBAN {GEHEIM}"))
    assert GEHEIM not in json.dumps(e) and "Müller" not in json.dumps(e)
    assert e["ausnahme"][0].startswith("ValueError @ ")
    assert protokoll.fehlertext(FileNotFoundError(2, "fehlt", "/ablage/Müller.pdf")) == "FileNotFoundError errno=2"


def test_zugriffsprotokoll_mit_routenvorlage(caplog):
    c = TestClient(create_app(OHNE_DB))
    with caplog.at_level(logging.DEBUG, logger="pachtserver.zugriff"):
        r = c.get("/api/m/musterstadt/paechter", params={"suche": "Müller"}, headers={"X-Request-ID": "pruefung-12345"})
        r2 = c.get("/api/gesundheit", headers={"X-Request-ID": "x y"})  # ungültig → neue Kennung
    assert r.headers["x-request-id"] == "pruefung-12345"
    assert len(r2.headers["x-request-id"]) == 32
    zugriffe = [x for x in caplog.records if x.name == "pachtserver.zugriff"]
    z = zugriffe[0]
    assert (z.route, z.status, z.mandant, z.anfrage, z.methode) == (
        "/api/m/{mandant}/paechter", r.status_code, "musterstadt", "pruefung-12345", "GET")
    zeile = protokoll.Format().format(z)
    assert "Müller" not in zeile and "suche" not in zeile
    assert json.loads(zeile)["route"] == "/api/m/{mandant}/paechter"
    assert zugriffe[1].levelno == logging.DEBUG  # Healthchecks nicht auf INFO


def test_textformat():
    record = logging.LogRecord("pachtserver.worker", logging.INFO, __file__, 1, "Auftrag beendet", (), None)
    record.mandant, record.status = "musterstadt", "fertig"
    zeile = protokoll.Format(json_zeilen=False).format(record)
    assert "Auftrag beendet" in zeile and "mandant=musterstadt" in zeile and "status=fertig" in zeile
