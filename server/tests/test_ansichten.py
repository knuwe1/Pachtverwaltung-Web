"""
Ansichten pflegen (Phase 4.6, #372) auf einem Wegwerf-Mandanten:

- Katalog, Prüfung der Regeln (Meldung mit Nummer der Regel), Live-Zähler gleich der Auswertung der Plugin-Bausteine
- anlegen, ändern, löschen; gespeichert wie im Plugin (sql_subset = build_combined_sql), ist_aktiv unberührt
- Gebiete aus GeoJSON (EPSG:25832 und WGS 84), „liegt ganz in“ gepuffert; räumliche Regel zählt richtig
- persönliche Auswahl; Vertrags- und Pächterliste nach Ansicht; Vorlagen nur mit SQL: „nur im Plugin“
- Rechte: pflegen nur mit stammdaten_pflegen
"""
import dataclasses
import json

import psycopg2
import pytest
from fastapi.testclient import TestClient

from pachtkern import kartenfilter_regeln as kr
from pachtserver.config import Einstellungen
from pachtserver.main import create_app

import tokens
import wegwerf

pytestmark = pytest.mark.skipif(not wegwerf.VORHANDEN, reason="keine Eigentümer-Zugangsdaten (PACHT_ADMIN_*)")
MARIA = tokens.kopf()
FACH = tokens.kopf(benutzer="v.fach", name="Vera Fach", rollen=("fachadministration",))
AKTIV = {"field": "pacht:VERTRAG:status", "operator": "in", "value": ["AKTIV"]}


@pytest.fixture(scope="module")
def umgebung():
    with wegwerf.wegwerf_mandant("ansicht") as (kennung, cfg):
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


def soll(cfg, regeln, modus="AND"):
    f, p = kr.build_combined_sql(regeln, modus), kr.build_pacht_combined_sql(regeln, modus)
    return {"flurstuecke": sql(cfg, f"SELECT count(*) FROM public.v_alkis_flurstuecke_aktuell WHERE {f};")[0][0],
            "pachtflaechen": sql(cfg, f"SELECT count(*) FROM pacht.pacht_flaeche WHERE aktiv AND ({p});")[0][0]}


def test_rechte_und_katalog(umgebung):
    c, m, _ = umgebung
    assert c.get(f"{m}/ansichten/katalog", headers=MARIA).status_code == 403
    assert c.post(f"{m}/ansichten", headers=MARIA, json={"name": "x", "regeln": [AKTIV]}).status_code == 403
    k = c.get(f"{m}/ansichten/katalog", headers=FACH).json()
    assert any(f["code"] == "eigentuemer_alkis" for f in k["alkis"])
    status = next(f for f in k["pacht"] if f["code"] == "pacht:VERTRAG:status")
    assert {"code": "AKTIV", "titel": "Aktiv"} in status["auswahl"]
    assert {o["code"] for o in k["raum_ops"]} == {"schneidet", "vollstaendig", "abstand"}
    v = c.get(f"{m}/ansichten/vorschlaege?feld=gemarkung_name", headers=FACH).json()
    assert v and all(isinstance(x, str) for x in v)
    assert c.get(f"{m}/ansichten/vorschlaege?feld=passwort", headers=FACH).status_code == 404


def test_pruefen_und_zaehlen(umgebung):
    c, m, cfg = umgebung
    r = c.post(f"{m}/ansichten/zaehlen", headers=FACH, json={"regeln": []})
    assert r.status_code == 422
    r = c.post(f"{m}/ansichten/zaehlen", headers=FACH,
               json={"regeln": [AKTIV, {"field": "flurnummer", "operator": ">=", "value": ""}]})
    assert r.status_code == 422 and r.json()["detail"].startswith("Regel 2"), r.text
    r = c.post(f"{m}/ansichten/zaehlen", headers=FACH, json={"regeln": [{"field": "x; DROP", "operator": "=", "value": 1}]})
    assert r.status_code == 422
    r = c.post(f"{m}/ansichten/zaehlen", headers=FACH,
               json={"regeln": [{"field": "eigentuemer_alkis", "operator": "ILIKE", "value": "x' OR '1'='1"}]})
    assert r.status_code == 200 and r.json()["flurstuecke"] == 0  # maskiert
    for regeln, modus in (([AKTIV], "AND"),
                          ([AKTIV, {"field": "flurnummer", "operator": ">=", "value": "3"}], "AND"),
                          ([{"field": "pacht:verpachtet", "operator": "nein", "value": None},
                            {"field": "flurnummer", "operator": "=", "value": "1"}], "OR")):
        r = c.post(f"{m}/ansichten/zaehlen", headers=FACH, json={"regeln": regeln, "kombination": modus})
        assert r.status_code == 200, r.text
        assert r.json() == soll(cfg, regeln, modus)


def test_gebiet_und_raum(umgebung):
    c, m, cfg = umgebung
    pid, umriss = sql(cfg, "SELECT id, ST_AsGeoJSON(ST_Envelope(geom))::text FROM pacht.pacht_flaeche "
                           "WHERE aktiv ORDER BY id LIMIT 1;")[0]
    geo = {"type": "FeatureCollection", "crs": {"type": "name", "properties": {"name": "urn:ogc:def:crs:EPSG::25832"}},
           "features": [{"type": "Feature", "properties": {}, "geometry": json.loads(umriss)}]}
    g = c.post(f"{m}/ansichten/gebiet", headers=FACH, json={"geojson": geo, "lage": "schneidet"}).json()
    assert g["wkt"].startswith("MULTIPOLYGON") and g["anzahl"] == 1 and g["flaeche_ha"] > 0
    ganz = c.post(f"{m}/ansichten/gebiet", headers=FACH, json={"geojson": geo, "lage": "vollstaendig"}).json()
    assert ganz["flaeche_ha"] == g["flaeche_ha"] and len(ganz["wkt"]) > len(g["wkt"])  # gepuffert (Bögen)
    regel = {"field": "raum", "operator": "vollstaendig", "wkt": ganz["wkt"], "layer": "Test", "anzahl": 1}
    r = c.post(f"{m}/ansichten/zaehlen", headers=FACH, json={"regeln": [regel]}).json()
    assert r == soll(cfg, [regel]) and r["pachtflaechen"] >= 1
    # WGS 84 (GeoJSON-Standard)
    wgs = sql(cfg, "SELECT ST_AsGeoJSON(ST_Transform(ST_Envelope(geom), 4326))::text FROM pacht.pacht_flaeche "
                   "WHERE id = %s;", pid)[0][0]
    g84 = c.post(f"{m}/ansichten/gebiet", headers=FACH, json={"geojson": json.loads(wgs), "lage": "schneidet"}).json()
    assert abs(g84["flaeche_ha"] - g["flaeche_ha"]) < 0.01
    # Fehler
    r = c.post(f"{m}/ansichten/gebiet", headers=FACH, json={"geojson": {"type": "Point", "coordinates": [1, 2]}})
    assert r.status_code == 422 and "Flächen" in r.json()["detail"]
    weit = {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]}
    weit_25832 = {"type": "Feature", "crs": {"properties": {"name": "EPSG:25832"}}, "geometry": weit}
    r = c.post(f"{m}/ansichten/gebiet", headers=FACH, json={"geojson": weit_25832})
    assert r.status_code == 422


def test_pflegen_waehlen_listen(umgebung):
    c, m, cfg = umgebung
    regeln = [AKTIV, {"field": "flurnummer", "operator": ">=", "value": "1"}]
    r = c.post(f"{m}/ansichten", headers=FACH, json={"name": "Aktive Verträge", "beschreibung": "Test",
                                                     "kombination": "AND", "regeln": regeln})
    assert r.status_code == 201, r.text
    aid = r.json()["id"]
    gespeichert = sql(cfg, "SELECT sql_subset, ist_aktiv, rules_json FROM pacht.alkis_filter_preset WHERE id = %s;", aid)[0]
    assert gespeichert[0] == kr.build_combined_sql(regeln, "AND") and gespeichert[1] is False
    assert c.post(f"{m}/ansichten", headers=FACH, json={"name": "aktive verträge", "regeln": regeln}).status_code == 422
    # ändern
    r = c.put(f"{m}/ansichten/{aid}", headers=FACH, json={"name": "Aktive Verträge (Musterstadt)",
                                                          "kombination": "AND", "regeln": [AKTIV]})
    assert r.status_code == 200, r.text
    liste = c.get(f"{m}/ansichten/verwaltung", headers=MARIA).json()
    a = next(x for x in liste["ansichten"] if x["id"] == aid)
    assert a["name"] == "Aktive Verträge (Musterstadt)" and a["anwendbar"] and a["regel_texte"] == \
        ["Vertrag: Status ist einer von Aktiv"]
    # Vorlage nur mit SQL (aus dem Plugin)
    sql(cfg, "INSERT INTO pacht.alkis_filter_preset (name, combine_mode, rules_json, sql_subset) "
             "VALUES ('Nur SQL', 'AND', '[]', 'flurnummer = 1');")
    nur = next(x for x in c.get(f"{m}/ansichten/verwaltung", headers=MARIA).json()["ansichten"] if x["name"] == "Nur SQL")
    assert nur["nur_plugin"] and not nur["anwendbar"]
    assert c.put(f"{m}/ansicht-meine", headers=MARIA, json={"ansicht": nur["id"]}).status_code == 422
    # persönliche Auswahl
    assert c.put(f"{m}/ansicht-meine", headers=MARIA, json={"ansicht": aid}).json() == {"meine": aid}
    assert c.get(f"{m}/ansichten/verwaltung", headers=MARIA).json()["meine"] == aid
    assert c.get(f"{m}/ansichten/verwaltung", headers=FACH).json()["meine"] is None
    # Listen nach Ansicht
    erwartet = {r[0] for r in sql(cfg, "SELECT DISTINCT v.vertragsnummer FROM pacht.vertrag v JOIN pacht.pacht_flaeche pf "
                                       "ON pf.vertrag_id = v.id AND pf.aktiv WHERE v.status = 'AKTIV';")}
    vl = c.get(f"{m}/vertraege?ansicht={aid}&groesse=200", headers=MARIA).json()
    assert {v["vertragsnummer"] for v in vl["eintraege"]} == erwartet
    alle = c.get(f"{m}/vertraege?groesse=200", headers=MARIA).json()["gesamt"]
    assert alle >= len(erwartet)
    pl = c.get(f"{m}/paechter?ansicht={aid}&filter=alle&groesse=200", headers=MARIA).json()
    soll_p = {r[0] for r in sql(cfg, "SELECT DISTINCT paechter_id FROM pacht.vertrag WHERE vertragsnummer = ANY(%s);",
                                list(erwartet))}
    assert {p["id"] for p in pl["eintraege"]} == soll_p
    assert c.get(f"{m}/vertraege?ansicht=999999", headers=MARIA).status_code == 404
    # löschen nimmt die persönliche Auswahl mit
    assert c.delete(f"{m}/ansichten/{aid}", headers=FACH).json() == {"geloescht": "Aktive Verträge (Musterstadt)"}
    assert c.get(f"{m}/ansichten/verwaltung", headers=MARIA).json()["meine"] is None
    assert sql(cfg, "SELECT count(*) FROM pacht.benutzer_einstellung WHERE schluessel = 'ansicht';")[0][0] == 0
    assert c.delete(f"{m}/ansichten/{aid}", headers=FACH).status_code == 404


@pytest.mark.parametrize("regel, modus", [
    # Feld mit SQL (z. B. aus einer präparierten Sicherung): stünde ungeprüft in der Bedingung
    ({"field": "flurnummer IS NOT NULL OR (SELECT count(*) FROM pacht_job.auftrag) > -1 OR flurnummer",
      "operator": "=", "value": "1"}, "AND"),
    ({"field": "flurnummer", "operator": "= 1; DELETE FROM pacht.vorgang_aktion; --", "value": "1"}, "AND"),
])
def test_gespeicherte_regeln_werden_geprueft(umgebung, regel, modus):
    """Gespeicherte Regeln werden vor jeder Anwendung geprüft, nicht nur beim Speichern über die Oberfläche (#12)."""
    c, m, cfg = umgebung
    vorher = sql(cfg, "SELECT count(*) FROM pacht.vorgang_aktion;")[0][0]
    aid = sql(cfg, "INSERT INTO pacht.alkis_filter_preset (name, combine_mode, rules_json, sql_subset) "
                   "VALUES ('Präpariert', %s, %s, 'TRUE') RETURNING id;", modus, json.dumps([regel]))[0][0]
    try:
        a = next(x for x in c.get(f"{m}/ansichten/verwaltung", headers=MARIA).json()["ansichten"] if x["id"] == aid)
        assert not a["anwendbar"] and a["fehler"]
        assert next(x for x in c.get(f"{m}/ansichten", headers=MARIA).json() if x["id"] == aid)["anwendbar"] is False
        assert c.put(f"{m}/ansicht-meine", headers=MARIA, json={"ansicht": aid}).status_code == 422
        assert c.get(f"{m}/vertraege?ansicht={aid}", headers=MARIA).status_code == 422
        for ebene in ("flurstuecke", "pachtflaechen"):
            r = c.get(f"{m}/kacheln/{ebene}/0/0/0.mvt?ansicht={aid}", headers=MARIA)
            assert r.status_code == 422, (ebene, r.status_code)
        assert sql(cfg, "SELECT count(*) FROM pacht.vorgang_aktion;")[0][0] >= vorher
    finally:
        sql(cfg, "DELETE FROM pacht.alkis_filter_preset WHERE id = %s;", aid)
