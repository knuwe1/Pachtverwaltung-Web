"""Vertrag mit Reitern und persönliche Einstellungen (#284) gegen die Demo-Umgebung."""
import os

import pytest
from fastapi.testclient import TestClient

from pachtserver.config import Einstellungen
from pachtserver.main import create_app

import tokens

STEUER_DSN = os.environ.get("PACHT_STEUER_DSN", "")
pytestmark = pytest.mark.skipif(not STEUER_DSN, reason="keine Demo-Umgebung (PACHT_STEUER_DSN)")
B = "/api/m/musterstadt"


@pytest.fixture(scope="module")
def c():
    e = Einstellungen(STEUER_DSN, os.environ["PACHT_APP_DB_USER"], os.environ["PACHT_APP_DB_PASSWORT"], "test")
    with TestClient(create_app(e, anmeldung=tokens.anmeldung())) as client:
        yield client


MARIA = tokens.kopf()


def test_uebersicht(c):
    v = c.get(f"{B}/vertraege/PV-2024-001", headers=MARIA)
    assert v.status_code == 200, v.text
    v = v.json()
    assert v["vertragsnummer"] == "PV-2024-001" and v["paechter_name"]
    assert v["vertragsart_text"] and "aufgaben_faellig" in v and "klon_pruefen" in v
    assert c.get(f"{B}/vertraege/PV-0000-999", headers=MARIA).status_code == 404


def test_reiter(c):
    lose = c.get(f"{B}/vertraege/PV-2024-001/pachtflaechen", headers=MARIA).json()
    assert lose and all("flurstuecke" in lo and "geom" not in lo for lo in lose)
    assert any(lo["flurstuecke"] for lo in lose)
    doks = c.get(f"{B}/vertraege/PV-2024-001/dokumente", headers=MARIA)
    assert doks.status_code == 200 and all("dateipfad" not in d and "inhalt" not in d for d in doks.json())
    assert isinstance(c.get(f"{B}/vertraege/PV-2024-001/aufgaben", headers=MARIA).json(), list)
    vg = c.get(f"{B}/vertraege/PV-2024-001/vorgang", headers=MARIA).json()
    assert set(vg) == {"vorgang", "aktionen"}
    if vg["vorgang"]:
        assert vg["vorgang"]["vorgangsnummer"].startswith("VG-")
        mit = c.get(f"{B}/vertraege/PV-2024-001/vorgang?bearbeitung=true", headers=MARIA).json()
        assert len(mit["aktionen"]) >= len(vg["aktionen"])


def test_ohne_recht_kein_zugriff(c):
    assert c.get(f"{B}/vertraege/PV-2024-001", headers=tokens.kopf(rollen=())).status_code == 403
    assert c.get(f"{B}/vertraege/PV-2024-001/dokumente").status_code == 401


def test_persoenliche_einstellungen(c):
    wert = {"spalten": ["vertragsnummer", "paechter_name", "pachtende"], "groesse": 50}
    r = c.put(f"{B}/einstellungen/test.vertraege.spalten", headers=MARIA, json={"wert": wert})
    assert r.status_code == 200, r.text
    assert c.get(f"{B}/einstellungen/test.vertraege.spalten", headers=MARIA).json()["wert"] == wert
    anton = tokens.kopf(benutzer="a.auskunft", name="Anton Auskunft", rollen=("auskunft",))
    assert c.get(f"{B}/einstellungen/test.vertraege.spalten", headers=anton).json()["wert"] is None
    assert c.put(f"{B}/einstellungen/Böse Taste", headers=MARIA, json={"wert": 1}).status_code in (400, 404)
    assert c.put(f"{B}/einstellungen/test.gross", headers=MARIA, json={"wert": "x" * 30000}).status_code == 413
