"""Verträge anlegen, bearbeiten, löschen (#305) – auf einem Wegwerf-Mandanten."""
import dataclasses
from datetime import date
from urllib.parse import quote

import psycopg2
import pytest
from fastapi.testclient import TestClient

from pachtkern.db import DatabaseManager
from pachtserver.config import Einstellungen
from pachtserver.main import create_app

import tokens
import wegwerf

pytestmark = pytest.mark.skipif(not wegwerf.VORHANDEN, reason="keine Eigentümer-Zugangsdaten (PACHT_ADMIN_*)")
MARIA = tokens.kopf()
VOLKER = tokens.kopf(benutzer="v.fach", name="Volker Fach", rollen=("fachadministration",))
AUSKUNFT = tokens.kopf(benutzer="a.auskunft", rollen=("auskunft",))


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


def aktionen(cfg, vid):
    return [r[0] for r in abfrage(cfg, """SELECT a.aktion FROM pacht.vorgang_aktion a JOIN pacht.vorgang v
                                          ON v.id = a.vorgang_id WHERE v.objekt_art = 'VERTRAG'
                                          AND v.objekt_schluessel = %s ORDER BY a.id;""", str(vid))]


def aendern(c, b, nummer, aenderungen, kopf=MARIA, **extra):
    v = c.get(f"{b}/vertraege/{nummer}", headers=MARIA).json()
    return c.patch(f"{b}/vertraege/{nummer}", headers={**kopf, **extra}, json={
        "version": v["zeilenversion"], "aenderungen": aenderungen, "basis": {k: v.get(k) for k in aenderungen}})


def test_vorgaben(umgebung):
    c, b, _ = umgebung
    v = c.get(f"{b}/vertrag-neu", headers=MARIA).json()
    jahr = date.today().year
    assert v["vertragsnummer"] == f"PV-{jahr}-001" and v["pachtbeginn"] == f"{jahr}-10-01"
    assert "LANDPACHT" in {a["code"] for a in v["arten"]} and "AKTIV" in v["status"]
    assert c.get(f"{b}/vertrag-neu", headers=AUSKUNFT).status_code == 403


def test_anlegen_und_pruefen(umgebung):
    c, b, cfg = umgebung
    r = c.post(f"{b}/vertraege", headers=MARIA, json={"daten": {
        "vertragsnummer": "PV-TEST-1", "paechter_id": 1, "pachtbeginn": "2026-10-01", "pachtende": "",
        "aktenzeichen": "AZ 1", "besondere_vereinbarungen": "Knickpflege"}})
    assert r.status_code == 201, r.text
    v = c.get(f"{b}/vertraege/PV-TEST-1", headers=MARIA).json()
    assert v["pachtende"] is None and v["status"] == "AKTIV" and v["zahlungsweise"] == "JAEHRLICH"
    assert "VERTRAG_ANGELEGT" in aktionen(cfg, v["id"])
    for daten, text in (({"vertragsnummer": "PV-TEST-1", "paechter_id": 1, "pachtbeginn": "2026-10-01"}, "vergeben"),
                        ({"vertragsnummer": "PV-TEST-2", "paechter_id": 1, "pachtbeginn": "2026-10-01",
                          "pachtende": "2025-01-01"}, "vor dem Pachtbeginn"),
                        ({"vertragsnummer": "PV-TEST-3", "paechter_id": 99999, "pachtbeginn": "2026-10-01"}, "Pächter"),
                        ({"vertragsnummer": "PV-TEST-4", "paechter_id": 1, "pachtbeginn": "2026-10-01",
                          "status": "XYZ"}, "Status"),
                        ({"vertragsnummer": "PV-TEST-5", "paechter_id": 1}, "Pachtbeginn"),
                        ({"vertragsnummer": "PV-TEST-6", "paechter_id": 1, "pachtbeginn": "2026-10-01",
                          "kuendigungsfrist_monate": 99}, "Kündigungsfrist")):
        r = c.post(f"{b}/vertraege", headers=MARIA, json={"daten": daten})
        assert r.status_code == 422 and text in r.json()["detail"], (daten, r.text)
    assert c.post(f"{b}/vertraege", headers=AUSKUNFT, json={"daten": {"vertragsnummer": "X"}}).status_code == 403


def test_bearbeiten_mit_vorgang(umgebung):
    c, b, cfg = umgebung
    r = aendern(c, b, "PV-TEST-1", {"status": "GEKUENDIGT", "pachtende": "2030-09-30", "kuendigungsfrist_monate": 12})
    assert r.status_code == 200, r.text
    assert sorted(r.json()["geaendert"]) == ["kuendigungsfrist_monate", "pachtende", "status"]
    v = r.json()["vertrag"]
    assert v["status"] == "GEKUENDIGT" and v["pachtende"] == "2030-09-30"
    r = aendern(c, b, "PV-TEST-1", {"paechter_id": 2})
    assert r.status_code == 200 and r.json()["vertrag"]["paechter_name"].startswith("Ökohof Brinkmann")
    assert {"VERTRAG_STATUS", "PAECHTERWECHSEL"} <= set(aktionen(cfg, v["id"]))
    # unveränderte Werte → keine Änderung (Datum als Text, Zahl als Zahl)
    r = aendern(c, b, "PV-TEST-1", {"pachtende": "2030-09-30", "kuendigungsfrist_monate": 12})
    assert r.json()["geaendert"] == []
    # Vertragsnummer ändern → neue Adresse
    r = aendern(c, b, "PV-TEST-1", {"vertragsnummer": "PV-TEST-1A"})
    assert r.status_code == 200 and r.json()["vertrag"]["vertragsnummer"] == "PV-TEST-1A"
    assert c.get(f"{b}/vertraege/PV-TEST-1", headers=MARIA).status_code == 404
    assert aendern(c, b, "PV-TEST-1A", {"vertragsnummer": "PV-2024-001"}).status_code == 422
    assert aendern(c, b, "PV-TEST-1A", {"pachtende": "2020-01-01"}).status_code == 422
    assert aendern(c, b, "PV-TEST-1A", {"version": 5}).status_code == 422, "nur Kopfdaten"


def test_konflikt_mit_dem_plugin(umgebung):
    c, b, _ = umgebung
    v = c.get(f"{b}/vertraege/PV-TEST-1A", headers=MARIA).json()
    db = DatabaseManager(umgebung[2])
    with db.sitzung(quelle="QGIS (Test)"), db.get_cursor(commit=True) as cur:
        cur.execute("UPDATE pacht.vertrag SET aktenzeichen = 'AZ aus QGIS' WHERE id = %s;", (v["id"],))
    r = c.patch(f"{b}/vertraege/PV-TEST-1A", headers=MARIA, json={
        "version": v["zeilenversion"], "aenderungen": {"aktenzeichen": "AZ aus dem Web"},
        "basis": {"aktenzeichen": v["aktenzeichen"]}})
    assert r.status_code == 409 and r.json()["konflikte"][0]["aktuell"] == "AZ aus QGIS"


def test_loeschen(umgebung):
    c, b, cfg = umgebung
    p = c.post(f"{b}/vertraege-loeschen/pruefen", headers=VOLKER, json={"nummern": ["PV-2024-001", "PV-TEST-1A"]}).json()
    hindernisse = {x["vertragsnummer"]: x["hindernisse"] for x in p}
    assert hindernisse["PV-2024-001"] and not hindernisse["PV-TEST-1A"]
    assert c.post(f"{b}/vertraege-loeschen", headers=MARIA, json={"nummern": ["PV-TEST-1A"]}).status_code == 403
    r = c.post(f"{b}/vertraege-loeschen", headers=VOLKER, json={"nummern": ["PV-TEST-1A"]})
    assert r.status_code == 422 and r.json()["begruendung_noetig"]
    # einer nicht löschbar → keiner wird gelöscht
    r = c.post(f"{b}/vertraege-loeschen", headers={**VOLKER, "X-Pacht-Begruendung": "x"},
               json={"nummern": ["PV-2024-001", "PV-TEST-1A"]})
    assert r.status_code == 422 and "Nicht löschbar" in r.json()["detail"] and "PV-2024-001" in r.json()["detail"]
    assert c.get(f"{b}/vertraege/PV-TEST-1A", headers=MARIA).status_code == 200
    r = c.post(f"{b}/vertraege-loeschen", headers={**VOLKER, "X-Pacht-Begruendung": quote("falsch angelegt")},
               json={"nummern": ["PV-TEST-1A"]})
    assert r.status_code == 200 and r.json() == {"geloescht": ["PV-TEST-1A"]}, r.text
    assert c.get(f"{b}/vertraege/PV-TEST-1A", headers=MARIA).status_code == 404
    assert abfrage(cfg, "SELECT grund, geloescht_von FROM pacht.vertrag_loeschung WHERE vertragsnummer = 'PV-TEST-1A';") \
        == [("falsch angelegt", "Volker Fach (v.fach)")]
    assert abfrage(cfg, "SELECT count(*) FROM pacht.fn_vorgang_pruefen();")[0][0] == 0
