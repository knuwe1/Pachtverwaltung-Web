"""Listen seitenweise (#283): Sortierung, Seiten, Vertragsliste mit Filtern."""
import os
from datetime import date
from decimal import Decimal

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from pachtserver import listen
from pachtserver.config import Einstellungen
from pachtserver.main import create_app

import tokens


def test_sortierung_din_natuerlich_leer_zuletzt():
    zeilen = [{"n": "PV-10"}, {"n": "PV-2"}, {"n": None}, {"n": "Äbt"}, {"n": "Abs"}, {"n": ""}]
    assert [z["n"] for z in listen.sortiere(zeilen, "n", {"n"})] == ["Abs", "Äbt", "PV-2", "PV-10", None, ""]
    assert [z["n"] for z in listen.sortiere(zeilen, "-n", {"n"})][:4] == ["PV-10", "PV-2", "Äbt", "Abs"]
    zahlen = [{"x": Decimal("2.5")}, {"x": 10}, {"x": None}, {"x": 1.0}]
    assert [z["x"] for z in listen.sortiere(zahlen, "x", {"x"})] == [1.0, Decimal("2.5"), 10, None]
    daten = [{"d": date(2030, 1, 1)}, {"d": date(2024, 5, 1)}]
    assert listen.sortiere(daten, "-d", {"d"})[0]["d"] == date(2030, 1, 1)
    with pytest.raises(HTTPException):
        listen.sortiere(zeilen, "geheim", {"n"})


def test_seite():
    zeilen = [{"i": i} for i in range(7)]
    s = listen.seite(zeilen, 2, 3)
    assert ([z["i"] for z in s["eintraege"]], s["gesamt"], s["seiten"]) == ([3, 4, 5], 7, 3)
    assert listen.seite(zeilen, 9, 3)["eintraege"] == []
    assert listen.seite([], 1, 50)["seiten"] == 1
    for nummer, groesse in ((0, 3), (1, 0), (1, listen.GROESSE_MAX + 1)):
        with pytest.raises(HTTPException):
            listen.seite(zeilen, nummer, groesse)


STEUER_DSN = os.environ.get("PACHT_STEUER_DSN", "")


@pytest.mark.skipif(not STEUER_DSN, reason="keine Demo-Umgebung (PACHT_STEUER_DSN)")
def test_vertragsliste_api():
    e = Einstellungen(STEUER_DSN, os.environ["PACHT_APP_DB_USER"], os.environ["PACHT_APP_DB_PASSWORT"], "test")
    k = tokens.kopf()
    with TestClient(create_app(e, anmeldung=tokens.anmeldung())) as c:
        alle = c.get("/api/m/musterstadt/vertraege", headers=k).json()
        assert alle["gesamt"] == alle["ungefiltert"] >= 3 and alle["sortierung"] == "standard"
        assert {"aufgaben_faellig", "klon_pruefen", "dokumente"} <= set(alle["eintraege"][0])
        eins = c.get("/api/m/musterstadt/vertraege?groesse=1&seite=2&sortierung=vertragsnummer", headers=k).json()
        nummern = sorted(v["vertragsnummer"] for v in alle["eintraege"])
        assert [v["vertragsnummer"] for v in eins["eintraege"]] == [nummern[1]] and eins["seiten"] == alle["gesamt"]
        absteigend = c.get("/api/m/musterstadt/vertraege?sortierung=-vertragsnummer", headers=k).json()
        assert [v["vertragsnummer"] for v in absteigend["eintraege"]] == nummern[::-1]
        gefunden = c.get("/api/m/musterstadt/vertraege?suche=PV-2024", headers=k).json()
        assert "PV-2024-001" in [v["vertragsnummer"] for v in gefunden["eintraege"]]
        assert gefunden["gesamt"] < alle["gesamt"] or alle["gesamt"] == 1
        ohne_scan = c.get("/api/m/musterstadt/vertraege?filter=ohne_scan", headers=k).json()
        assert all(not any(d["art"] == "VERTRAG_SCAN" for d in v["dokumente"] or []) for v in ohne_scan["eintraege"])
        aktiv = c.get("/api/m/musterstadt/vertraege?status=AKTIV", headers=k).json()
        assert all(v["status"] == "AKTIV" for v in aktiv["eintraege"])
        for falsch in ("status=KAPUTT", "filter=gibtsnicht", "sortierung=passwort", "groesse=0", "seite=0"):
            assert c.get(f"/api/m/musterstadt/vertraege?{falsch}", headers=k).status_code == 400, falsch
        werte = c.get("/api/m/musterstadt/vertraege-filter", headers=k).json()
        assert "ohne_scan" in [f["code"] for f in werte["filter"]] and "AKTIV" in werte["status"]
