"""
Randfälle der Geometrie-Fachregeln über die API (#362, aus der Abnahme Phase 3 #343). Die Regeln selbst stehen im
Fachdienst des Plugins bzw. in den Triggern und sind dort mit `tests/test_db_workflows.py` geprüft (Fälle 20, 22, 22b,
24, 25, 25b, 26, 27). Hier wird der Weg über die API abgesichert: Ablehnung als 422 mit verständlicher Meldung,
Begründung im Vorgang, Prüfkette gültig.

Jeder Test arbeitet auf einem eigenen Wegwerf-Mandanten (Demobestand Musterstadt):
- Flst. 101 (405000–405200 × 5755000–5755150, 30.000 m²): Los 1a (id 1, PV-2024-001), ganz
- Flst. 102 (405200–405400 × 5755000–5755200, 40.000 m²): Los 1b (id 2, PV-2024-001, Süd bis y = 5755120) und
  Los 2a (id 3, PV-2025-002, Nord) – in zwei Teilflächen gegliedert
- Flst. 104 (405000–405150 × 5755150–5755300, 22.500 m²): frei, grenzt nördlich an Flst. 101
- Flst. 103/2 und 103/3 (405400–405600 × 5755000–5755150): Los 3a (id 4, PV-2023-003)
"""
import dataclasses
from urllib.parse import quote

import psycopg2
import pytest
from fastapi.testclient import TestClient

from pachtserver.config import Einstellungen
from pachtserver.gliederung_pruefung import MAX_REPARATUR
from pachtserver.main import create_app

import tokens
import wegwerf

pytestmark = pytest.mark.skipif(not wegwerf.VORHANDEN, reason="keine Eigentümer-Zugangsdaten (PACHT_ADMIN_*)")
MARIA = tokens.kopf()
VERA = tokens.kopf(benutzer="v.verwaltung", name="Vera Verwaltung", rollen=("fachadministration",))
F101, F102, F104 = "DEALKS0000000101", "DEALKS0000000102", "DEALKS0000000104"


def mit_grund(kopf, grund="Randfall (Test)"):
    return {**kopf, "X-Pacht-Begruendung": quote(grund)}


@pytest.fixture()
def umgebung():
    """Eigener Mandant je Test – die Randfälle verändern Lose und Gliederung grundlegend."""
    with wegwerf.wegwerf_mandant() as (kennung, cfg):
        e = dataclasses.replace(Einstellungen.aus_umgebung(), umgebung="test")
        with TestClient(create_app(e, anmeldung=tokens.anmeldung())) as c:
            yield c, f"/api/m/{kennung}", cfg
            assert sql(cfg, "SELECT count(*) FROM pacht.fn_vorgang_pruefen();")[0][0] == 0  # Prüfkette gültig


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


def teilflaechen(cfg, gml):
    """Aktive Teilflächen eines Flurstücks: (Bezeichnung, Los-ID oder None, verpachtet, Fläche m²)"""
    return sql(cfg, """SELECT t.bezeichnung, t.pacht_flaeche_id, coalesce(pf.aktiv, false), round(ST_Area(t.geom))
                       FROM pacht.teilflaeche t LEFT JOIN pacht.pacht_flaeche pf ON pf.id = t.pacht_flaeche_id
                       WHERE t.alkis_gml_id = %s AND t.aktiv ORDER BY ST_YMin(t.geom), ST_XMin(t.geom);""", gml)


def lueckenlos(cfg, gml):
    return sql(cfg, "SELECT round(luecke_m2), round(ueberlappung_m2) FROM pacht.fn_gliederung_pruefen(%s);", gml)[0] \
        == (0, 0)


def teile(c, m, gml_ids, linien, **weiter):
    r = c.post(f"{m}/gliederung/teile", headers=MARIA, json={"gml_ids": gml_ids, "linien": linien, **weiter})
    assert r.status_code == 200, r.text
    return r.json()["teile"]


def zuordnen(teile_liste, ziele):
    return [{"nr": t["nr"], "wkt": t["wkt"], "flaeche_m2": t["flaeche_m2"], **z} for t, z in zip(teile_liste, ziele)]


def rechteck(x1, y1, x2, y2):
    return {"type": "Polygon", "coordinates": [[[x1, y1], [x2, y1], [x2, y2], [x1, y2], [x1, y1]]]}


# --- Fall 20: Gliederung nach Beenden, Löschen und Verkleinern; Neuaufbau ----------------------------------------

def test_gliederung_nach_beenden_loeschen_verkleinern(umgebung):
    c, m, cfg = umgebung
    assert [(t[1], t[2]) for t in teilflaechen(cfg, F102)] == [(2, True), (3, True)]
    # Beenden: die Teilfläche bleibt (mit Verweis auf das beendete Los), gilt aber als unverpachtet
    r = c.post(f"{m}/pachtflaechen/status", headers=mit_grund(MARIA, "Pächter hat gekündigt"),
               json={"ids": [3], "aktion": "beenden", "beendet_am": "2026-12-31"})
    assert r.status_code == 200, r.text
    assert [(t[1], t[2]) for t in teilflaechen(cfg, F102)] == [(2, True), (3, False)]
    assert lueckenlos(cfg, F102)
    # wieder aktivieren: verpachtet wie vorher
    r = c.post(f"{m}/pachtflaechen/status", headers=mit_grund(MARIA, "Kündigung zurückgenommen"),
               json={"ids": [3], "aktion": "reaktivieren"})
    assert r.status_code == 200, r.text
    assert [(t[1], t[2]) for t in teilflaechen(cfg, F102)] == [(2, True), (3, True)]

    # Verkleinern über die API: Los 1b gibt den Streifen y 5755000–5755040 ab → er wird eine freie Teilfläche
    version = c.get(f"{m}/pachtflaechen/2", headers=MARIA).json()["version"]
    r = c.patch(f"{m}/pachtflaechen/2", headers=mit_grund(MARIA, "Weg abgegeben"),
                json={"version": version, "geometrie": rechteck(405200, 5755040, 405400, 5755120)})
    assert r.status_code == 200, r.text
    tf = teilflaechen(cfg, F102)
    assert [(t[1], t[2], t[3]) for t in tf] == [(None, False, 8000), (2, True, 16000), (3, True, 16000)], tf
    assert lueckenlos(cfg, F102)

    # Löschen (Fachadministration): die Teilfläche des Loses bleibt als unverpachtete erhalten
    r = c.post(f"{m}/pachtflaechen/status", headers=mit_grund(VERA, "Fehleingabe"),
               json={"ids": [3], "aktion": "loeschen"})
    assert r.status_code == 200, r.text
    tf = teilflaechen(cfg, F102)
    assert len(tf) == 3 and [t[2] for t in tf] == [False, True, False] and lueckenlos(cfg, F102)

    # Neuaufbau (Reparatur „neu aufbauen“) nach einer Lücke: je Los eine Teilfläche, der freie Rest eine
    sql(cfg, "UPDATE pacht.teilflaeche SET aktiv = FALSE WHERE alkis_gml_id = %s AND pacht_flaeche_id = 2;", F102)
    assert not lueckenlos(cfg, F102)
    r = c.post(f"{m}/gliederung/reparieren", headers=MARIA, json={"eintraege": [{"gml": F102, "aktion": "neu_aufbauen"}]})
    assert r.status_code == 200 and r.json()["ergebnisse"][0]["ok"], r.text
    tf = teilflaechen(cfg, F102)
    assert sorted(t[1] for t in tf if t[2]) == [2] and lueckenlos(cfg, F102), tf
    assert round(sum(t[3] for t in tf)) == 40000


# --- Fall 22: Zusammenlegen nur bei Nachbarn; Auflösen, wenn nur eine Teilfläche bleibt ---------------------------

def test_zusammenlegen_nachbarn_und_aufloesen(umgebung):
    c, m, cfg = umgebung
    # Flst. 104 (frei) in drei Streifen: West, Mitte, Ost – alle unverpachtet, kein Grund nötig
    t = teile(c, m, [F104], [[[405050, 5755140], [405050, 5755310]], [[405100, 5755140], [405100, 5755310]]])
    assert [x["flaeche_m2"] for x in t] == [7500, 7500, 7500]
    r = c.post(f"{m}/gliederung/aufteilen", headers=MARIA,
               json={"gml_ids": [F104], "teile": zuordnen(t, [{"ziel": "unverpachtet"}] * 3)})
    assert r.status_code == 200, r.text
    ids = [i for (i,) in sql(cfg, "SELECT id FROM pacht.teilflaeche WHERE alkis_gml_id = %s AND aktiv "
                                   "ORDER BY ST_XMin(geom);", F104)]
    assert len(ids) == 3
    # West und Ost grenzen nicht aneinander
    r = c.post(f"{m}/teilflaechen/zusammenlegen/vorschau", headers=MARIA, json={"ids": [ids[0], ids[2]]})
    assert r.status_code == 422 and "grenzen nicht aneinander" in r.json()["detail"], r.text
    r = c.post(f"{m}/teilflaechen/zusammenlegen", headers=MARIA, json={"ids": [ids[0], ids[2]]})
    assert r.status_code == 422
    assert c.post(f"{m}/teilflaechen/zusammenlegen/vorschau", headers=MARIA, json={"ids": [ids[0]]}).status_code == 422
    # Mitte + Ost, danach West dazu → nur eine Teilfläche bliebe: die Gliederung wird aufgelöst
    assert c.post(f"{m}/teilflaechen/zusammenlegen", headers=MARIA, json={"ids": ids[1:]}).status_code == 200
    rest = [i for (i,) in sql(cfg, "SELECT id FROM pacht.teilflaeche WHERE alkis_gml_id = %s AND aktiv;", F104)]
    assert len(rest) == 2
    r = c.post(f"{m}/teilflaechen/zusammenlegen", headers=MARIA, json={"ids": rest})
    assert r.status_code == 200, r.text
    assert teilflaechen(cfg, F104) == []
    assert not c.get(f"{m}/gliederung", params={"gml_ids": F104}, headers=MARIA).json()["gegliedert"]


# --- Fall 22b: Reparaturen „auflösen“ (ohne Los) und „neu aufbauen“ (Lücke) -----------------------------------------

def test_reparieren_aufloesen_und_neu_aufbauen(umgebung):
    c, m, cfg = umgebung
    # Befund OHNE_LOS: Flst. 104 gegliedert, aber kein Los darauf → auflösen
    t = teile(c, m, [F104], [[[405075, 5755140], [405075, 5755310]]])
    assert c.post(f"{m}/gliederung/aufteilen", headers=MARIA, json={
        "gml_ids": [F104], "teile": zuordnen(t, [{"ziel": "unverpachtet"}] * 2)}).status_code == 200
    assert len(teilflaechen(cfg, F104)) == 2
    # Befund LÜCKE: eine Teilfläche von Flst. 102 schrumpft → neu aufbauen
    sql(cfg, """UPDATE pacht.teilflaeche SET geom = ST_Multi(ST_Buffer(geom, -5)) WHERE alkis_gml_id = %s
                AND pacht_flaeche_id = 3;""", F102)
    assert not lueckenlos(cfg, F102)
    r = c.post(f"{m}/gliederung/reparieren", headers=MARIA, json={"eintraege": [
        {"gml": F104, "aktion": "aufloesen"}, {"gml": F102, "aktion": "neu_aufbauen"}]})
    assert r.status_code == 200, r.text
    e = r.json()["ergebnisse"]
    assert e[0]["ok"] and e[1]["ok"] and r.json()["ok"] == 2, e
    assert teilflaechen(cfg, F104) == []
    assert sorted(t[1] for t in teilflaechen(cfg, F102)) == [2, 3] and lueckenlos(cfg, F102)
    # Grenzen der Reparatur: höchstens MAX_REPARATUR Flurstücke auf einmal, leere Liste abgewiesen
    viele = [{"gml": f"DEALKS{i:010d}", "aktion": "abgleichen"} for i in range(MAX_REPARATUR + 1)]
    assert c.post(f"{m}/gliederung/reparieren", headers=MARIA, json={"eintraege": viele}).status_code == 422
    assert c.post(f"{m}/gliederung/reparieren", headers=MARIA, json={"eintraege": []}).status_code == 422


# --- Fall 24: Weiterverpachten – die Teilfläche bleibt mit ihrem Namen --------------------------------------------

def test_weiterverpachten_behaelt_teilflaeche(umgebung):
    c, m, cfg = umgebung
    [(tid, name)] = sql(cfg, "SELECT id, bezeichnung FROM pacht.teilflaeche WHERE alkis_gml_id = %s AND aktiv "
                             "AND pacht_flaeche_id = 3;", F102)
    r = c.patch(f"{m}/teilflaechen/{tid}", headers=MARIA, json={"bezeichnung": "Uferwiese", "bemerkung": "am Bach"})
    assert r.status_code == 200, r.text
    r = c.post(f"{m}/pachtflaechen/3/vertrag-wechsel", headers=mit_grund(MARIA, "Pächterwechsel"),
               json={"ziel": "PV-2023-003", "weiterverpachten_zum": "2027-01-01"})
    assert r.status_code == 200, r.text
    neu = r.json()["pacht_flaeche_id"]
    # dieselbe Teilfläche (ID, Name, Bemerkung) gehört jetzt zum neuen Los
    assert sql(cfg, "SELECT id, bezeichnung, bemerkung FROM pacht.teilflaeche WHERE alkis_gml_id = %s AND aktiv "
                    "AND pacht_flaeche_id = %s;", F102, neu) == [(tid, "Uferwiese", "am Bach")]
    assert lueckenlos(cfg, F102)
    # das beendete Los lässt sich nicht mehr umhängen; derselbe Vertrag wird abgewiesen
    r = c.post(f"{m}/pachtflaechen/3/vertrag-wechsel", headers=mit_grund(MARIA), json={"ziel": "PV-2024-001"})
    assert r.status_code == 422 and "Beendete" in r.json()["detail"], r.text
    r = c.post(f"{m}/pachtflaechen/{neu}/vertrag-wechsel", headers=mit_grund(MARIA), json={"ziel": "PV-2023-003"})
    assert r.status_code == 422 and "anderen Vertrag" in r.json()["detail"], r.text
    r = c.post(f"{m}/pachtflaechen/{neu}/vertrag-wechsel", headers=mit_grund(MARIA), json={"ziel": "PV-9999-999"})
    assert r.status_code in (404, 422), r.text


# --- Fall 25: Aufteilen mit leer ausgehenden Losen, Prüfungen, überlagernde Nutzung ------------------------------

def test_aufteilen_leere_lose_und_pruefungen(umgebung):
    c, m, cfg = umgebung
    t = teile(c, m, [F102], [[[405300, 5754990], [405300, 5755210]]])  # 4 Teile: SW, SO, NW, NO (nach y, x)
    assert [x["flaeche_m2"] for x in t] == [8000, 8000, 12000, 12000]
    # neues Los ohne Vertrag, unbekanntes Los, kein Teil
    r = c.post(f"{m}/gliederung/vorschau", headers=MARIA, json={"gml_ids": [F102], "teile": zuordnen(t, [
        {"ziel": "neues_los"}, {"ziel": "unverpachtet"}, {"ziel": "unverpachtet"}, {"ziel": "unverpachtet"}])})
    assert r.status_code == 422 and "fehlt der Vertrag" in r.json()["detail"], r.text
    r = c.post(f"{m}/gliederung/vorschau", headers=MARIA, json={"gml_ids": [F102], "teile": zuordnen(t, [
        {"ziel": "los", "los_id": 999}, {"ziel": "unverpachtet"}, {"ziel": "unverpachtet"}, {"ziel": "unverpachtet"}])})
    assert r.status_code == 422 and "gibt es auf diesem Flurstück nicht" in r.json()["detail"], r.text
    r = c.post(f"{m}/gliederung/vorschau", headers=MARIA, json={"gml_ids": [F102], "teile": zuordnen(t, [
        {"ziel": "neues_los", "vertragsnummer": "PV-9999-999"}, *[{"ziel": "unverpachtet"}] * 3])})
    assert r.status_code in (404, 422), r.text
    assert c.post(f"{m}/gliederung/vorschau", headers=MARIA, json={"gml_ids": [F102], "teile": []}).status_code == 422

    # Los 2a bekommt keinen Teil → geht leer aus; Voreinstellung: beenden zum gewählten Datum
    ziele = [{"ziel": "los", "los_id": 2}, {"ziel": "unverpachtet"}, {"ziel": "unverpachtet"},
             {"ziel": "unverpachtet", "bezeichnung": "Brache"}]
    v = c.post(f"{m}/gliederung/vorschau", headers=MARIA, json={"gml_ids": [F102], "teile": zuordnen(t, ziele)}).json()
    assert [lo["id"] for lo in v["leere_lose"]] == [3] and v["leere_lose_aktion"] == "beenden", v
    daten = {"gml_ids": [F102], "teile": zuordnen(t, ziele), "beendet_am": "2026-12-31"}
    r = c.post(f"{m}/gliederung/aufteilen", headers=MARIA, json=daten)
    assert r.status_code == 422 and r.json()["begruendung_noetig"]
    r = c.post(f"{m}/gliederung/aufteilen", headers=mit_grund(MARIA, "Uferstreifen fällt weg"), json=daten)
    assert r.status_code == 200, r.text
    assert r.json()["beendet"] == [3], r.json()
    assert sql(cfg, "SELECT aktiv, beendet_am::text FROM pacht.pacht_flaeche WHERE id = 3;")[0] == (False, "2026-12-31")
    assert float(sql(cfg, "SELECT flaeche_gis_m2 FROM pacht.pacht_flaeche WHERE id = 2;")[0][0]) == 8000
    assert lueckenlos(cfg, F102)

    # Einstellung „löschen“: Los 1a geht beim Aufteilen von Flst. 101 leer aus und wird gelöscht
    sql(cfg, "INSERT INTO pacht.einstellung (schluessel, wert) VALUES ('aufteilung.leere_lose', 'loeschen') "
             "ON CONFLICT (schluessel) DO UPDATE SET wert = EXCLUDED.wert;")
    t101 = teile(c, m, [F101], [[[405100, 5754990], [405100, 5755160]]])
    daten = {"gml_ids": [F101], "teile": zuordnen(t101, [{"ziel": "unverpachtet"}] * 2)}
    v = c.post(f"{m}/gliederung/vorschau", headers=MARIA, json=daten).json()
    assert [lo["id"] for lo in v["leere_lose"]] == [1] and v["leere_lose_aktion"] == "loeschen", v
    r = c.post(f"{m}/gliederung/aufteilen", headers=mit_grund(MARIA, "Fläche zurück an die Gemeinde"), json=daten)
    assert r.status_code == 200, r.text
    assert sql(cfg, "SELECT count(*) FROM pacht.pacht_flaeche WHERE id = 1;")[0][0] == 0

    # überlagernde Nutzungsart (z. B. Ökokonto) zählt beim Aufteilen nicht als Los des Flurstücks
    sql(cfg, "UPDATE pacht.nutzungsart_katalog SET ueberlagernd = TRUE WHERE code = 'OEKOKONTO';")
    sql(cfg, """INSERT INTO pacht.pacht_flaeche (vertrag_id, los_bezeichnung, nutzungsart_code, geom)
                VALUES (3, 'Ökokonto über 102 (Test)', 'OEKOKONTO', ST_Multi(ST_GeomFromText(
                  'POLYGON((405200 5755000,405400 5755000,405400 5755200,405200 5755200,405200 5755000))', 25832)));""")
    lose = c.get(f"{m}/gliederung", params={"gml_ids": F102}, headers=MARIA).json()["lose"]
    assert [lo["id"] for lo in lose] == [2], lose
    assert c.get(f"{m}/doppelverpachtungen", headers=MARIA).json() == []


# --- Fall 25b: Gebiet aus mehreren Flurstücken gemeinsam aufteilen ------------------------------------------------

def test_gemeinsam_aufteilen(umgebung):
    c, m, cfg = umgebung
    gebiet = [F101, F104]
    # zu viele Flurstücke
    viele = [f"DEALKS{i:010d}" for i in range(31)]
    r = c.post(f"{m}/gliederung/teile", headers=MARIA, json={"gml_ids": viele, "linien": []})
    assert r.status_code == 422 and "Höchstens 30" in r.json()["detail"], r.text
    # eine Linie quer über beide Flurstücke (x = 405100), ohne die vorhandenen Kanten (Los 1a deckt Flst. 101 ganz,
    # seine Kanten wären schon die Flurstücksgrenze): 2 Teile; mit Flurstücksgrenzen als zusätzlichem Schnitt 4
    linie = [[[405100, 5754990], [405100, 5755310]]]
    ohne = teile(c, m, gebiet, linie, mit_gliederung=False)
    mit = teile(c, m, gebiet, linie, mit_gliederung=False, flurstuecksgrenzen=True)
    assert (len(ohne), len(mit)) == (2, 4)
    assert round(sum(x["flaeche_m2"] for x in ohne)) == round(sum(x["flaeche_m2"] for x in mit)) == 52500
    # West bleibt bei Los 1a (wächst nach Flst. 104), Ost wird ein neues Los über beide Flurstücke (PV-2023-003)
    def x_min(teil):
        return min(p[0] for poly in teil["geometrie"]["coordinates"] for ring in poly for p in ring)
    west = min(ohne, key=x_min)
    ziele = [{"ziel": "los", "los_id": 1} if x is west else {"ziel": "neues_los", "vertragsnummer": "PV-2023-003",
                                                             "bezeichnung": "Los 3c - Ostteil"} for x in ohne]
    assert len(ohne) == 2
    daten = {"gml_ids": gebiet, "teile": zuordnen(ohne, ziele)}
    v = c.post(f"{m}/gliederung/vorschau", headers=MARIA, json=daten)
    assert v.status_code == 200, v.text
    r = c.post(f"{m}/gliederung/aufteilen", headers=mit_grund(MARIA, "Ostteil an Westhoff"), json=daten)
    assert r.status_code == 200, r.text
    [neu] = r.json()["neue_lose"]
    flst = sorted(g for (g,) in sql(cfg, "SELECT trim(alkis_gml_id) FROM pacht.pacht_flurstueck_ref "
                                         "WHERE pacht_flaeche_id = %s;", neu))
    assert flst == sorted(gebiet), flst
    # Gliederung je Flurstück, jeweils lückenlos
    for g in gebiet:
        assert len(teilflaechen(cfg, g)) == 2 and lueckenlos(cfg, g), g


# --- Fall 26: Lageplan je Flurstück – überlappende Lose einmal, beendete entfallen --------------------------------

def test_lageplan_flaeche_je_flurstueck(umgebung):
    c, m, cfg = umgebung
    sql(cfg, "INSERT INTO pacht.einstellung (schluessel, wert) VALUES ('lageplan.inhalt', 'FLURSTUECKE') "
             "ON CONFLICT (schluessel) DO UPDATE SET wert = EXCLUDED.wert;")
    # zweites Los desselben Vertrags überlappt Los 1a auf Flst. 101 (Westhälfte) – zählt nur einmal
    sql(cfg, """INSERT INTO pacht.pacht_flaeche (vertrag_id, los_bezeichnung, nutzungsart_code, geom)
                VALUES (1, 'Los 1x - Überlappung (Test)', 'OEKOKONTO', ST_Multi(ST_GeomFromText(
                  'POLYGON((405000 5755000,405100 5755000,405100 5755150,405000 5755150,405000 5755000))', 25832)));""")
    svg = c.get(f"{m}/vertraege/PV-2024-001/lageplan/blatt/1.svg", headers=MARIA).text
    assert "Flst. 101, Fläche: 30000 m²" in svg and "Flst. 102, Fläche: 24000 m²" in svg
    # beendetes Los entfällt: Los 1b beenden → Flst. 102 steht nicht mehr im Lageplan
    r = c.post(f"{m}/pachtflaechen/status", headers=mit_grund(MARIA), json={"ids": [2], "aktion": "beenden"})
    assert r.status_code == 200, r.text
    u = c.get(f"{m}/vertraege/PV-2024-001/lageplan", headers=MARIA).json()
    assert u["blaetter"][0]["eintraege"] == ["Flst. 101"], u
    svg = c.get(f"{m}/vertraege/PV-2024-001/lageplan/blatt/1.svg", headers=MARIA).text
    assert "Flst. 102, Fläche" not in svg
    # im Modus „Pachtflächen“ ebenso: nur aktive Lose
    sql(cfg, "UPDATE pacht.einstellung SET wert = 'PACHTFLAECHEN' WHERE schluessel = 'lageplan.inhalt';")
    eintraege = c.get(f"{m}/vertraege/PV-2024-001/lageplan", headers=MARIA).json()["blaetter"][0]["eintraege"]
    assert not any("Los 1b" in e for e in eintraege), eintraege


# --- Fall 27: Verschmelzen – Nachbarschaft, führendes Los, Fuge, Gliederung, ungeteiltes Flurstück ----------------

def test_verschmelzen_randfaelle(umgebung):
    c, m, cfg = umgebung
    # nicht aneinandergrenzend: Los 1a (Flst. 101) und ein Los desselben Vertrags auf Flst. 103/3
    sql(cfg, """INSERT INTO pacht.pacht_flaeche (vertrag_id, los_bezeichnung, nutzungsart_code, geom)
                VALUES (1, 'Los 1z - abseits (Test)', 'ACKER', ST_Multi(ST_GeomFromText(
                  'POLYGON((405540 5755020,405580 5755020,405580 5755060,405540 5755060,405540 5755020))', 25832)));""")
    abseits = sql(cfg, "SELECT id FROM pacht.pacht_flaeche WHERE los_bezeichnung = 'Los 1z - abseits (Test)';")[0][0]
    r = c.post(f"{m}/pachtflaechen/verschmelzen/vorschau", headers=MARIA, json={"ids": [1, abseits]})
    assert r.status_code == 422 and "grenzen nicht aneinander" in r.json()["detail"], r.text
    # führendes Los muss eines der gewählten sein
    r = c.post(f"{m}/pachtflaechen/verschmelzen", headers=mit_grund(MARIA), json={"ids": [1, 2], "fuehrend_id": 4})
    assert r.status_code == 422 and "führende Los" in r.json()["detail"], r.text
    # beendete Lose nicht
    assert c.post(f"{m}/pachtflaechen/status", headers=mit_grund(MARIA),
                  json={"ids": [abseits], "aktion": "beenden"}).status_code == 200
    r = c.post(f"{m}/pachtflaechen/verschmelzen/vorschau", headers=MARIA, json={"ids": [1, abseits]})
    assert r.status_code == 422 and "Beendete" in r.json()["detail"], r.text

    # Los 2a als Korrektur zu PV-2024-001, dann 1b + 2a verschmelzen → Flst. 102 wieder ungeteilt
    r = c.post(f"{m}/pachtflaechen/3/vertrag-wechsel", headers=mit_grund(MARIA, "falsch erfasst"),
               json={"ziel": "PV-2024-001"})
    assert r.status_code == 200, r.text
    r = c.post(f"{m}/pachtflaechen/verschmelzen", headers=mit_grund(MARIA, "ein Schlag"),
               json={"ids": [2, 3], "fuehrend_id": 2})
    assert r.status_code == 200, r.text
    assert r.json()["geloescht"] == [3] and r.json()["flaeche_m2"] == 40000
    # Fuge geschlossen: ein einziges Polygon über das ganze Flurstück
    assert sql(cfg, "SELECT ST_NumGeometries(geom), round(ST_Area(geom)) FROM pacht.pacht_flaeche WHERE id = 2;")[0] \
        == (1, 40000)
    assert teilflaechen(cfg, F102) == []  # ungeteiltes Flurstück: Gliederung aufgelöst
    # Protokoll: Zuschnitt des führenden Loses und das aufgegangene Los, beide mit dem Grund
    eintraege = sql(cfg, """SELECT los_bezeichnung, ereignis_typ FROM pacht.fortfuehrung_historie
                             WHERE bemerkung LIKE 'ein Schlag%%' ORDER BY id;""")
    assert {e[0] for e in eintraege} >= {"Los 1b - Mittelacker Süd (Teilfläche Flst. 102)",
                                         "Los 2a - Uferwiese Nord (Teilfläche Flst. 102)"}, eintraege
