"""Pächter anlegen, deaktivieren, reaktivieren, löschen (#303) – auf einem Wegwerf-Mandanten."""
import dataclasses
from datetime import date
from urllib.parse import quote

import psycopg2
import pytest
from fastapi.testclient import TestClient

from pachtserver.config import Einstellungen
from pachtserver.main import create_app
from pachtserver.paechter import iban_gueltig

import tokens
import wegwerf

pytestmark = pytest.mark.skipif(not wegwerf.VORHANDEN, reason="keine Eigentümer-Zugangsdaten (PACHT_ADMIN_*)")
MARIA = tokens.kopf()
VOLKER = tokens.kopf(benutzer="v.fach", name="Volker Fach", rollen=("fachadministration",))
AUSKUNFT = tokens.kopf(benutzer="a.auskunft", rollen=("auskunft",))
NEU = {"nachname_oder_firma": "Grünland Meyer", "vorname": "Jana", "ort": "Musterstadt", "plz": "48143",
       "iban": "DE02 1203 0000 0000 2020 51"}


@pytest.fixture(scope="module")
def umgebung():
    with wegwerf.wegwerf_mandant() as (kennung, cfg):
        e = dataclasses.replace(Einstellungen.aus_umgebung(), umgebung="test")
        with TestClient(create_app(e, anmeldung=tokens.anmeldung())) as c:
            yield c, f"/api/m/{kennung}", cfg


def abfrage(cfg, sql_text, *werte):
    conn = psycopg2.connect(host=cfg.host, port=cfg.port, dbname=cfg.database, user=cfg.user, password=cfg.password)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute(sql_text, werte)
        erg = cur.fetchall() if cur.description else None
    conn.close()
    return erg


def letzte_aktion(cfg, pid):
    return abfrage(cfg, """SELECT a.aktion, a.quelle, a.grund FROM pacht.vorgang_aktion a JOIN pacht.vorgang v
                           ON v.id = a.vorgang_id WHERE v.objekt_art = 'PAECHTER' AND v.objekt_schluessel = %s
                           ORDER BY a.id DESC LIMIT 1;""", str(pid))[0]


def test_iban_pruefziffer():
    assert iban_gueltig("DE02 1203 0000 0000 2020 51") and iban_gueltig("DE89370400440532013000")
    assert not iban_gueltig("DE89370400440532013001") and not iban_gueltig("XX")


def test_vorgaben_und_doublettenhinweis(umgebung):
    c, b, _ = umgebung
    v = c.get(f"{b}/paechter-neu", headers=MARIA).json()
    jahr = date.today().year
    assert v["partei_nr"] == (f"P-{jahr}-004" if jahr == 2026 else f"P-{jahr}-001")
    assert {r["code"] for r in v["rollen"]} == {"PAECHTER", "BEWIRTSCHAFTER", "VERPAECHTER"}
    r = c.post(f"{b}/paechter-pruefen", headers=MARIA, json={"daten": {"nachname_oder_firma": "Hof Schulze Berge GbR",
                                                                      "vorname": "Heinrich"}}).json()
    assert r["aehnliche"] and r["aehnliche"][0]["partei_nr"] == "P-2026-001" and r["aehnliche"][0]["gruende"]
    r = c.post(f"{b}/paechter-pruefen", headers=MARIA, json={"daten": {"nachname_oder_firma": "Ganz Anders",
                                                                      "betriebsnummer_lw": "276-05-445566"}}).json()
    assert [x["partei_nr"] for x in r["aehnliche"]] == ["P-2026-002"], "gleiche Betriebsnummer"
    assert c.post(f"{b}/paechter-pruefen", headers=AUSKUNFT, json={"daten": NEU}).status_code == 403


def test_anlegen(umgebung):
    c, b, cfg = umgebung
    nr = c.get(f"{b}/paechter-neu", headers=MARIA).json()["partei_nr"]
    r = c.post(f"{b}/paechter", headers=MARIA, json={"daten": {**NEU, "partei_nr": nr}})
    assert r.status_code == 201, r.text
    pid = r.json()["id"]
    d = c.get(f"{b}/paechter/{pid}", headers=MARIA).json()
    assert d["name"] == "Grünland Meyer, Jana" and d["rolle"] == "PAECHTER" and d["aktiv"]
    assert letzte_aktion(cfg, pid)[:2] == ("PAECHTER_ANGELEGT", "Web")
    # gleiche Nummer, ungültige IBAN, leerer Name, fremdes Feld
    for daten, text in (({**NEU, "partei_nr": nr}, "schon vergeben"),
                        ({**NEU, "partei_nr": "X-1", "iban": "DE00123"}, "IBAN"),
                        ({"partei_nr": "X-2", "nachname_oder_firma": " "}, "Name"),
                        ({"partei_nr": "X-3", "nachname_oder_firma": "A", "aktiv": False}, "Unbekannte Felder")):
        r = c.post(f"{b}/paechter", headers=MARIA, json={"daten": daten})
        assert r.status_code == 422 and text in r.json()["detail"], (daten, r.text)
    assert c.post(f"{b}/paechter", headers=AUSKUNFT, json={"daten": {**NEU, "partei_nr": "X-4"}}).status_code == 403


def test_aendern_prueft_iban(umgebung):
    c, b, _ = umgebung
    p = c.get(f"{b}/paechter/1", headers=MARIA).json()
    r = c.patch(f"{b}/paechter/1", headers=MARIA, json={"version": p["version"], "aenderungen": {"iban": "DE001"},
                                                       "basis": {}})
    assert r.status_code == 422 and "IBAN" in r.json()["detail"]


def test_deaktivieren_reaktivieren(umgebung):
    c, b, cfg = umgebung
    pid = c.post(f"{b}/paechter", headers=MARIA, json={"daten": {"partei_nr": "T-DEAKT", "nachname_oder_firma":
                                                                 "Ohne Vertrag"}}).json()["id"]
    bez = {x["id"]: x for x in c.post(f"{b}/paechter-bezuege", headers=MARIA, json={"ids": [1, pid]}).json()}
    assert bez[1]["vertraege"] and not bez[pid]["vertraege"]
    r = c.post(f"{b}/paechter-entfernen/deaktivieren", headers=MARIA, json={"ids": [pid]})
    assert r.status_code == 200 and r.json() == {"geaendert": 1}
    assert c.get(f"{b}/paechter/{pid}", headers=MARIA).json()["aktiv"] is False
    assert letzte_aktion(cfg, pid)[:2] == ("PAECHTER_AKTIV", "Web – Pächter deaktivieren")
    assert c.post(f"{b}/paechter-entfernen/reaktivieren", headers=MARIA, json={"ids": [pid]}).json() == {"geaendert": 1}
    # mit Vertrag: abgelehnt, mit Hinweis auf die Verträge
    r = c.post(f"{b}/paechter-entfernen/deaktivieren", headers=MARIA, json={"ids": [1]})
    assert r.status_code == 422 and "PV-2024-001" in r.json()["detail"]
    assert c.post(f"{b}/paechter-entfernen/xyz", headers=MARIA, json={"ids": [pid]}).status_code == 422


def test_loeschen_mit_recht_und_begruendung(umgebung):
    c, b, cfg = umgebung
    pid = c.post(f"{b}/paechter", headers=MARIA, json={"daten": {"partei_nr": "T-LOESCH", "nachname_oder_firma":
                                                                 "Zum Löschen"}}).json()["id"]
    assert c.post(f"{b}/paechter-entfernen/loeschen", headers=MARIA, json={"ids": [pid]}).status_code == 403
    abfrage(cfg, "UPDATE pacht.vorgang_aktionsart SET begruendung = 'PFLICHT' WHERE code = 'PAECHTER_GELOESCHT';")
    try:
        r = c.post(f"{b}/paechter-entfernen/loeschen", headers=VOLKER, json={"ids": [pid]})
        assert r.status_code == 422 and r.json()["begruendung_noetig"], r.text
        grund = "Doppelt erfasst – „Altlast“"
        r = c.post(f"{b}/paechter-entfernen/loeschen", headers={**VOLKER, "X-Pacht-Begruendung": quote(grund)},
                   json={"ids": [pid]})
        assert r.status_code == 200 and r.json()["namen"] == ["Zum Löschen"], r.text
    finally:
        abfrage(cfg, "UPDATE pacht.vorgang_aktionsart SET begruendung = 'OPTIONAL' WHERE code = 'PAECHTER_GELOESCHT';")
    assert c.get(f"{b}/paechter/{pid}", headers=MARIA).status_code == 404
    aktion, quelle, g = letzte_aktion(cfg, pid)
    assert (aktion, quelle, g) == ("PAECHTER_GELOESCHT", "Web – Pächter löschen", grund)
    assert abfrage(cfg, "SELECT abschlussgrund FROM pacht.vorgang WHERE objekt_art = 'PAECHTER' "
                        "AND objekt_schluessel = %s;", str(pid))[0][0] == f"Pächter gelöscht: {grund}"
    assert abfrage(cfg, "SELECT count(*) FROM pacht.fn_vorgang_pruefen();")[0][0] == 0
