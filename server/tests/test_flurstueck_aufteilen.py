"""
Flurstück aufteilen und Gliederung bearbeiten (#337) auf einem Wegwerf-Mandanten – über den Fachdienst des Plugins
(`core/gliederung.py`).

Demobestand Musterstadt: Flst. 102 (405200–405400 × 5755000–5755200, 40.000 m²) trägt Los 1b (id 2, PV-2024-001,
Süd bis y = 5755120, 24.000 m²) und Los 2a (id 3, PV-2025-002, Nord, 16.000 m²) – gegliedert in zwei Teilflächen.
Flst. 104 (405000–405150 × 5755150–5755300) ist frei, Flst. 101 (Los 1a) grenzt südlich an.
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
F102, F104, F101 = "DEALKS0000000102", "DEALKS0000000104", "DEALKS0000000101"


def mit_grund(kopf, grund="Flurstück geteilt"):
    return {**kopf, "X-Pacht-Begruendung": quote(grund)}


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


def test_uebersicht(umgebung):
    c, m, _ = umgebung
    r = c.get(f"{m}/gliederung", params={"gml_ids": F102}, headers=ANTON)
    assert r.status_code == 200, r.text
    d = r.json()
    assert [lo["id"] for lo in d["lose"]] == [2, 3] and d["gegliedert"] and not d["gebiet"]
    assert len(d["teilflaechen"]) == 2 and all(t["geometrie"]["type"] == "MultiPolygon" for t in d["teilflaechen"])
    assert d["flurstueck"]["ausdehnung"] == [405200, 5755000, 405400, 5755200] and "wkt" not in d["flurstueck"]
    assert d["leere_lose"] == "beenden" and d["betrag_bezeichnung"] == "Jahrespacht"
    # Gebiet aus zwei Flurstücken; nicht aneinandergrenzende werden abgewiesen
    g = c.get(f"{m}/gliederung", params={"gml_ids": f"{F101},{F104}"}, headers=MARIA).json()
    assert g["gebiet"] and g["flurstueck"]["flaeche_m2"] == 52500 and [lo["id"] for lo in g["lose"]] == [1]
    r = c.get(f"{m}/gliederung", params={"gml_ids": f"{F102},{F104}"}, headers=MARIA)
    assert r.status_code == 422 and r.json()["detail"] == ("Die gewählten Flurstücke grenzen nicht alle aneinander: "
                                                           "104 grenzt nicht an 102. Bitte ein zusammenhängendes Gebiet wählen.")
    # Teile bilden nur mit Recht „bearbeiten“
    assert c.post(f"{m}/gliederung/teile", headers=ANTON, json={"gml_ids": [F102]}).status_code == 403


def test_zusammenhang(umgebung):
    """#390: grenzen die gewählten Flurstücke aneinander? (Regel des Plugins, mit Nummern in der Meldung)"""
    c, m, _ = umgebung
    F1032, F1033 = "DEALKS0000001032", "DEALKS0000001033"

    def z(*ids, kopf=ANTON):
        r = c.get(f"{m}/gliederung/zusammenhang", params={"gml_ids": ",".join(ids)}, headers=kopf)
        assert r.status_code == 200, r.text
        return r.json()

    d = z(F104, F101, F102)  # 104 grenzt an 101, 101 an 102
    assert d["zusammenhaengend"] and d["text"] == "" and d["nicht_gefunden"] == []
    assert [(f["gml_id"], f["nr"], f["flurnummer"]) for f in d["flurstuecke"]] == [
        (F104, "104", 3), (F101, "101", 3), (F102, "102", 3)]
    assert len({f["gruppe"] for f in d["flurstuecke"]}) == 1
    assert z(F102, F1032, F1033)["zusammenhaengend"]
    d = z(F102, F104, F1033)  # drei einzelne Inseln
    assert not d["zusammenhaengend"] and len({f["gruppe"] for f in d["flurstuecke"]}) == 3
    assert d["text"] == ("Die gewählten Flurstücke grenzen nicht alle aneinander: 104 und 103/3 grenzen nicht an 102. "
                         "Bitte ein zusammenhängendes Gebiet wählen.")
    d = z(F101, F102, F1033)  # größte zusammenhängende Gruppe zuerst genannt
    assert d["text"].startswith("Die gewählten Flurstücke grenzen nicht alle aneinander: 103/3 grenzt nicht an 101 und 102.")
    d = z(F101, "DEALKS9999999999")
    assert not d["zusammenhaengend"] and d["nicht_gefunden"] == ["DEALKS9999999999"] and "nicht (mehr)" in d["text"]
    assert z(F102)["zusammenhaengend"]
    r = c.get(f"{m}/gliederung/zusammenhang", params={"gml_ids": ",".join(f"X{i}" for i in range(31))}, headers=ANTON)
    assert r.status_code == 422 and "30" in r.json()["detail"]


def test_teile_bilden(umgebung):
    c, m, _ = umgebung
    ohne = c.post(f"{m}/gliederung/teile", headers=MARIA, json={"gml_ids": [F102], "linien": []}).json()["teile"]
    assert [(t["flaeche_m2"], t["vorschlag"]) for t in ohne] == [(16000, {"ziel": "los", "los_id": 3}),
                                                                 (24000, {"ziel": "los", "los_id": 2})]
    # Linie ragt über den Rand hinaus; Endpunkt knapp vor dem Rand rastet ein (wie im Plugin)
    r = c.post(f"{m}/gliederung/teile", headers=MARIA,
               json={"gml_ids": [F102], "linien": [[[405300, 5754990], [405300, 5755199.7]]]})
    assert r.status_code == 200, r.text
    teile = r.json()["teile"]
    assert [(t["nr"], t["flaeche_m2"]) for t in teile] == [(1, 8000), (2, 8000), (3, 12000), (4, 12000)]
    assert all(t["vorschlag"] is None for t in teile)
    assert teile[0]["geometrie"]["type"] == "MultiPolygon" and "crs" not in teile[0]["geometrie"]
    # ohne die vorhandene Gliederung: nur die Linie teilt
    r = c.post(f"{m}/gliederung/teile", headers=MARIA, json={"gml_ids": [F102], "mit_gliederung": False,
                                                             "linien": [[[405300, 5754990], [405300, 5755210]]]})
    assert [t["flaeche_m2"] for t in r.json()["teile"]] == [20000, 20000]
    # geschlossene Linie = Ausschnitt
    ring = [[405020, 5755170], [405060, 5755170], [405060, 5755210], [405020, 5755210], [405020.2, 5755170.2]]
    r = c.post(f"{m}/gliederung/teile", headers=MARIA, json={"gml_ids": [F104], "linien": [ring]})
    assert sorted(t["flaeche_m2"] for t in r.json()["teile"]) == [1600, 20900]
    r = c.post(f"{m}/gliederung/teile", headers=MARIA, json={"gml_ids": [F102], "linien": [[[1, "x"]]]})
    assert r.status_code == 422


def _teile_102(c, m):
    teile = c.post(f"{m}/gliederung/teile", headers=MARIA,
                   json={"gml_ids": [F102], "linien": [[[405300, 5754990], [405300, 5755210]]]}).json()["teile"]
    zuordnung = [{"ziel": "los", "los_id": 3}, {"ziel": "neues_los", "vertragsnummer": "PV-2023-003"},
                 {"ziel": "los", "los_id": 2}, {"ziel": "unverpachtet", "bezeichnung": "Uferstreifen"}]
    return [{"nr": t["nr"], "wkt": t["wkt"], "flaeche_m2": t["flaeche_m2"], **z} for t, z in zip(teile, zuordnung)]


def test_vorschau_und_aufteilen(umgebung):
    c, m, cfg = umgebung
    teile = _teile_102(c, m)
    r = c.post(f"{m}/gliederung/vorschau", headers=MARIA, json={"gml_ids": [F102], "teile": teile})
    assert r.status_code == 200, r.text
    v = r.json()
    vt = {x["vertragsnummer"]: x for x in v["vertraege"]}
    assert [(lo["art"], lo["vorher_m2"], lo["nachher_m2"]) for lo in vt["PV-2024-001"]["lose"]] == [("geaendert", 24000, 12000)]
    assert [(lo["art"], lo["nachher_m2"]) for lo in vt["PV-2023-003"]["lose"]] == [("neu", 8000)]
    assert vt["PV-2023-003"]["lose"][0]["los_bezeichnung"] == "Los Flst. 102 – Teil 2"
    assert all(x["anpassbar"] for x in v["vertraege"]) and v["unverpachtet_m2"] == 12000 and not v["leere_lose"]
    assert v["vertraege_ohne_pachtflaeche"] == [] and not any(x["keine_aktive_mehr"] for x in v["vertraege"])
    # Fehler in der Zuordnung
    doppelt = [dict(teile[0]), dict(teile[1], ziel="los", los_id=3), *teile[2:]]
    r = c.post(f"{m}/gliederung/vorschau", headers=MARIA, json={"gml_ids": [F102], "teile": doppelt})
    assert r.status_code == 422 and "ein Los kann nur ein Teil sein" in r.json()["detail"]
    r = c.post(f"{m}/gliederung/vorschau", headers=MARIA,
               json={"gml_ids": [F102], "teile": [dict(teile[0], ziel=None), *teile[1:]]})
    assert r.status_code == 422 and "Zuordnung" in r.json()["detail"]
    r = c.post(f"{m}/gliederung/vorschau", headers=MARIA, json={"gml_ids": [F102], "teile": teile[:3]})
    assert r.status_code == 422 and "lückenlos" in r.json()["detail"]

    # Lose werden kleiner → Grund ist Pflicht
    daten = {"gml_ids": [F102], "teile": teile, "pacht_neu": {"PV-2024-001": 1500}}
    r = c.post(f"{m}/gliederung/aufteilen", headers=MARIA, json=daten)
    assert r.status_code == 422 and r.json()["begruendung_noetig"]
    r = c.post(f"{m}/gliederung/aufteilen", headers=mit_grund(MARIA, "Hofstelle abgeteilt"), json=daten)
    assert r.status_code == 200, r.text
    erg = r.json()
    assert sorted(erg["geaendert"]) == [2, 3] and len(erg["neue_lose"]) == 1 and not erg["beendet"]
    neu = erg["neue_lose"][0]
    assert sql(cfg, "SELECT vertrag_id, flaeche_gis_m2, los_bezeichnung FROM pacht.pacht_flaeche WHERE id = %s;", neu)[0] \
        == (3, 8000, "Los Flst. 102 – Teil 2")
    assert [float(x[0]) for x in sql(cfg, "SELECT flaeche_gis_m2 FROM pacht.pacht_flaeche WHERE id IN (2, 3) ORDER BY id;")] \
        == [12000, 8000]
    assert float(sql(cfg, "SELECT pachtzins_pauschal_eur FROM pacht.vertrag WHERE id = 1;")[0][0]) == 1500
    assert sql(cfg, f"SELECT count(*), bool_or(bezeichnung = 'Uferstreifen') FROM pacht.teilflaeche "
                    f"WHERE alkis_gml_id = '{F102}' AND aktiv;")[0] == (4, True)
    assert sql(cfg, f"SELECT round(luecke_m2), round(ueberlappung_m2) FROM pacht.fn_gliederung_pruefen('{F102}');")[0] \
        == (0, 0)
    assert sql(cfg, "SELECT count(*) FROM pacht.fortfuehrung_historie WHERE bemerkung = 'Hofstelle abgeteilt';")[0][0] >= 2
    assert sql(cfg, "SELECT count(*) FROM pacht.fn_vorgang_pruefen();")[0][0] == 0


def test_gliederung_pflegen(umgebung):
    c, m, cfg = umgebung
    tf = dict(sql(cfg, f"SELECT bezeichnung, id FROM pacht.teilflaeche WHERE alkis_gml_id = '{F102}' AND aktiv;"))
    ufer = tf["Uferstreifen"]
    los1b = sql(cfg, f"SELECT id FROM pacht.teilflaeche WHERE alkis_gml_id = '{F102}' AND aktiv "
                     "AND pacht_flaeche_id = 2;")[0][0]
    # umbenennen; Bezeichnung im Flurstück eindeutig
    r = c.patch(f"{m}/teilflaechen/{ufer}", headers=MARIA, json={"bezeichnung": "Ufer", "bemerkung": "Böschung"})
    assert r.status_code == 200, r.text
    andere = next(b for b, i in tf.items() if i != ufer)
    r = c.patch(f"{m}/teilflaechen/{ufer}", headers=MARIA, json={"bezeichnung": andere.upper()})
    assert r.status_code == 422 and "gibt es in diesem Flurstück schon" in r.json()["detail"]
    # zusammenlegen: Ufer (unverpachtet) + Teil von Los 1b → das Los wächst, Grund ist Pflicht
    v = c.post(f"{m}/teilflaechen/zusammenlegen/vorschau", headers=MARIA, json={"ids": [ufer, los1b]}).json()
    assert v["bleibt"]["id"] == los1b and (v["los"]["vorher_m2"], v["los"]["nachher_m2"]) == (12000, 24000)
    r = c.post(f"{m}/teilflaechen/zusammenlegen", headers=MARIA, json={"ids": [ufer, los1b]})
    assert r.status_code == 422 and r.json()["begruendung_noetig"]
    r = c.post(f"{m}/teilflaechen/zusammenlegen", headers=mit_grund(MARIA, "wieder ein Schlag"),
               json={"ids": [ufer, los1b]})
    assert r.status_code == 200 and r.json()["id"] == los1b
    assert float(sql(cfg, "SELECT flaeche_gis_m2 FROM pacht.pacht_flaeche WHERE id = 2;")[0][0]) == 24000
    # verschiedene Lose lassen sich nicht zusammenlegen
    zwei = [i for (i,) in sql(cfg, f"SELECT id FROM pacht.teilflaeche WHERE alkis_gml_id = '{F102}' AND aktiv "
                                   "AND pacht_flaeche_id IN (2, 3);")]
    r = c.post(f"{m}/teilflaechen/zusammenlegen/vorschau", headers=MARIA, json={"ids": zwei})
    assert r.status_code == 422 and "verschiedener Pachtlose" in r.json()["detail"]

    # Flst. 104 (frei) in zwei unverpachtete Teile – kein Los ändert sich, kein Grund nötig –, eines zuordnen
    teile = c.post(f"{m}/gliederung/teile", headers=MARIA,
                   json={"gml_ids": [F104], "linien": [[[405075, 5755140], [405075, 5755310]]]}).json()["teile"]
    r = c.post(f"{m}/gliederung/aufteilen", headers=MARIA, json={"gml_ids": [F104], "teile": [
        {"nr": t["nr"], "wkt": t["wkt"], "flaeche_m2": t["flaeche_m2"], "ziel": "unverpachtet"} for t in teile]})
    assert r.status_code == 200, r.text
    tid = sql(cfg, f"SELECT id FROM pacht.teilflaeche WHERE alkis_gml_id = '{F104}' AND aktiv ORDER BY id LIMIT 1;")[0][0]
    r = c.post(f"{m}/teilflaechen/{tid}/zuordnen", headers=MARIA,
               json={"vertragsnummer": "PV-2023-003", "los_bezeichnung": "Los 3b - Westwiese"})
    assert r.status_code == 200, r.text
    pid = r.json()["pacht_flaeche_id"]
    assert sql(cfg, "SELECT vertrag_id, flaeche_gis_m2, nutzungsart_code FROM pacht.pacht_flaeche WHERE id = %s;", pid)[0] \
        == (3, 11250, "GRUENLAND")
    r = c.post(f"{m}/teilflaechen/{tid}/zuordnen", headers=MARIA, json={"vertragsnummer": "PV-2025-002"})
    assert r.status_code == 422 and "bereits verpachtet" in r.json()["detail"]
    assert c.post(f"{m}/teilflaechen/999999/zuordnen", headers=MARIA,
                  json={"vertragsnummer": "PV-2025-002"}).status_code == 404
    assert sql(cfg, "SELECT count(*) FROM pacht.fn_vorgang_pruefen();")[0][0] == 0
