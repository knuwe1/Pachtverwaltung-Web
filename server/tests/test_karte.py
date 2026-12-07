"""Karte (#285): Kachelgitter, Vektorkacheln, Ansichten, Ausdehnung. Kacheln werden ohne Zusatzbibliothek geprüft:
Layernamen und Werte stehen in MVT als Klartext."""
import json
import math
import os

import psycopg2
import pytest
from fastapi.testclient import TestClient

from pachtserver import karte
from pachtserver.config import Einstellungen
from pachtserver.main import create_app

import tokens

STEUER_DSN = os.environ.get("PACHT_STEUER_DSN", "")
B = "/api/m/musterstadt"
MARIA = tokens.kopf()


def kachel_fuer(x: float, y: float, z: int) -> tuple[int, int]:
    breite = karte.KACHEL_PX * karte.AUFLOESUNGEN[z]
    return math.floor((x - karte.URSPRUNG[0]) / breite), math.floor((karte.URSPRUNG[1] - y) / breite)


def test_kachelgitter_wie_basemap():
    assert len(karte.AUFLOESUNGEN) == karte.STUFEN and karte.AUFLOESUNGEN[0] == pytest.approx(4891.97, abs=0.01)
    assert karte.AUFLOESUNGEN[13] == pytest.approx(0.597, abs=0.001)  # feinste Stufe von basemap.de
    x0, y0, x1, y1 = karte.kachel_ausdehnung(0, 0, 0)
    assert (x0, y1) == karte.URSPRUNG and x1 - x0 == pytest.approx(256 * karte.AUFLOESUNGEN[0])
    for falsch in ((-1, 0, 0), (karte.STUFEN, 0, 0), (5, -1, 0)):
        with pytest.raises(Exception):
            karte.kachel_ausdehnung(*falsch)


@pytest.fixture(scope="module")
def c():
    if not STEUER_DSN:
        pytest.skip("keine Demo-Umgebung (PACHT_STEUER_DSN)")
    e = Einstellungen(STEUER_DSN, os.environ["PACHT_APP_DB_USER"], os.environ["PACHT_APP_DB_PASSWORT"], "test")
    with TestClient(create_app(e, anmeldung=tokens.anmeldung())) as client:
        yield client


def kachel(c, ebene, z=12, punkt=(405300, 5755100), ansicht=None):
    x, y = kachel_fuer(*punkt, z)
    r = c.get(f"{B}/kacheln/{ebene}/{z}/{x}/{y}.mvt" + (f"?ansicht={ansicht}" if ansicht else ""), headers=MARIA)
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == "application/vnd.mapbox-vector-tile"
    return r.content


def test_einstellungen_und_ausdehnung(c):
    k = c.get(f"{B}/karte", headers=MARIA).json()
    x0, y0, x1, y1 = k["ausdehnung"]
    assert x0 <= 405300 <= x1 and y0 <= 5755100 <= y1
    assert k["kachelgitter"]["crs"] == "EPSG:25832" and len(k["kachelgitter"]["aufloesungen"]) == karte.STUFEN
    assert {h["id"] for h in k["hintergrund"]} >= {"basemap_grau", "basemap_farbe"}
    a = c.get(f"{B}/vertraege/PV-2024-001/ausdehnung", headers=MARIA).json()["ausdehnung"]
    assert a and a[0] < a[2] and a[1] < a[3]


def test_kacheln(c):
    flst = kachel(c, "flurstuecke")
    assert b"flurstuecke" in flst and b"DEALKS0000000102" in flst
    pf = kachel(c, "pachtflaechen")
    assert b"pachtflaechen" in pf and b"PV-2024-001" in pf
    assert b"flurstuecke_beschriftung" in flst and b"pachtflaechen_beschriftung" in pf
    assert kachel(c, "flurstuecke", punkt=(300000, 5300000)) == b""  # weit weg: leer
    assert c.get(f"{B}/kacheln/geheim/12/0/0.mvt", headers=MARIA).status_code == 404
    assert c.get(f"{B}/kacheln/flurstuecke/99/0/0.mvt", headers=MARIA).status_code == 404
    assert c.get(f"{B}/kacheln/flurstuecke/12/0/0.mvt").status_code == 401


def test_ansichten(c):
    """Ansichten aus Regeln (auch mit % im Wert) gelten für Flurstücke und Pachtflächen; frei bearbeitetes SQL nicht."""
    from pachtserver.mandanten import Mandantenverzeichnis

    v = Mandantenverzeichnis(STEUER_DSN, os.environ["PACHT_APP_DB_USER"], os.environ["PACHT_APP_DB_PASSWORT"])
    cfg = v.config(v.mandant("musterstadt"))  # Verbindung wie die API, nicht fest „db“ (CI: localhost)
    conn = psycopg2.connect(host=cfg.host, port=cfg.port, dbname=cfg.database, user=cfg.user, password=cfg.password)
    conn.autocommit = True
    vorlagen = {
        "Test: niemand": [{"field": "eigentuemer_alkis", "operator": "ILIKE", "value": "kein Eigentümer 100%"}],
        "Test: aktive Verträge": [{"field": "pacht:VERTRAG:status", "operator": "in", "value": ["AKTIV"]}],
        "Test: freies SQL": [],
    }
    ids = {}
    try:
        with conn.cursor() as cur:
            for name, regeln in vorlagen.items():
                cur.execute("INSERT INTO pacht.alkis_filter_preset (name, rules_json, sql_subset) VALUES (%s, %s, %s) "
                            "RETURNING id;", (name, json.dumps(regeln), "true"))
                ids[name] = cur.fetchone()[0]
        liste = {a["name"]: a for a in c.get(f"{B}/ansichten", headers=MARIA).json()}
        assert liste["Test: niemand"]["anwendbar"] and not liste["Test: freies SQL"]["anwendbar"]
        assert kachel(c, "flurstuecke", ansicht=ids["Test: niemand"]) == b""
        assert kachel(c, "pachtflaechen", ansicht=ids["Test: niemand"]) == b""
        assert b"PV-2024-001" in kachel(c, "pachtflaechen", ansicht=ids["Test: aktive Verträge"])
        assert b"DEALKS0000000101" in kachel(c, "flurstuecke", ansicht=ids["Test: aktive Verträge"])
        x, y = kachel_fuer(405300, 5755100, 12)
        frei = c.get(f"{B}/kacheln/flurstuecke/12/{x}/{y}.mvt?ansicht={ids['Test: freies SQL']}", headers=MARIA)
        assert frei.status_code == 422 and "frei bearbeitetem SQL" in frei.json()["detail"]
        assert c.get(f"{B}/kacheln/flurstuecke/12/{x}/{y}.mvt?ansicht=999999", headers=MARIA).status_code == 404
    finally:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM pacht.alkis_filter_preset WHERE id = ANY(%s);", (list(ids.values()),))
        conn.close()
