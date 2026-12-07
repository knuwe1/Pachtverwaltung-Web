"""Aufgaben anlegen, bearbeiten, erledigen, Checkliste und Kriterien (#307) – auf einem Wegwerf-Mandanten."""
import dataclasses
from datetime import date, timedelta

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
FRIEDA = tokens.kopf(benutzer="f.feld", name="Frieda Feld", rollen=("aussendienst",))
AUSKUNFT = tokens.kopf(benutzer="a.auskunft", rollen=("auskunft",))
HEUTE = date.today()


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


def neu(c, b, kopf=MARIA, **zusatz):
    daten = {"titel": "Pachtzins prüfen", "prioritaet": "HOCH", "bezug": "FEST",
             "faellig_am": (HEUTE + timedelta(days=5)).isoformat(), "vertrag_id": 1, **zusatz.pop("daten", {})}
    return c.post(f"{b}/aufgaben", headers=kopf, json={"daten": daten, **zusatz})


def test_vorgaben(umgebung):
    c, b, _ = umgebung
    v = c.get(f"{b}/aufgabe-vorgaben", headers=MARIA).json()
    assert v["vorschlaege"] and {s["code"] for s in v["status"]} == {"OFFEN", "IN_ARBEIT", "ZURUECKGESTELLT"}
    felder = {f["code"]: f for f in v["kriterien"]["VERTRAG"]}
    assert felder["status"]["auswahl"] and felder["pachtende"]["typ"] == "datum"


def test_anlegen_und_pruefen(umgebung):
    c, b, _ = umgebung
    r = neu(c, b, daten={"zustaendig": "Maria Muster"})
    assert r.status_code == 201, r.text
    a = c.get(f"{b}/aufgaben/{r.json()['id']}", headers=MARIA).json()
    assert a["titel"] == "Pachtzins prüfen" and a["vertragsnummer"] == "PV-2024-001" and a["version"]
    for daten, text in (({"titel": " "}, "Titel"), ({"bezug": "PACHTENDE", "vertrag_id": None}, "Vertrag"),
                        ({"faellig_am": None}, "Fälligkeitsdatum"), ({"status": "ERLEDIGT"}, "Erledigen"),
                        ({"wiederholung": "STÄNDIG"}, "Wiederholung")):
        r = neu(c, b, daten=daten)
        assert r.status_code == 422 and text in r.json()["detail"], (daten, r.text)
    assert neu(c, b, kopf=AUSKUNFT).status_code == 403
    assert neu(c, b, kopf=FRIEDA).status_code == 403


def test_checkliste_aus_auswahl_und_kriterien(umgebung):
    c, b, _ = umgebung
    a = neu(c, b, daten={"titel": "Begehung"}, objekte={"art": "PAECHTER", "ids": [1, 2]}).json()["id"]
    objekte = c.get(f"{b}/aufgaben/{a}", headers=MARIA).json()["objekte"]
    assert [o["art"] for o in objekte] == ["PAECHTER", "PAECHTER"]
    kriterien = {"objekt": "VERTRAG", "verknuepfung": "UND",
                 "bedingungen": [{"feld": "status", "op": "in", "wert": ["AKTIV"]}]}
    p = c.post(f"{b}/aufgabe-kriterien/pruefen", headers=MARIA, json={"abfrage": kriterien}).json()
    assert p["anzahl"] == 3 and "Status ist einer von Aktiv" in p["beschreibung"] and len(p["vorschau"]) == 3
    k = neu(c, b, daten={"titel": "Verlängerung prüfen"}, abfrage=kriterien).json()["id"]
    d = c.get(f"{b}/aufgaben/{k}", headers=MARIA).json()
    assert len(d["objekte"]) == 3 and d["abfrage"]["objekt"] == "VERTRAG" and d["abfrage_text"]
    falsch = {"objekt": "VERTRAG", "bedingungen": [{"feld": "gibtsnicht", "op": "in", "wert": []}]}
    assert c.post(f"{b}/aufgabe-kriterien/pruefen", headers=MARIA, json={"abfrage": falsch}).status_code == 422
    # abhaken (auch Außendienst), Notiz, entfernen (nur Bearbeitung)
    o, entfernt = d["objekte"][0]["id"], d["objekte"][0]["vertrag_id"]
    r = c.patch(f"{b}/aufgaben/{k}/objekte/{o}", headers=FRIEDA, json={"erledigt": True, "notiz": "vor Ort geprüft"})
    assert r.status_code == 200
    d = c.get(f"{b}/aufgaben/{k}", headers=MARIA).json()
    assert d["objekte_erledigt"] == 1 and d["objekte"][0]["notiz"] == "vor Ort geprüft"
    assert c.delete(f"{b}/aufgaben/{k}/objekte/{o}", headers=FRIEDA).status_code == 403
    assert c.delete(f"{b}/aufgaben/{a}/objekte/{o}", headers=MARIA).status_code == 404, "anderer Aufgabe"
    assert c.delete(f"{b}/aufgaben/{k}/objekte/{o}", headers=MARIA).status_code == 200
    r = c.post(f"{b}/aufgaben/{k}/objekte", headers=MARIA, json={"art": "VERTRAG", "ids": [entfernt, 2]})
    assert r.json() == {"neu": 1}, "der entfernte kommt wieder, der vorhandene nicht doppelt"


def test_bearbeiten_und_konflikt(umgebung):
    c, b, cfg = umgebung
    aid = neu(c, b, daten={"titel": "Zaun prüfen"}).json()["id"]
    a = c.get(f"{b}/aufgaben/{aid}", headers=MARIA).json()
    r = c.patch(f"{b}/aufgaben/{aid}", headers=MARIA, json={
        "version": a["version"], "aenderungen": {"titel": "Zaun und Tor prüfen", "prioritaet": "NIEDRIG"},
        "basis": {"titel": a["titel"], "prioritaet": a["prioritaet"]}})
    assert r.status_code == 200 and sorted(r.json()["geaendert"]) == ["prioritaet", "titel"], r.text
    assert r.json()["aufgabe"]["titel"] == "Zaun und Tor prüfen"
    alt = r.json()["aufgabe"]
    db = DatabaseManager(cfg)
    with db.sitzung(quelle="QGIS (Test)"), db.get_cursor(commit=True) as cur:
        cur.execute("UPDATE pacht.aufgabe SET titel = 'aus QGIS' WHERE id = %s;", (aid,))
    r = c.patch(f"{b}/aufgaben/{aid}", headers=MARIA, json={
        "version": alt["version"], "aenderungen": {"titel": "aus dem Web"}, "basis": {"titel": alt["titel"]}})
    assert r.status_code == 409 and r.json()["konflikte"][0]["aktuell"] == "aus QGIS"
    # andere Felder trotz veralteter Version: übernommen, der Titel aus QGIS bleibt
    r = c.patch(f"{b}/aufgaben/{aid}", headers=MARIA, json={
        "version": alt["version"], "aenderungen": {"kategorie": "Kontrolle"}, "basis": {"kategorie": alt["kategorie"]}})
    assert r.status_code == 200 and r.json()["aufgabe"]["titel"] == "aus QGIS"
    r = c.patch(f"{b}/aufgaben/{aid}", headers=MARIA, json={
        "version": r.json()["version"], "aenderungen": {"bezug": "PACHTENDE", "vertrag_id": None}, "basis": {}})
    assert r.status_code == 422


def test_erledigen_wiederholung_und_aktionen(umgebung):
    c, b, cfg = umgebung
    aid = neu(c, b, daten={"titel": "Jährliche Kontrolle", "wiederholung": "JAEHRLICH"}).json()["id"]
    assert c.post(f"{b}/aufgaben/{aid}/notizen", headers=FRIEDA, json={"text": "Pächter angerufen"}).status_code == 201
    r = c.post(f"{b}/aufgaben/{aid}/erledigen", headers=FRIEDA, json={"notiz": "alles in Ordnung"})
    assert r.status_code == 200 and r.json()["folgeaufgabe"], r.text
    folge = c.get(f"{b}/aufgaben/{r.json()['folgeaufgabe']}", headers=MARIA).json()
    assert folge["faellig"] == (HEUTE + timedelta(days=5)).replace(year=HEUTE.year + 1).isoformat()
    alt = c.get(f"{b}/aufgaben/{aid}", headers=MARIA).json()
    assert alt["status"] == "ERLEDIGT" and alt["erledigt_von"] == "Frieda Feld (f.feld)"
    assert [n["text"] for n in alt["notizen"]] == ["Pächter angerufen"]
    assert c.post(f"{b}/aufgaben/{aid}/wieder_oeffnen", headers=FRIEDA).status_code == 403
    assert c.post(f"{b}/aufgaben/{aid}/wieder_oeffnen", headers=MARIA).status_code == 200
    ziel = (HEUTE + timedelta(days=30)).isoformat()
    assert c.post(f"{b}/aufgaben/{aid}/wiedervorlage", headers=MARIA, json={"datum": ziel}).status_code == 200
    assert c.get(f"{b}/aufgaben/{aid}", headers=MARIA).json()["faellig"] == ziel
    assert c.post(f"{b}/aufgaben/{aid}/verwerfen", headers=MARIA, json={"notiz": "doppelt"}).status_code == 200
    assert c.post(f"{b}/aufgaben/{aid}/verwerfen", headers=MARIA).status_code == 422, "schon abgeschlossen"
    assert c.post(f"{b}/aufgaben/{aid}/xyz", headers=MARIA).status_code == 422
    assert c.post(f"{b}/aufgaben/{aid}/loeschen", headers=FRIEDA).status_code == 403
    assert c.post(f"{b}/aufgaben/{aid}/loeschen", headers=MARIA).status_code == 200
    assert c.get(f"{b}/aufgaben/{aid}", headers=MARIA).status_code == 404
    assert abfrage(cfg, "SELECT count(*) FROM pacht.fn_vorgang_pruefen();")[0][0] == 0
