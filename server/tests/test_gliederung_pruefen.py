"""
Gliederung prüfen und reparieren, Doppelverpachtung (#338) auf einem Wegwerf-Mandanten – über den Fachdienst des
Plugins (`core/gliederung.py`).

Demobestand Musterstadt: Flst. 102 ist in zwei Teilflächen gegliedert (Los 1b, PV-2024-001 und Los 2a, PV-2025-002),
Flst. 101 trägt Los 1a (PV-2024-001) ganz. Die Tests erzeugen die Befunde selbst: eine Teilfläche von Flst. 102 fällt
weg (nur noch eine Teilfläche → neu abgleichen), ein zweites Los in PV-2023-003 überdeckt die Westhälfte von
Flst. 101 (Doppelverpachtung).
"""
import dataclasses
import os

import psycopg2
import pytest
from fastapi.testclient import TestClient

from pachtserver.config import Einstellungen
from pachtserver.main import create_app
from pachtserver.mandanten import Mandantenverzeichnis
from pachtserver.worker import Worker

import tokens
import wegwerf

pytestmark = pytest.mark.skipif(not wegwerf.VORHANDEN, reason="keine Eigentümer-Zugangsdaten (PACHT_ADMIN_*)")
MARIA = tokens.kopf()
ANTON = tokens.kopf(benutzer="a.auskunft", name="Anton Auskunft", rollen=("auskunft",))
F101, F102 = "DEALKS0000000101", "DEALKS0000000102"


@pytest.fixture(scope="module")
def umgebung():
    with wegwerf.wegwerf_mandant() as (kennung, cfg):
        e = dataclasses.replace(Einstellungen.aus_umgebung(), umgebung="test")
        with TestClient(create_app(e, anmeldung=tokens.anmeldung())) as c:
            yield c, f"/api/m/{kennung}", kennung, cfg


def sql(cfg, text, *werte):
    conn = psycopg2.connect(host=cfg.host, port=cfg.port, dbname=cfg.database, user=cfg.user, password=cfg.password)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute("SELECT set_config('pacht.quelle', 'QGIS (Test)', false), "
                    "set_config('pacht.aenderungsgrund', 'Test', false);")
        cur.execute(text, werte)
        erg = cur.fetchall() if cur.description else None
    conn.close()
    return erg


def pruefen(c, m, kennung):
    """Prüflauf als Auftrag erteilen und nur für diesen Mandanten ausführen."""
    r = c.post(f"{m}/auftraege", headers=MARIA, json={"art": "gliederung_pruefen", "parameter": {}})
    assert r.status_code == 202, r.text
    v = Mandantenverzeichnis(os.environ["PACHT_STEUER_DSN"], os.environ["PACHT_APP_DB_USER"],
                             os.environ["PACHT_APP_DB_PASSWORT"])
    try:
        w, mand = Worker(v, name="test-worker", frist_s=1), v.mandant(kennung)
        w.ausfuehren(mand, w._naechster(mand))
    finally:
        v.schliessen()
    return c.get(f"{m}/auftraege/{r.json()['id']}", headers=MARIA).json()


def test_ausgangslage(umgebung):
    c, m, kennung, _ = umgebung
    leer = c.get(f"{m}/gliederung/befunde", headers=ANTON).json()
    assert leer["stand"] is None and leer["befunde"] == [] and not leer["laeuft"]
    a = pruefen(c, m, kennung)
    assert a["status"] == "fertig" and a["ergebnis"]["anzahl"] == 0 and a["ergebnis"]["doppelt"] == 0, a
    assert c.get(f"{m}/doppelverpachtungen", headers=ANTON).json() == []
    assert c.get(f"{m}/flurstuecke/{F102}", headers=ANTON).json()["befunde"] == []


def test_befund_und_reparatur(umgebung):
    c, m, kennung, cfg = umgebung
    # Teilfläche von Los 2a fällt weg → nur noch eine Teilfläche
    sql(cfg, "UPDATE pacht.teilflaeche SET aktiv = FALSE WHERE alkis_gml_id = %s AND pacht_flaeche_id = 3;", F102)
    assert pruefen(c, m, kennung)["ergebnis"]["anzahl"] == 1
    liste = c.get(f"{m}/gliederung/befunde", headers=MARIA).json()
    assert liste["von"] == "Maria Muster (m.muster)" and liste["stand"]
    [b] = liste["befunde"]
    assert (b["gml"], b["flurstueck_nr"], b["befund"], b["aktion"], b["aktion_text"]) == (
        F102, "102", "einzeln", "abgleichen", "neu abgleichen"), b
    # Hinweis im Flurstück und im Vertrag
    assert c.get(f"{m}/flurstuecke/{F102}", headers=ANTON).json()["befunde"][0]["text"] == "nur eine Teilfläche"
    h = c.get(f"{m}/vertraege/PV-2025-002", headers=ANTON).json()["flaechenhinweise"]
    assert [x["art"] for x in h] == ["gliederung"] and "Gliederung prüfen" in h[0]["text"], h

    # Reparieren nur mit Recht „bearbeiten“, nur bekannte Aktionen
    eintrag = {"gml": F102, "aktion": "abgleichen"}
    assert c.post(f"{m}/gliederung/reparieren", headers=ANTON, json={"eintraege": [eintrag]}).status_code == 403
    r = c.post(f"{m}/gliederung/reparieren", headers=MARIA, json={"eintraege": [{"gml": F102, "aktion": "x"}]})
    assert r.status_code == 422
    # Auflösen geht nicht, solange Teilflächen verpachtet sind – der Fehler bleibt beim Flurstück
    r = c.post(f"{m}/gliederung/reparieren", headers=MARIA, json={"eintraege": [{"gml": F102, "aktion": "aufloesen"},
                                                                               eintrag]})
    assert r.status_code == 200, r.text
    e = r.json()["ergebnisse"]
    assert not e[0]["ok"] and "verpachtete Teilflächen" in e[0]["text"]
    assert e[1]["ok"] and e[1]["teilflaechen"] == 2 and r.json()["ok"] == 1
    assert sql(cfg, "SELECT count(*) FROM pacht.teilflaeche WHERE alkis_gml_id = %s AND aktiv;", F102)[0][0] == 2
    # die Arbeitsliste ist bereinigt, ohne neuen Prüflauf
    liste = c.get(f"{m}/gliederung/befunde", headers=MARIA).json()
    assert liste["befunde"] == [] and liste["erledigt"] == 1
    assert sql(cfg, "SELECT count(*) FROM pacht.fn_vorgang_pruefen();")[0][0] == 0


def test_doppelverpachtung(umgebung):
    c, m, _, cfg = umgebung
    # zweites Los über der Westhälfte von Flst. 101 (Los 1a liegt dort ganz)
    sql(cfg, """INSERT INTO pacht.pacht_flaeche (vertrag_id, los_bezeichnung, nutzungsart_code, geom)
                VALUES (3, 'Los 3x - Doppel (Test)', 'ACKER',
                        ST_GeomFromText('POLYGON((405000 5755000,405000 5755150,405100 5755150,405100 5755000,
                                                  405000 5755000))', 25832));""")
    try:
        [d] = c.get(f"{m}/doppelverpachtungen", headers=ANTON).json()
        assert (d["gml_id"], d["flurstueck_nr"], d["doppelt_m2"], d["vertraege"]) == (
            F101, "101", 15000.0, ["PV-2023-003", "PV-2024-001"]), d
        assert d["geometrie"]["type"] == "MultiPolygon" and "crs" not in d["geometrie"]
        assert d["ausdehnung"] == [405000, 5755000, 405200, 5755150] and d["gemarkung_name"]
        assert d["gebiet"] == [F101]
        h = c.get(f"{m}/vertraege/PV-2024-001", headers=ANTON).json()["flaechenhinweise"]
        doppelt = [x for x in h if x["art"] == "doppelt"]
        assert [(x["gml"], x["text"]) for x in doppelt] == [
            (F101, "Flurstück 101: 15.000 m² doppelt verpachtet (auch PV-2023-003)")], h
        # #390: ein Los über die Grenze 101/102 überdeckt Los 1a und Los 1b → beide Flurstücke bilden ein Gebiet
        sql(cfg, """INSERT INTO pacht.pacht_flaeche (vertrag_id, los_bezeichnung, nutzungsart_code, geom)
                    VALUES (3, 'Los 3y - Grenze (Test)', 'ACKER',
                            ST_GeomFromText('POLYGON((405150 5755000,405150 5755100,405300 5755100,405300 5755000,
                                                      405150 5755000))', 25832));""")
        liste = c.get(f"{m}/doppelverpachtungen", headers=ANTON).json()
        assert sorted(d["gml_id"] for d in liste) == [F101, F102]
        assert all(sorted(d["gebiet"]) == [F101, F102] for d in liste), liste
        sql(cfg, "DELETE FROM pacht.pacht_flaeche WHERE los_bezeichnung = 'Los 3y - Grenze (Test)';")
        # überlagernde Nutzungsarten zählen nicht als Doppelverpachtung
        sql(cfg, "UPDATE pacht.pacht_flaeche SET nutzungsart_code = 'OEKOKONTO' "
                 "WHERE los_bezeichnung = 'Los 3x - Doppel (Test)';")
        ueberlagernd = sql(cfg, "SELECT pacht.fn_nutzungsart_ueberlagernd('OEKOKONTO');")[0][0]
        assert (c.get(f"{m}/doppelverpachtungen", headers=ANTON).json() == []) is bool(ueberlagernd)
    finally:
        sql(cfg, "DELETE FROM pacht.pacht_flaeche WHERE los_bezeichnung LIKE 'Los 3_ - %% (Test)';")
