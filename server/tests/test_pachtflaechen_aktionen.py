"""
Pachtflächen-Aktionen (#336) auf einem Wegwerf-Mandanten – über den Fachdienst des Plugins
(`core/pachtflaeche_status.py`): beenden mit Datum und angepasster Jahrespacht, wieder aktivieren, endgültig löschen
(nur Fachadministration), einem anderen Vertrag zuordnen (Korrektur und Weiterverpachten), verschmelzen.
Begründung ist jeweils Pflicht; die Prüfkette bleibt gültig.

Demobestand Musterstadt: PV-2024-001 (Jahrespacht 2.112 €) mit Los 1a (id 1, Flst. 101) und Los 1b (id 2, Teil von
Flst. 102) – sie grenzen bei x = 405200 aneinander; PV-2025-002 mit Los 2a (id 3); PV-2023-003 mit Los 3a (id 4).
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
VERA = tokens.kopf(benutzer="v.verwaltung", name="Vera Verwaltung", rollen=("fachadministration",))
ANTON = tokens.kopf(benutzer="a.auskunft", name="Anton Auskunft", rollen=("auskunft",))


def mit_grund(kopf, grund="Pächter hat gekündigt"):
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
        cur.execute("SELECT set_config('pacht.aenderungsgrund', 'Test', false);")
        cur.execute(text, werte)
        erg = cur.fetchall() if cur.description else None
    conn.close()
    return erg


def test_beenden_und_wieder_aktivieren(umgebung):
    c, m, cfg = umgebung
    r = c.post(f"{m}/pachtflaechen/status/vorschau", headers=MARIA, json={"ids": [2], "aktion": "beenden"})
    assert r.status_code == 200, r.text
    v = r.json()
    assert (v["flaeche_vorher_m2"], v["flaeche_nachher_m2"]) == (54000, 30000)
    assert v["pauschal"] and v["betrag_bezeichnung"] == "Jahrespacht" and not v["keine_aktive_mehr"]
    # Grund ist Pflicht
    r = c.post(f"{m}/pachtflaechen/status", headers=MARIA, json={"ids": [2], "aktion": "beenden"})
    assert r.status_code == 422 and r.json()["begruendung_noetig"]
    r = c.post(f"{m}/pachtflaechen/status", headers=mit_grund(MARIA),
               json={"ids": [2], "aktion": "beenden", "beendet_am": "2026-09-30", "neue_pauschalpacht": 1200})
    assert r.status_code == 200, r.text
    assert r.json()["pacht_angepasst"] is True
    assert sql(cfg, "SELECT aktiv, beendet_am::text FROM pacht.pacht_flaeche WHERE id = 2;")[0] == (False, "2026-09-30")
    assert float(sql(cfg, "SELECT pachtzins_pauschal_eur FROM pacht.vertrag WHERE id = 1;")[0][0]) == 1200
    # nicht zweimal beenden; wieder aktivieren
    r = c.post(f"{m}/pachtflaechen/status", headers=mit_grund(MARIA), json={"ids": [2], "aktion": "beenden"})
    assert r.status_code == 422 and "nicht erneut beenden" in r.json()["detail"]
    r = c.post(f"{m}/pachtflaechen/status", headers=mit_grund(MARIA, "Kündigung zurückgenommen"),
               json={"ids": [2], "aktion": "reaktivieren", "neue_pauschalpacht": 2112})
    assert r.status_code == 200, r.text
    assert sql(cfg, "SELECT aktiv, beendet_am FROM pacht.pacht_flaeche WHERE id = 2;")[0] == (True, None)
    # Lose verschiedener Verträge, unbekannte Aktion, Rechte
    r = c.post(f"{m}/pachtflaechen/status/vorschau", headers=MARIA, json={"ids": [1, 3], "aktion": "beenden"})
    assert r.status_code == 422 and "selben Vertrag" in r.json()["detail"]
    assert c.post(f"{m}/pachtflaechen/status/vorschau", headers=MARIA, json={"ids": [1], "aktion": "x"}).status_code == 422
    assert c.post(f"{m}/pachtflaechen/status/vorschau", headers=ANTON,
                  json={"ids": [1], "aktion": "beenden"}).status_code == 403


def test_endgueltig_loeschen(umgebung):
    c, m, cfg = umgebung
    neu = sql(cfg, """INSERT INTO pacht.pacht_flaeche (vertrag_id, los_bezeichnung, geom)
                      VALUES (1, 'Los Fehleingabe', ST_Multi(ST_GeomFromText(
                        'POLYGON((405000 5755150,405150 5755150,405150 5755300,405000 5755300,405000 5755150))', 25832)))
                      RETURNING id;""")[0][0]
    daten = {"ids": [neu], "aktion": "loeschen"}
    assert c.post(f"{m}/pachtflaechen/status/vorschau", headers=MARIA, json=daten).status_code == 403
    assert c.post(f"{m}/pachtflaechen/status", headers=mit_grund(MARIA), json=daten).status_code == 403
    r = c.post(f"{m}/pachtflaechen/status", headers=mit_grund(VERA, "Fehleingabe"), json=daten)
    assert r.status_code == 200, r.text
    assert sql(cfg, "SELECT count(*) FROM pacht.pacht_flaeche WHERE id = %s;", neu)[0][0] == 0
    assert sql(cfg, """SELECT bemerkung FROM pacht.fortfuehrung_historie
                       WHERE ereignis_typ = 'PACHTFLAECHE_GELOESCHT' AND los_bezeichnung = 'Los Fehleingabe';""")[0][0] \
        == "Fehleingabe"


def test_anderem_vertrag_zuordnen(umgebung):
    c, m, cfg = umgebung
    r = c.get(f"{m}/pachtflaechen/4/vertrag-wechsel", params={"ziel": "PV-2025-002"}, headers=MARIA)
    assert r.status_code == 200, r.text
    v = r.json()
    assert [x["vertragsnummer"] for x in v["vertraege"]] == ["PV-2023-003", "PV-2025-002"]
    assert all(x["anpassbar"] for x in v["vertraege"]) and v["betrag_bezeichnung"] == "Jahrespacht"
    assert c.get(f"{m}/pachtflaechen/4/vertrag-wechsel", params={"ziel": "PV-2023-003"},
                 headers=MARIA).status_code == 422
    # Korrektur: Los 3a gehört zu PV-2025-002; Jahrespacht von PV-2023-003 auf „keine Angabe“
    r = c.post(f"{m}/pachtflaechen/4/vertrag-wechsel", headers=MARIA, json={"ziel": "PV-2025-002"})
    assert r.status_code == 422 and r.json()["begruendung_noetig"]
    r = c.post(f"{m}/pachtflaechen/4/vertrag-wechsel", headers=mit_grund(MARIA, "falsch erfasst"),
               json={"ziel": "PV-2025-002", "pacht_neu": {"PV-2023-003": 0, "PV-2025-002": 1362}})
    assert r.status_code == 200, r.text
    assert r.json() == {"pacht_flaeche_id": 4, "von": "PV-2023-003", "nach": "PV-2025-002"}
    assert sql(cfg, "SELECT vertrag_id FROM pacht.pacht_flaeche WHERE id = 4;")[0][0] == 2
    assert sql(cfg, "SELECT pachtzins_pauschal_eur FROM pacht.vertrag WHERE id = 3;")[0][0] is None
    assert float(sql(cfg, "SELECT pachtzins_pauschal_eur FROM pacht.vertrag WHERE id = 2;")[0][0]) == 1362
    # Weiterverpachten zum Datum: Los 2a endet in PV-2025-002, neues Los in PV-2023-003
    r = c.post(f"{m}/pachtflaechen/3/vertrag-wechsel", headers=mit_grund(MARIA, "Pächterwechsel ab 1.10."),
               json={"ziel": "PV-2023-003", "weiterverpachten_zum": "2026-10-01"})
    assert r.status_code == 200, r.text
    neu = r.json()["pacht_flaeche_id"]
    assert neu != 3
    assert sql(cfg, "SELECT aktiv, beendet_am::text FROM pacht.pacht_flaeche WHERE id = 3;")[0] == (False, "2026-10-01")
    assert sql(cfg, "SELECT vertrag_id, aktiv FROM pacht.pacht_flaeche WHERE id = %s;", neu)[0] == (3, True)
    # Betrag nicht anpassbar für unbeteiligten Vertrag; beendetes Los
    r = c.post(f"{m}/pachtflaechen/{neu}/vertrag-wechsel", headers=mit_grund(MARIA),
               json={"ziel": "PV-2025-002", "pacht_neu": {"PV-2024-001": 5}})
    assert r.status_code == 422 and "PV-2024-001" in r.json()["detail"]
    assert c.get(f"{m}/pachtflaechen/3/vertrag-wechsel", params={"ziel": "PV-2024-001"},
                 headers=MARIA).status_code == 422


def test_verschmelzen(umgebung):
    c, m, cfg = umgebung
    r = c.post(f"{m}/pachtflaechen/verschmelzen/vorschau", headers=MARIA, json={"ids": [1, 4]})
    assert r.status_code == 422 and "desselben Vertrags" in r.json()["detail"]
    r = c.post(f"{m}/pachtflaechen/verschmelzen/vorschau", headers=MARIA, json={"ids": [1]})
    assert r.status_code == 422 and "mindestens zwei" in r.json()["detail"]
    v = c.post(f"{m}/pachtflaechen/verschmelzen/vorschau", headers=MARIA, json={"ids": [1, 2]}).json()
    assert v["flaeche_m2"] == 54000 and v["flurstuecke"] == ["DEALKS0000000101", "DEALKS0000000102"]
    r = c.post(f"{m}/pachtflaechen/verschmelzen", headers=MARIA, json={"ids": [1, 2], "fuehrend_id": 1})
    assert r.status_code == 422 and r.json()["begruendung_noetig"]
    r = c.post(f"{m}/pachtflaechen/verschmelzen", headers=mit_grund(MARIA, "ein Schlag"),
               json={"ids": [1, 2], "fuehrend_id": 1, "los_bezeichnung": "Los 1 - West- und Mittelacker"})
    assert r.status_code == 200, r.text
    assert r.json()["geloescht"] == [2] and r.json()["flaeche_m2"] == 54000
    assert sql(cfg, "SELECT los_bezeichnung, flaeche_gis_m2 FROM pacht.pacht_flaeche WHERE id = 1;")[0] \
        == ("Los 1 - West- und Mittelacker", 54000)
    assert sql(cfg, "SELECT count(*) FROM pacht.pacht_flaeche WHERE id = 2;")[0][0] == 0
    assert sql(cfg, "SELECT count(*) FROM pacht.fn_vorgang_pruefen();")[0][0] == 0
