"""
Pachtfläche anlegen (#334) auf einem Wegwerf-Mandanten: Vorgaben, wählbare Flurstücke mit Nutzungsvorschlag,
Vorschau (Probelauf, hinterlässt nichts), Anlegen mit Vorgang und Begründung – und **dasselbe Ergebnis wie im Plugin**
(Fläche, Teilfläche, Flurstücksbezüge, Pachtzins), auch mit Pachtzinsberechnung aus den Pachtlosen.

Demobestand Musterstadt: Flst. 104 (22.500 m²) ist frei, Flst. 101 ganz an PV-2024-001 Los 1a verpachtet.
"""
import dataclasses
from urllib.parse import quote

import psycopg2
import pytest
from fastapi.testclient import TestClient

from pachtkern.db import DatabaseManager
from pachtkern.repository import PachtRepository
from pachtserver.config import Einstellungen
from pachtserver.main import create_app

import tokens
import wegwerf

pytestmark = pytest.mark.skipif(not wegwerf.VORHANDEN, reason="keine Eigentümer-Zugangsdaten (PACHT_ADMIN_*)")
MARIA = tokens.kopf()
ANTON = tokens.kopf(benutzer="a.auskunft", name="Anton Auskunft", rollen=("auskunft",))
F104, F101 = "DEALKS0000000104", "DEALKS0000000101"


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
        cur.execute("SELECT set_config('pacht.aenderungsgrund', 'Test', false);")
        cur.execute(text, werte)
        erg = cur.fetchall() if cur.description else None
    conn.close()
    return erg


def merkmale(cfg, pid):
    return sql(cfg, """SELECT flaeche_gis_m2, ist_teilflaeche, pachtzins_berechnet_eur, nutzungsart_code,
                              preis_pro_einheit_eur, ROUND(ST_Area(geom)::numeric, 2),
                              (SELECT array_agg(TRIM(alkis_gml_id) ORDER BY alkis_gml_id) FROM pacht.pacht_flurstueck_ref r
                               WHERE r.pacht_flaeche_id = pf.id AND r.status_zuordnung = 'AKTIV')
                       FROM pacht.pacht_flaeche pf WHERE id = %s;""", pid)[0]


def test_vorgaben_und_flurstuecke(umgebung):
    c, m, _ = umgebung
    r = c.get(f"{m}/vertraege/PV-2024-001/pachtflaechen/vorgaben", headers=MARIA)
    assert r.status_code == 200, r.text
    v = r.json()
    assert v["vertrag"]["vertragsnummer"] == "PV-2024-001" and v["los_bezeichnung"] == "Los - "
    assert v["pachtzins_berechnet"] is False
    assert {"code": "ACKER", "bezeichnung": next(n["bezeichnung"] for n in v["nutzungsarten"] if n["code"] == "ACKER"),
            "standard_preis_ha": 380.0} in v["nutzungsarten"]
    assert c.get(f"{m}/vertraege/PV-2024-001/pachtflaechen/vorgaben", headers=ANTON).status_code == 403
    assert c.get(f"{m}/vertraege/GIBTS-NICHT/pachtflaechen/vorgaben", headers=MARIA).status_code == 404
    r = c.get(f"{m}/flurstuecke-waehlbar", params={"suche": "10", "gml_ids": F104}, headers=MARIA).json()
    liste = {f["nr"]: f for f in r["flurstuecke"]}
    assert r["flurstuecke"][0]["gml_id"] == F104  # gewählte zuerst
    assert liste["101"]["verpachtet_m2"] == 30000 and liste["104"]["verpachtet_m2"] == 0
    assert "nutzungsart_vorschlag" in r


def test_vorschau_hinterlaesst_nichts(umgebung):
    c, m, cfg = umgebung
    vorher = sql(cfg, "SELECT (SELECT count(*) FROM pacht.pacht_flaeche), (SELECT count(*) FROM pacht.vorgang_aktion);")
    r = c.post(f"{m}/vertraege/PV-2024-001/pachtflaechen/vorschau", headers=MARIA,
               json={"daten": {"los_bezeichnung": "Los 1c - Nordwiese", "nutzungsart_code": "GRUENLAND",
                               "flurstueck_gml_ids": [F104]}})
    assert r.status_code == 200, r.text
    v = r.json()
    n = v["probelauf"]["nachher"]
    assert (n["flaeche_gis_m2"], n["ist_teilflaeche"], n["flurstuecksbezuege"]) == (22500, False, 1)
    assert n["pachtzins_berechnet_eur"] == round(2.25 * 210, 2)  # Standardpreis Grünland
    assert n["vertrag"]["flaeche_m2"] - v["probelauf"]["vorher"]["vertrag"]["flaeche_m2"] == 22500
    assert v["geometrie"]["type"] == "MultiPolygon"
    assert [(f["nr"], f["ganz"]) for f in v["pruefung"]["flurstuecke"]] == [("104", True)]
    assert v["pruefung"]["ueberlappungen"] == []
    # schon verpachtetes Flst. 101: Hinweis auf Doppelverpachtung
    v = c.post(f"{m}/vertraege/PV-2025-002/pachtflaechen/vorschau", headers=MARIA,
               json={"daten": {"los_bezeichnung": "Los doppelt", "flurstueck_gml_ids": [F101]}}).json()
    assert any("Doppelverpachtung" in h for h in v["pruefung"]["hinweise"])
    assert v["pruefung"]["ueberlappungen"][0]["los"].startswith("Los 1a")
    assert sql(cfg, "SELECT (SELECT count(*) FROM pacht.pacht_flaeche), (SELECT count(*) FROM pacht.vorgang_aktion);") \
        == vorher


def test_pruefungen(umgebung):
    c, m, _ = umgebung
    url = f"{m}/vertraege/PV-2024-001/pachtflaechen"
    for daten, text in (({"los_bezeichnung": "Los x", "flurstueck_gml_ids": []}, "mindestens ein Flurstück"),
                        ({"los_bezeichnung": "Los - ", "flurstueck_gml_ids": [F104]}, "Los-Bezeichnung"),
                        ({"los_bezeichnung": "Los x", "flurstueck_gml_ids": [F104], "nutzungsart_code": "XX"},
                         "Nutzungsart"),
                        ({"los_bezeichnung": "Los x", "flurstueck_gml_ids": ["DEALKS9"]}, "nicht (mehr) im ALKIS")):
        r = c.post(url, headers=MARIA, json={"daten": daten})
        assert r.status_code == 422 and text in r.json()["detail"], (daten, r.text)
    assert c.post(url, headers=ANTON, json={"daten": {"los_bezeichnung": "Los x", "flurstueck_gml_ids": [F104]}}) \
        .status_code == 403


def test_anlegen_wie_im_plugin(umgebung):
    c, m, cfg = umgebung
    daten = {"los_bezeichnung": "Los 1c - Nordwiese", "nutzungsart_code": "GRUENLAND", "flurstueck_gml_ids": [F104]}
    vorschau = c.post(f"{m}/vertraege/PV-2024-001/pachtflaechen/vorschau", headers=MARIA, json={"daten": daten}).json()
    # Begründung vorgeschrieben → 422, danach mit Begründung
    sql(cfg, "UPDATE pacht.vorgang_aktionsart SET begruendung = 'PFLICHT' WHERE code = 'PACHTFLAECHE_ANGELEGT';")
    r = c.post(f"{m}/vertraege/PV-2024-001/pachtflaechen", headers=MARIA, json={"daten": daten})
    assert r.status_code == 422 and r.json()["begruendung_noetig"]
    r = c.post(f"{m}/vertraege/PV-2024-001/pachtflaechen", json={"daten": daten},
               headers={**MARIA, "X-Pacht-Begruendung": quote("Pachtantrag vom 1.11.")})
    assert r.status_code == 201, r.text
    web = r.json()["id"]
    sql(cfg, "UPDATE pacht.vorgang_aktionsart SET begruendung = 'OPTIONAL' WHERE code = 'PACHTFLAECHE_ANGELEGT';")
    web_merkmale = merkmale(cfg, web)
    assert web_merkmale[0] == vorschau["probelauf"]["nachher"]["flaeche_gis_m2"]
    assert float(web_merkmale[2]) == vorschau["probelauf"]["nachher"]["pachtzins_berechnet_eur"]
    aktion = sql(cfg, """SELECT a.quelle, a.grund FROM pacht.vorgang_aktion a JOIN pacht.vorgang v ON v.id = a.vorgang_id
                         WHERE v.objekt_art = 'VERTRAG' AND v.objekt_schluessel = '1' AND a.aktion = 'PACHTFLAECHE_ANGELEGT'
                         ORDER BY a.id DESC LIMIT 1;""")[0]
    assert aktion[0].startswith("Web") and aktion[1] == "Pachtantrag vom 1.11."
    # Gegenprobe: dasselbe über den Fachdienst des Plugins
    sql(cfg, "DELETE FROM pacht.pacht_flaeche WHERE id = %s;", web)
    plugin = PachtRepository(DatabaseManager(cfg)).create_pacht_flaechen_from_alkis([{
        "vertrag_id": 1, "los_bezeichnung": "Los 1c - Nordwiese", "nutzungsart_code": "GRUENLAND",
        "preis_pro_einheit_eur": 210.0, "flurstueck_gml_ids": [F104]}])[0]
    assert merkmale(cfg, plugin) == web_merkmale
    sql(cfg, "DELETE FROM pacht.pacht_flaeche WHERE id = %s;", plugin)

    # mit Pachtzinsberechnung aus den Pachtlosen gilt der eingegebene Hektarpreis
    sql(cfg, """INSERT INTO pacht.einstellung (schluessel, wert) VALUES ('pachtzins.berechnung', 'PACHTLOSE')
                ON CONFLICT (schluessel) DO UPDATE SET wert = EXCLUDED.wert;""")
    try:
        assert c.get(f"{m}/vertraege/PV-2024-001/pachtflaechen/vorgaben", headers=MARIA).json()["pachtzins_berechnet"]
        r = c.post(f"{m}/vertraege/PV-2024-001/pachtflaechen", headers=MARIA,
                   json={"daten": {**daten, "preis_pro_einheit_eur": 300}})
        assert r.status_code == 201 and r.json()["pachtzins_berechnet_eur"] == 675.0  # 2,25 ha × 300 €
        sql(cfg, "DELETE FROM pacht.pacht_flaeche WHERE id = %s;", r.json()["id"])
        r = c.post(f"{m}/vertraege/PV-2024-001/pachtflaechen", headers=MARIA,
                   json={"daten": {**daten, "preis_pro_einheit_eur": -1}})
        assert r.status_code == 422 and "Hektarpreis" in r.json()["detail"]
    finally:
        sql(cfg, "DELETE FROM pacht.einstellung WHERE schluessel = 'pachtzins.berechnung';")
    assert sql(cfg, "SELECT count(*) FROM pacht.fn_vorgang_pruefen();")[0][0] == 0
