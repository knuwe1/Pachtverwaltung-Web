"""
ALKIS-Fortführungen als Arbeitsliste (Phase 4.4, #370) auf zwei Wegwerf-Mandanten mit der erfundenen NAS-Fortführung
(server/tests/daten/alkis_musterstadt_fortfuehrung.xml: Flst. 102 geteilt, Flst. 104 mit Kreisbogen):

- Liste und Detail: offene Fälle je Pachtfläche mit Nachfolgern, Geometrien für die Karte
- Gleichheit mit dem Plugin: dieselben Fälle einmal mit `PachtRepository.resolve_alkis_fortfuehrung` (Plugin), einmal
  über die API übernommen → gleiche Flurstücksbezüge und gleiches Revisionslog
- Zurückstellen mit Vermerk und Wiedervorlage, wieder öffnen; Rechte (Auskunft nur lesen)
"""
import dataclasses
from pathlib import Path

import psycopg2
import pytest
from fastapi.testclient import TestClient

from pachtkern import nas_importer
from pachtkern.db import DatabaseManager
from pachtkern.repository import PachtRepository
from pachtserver.config import Einstellungen
from pachtserver.main import create_app

import tokens
import wegwerf

pytestmark = pytest.mark.skipif(not wegwerf.VORHANDEN, reason="keine Eigentümer-Zugangsdaten (PACHT_ADMIN_*)")
NAS = Path(__file__).parent / "daten" / "alkis_musterstadt_fortfuehrung.xml"
MARIA = tokens.kopf()
AUSKUNFT = tokens.kopf(benutzer="a.auskunft", name="Anna Auskunft", rollen=("auskunft",))


def sql(cfg, text, *werte):
    conn = psycopg2.connect(host=cfg.host, port=cfg.port, dbname=cfg.database, user=cfg.user, password=cfg.password)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute(text, werte)
        erg = cur.fetchall() if cur.description else None
    conn.close()
    return erg


def fortfuehrung_einspielen(cfg):
    """Die NAS-Fortführung wie der ALKIS-Import einspielen (als Eigentümer, ohne Worker)."""
    daten = nas_importer.nas_lesen(NAS)
    conn = psycopg2.connect(host=cfg.host, port=cfg.port, dbname=cfg.database, user=cfg.user, password=cfg.password)
    with conn, conn.cursor() as cur:
        nas_importer.alkis_schreiben(cur, daten)
    conn.close()


def bezuege(cfg):
    return sql(cfg, """SELECT pacht_flaeche_id, trim(alkis_gml_id), status_zuordnung, zaehler, nenner,
                              round(flaeche_schnitt_gis_m2::numeric, 1)::text
                       FROM pacht.pacht_flurstueck_ref ORDER BY 1, 2, 3, 4, 5;""")


def revisionslog(cfg):
    return sql(cfg, """SELECT vertrag_id, pacht_flaeche_id, ereignis_typ, alt_flurstuecke_text, neu_flurstuecke_text,
                              round(differenz_flaeche_m2::numeric, 1)::text, bemerkung
                       FROM pacht.fortfuehrung_historie ORDER BY pacht_flaeche_id, id;""")


@pytest.fixture(scope="module")
def zwei():
    with wegwerf.wegwerf_mandant("ff-web") as (kennung, cfg), wegwerf.wegwerf_mandant("ff-plugin") as (_, cfg_plugin):
        fortfuehrung_einspielen(cfg)
        fortfuehrung_einspielen(cfg_plugin)
        e = dataclasses.replace(Einstellungen.aus_umgebung(), umgebung="test")
        with TestClient(create_app(e, anmeldung=tokens.anmeldung())) as c:
            yield c, kennung, cfg, cfg_plugin


def test_liste_und_detail(zwei):
    c, kennung, _, _ = zwei
    m = f"/api/m/{kennung}"
    r = c.get(f"{m}/fortfuehrungen", headers=AUSKUNFT)
    assert r.status_code == 200, r.text
    liste = r.json()
    assert liste["offen"] >= 2 and liste["zurueckgestellt"] == 0
    nummern = {x["alt"] for f in liste["faelle"] for x in f["flurstuecke"]}
    assert nummern == {"102", "103/1"}, nummern  # 104 trägt kein Los; 103/1 ist im Demobestand schon offen
    f102 = next(f for f in liste["faelle"] if any(x["alt"] == "102" for x in f["flurstuecke"]))
    assert not f102["ohne_nachfolger"] and f102["status"] == "offen"
    d = c.get(f"{m}/fortfuehrungen/{f102['pacht_flaeche_id']}", headers=AUSKUNFT).json()
    assert d["los_geometrie"]["type"] in ("Polygon", "MultiPolygon")
    assert [a["nr"] for a in d["alt_geometrien"]] == ["102"]
    assert [n["nr"] for n in d["neu_flurstuecke"]] == ["102/1"], d["neu_flurstuecke"]  # das Los liegt nur auf 102/1
    assert len(d["ausdehnung"]) == 4
    assert c.get(f"{m}/fortfuehrungen/999999", headers=AUSKUNFT).status_code == 404
    assert c.get(f"{m}/fortfuehrungen?status=x", headers=AUSKUNFT).status_code == 400
    nr = f102["vertragsnummer"]
    assert {f["vertragsnummer"] for f in c.get(f"{m}/fortfuehrungen?vertrag={nr}", headers=AUSKUNFT).json()["faelle"]} == {nr}
    # in der Vertragsliste als Filter
    r = c.get(f"{m}/vertraege?filter=fortfuehrung", headers=AUSKUNFT)
    assert r.status_code == 200 and nr in {v["vertragsnummer"] for v in r.json()["eintraege"]}, r.text[:300]


def test_rechte(zwei):
    c, kennung, _, _ = zwei
    m = f"/api/m/{kennung}"
    for pfad, rumpf in (("uebernehmen", {"ids": [1]}), ("zurueckstellen", {"ids": [1], "vermerk": "x"}),
                        ("oeffnen", {"ids": [1]})):
        assert c.post(f"{m}/fortfuehrungen/{pfad}", headers=AUSKUNFT, json=rumpf).status_code == 403


def test_zurueckstellen_und_oeffnen(zwei):
    c, kennung, cfg, _ = zwei
    m = f"/api/m/{kennung}"
    pid = c.get(f"{m}/fortfuehrungen", headers=MARIA).json()["faelle"][0]["pacht_flaeche_id"]
    r = c.post(f"{m}/fortfuehrungen/zurueckstellen", headers=MARIA, json={"ids": [pid], "vermerk": " "})
    assert r.status_code == 422 and "Vermerk" in r.json()["detail"]
    r = c.post(f"{m}/fortfuehrungen/zurueckstellen", headers=MARIA,
               json={"ids": [pid], "vermerk": "Rückfrage beim Vermessungsamt", "wiedervorlage": "2000-01-01"})
    assert r.status_code == 200, r.text
    liste = c.get(f"{m}/fortfuehrungen", headers=MARIA).json()
    assert pid not in {f["pacht_flaeche_id"] for f in liste["faelle"]} and liste["zurueckgestellt"] == 1
    assert liste["wiedervorlage_faellig"] == 1
    z = c.get(f"{m}/fortfuehrungen?status=zurueckgestellt", headers=MARIA).json()["faelle"]
    assert [(f["pacht_flaeche_id"], f["vermerk"], f["faellig"]) for f in z] == [(pid, "Rückfrage beim Vermessungsamt", True)]
    assert z[0]["zurueckgestellt_von"].startswith("Maria")
    assert c.post(f"{m}/fortfuehrungen/oeffnen", headers=MARIA, json={"ids": [pid]}).json() == {"geoeffnet": 1}
    assert c.get(f"{m}/fortfuehrungen", headers=MARIA).json()["zurueckgestellt"] == 0
    assert c.post(f"{m}/fortfuehrungen/zurueckstellen", headers=MARIA,
                  json={"ids": [999999], "vermerk": "x"}).status_code == 422
    # zurückgestellt und dann übernommen: der Vermerk verschwindet mit
    c.post(f"{m}/fortfuehrungen/zurueckstellen", headers=MARIA, json={"ids": [pid], "vermerk": "später"})
    assert sql(cfg, "SELECT count(*) FROM pacht.fortfuehrung_zurueckgestellt;")[0][0] == 1


def test_uebernehmen_wie_im_plugin(zwei):
    c, kennung, cfg, cfg_plugin = zwei
    m = f"/api/m/{kennung}"
    ids = sorted(f["pacht_flaeche_id"] for f in c.get(f"{m}/fortfuehrungen?status=alle", headers=MARIA).json()["faelle"])
    assert ids == sorted(r[0] for r in sql(cfg_plugin, "SELECT DISTINCT pacht_flaeche_id FROM pacht.v_alkis_fortfuehrung_konflikte;"))
    assert bezuege(cfg) == bezuege(cfg_plugin)

    db = DatabaseManager(cfg_plugin)
    with db.sitzung(quelle="QGIS (Referenz)", grund="Katasterfortführung übernommen"):
        for pid in ids:
            PachtRepository(db).resolve_alkis_fortfuehrung(pid, "Referenz", "Katasterfortführung übernommen")

    r = c.post(f"{m}/fortfuehrungen/uebernehmen", headers=MARIA, json={"ids": ids + [999999]})
    assert r.status_code == 200, r.text
    erg = r.json()
    assert erg["ok"] == len(ids)
    assert [e for e in erg["ergebnisse"] if not e["ok"]] == [
        {"pacht_flaeche_id": 999999, "ok": False, "text": "keine offene Fortführung (mehr)"}]

    assert bezuege(cfg) == bezuege(cfg_plugin)
    assert revisionslog(cfg) == revisionslog(cfg_plugin)
    assert sql(cfg, "SELECT count(*) FROM pacht.v_alkis_fortfuehrung_konflikte;")[0][0] == 0
    assert sql(cfg, "SELECT count(*) FROM pacht.fortfuehrung_zurueckgestellt;")[0][0] == 0
    assert sql(cfg, "SELECT DISTINCT bearbeiter FROM pacht.fortfuehrung_historie WHERE ereignis_typ = 'KATASTER_FORTFUEHRUNG';") \
        == [("Maria Muster (m.muster)",)]
    assert sql(cfg, "SELECT count(*) FROM pacht.fn_vorgang_pruefen();")[0][0] == 0

    h = c.get(f"{m}/fortfuehrungen/historie", headers=AUSKUNFT).json()
    assert len(h) == len(ids) and all(e["ereignis_typ"] == "KATASTER_FORTFUEHRUNG" for e in h)
    nr = h[0]["vertragsnummer"]
    assert {e["vertragsnummer"] for e in c.get(f"{m}/fortfuehrungen/historie?vertrag={nr}", headers=AUSKUNFT).json()} == {nr}
    assert c.get(f"{m}/fortfuehrungen", headers=MARIA).json()["offen"] == 0
    # leere Auswahl
    assert c.post(f"{m}/fortfuehrungen/uebernehmen", headers=MARIA, json={"ids": []}).status_code == 422
