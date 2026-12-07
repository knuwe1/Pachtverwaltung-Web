"""Globale Suche (#287) gegen die Demo-Umgebung (Musterstadt)."""
import os

import pytest
from fastapi.testclient import TestClient

from pachtserver.config import Einstellungen
from pachtserver.main import create_app

import tokens

STEUER_DSN = os.environ.get("PACHT_STEUER_DSN", "")
pytestmark = pytest.mark.skipif(not STEUER_DSN, reason="keine Demo-Umgebung (PACHT_STEUER_DSN)")
B = "/api/m/musterstadt"
K = tokens.kopf()


@pytest.fixture(scope="module")
def c():
    e = Einstellungen(STEUER_DSN, os.environ["PACHT_APP_DB_USER"], os.environ["PACHT_APP_DB_PASSWORT"], "test")
    with TestClient(create_app(e, anmeldung=tokens.anmeldung())) as client:
        yield client


def suche(c, text, kopf=K):
    r = c.get(f"{B}/suche", params={"text": text}, headers=kopf)
    assert r.status_code == 200, r.text
    return r.json()


def test_vertragsnummer_zuerst_genau(c):
    s = suche(c, "PV-2024-001")
    assert s["vertraege"][0]["vertragsnummer"] == "PV-2024-001" and s["vertraege"][0]["grund"] == ""
    assert [v["vertragsnummer"] for v in suche(c, "PV-20")["vertraege"]][:1]  # Anfang der Nummer


def test_paechter_und_vertraege_ueber_namen(c):
    s = suche(c, "brinkmann")
    assert [p["partei_nr"] for p in s["paechter"]] == ["P-2026-002"]
    assert s["vertraege"] and all(v["grund"] == "Pächter" for v in s["vertraege"])
    assert s["flurstuecke"] == [], "reiner Text sucht keine Eigentümer"
    assert "iban" not in s["paechter"][0]


def test_aktenzeichen(c):
    s = suche(c, "AZ-23.4-2024-01")
    assert s["vertraege"][0]["vertragsnummer"] == "PV-2024-001"
    assert s["vertraege"][0]["grund"].startswith("Aktenzeichen")


def test_flurstueck(c):
    s = suche(c, "Flur 3 102")
    assert [f["gml_id"] for f in s["flurstuecke"]] == ["DEALKS0000000102"]
    s = suche(c, "05124500300102______")
    assert [f["gml_id"] for f in s["flurstuecke"]] == ["DEALKS0000000102"]


def test_kurz_leer_und_rechte(c):
    assert suche(c, "P") == {"text": "P", "vertraege": [], "paechter": [], "flurstuecke": [], "dokumente": [], "mehr": {}}
    assert c.get(f"{B}/suche", params={"text": "PV"}).status_code == 401
    assert c.get(f"{B}/suche", params={"text": "PV"}, headers=tokens.kopf(rollen=())).status_code == 403
