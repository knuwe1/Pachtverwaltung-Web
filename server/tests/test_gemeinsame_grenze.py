"""
Erweitert: gemeinsame Grenze zweier Pachtflächen verschieben (#347) auf einem Wegwerf-Mandanten.

Demobestand Musterstadt: Los 1b (id 2, PV-2024-001) ist der südliche Teil von Flst. 102 (405200–405400 ×
5755000–5755120), Los 2a (id 3, PV-2025-002) der nördliche (bis 5755200); die gemeinsame Grenze liegt bei y = 5755120.
"""
import dataclasses
from urllib.parse import quote

import psycopg2
import pytest
from fastapi.testclient import TestClient

from pachtserver.config import Einstellungen
from pachtserver.main import create_app

import tokens
import wegwerf

pytestmark = pytest.mark.skipif(not wegwerf.VORHANDEN, reason="keine Eigentümer-Zugangsdaten (PACHT_ADMIN_*)")
MARIA = tokens.kopf()
ANTON = tokens.kopf(benutzer="a.auskunft", name="Anton Auskunft", rollen=("auskunft",))
GRUND = {**MARIA, "X-Pacht-Begruendung": quote("Grenze nach Vermessung angepasst")}
X1, X2, Y0, YG, Y2 = 405200, 405400, 5755000, 5755120, 5755200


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
        cur.execute(text, werte)
        erg = cur.fetchall() if cur.description else None
    conn.close()
    return erg


def flaechen(cfg):
    return dict(sql(cfg, "SELECT id, ROUND(ST_Area(geom))::int FROM pacht.pacht_flaeche WHERE id IN (2, 3);"))


def test_nachbarn(umgebung):
    c, m, _ = umgebung
    assert c.get(f"{m}/pachtflaechen/2/nachbarn", headers=ANTON).status_code == 403
    n = {x["id"]: x for x in c.get(f"{m}/pachtflaechen/2/nachbarn", headers=MARIA).json()}
    assert 3 in n and 1 in n  # Los 2a nördlich, Los 1a westlich
    assert n[3]["vertragsnummer"] == "PV-2025-002" and n[3]["laenge_m"] == pytest.approx(200, abs=0.5)
    assert n[3]["version"] and n[3]["grenze"]["type"] in ("LineString", "MultiLineString")
    assert c.get(f"{m}/pachtflaechen/999999/nachbarn", headers=MARIA).status_code == 404


def test_vorschau(umgebung):
    c, m, cfg = umgebung
    vorher = flaechen(cfg)
    # Grenze 10 m nach Norden: Los 1b wächst, Los 2a verliert genauso viel
    r = c.post(f"{m}/pachtflaechen/2/grenze/vorschau", headers=MARIA,
               json={"nachbar_id": 3, "geometrie": rechteck(X1, Y0, X2, YG + 10)})
    assert r.status_code == 200, r.text
    v = r.json()
    a, b = v["flaechen"]
    assert (a["id"], a["vorher_m2"], a["nachher_m2"], a["differenz_m2"]) == (2, 24000, 26000, 2000)
    assert (b["id"], b["vorher_m2"], b["nachher_m2"], b["differenz_m2"]) == (3, 16000, 14000, -2000)
    assert a["pachtzins_nachher"] > a["pachtzins_vorher"] and b["pachtzins_nachher"] < b["pachtzins_vorher"]
    assert {x["vertragsnummer"] for x in v["vertraege"]} == {"PV-2024-001", "PV-2025-002"}
    assert flaechen(cfg) == vorher  # nichts gespeichert

    # ein Außenpunkt nach innen: der frei gewordene Streifen grenzt nicht an Los 2a – er geht nicht an die Nachbarin
    v = c.post(f"{m}/pachtflaechen/2/grenze/vorschau", headers=MARIA,
               json={"nachbar_id": 3, "geometrie": rechteck(X1, Y0 + 10, X2, YG)}).json()
    assert [f["nachher_m2"] for f in v["flaechen"]] == [22000, 16000]
    # über die gemeinsame Außengrenze hinaus wächst keine der beiden
    v = c.post(f"{m}/pachtflaechen/2/grenze/vorschau", headers=MARIA,
               json={"nachbar_id": 3, "geometrie": rechteck(X1, Y0 - 20, X2, YG + 10)}).json()
    assert [f["nachher_m2"] for f in v["flaechen"]] == [26000, 14000]
    # ganz überdeckt: die Nachbarfläche wäre leer
    r = c.post(f"{m}/pachtflaechen/2/grenze/vorschau", headers=MARIA,
               json={"nachbar_id": 3, "geometrie": rechteck(X1, Y0, X2, Y2)})
    assert r.status_code == 422 and "Nachbarfläche wäre danach leer" in r.json()["detail"]
    # keine Nachbarin (im Demobestand grenzen alle aktiven Lose an Los 1b)
    r = c.post(f"{m}/pachtflaechen/2/grenze/vorschau", headers=MARIA,
               json={"nachbar_id": 999999, "geometrie": rechteck(X1, Y0, X2, YG + 10)})
    assert r.status_code == 422 and "grenzt nicht" in r.json()["detail"]


def test_speichern_konflikt_und_zurueck(umgebung):
    c, m, cfg = umgebung
    n = {x["id"]: x for x in c.get(f"{m}/pachtflaechen/2/nachbarn", headers=MARIA).json()}
    version = c.get(f"{m}/pachtflaechen/2", headers=MARIA).json()["version"]
    rumpf = {"nachbar_id": 3, "geometrie": rechteck(X1, Y0, X2, YG + 10), "version": version,
             "nachbar_version": n[3]["version"]}
    assert c.post(f"{m}/pachtflaechen/2/grenze", headers=ANTON, json=rumpf).status_code == 403
    # Begründung ist Pflicht (wie beim Umriss)
    r = c.post(f"{m}/pachtflaechen/2/grenze", headers=MARIA, json=rumpf)
    assert r.status_code == 422 and r.json().get("begruendung_noetig"), r.text
    # Konfliktschutz über die Version der Nachbarfläche
    r = c.post(f"{m}/pachtflaechen/2/grenze", headers=GRUND, json=dict(rumpf, nachbar_version="0"))
    assert r.status_code == 409, r.text
    protokoll_vorher = {fid: len(c.get(f"{m}/pachtflaechen/{fid}", headers=MARIA).json()["protokoll"]) for fid in (2, 3)}

    r = c.post(f"{m}/pachtflaechen/2/grenze", headers=GRUND, json=rumpf)
    assert r.status_code == 200, r.text
    erg = {f["id"]: f for f in r.json()["flaechen"]}
    assert (erg[2]["flaeche_gis_m2"], erg[3]["flaeche_gis_m2"]) == (26000, 14000)
    assert flaechen(cfg) == {2: 26000, 3: 14000}
    for fid in (2, 3):  # Flächenprotokoll je Fläche, mit Grund
        p = c.get(f"{m}/pachtflaechen/{fid}", headers=MARIA).json()["protokoll"]
        assert len(p) == protokoll_vorher[fid] + 1 and "Vermessung" in (p[0].get("bemerkung") or "")
    # die alte Version gilt nicht mehr
    assert c.post(f"{m}/pachtflaechen/2/grenze", headers=GRUND, json=rumpf).status_code == 409

    # und wieder zurück – auch von der anderen Seite aus
    n2 = {x["id"]: x for x in c.get(f"{m}/pachtflaechen/3/nachbarn", headers=MARIA).json()}
    r = c.post(f"{m}/pachtflaechen/3/grenze", headers=GRUND, json={
        "nachbar_id": 2, "geometrie": rechteck(X1, YG, X2, Y2),
        "version": c.get(f"{m}/pachtflaechen/3", headers=MARIA).json()["version"], "nachbar_version": n2[2]["version"]})
    assert r.status_code == 200, r.text
    assert flaechen(cfg) == {2: 24000, 3: 16000}
