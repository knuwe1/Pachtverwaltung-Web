"""
Kartenbearbeitung (#333) auf einem Wegwerf-Mandanten: Ausschnitt zum Zeichnen und Fangen, Prüfung vor dem Speichern
mit Probelauf über die Trigger (danach verworfen – nichts bleibt in der Datenbank), Teilen von Flurstücken.

Demobestand Musterstadt: Flst. 101 (200 × 150 m) ist ganz an PV-2024-001 Los 1a verpachtet (400 €/ha), Flst. 104
(150 × 150 m) ist frei, Flst. 102 teilen sich Los 1b und Los 2a.
"""
import dataclasses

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


def rechteck(x1, y1, x2, y2):
    return {"type": "Polygon", "coordinates": [[[x1, y1], [x2, y1], [x2, y2], [x1, y2], [x1, y1]]]}


@pytest.fixture(scope="module")
def umgebung():
    with wegwerf.wegwerf_mandant() as (kennung, cfg):
        e = dataclasses.replace(Einstellungen.aus_umgebung(), umgebung="test")
        with TestClient(create_app(e, anmeldung=tokens.anmeldung())) as c:
            yield c, f"/api/m/{kennung}", cfg


def abfrage(cfg, sql_text, *werte):
    conn = psycopg2.connect(host=cfg.host, port=cfg.port, dbname=cfg.database, user=cfg.user, password=cfg.password)
    with conn.cursor() as cur:
        cur.execute(sql_text, werte)
        erg = cur.fetchall()
    conn.close()
    return erg


def stand(cfg):
    """Alles, was ein Probelauf verändern könnte."""
    return abfrage(cfg, """SELECT (SELECT string_agg(id || ':' || xmin::text || ':' || flaeche_gis_m2, ',' ORDER BY id)
                                   FROM pacht.pacht_flaeche),
                                  (SELECT count(*) FROM pacht.vorgang_aktion),
                                  (SELECT count(*) FROM pacht.pacht_flurstueck_ref),
                                  (SELECT count(*) FROM pacht.teilflaeche);""")[0]


def test_ausschnitt(umgebung):
    c, m, _ = umgebung
    r = c.get(f"{m}/karte/ausschnitt", params={"bbox": "404900,5754900,405700,5755400"}, headers=MARIA)
    assert r.status_code == 200, r.text
    d = r.json()
    assert {f["properties"]["nr"] for f in d["flurstuecke"]["features"]} >= {"101", "102", "104"}
    los = {f["id"]: f["properties"] for f in d["pachtflaechen"]["features"]}
    assert los[1]["vertragsnummer"] == "PV-2024-001" and los[1]["version"]
    assert d["pachtflaechen"]["features"][0]["geometry"]["type"] == "MultiPolygon"
    # nur, was im Ausschnitt liegt
    r = c.get(f"{m}/karte/ausschnitt", params={"bbox": "405010,5755010,405020,5755020"}, headers=MARIA)
    assert [f["id"] for f in r.json()["pachtflaechen"]["features"]] == [1]
    # zu groß, unlesbar
    r = c.get(f"{m}/karte/ausschnitt", params={"bbox": "400000,5750000,410000,5760000"}, headers=MARIA)
    assert r.status_code == 422 and "hineinzoomen" in r.json()["detail"]
    assert c.get(f"{m}/karte/ausschnitt", params={"bbox": "a,b"}, headers=MARIA).status_code == 400
    assert c.get(f"{m}/karte/ausschnitt", params={"bbox": "1,2,3,4"}).status_code == 401


def test_pruefen_umriss_mit_probelauf(umgebung):
    c, m, cfg = umgebung
    vorher = stand(cfg)
    # Los 1a auf die westliche Hälfte von Flst. 101 verkleinern
    r = c.post(f"{m}/geometrie/pruefen", json={"geometrie": rechteck(405000, 5755000, 405100, 5755150),
                                               "pacht_flaeche_id": 1}, headers=MARIA)
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["flaeche_m2"] == 15000 and p["gueltig"] and p["ausserhalb_m2"] == 0
    assert [(f["nr"], f["anteil_m2"], f["ganz"]) for f in p["flurstuecke"]] == [("101", 15000, False)]
    assert p["ueberlappungen"] == [] and p["hinweise"] == []
    pl = p["probelauf"]
    assert (pl["vorher"]["flaeche_gis_m2"], pl["vorher"]["pachtzins_berechnet_eur"], pl["vorher"]["ist_teilflaeche"]) \
        == (30000, 1200, False)
    assert (pl["nachher"]["flaeche_gis_m2"], pl["nachher"]["pachtzins_berechnet_eur"], pl["nachher"]["ist_teilflaeche"]) \
        == (15000, 600, True)
    assert pl["nachher"]["flurstuecksbezuege"] == 1
    assert pl["vorher"]["vertrag"]["flaeche_m2"] - pl["nachher"]["vertrag"]["flaeche_m2"] == 15000
    assert stand(cfg) == vorher  # Probelauf verworfen: keine Änderung, kein Vorgang


def test_pruefen_neue_flaeche_und_hinweise(umgebung):
    c, m, cfg = umgebung
    vorher = stand(cfg)
    # ganzes freies Flst. 104 als neue Pachtfläche an PV-2024-001
    r = c.post(f"{m}/geometrie/pruefen", json={"geometrie": rechteck(405000, 5755150, 405150, 5755300),
                                               "vertrag_id": 1}, headers=MARIA)
    p = r.json()
    assert [(f["nr"], f["ganz"]) for f in p["flurstuecke"]] == [("104", True)]
    assert p["probelauf"]["nachher"]["ist_teilflaeche"] is False
    assert p["probelauf"]["nachher"]["vertrag"]["flaeche_m2"] - p["probelauf"]["vorher"]["vertrag"]["flaeche_m2"] == 22500
    # über die Grenze von Los 1a und Los 1b, teils außerhalb aller Flurstücke
    r = c.post(f"{m}/geometrie/pruefen", json={"geometrie": rechteck(405150, 5754950, 405250, 5755050)},
               headers=MARIA)
    p = r.json()
    assert "probelauf" not in p
    assert sorted(u["los"][:6] for u in p["ueberlappungen"]) == ["Los 1a", "Los 1b"]
    assert p["ausserhalb_m2"] == 5000
    assert "5.000,00 m² liegen außerhalb von Flurstücken." in p["hinweise"]
    assert any("Doppelverpachtung" in h for h in p["hinweise"])
    # Schleife: ungültig, wird repariert
    schleife = {"type": "Polygon", "coordinates": [[[405010, 5755010], [405050, 5755050], [405050, 5755010],
                                                    [405010, 5755050], [405010, 5755010]]]}
    p = c.post(f"{m}/geometrie/pruefen", json={"geometrie": schleife}, headers=MARIA).json()
    assert p["gueltig"] is False and p["flaeche_m2"] == 800
    # Auskunft: räumliche Prüfung ja, Probelauf (Schreibversuch) nein
    p = c.post(f"{m}/geometrie/pruefen", json={"geometrie": rechteck(405000, 5755000, 405100, 5755150),
                                               "pacht_flaeche_id": 1}, headers=ANTON).json()
    assert p["flaeche_m2"] == 15000 and "probelauf" not in p
    # Fehler
    assert c.post(f"{m}/geometrie/pruefen", json={"geometrie": {"type": "Point", "coordinates": [1, 2]}},
                  headers=MARIA).status_code == 422
    assert c.post(f"{m}/geometrie/pruefen", json={"geometrie": {"type": "Polygon", "coordinates": "x"}},
                  headers=MARIA).status_code == 422
    assert c.post(f"{m}/geometrie/pruefen", json={"geometrie": rechteck(405000, 5755000, 405100, 5755150),
                                                  "pacht_flaeche_id": 999999}, headers=MARIA).status_code == 404
    assert stand(cfg) == vorher


def test_teilen(umgebung):
    c, m, cfg = umgebung
    vorher = stand(cfg)
    url = f"{m}/geometrie/teilen"
    # Abschneiden: Flst. 104 waagerecht in der Mitte
    r = c.post(url, json={"gml_ids": ["DEALKS0000000104"], "art": "linie",
                          "punkte": [[404990, 5755225], [405160, 5755225]]}, headers=ANTON)
    assert r.status_code == 200, r.text
    teile = r.json()["features"]
    assert [(t["properties"]["nr"], t["properties"]["flaeche_m2"], t["properties"]["anteil_prozent"]) for t in teile] \
        == [(1, 11250, 50), (2, 11250, 50)]
    # Linie endet innen → verständliche Meldung
    r = c.post(url, json={"gml_ids": ["DEALKS0000000104"], "art": "linie",
                          "punkte": [[404990, 5755225], [405075, 5755225]]}, headers=MARIA)
    assert r.status_code == 422 and "außerhalb der Ausgangsfläche enden" in r.json()["detail"]
    # Ausschnitt
    r = c.post(url, json={"gml_ids": ["DEALKS0000000104"], "art": "ausschnitt",
                          "punkte": [[405010, 5755160], [405060, 5755160], [405060, 5755210], [405010, 5755210]]},
               headers=MARIA)
    assert [t["properties"]["flaeche_m2"] for t in r.json()["features"]] == [2500]
    # Aufteilen über zwei Flurstücke (101 und 104) mit zwei Linien, T-Stück rastet ein
    r = c.post(url, json={"gml_ids": ["DEALKS0000000101", "DEALKS0000000104"], "art": "linien",
                          "linien": [[[404990, 5755150], [405210, 5755150]], [[405100, 5755150.3], [405100, 5755310]]]},
               headers=MARIA)
    assert sorted(t["properties"]["flaeche_m2"] for t in r.json()["features"]) == [7500, 15000, 30000]
    # unbekanntes Flurstück, unbekannte Art
    assert c.post(url, json={"gml_ids": ["X"], "art": "linie", "punkte": []}, headers=MARIA).status_code == 404
    assert c.post(url, json={"gml_ids": ["DEALKS0000000104"], "art": "x"}, headers=MARIA).status_code == 422
    assert stand(cfg) == vorher
