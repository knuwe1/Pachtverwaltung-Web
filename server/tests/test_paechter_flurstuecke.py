"""Pächter und Flurstücke – Listen und Detail (#286) gegen die Demo-Umgebung (Musterstadt)."""
import os

import pytest
from fastapi.testclient import TestClient

from pachtserver.config import Einstellungen
from pachtserver.main import create_app

import tokens

STEUER_DSN = os.environ.get("PACHT_STEUER_DSN", "")
pytestmark = pytest.mark.skipif(not STEUER_DSN, reason="keine Demo-Umgebung (PACHT_STEUER_DSN)")
B = "/api/m/musterstadt"
MARIA = tokens.kopf()  # Sachbearbeitung: sieht Bankverbindung
AUSKUNFT = tokens.kopf(benutzer="a.auskunft", rollen=("auskunft",))


@pytest.fixture(scope="module")
def c():
    e = Einstellungen(STEUER_DSN, os.environ["PACHT_APP_DB_USER"], os.environ["PACHT_APP_DB_PASSWORT"], "test")
    with TestClient(create_app(e, anmeldung=tokens.anmeldung())) as client:
        yield client


def test_paechterliste_filter_suche_sortierung(c):
    r = c.get(f"{B}/paechter?filter=alle", headers=MARIA)
    assert r.status_code == 200, r.text
    alle = r.json()
    assert alle["gesamt"] >= 3 and alle["ungefiltert"] >= alle["gesamt"]
    namen = [p["name"] for p in alle["eintraege"]]
    assert "Hof Schulze-Berge GbR, Heinrich" in namen
    treffer = c.get(f"{B}/paechter?filter=alle&suche=brinkmann", headers=MARIA).json()["eintraege"]
    assert [p["partei_nr"] for p in treffer] == ["P-2026-002"]
    # Suche ohne Rücksicht auf Umlaute/Groß-/Kleinschreibung (wie im Plugin)
    assert c.get(f"{B}/paechter?filter=alle&suche=OEKOHOF", headers=MARIA).json()["gesamt"] == 1
    absteigend = c.get(f"{B}/paechter?filter=alle&sortierung=-partei_nr", headers=MARIA).json()["eintraege"]
    nrn = [p["partei_nr"] for p in absteigend]
    assert nrn == sorted(nrn, reverse=True)
    ohne = c.get(f"{B}/paechter?filter=ohne_vertrag", headers=MARIA).json()["eintraege"]
    assert all(p["aktiv"] and not p["vertraege_anzahl"] for p in ohne)
    assert c.get(f"{B}/paechter?filter=xyz", headers=MARIA).status_code == 400
    f = c.get(f"{B}/paechter-filter", headers=MARIA).json()
    assert {x["code"] for x in f["filter"]} == {"aktiv", "ohne_vertrag", "inaktiv", "alle"}


def test_bankverbindung_nur_mit_recht(c):
    zeile = c.get(f"{B}/paechter?filter=alle&suche=P-2026-001", headers=MARIA).json()["eintraege"][0]
    assert "iban" not in zeile  # die Liste trägt keine Bankverbindung (Datensparsamkeit, #44) – nur das Detail
    mit = c.get(f"{B}/paechter/{zeile['id']}", headers=MARIA).json()
    assert mit["iban"] == "DE89370400440532013000" and mit["bankverbindung_sichtbar"]
    ohne = c.get(f"{B}/paechter?filter=alle&suche=P-2026-001", headers=AUSKUNFT).json()["eintraege"][0]
    assert "iban" not in ohne and "kassenzeichen_hkr" not in ohne and not ohne["bankverbindung_sichtbar"]
    d = c.get(f"{B}/paechter/{ohne['id']}", headers=AUSKUNFT).json()
    assert "iban" not in d


def test_paechterdetail(c):
    p = c.get(f"{B}/paechter?filter=alle&suche=P-2026-001", headers=MARIA).json()["eintraege"][0]
    d = c.get(f"{B}/paechter/{p['id']}", headers=MARIA)
    assert d.status_code == 200, d.text
    d = d.json()
    assert [v["vertragsnummer"] for v in d["vertraege"]] == ["PV-2024-001"]
    assert d["summen"]["vertraege_aktiv"] == 1 and d["summen"]["flaeche_ha"] > 0
    # Nutzungsarten des Pächters; Anteil wie im Plugin bezogen auf die verpachtete Fläche insgesamt
    assert d["kennzahlen"] and abs(sum(k["flaeche_ha"] for k in d["kennzahlen"]) - d["summen"]["flaeche_ha"]) < 0.01
    assert c.get(f"{B}/paechter/999999", headers=MARIA).status_code == 404


def test_flurstueck_suche_und_detail(c):
    s = c.get(f"{B}/flurstuecke?suche=102", headers=MARIA).json()
    assert s["eindeutig"] and s["treffer"][0]["gml_id"] == "DEALKS0000000102"
    assert "wkb_geometry" not in s["treffer"][0]
    mehrere = c.get(f"{B}/flurstuecke?suche=101; 102; 9999", headers=MARIA).json()
    assert {t["gml_id"] for t in mehrere["treffer"]} >= {"DEALKS0000000101", "DEALKS0000000102"}
    assert mehrere["nicht_gefunden"]
    assert c.get(f"{B}/flurstuecke?suche=", headers=MARIA).json()["treffer"] == []
    d = c.get(f"{B}/flurstuecke/DEALKS0000000102", headers=MARIA)
    assert d.status_code == 200, d.text
    d = d.json()
    assert d["flurstueckskennzeichen"].startswith("051245") and len(d["ausdehnung"]) == 4
    assert {lo["vertragsnummer"] for lo in d["lose"]}, "Flurstück 102 ist in Teilflächen verpachtet"
    assert "wkb_geometry" not in d
    assert c.get(f"{B}/flurstuecke/DEALKS_GIBT_ES_NICHT", headers=MARIA).status_code == 404


def test_ohne_anmeldung(c):
    assert c.get(f"{B}/paechter").status_code == 401
    assert c.get(f"{B}/flurstuecke?suche=102").status_code == 401
    assert c.get(f"{B}/paechter", headers=tokens.kopf(rollen=())).status_code == 403
