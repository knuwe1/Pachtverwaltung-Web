"""
Pachtfläche bearbeiten (#335) auf einem Wegwerf-Mandanten: Zuschnitt in der freien Fläche (nachjustieren, abschneiden
mit Teilwahl, ausschneiden), Speichern mit Begründungspflicht und Konfliktschutz gegenüber dem Plugin, Losangaben,
Flächenprotokoll – und dasselbe Ergebnis wie der Fachdienst des Plugins.

Demobestand Musterstadt: Los 1b (id 2, PV-2024-001, 380 €/ha) ist der südliche Teil von Flst. 102
(405200–405400 × 5755000–5755120), Los 2a (id 3) der nördliche; Flst. 102 ist damit ganz verpachtet.
"""
import dataclasses
from urllib.parse import quote

import psycopg2
import pytest
from fastapi.testclient import TestClient

from pachtkern.db import DatabaseManager
from pachtkern.flaechen_protokoll import FlaechenProtokollService
from pachtserver.config import Einstellungen
from pachtserver.main import create_app

import tokens
import wegwerf

pytestmark = pytest.mark.skipif(not wegwerf.VORHANDEN, reason="keine Eigentümer-Zugangsdaten (PACHT_ADMIN_*)")
MARIA = tokens.kopf()
ANTON = tokens.kopf(benutzer="a.auskunft", name="Anton Auskunft", rollen=("auskunft",))
GRUND = {**MARIA, "X-Pacht-Begruendung": quote("Grenze an Feldweg angepasst")}


def rechteck(x1, y1, x2, y2):
    return {"type": "Polygon", "coordinates": [[[x1, y1], [x2, y1], [x2, y2], [x1, y2], [x1, y1]]]}


@pytest.fixture(scope="module")
def umgebung():
    with wegwerf.wegwerf_mandant() as (kennung, cfg):
        e = dataclasses.replace(Einstellungen.aus_umgebung(), umgebung="test")
        with TestClient(create_app(e, anmeldung=tokens.anmeldung())) as c:
            yield c, f"/api/m/{kennung}", cfg


def sql(cfg, text, *werte):
    conn = psycopg2.connect(host=cfg.host, port=cfg.port, dbname=cfg.database, user=cfg.user, password=cfg.password)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute("SELECT set_config('pacht.aenderungsgrund', 'Test', false), set_config('pacht.quelle', 'QGIS (Test)', false);")
        cur.execute(text, werte)
        erg = cur.fetchall() if cur.description else None
    conn.close()
    return erg


def test_laden(umgebung):
    c, m, _ = umgebung
    r = c.get(f"{m}/pachtflaechen/2", headers=MARIA)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["angaben"]["los_bezeichnung"].startswith("Los 1b") and d["angaben"]["vertragsnummer"] == "PV-2024-001"
    assert d["flaeche_m2"] == 24000 and d["gml_ids"] == ["DEALKS0000000102"] and d["version"]
    assert d["moeglich"] == {"nachjustieren": True, "zuschneiden": True, "grund": None}
    assert d["frei"]["type"] in ("Polygon", "MultiPolygon")  # Flst. 102 ohne Los 2a
    assert d["protokoll"] == []
    assert c.get(f"{m}/pachtflaechen/2", headers=ANTON).status_code == 403
    assert c.get(f"{m}/pachtflaechen/99999", headers=MARIA).status_code == 404


def test_zuschnitt(umgebung):
    c, m, _ = umgebung
    url = f"{m}/pachtflaechen/2/zuschnitt"
    # nachjustiert bis in Los 2a hinein: wird auf die freie Fläche zugeschnitten
    r = c.post(url, headers=MARIA, json={"art": "frei", "punkte": [[405200, 5755000], [405300, 5755000],
                                                                   [405300, 5755150], [405200, 5755150]]})
    assert r.status_code == 200, r.text
    assert r.json()["flaeche_m2"] == 12000
    # abschneiden: senkrechte Linie bei x = 405300, westlichen Teil anklicken
    linie = [[405300, 5754990], [405300, 5755130]]
    r = c.post(url, headers=MARIA, json={"art": "abschneiden", "punkte": linie, "klickpunkte": [[405250, 5755050]]})
    d = r.json()
    assert [(t["flaeche_m2"], t["gewaehlt"]) for t in d["teile"]] in ([(12000, True), (12000, False)],
                                                                       [(12000, False), (12000, True)])
    assert d["flaeche_m2"] == 12000
    # Wahl über die Nummer (Liste in der Oberfläche)
    d2 = c.post(url, headers=MARIA, json={"art": "abschneiden", "punkte": linie, "gewaehlt": [0, 1]}).json()
    assert d2["flaeche_m2"] == 24000 and all(t["gewaehlt"] for t in d2["teile"])
    # ohne Klick: nichts gewählt
    assert c.post(url, headers=MARIA, json={"art": "abschneiden", "punkte": linie}).json()["geometrie"] is None
    # ausschneiden beginnt innen
    r = c.post(url, headers=MARIA, json={"art": "ausschneiden", "punkte": [[405210, 5755010], [405260, 5755010],
                                                                          [405260, 5755060], [405210, 5755060]]})
    assert r.json()["flaeche_m2"] == 2500
    r = c.post(url, headers=MARIA, json={"art": "ausschneiden", "punkte": [[405190, 5755010], [405260, 5755010],
                                                                          [405260, 5755060]]})
    assert r.status_code == 422 and "innerhalb" in r.json()["detail"]
    assert c.post(url, headers=MARIA, json={"art": "x", "punkte": []}).status_code == 422


def test_speichern_mit_konfliktschutz_wie_im_plugin(umgebung):
    c, m, cfg = umgebung
    version = c.get(f"{m}/pachtflaechen/2", headers=MARIA).json()["version"]
    neu = rechteck(405200, 5755000, 405300, 5755150)  # ragt in Los 2a – wird zugeschnitten
    # Begründung ist für Geometrie vorgeschrieben (Aktionskatalog)
    r = c.patch(f"{m}/pachtflaechen/2", headers=MARIA, json={"version": version, "geometrie": neu})
    assert r.status_code == 422 and r.json()["begruendung_noetig"]
    # inzwischen im Plugin geändert → Konflikt mit aktuellem Umriss
    sql(cfg, "UPDATE pacht.pacht_flaeche SET auflagen = 'Kein Umbruch' WHERE id = 2;")
    r = c.patch(f"{m}/pachtflaechen/2", headers=GRUND, json={"version": version, "geometrie": neu})
    assert r.status_code == 409, r.text
    k = r.json()
    assert k["aktuell"]["angaben"]["auflagen"] == "Kein Umbruch" and k["aktuell"]["geometrie"]["type"] == "MultiPolygon"
    r = c.patch(f"{m}/pachtflaechen/2", headers=GRUND, json={"version": k["version"], "geometrie": neu})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["geaendert"] == ["Fläche"] and d["differenz_m2"] == -12000
    assert (d["flaeche_gis_m2"], d["ist_teilflaeche"], d["pachtzins_berechnet_eur"]) == (12000, True, 456)
    web = sql(cfg, "SELECT flaeche_gis_m2, pachtzins_berechnet_eur, ST_AsText(geom) FROM pacht.pacht_flaeche WHERE id = 2;")[0]
    # Protokoll mit Person und Grund
    prot = c.get(f"{m}/pachtflaechen/2", headers=MARIA).json()["protokoll"]
    assert prot[0]["alt_flaeche_m2"] == 24000 and prot[0]["neu_flaeche_m2"] == 12000
    assert "Maria Muster" in prot[0]["bearbeiter"] and "Feldweg" in (prot[0]["bemerkung"] or "")
    # Gegenprobe: derselbe Umriss über den Fachdienst des Plugins ergibt dieselben Werte
    plugin = FlaechenProtokollService(DatabaseManager(cfg))
    plugin.geometrie_aendern(2, "POLYGON((405200 5755000,405400 5755000,405400 5755120,405200 5755120,405200 5755000))",
                             grund="zurück", bearbeiter="Test")
    plugin.geometrie_aendern(2, web[2], grund="wie im Web", bearbeiter="Test")
    assert sql(cfg, "SELECT flaeche_gis_m2, pachtzins_berechnet_eur, ST_AsText(geom) FROM pacht.pacht_flaeche WHERE id = 2;")[0] == web
    assert sql(cfg, "SELECT count(*) FROM pacht.fn_vorgang_pruefen();")[0][0] == 0


def test_losangaben(umgebung):
    c, m, cfg = umgebung
    d = c.get(f"{m}/pachtflaechen/3", headers=MARIA).json()
    angaben = {"los_bezeichnung": "Los 2a - Uferwiese", "nutzungsart_code": "GRUENLAND", "auflagen": "5 m Randstreifen"}
    r = c.patch(f"{m}/pachtflaechen/3", headers=MARIA, json={"version": d["version"], "angaben": angaben})
    assert r.status_code == 422 and r.json()["begruendung_noetig"]
    r = c.patch(f"{m}/pachtflaechen/3", headers=GRUND,
                json={"version": d["version"], "angaben": {**angaben, "preis_pro_einheit_eur": 210}})
    assert r.status_code == 200, r.text
    assert set(r.json()["geaendert"]) >= {"Bezeichnung", "Auflagen", "Preis"}
    assert sql(cfg, "SELECT los_bezeichnung, auflagen, preis_pro_einheit_eur FROM pacht.pacht_flaeche WHERE id = 3;")[0] \
        == ("Los 2a - Uferwiese", "5 m Randstreifen", 210)
    v = r.json()["version"]
    r = c.patch(f"{m}/pachtflaechen/3", headers=GRUND, json={"version": v, "angaben": {**angaben, "los_bezeichnung": " "}})
    assert r.status_code == 422 and "Los-Bezeichnung" in r.json()["detail"]
    assert c.patch(f"{m}/pachtflaechen/3", headers=GRUND, json={"version": v}).status_code == 422
    assert c.patch(f"{m}/pachtflaechen/3", headers=ANTON, json={"version": v, "angaben": angaben}).status_code == 403
