"""
Abnahme Phase 3 (#343): Paralleltest Plugin ↔ Web-Anwendung für die Geometriewerkzeuge.

Zwei Wegwerf-Mandanten aus demselben Demobestand. Auf dem einen arbeitet das **Plugin** über seine eigenen Fachdienste
(DatabaseManager, PachtRepository, FlaechenProtokollService, PachtflaecheStatusService, GliederungService), auf dem
anderen die **Web-API** – jeweils dieselbe Folge von Schritten:

 1. Pachtfläche aus einem ganzen Flurstück anlegen
 2. gemeinsame Grenze zweier Lose verschieben (im Plugin: beide Umrisse setzen)
 3. Umriss eines Loses ändern
 4. Losangaben ändern
 5. Los beenden und wieder aktivieren
 6. Flurstück aufteilen (Teile neu zuordnen, neues Los, unverpachteter Rest)
 7. angrenzende Lose verschmelzen
 8. Los einem anderen Vertrag zuordnen (Korrektur)
 9. (#390) Gebiet aus zwei angrenzenden Flurstücken aufteilen: ein Teil über die Flurstücksgrenze hinweg wird ein neues
    Los des Vertrags (wie aus „Pachtfläche anlegen“ → „Teil davon als Pachtlos“), der Rest geht an ein vorhandenes Los

Danach müssen beide Datenbanken übereinstimmen („Fingerabdruck“): Lose mit Vertrag, Status, Fläche, Pachtzins und
Umriss (symmetrische Differenz unter 0,01 m²), Flurstücksbezüge mit Anteilen, Gliederung der Flurstücke, Flächenprotokoll, Pauschalpacht und
Jahresfläche der Verträge sowie die Vorgänge (Objekt, Aktion, Begründung). Akteur und Quelle unterscheiden sich
gewollt (Plugin bzw. „Web …“); die Prüfsummenkette ist auf beiden Seiten gültig.
"""
import dataclasses
import json
from contextlib import ExitStack
from urllib.parse import quote

import psycopg2
import pytest
from fastapi.testclient import TestClient

from pachtkern import gliederung as gl
from pachtkern.db import DatabaseManager
from pachtkern.flaechen_protokoll import FlaechenProtokollService
from pachtkern.pachtflaeche_status import PachtflaecheStatusService
from pachtkern.repository import PachtRepository
from pachtserver.config import Einstellungen
from pachtserver.main import create_app

import tokens
import wegwerf

pytestmark = pytest.mark.skipif(not wegwerf.VORHANDEN, reason="keine Eigentümer-Zugangsdaten (PACHT_ADMIN_*)")
MARIA = tokens.kopf()
AKTEUR = "Maria Muster (m.muster)"
F101, F102, F104 = "DEALKS0000000101", "DEALKS0000000102", "DEALKS0000000104"
QUELLE = "QGIS (Paralleltest)"


def rechteck_wkt(x1, y1, x2, y2):
    return f"POLYGON(({x1} {y1},{x2} {y1},{x2} {y2},{x1} {y2},{x1} {y1}))"


def rechteck(x1, y1, x2, y2):
    return {"type": "Polygon", "coordinates": [[[x1, y1], [x2, y1], [x2, y2], [x1, y2], [x1, y1]]]}


def grund(text):
    return {**MARIA, "X-Pacht-Begruendung": quote(text)}


def sql(cfg, text, *werte):
    conn = psycopg2.connect(host=cfg.host, port=cfg.port, dbname=cfg.database, user=cfg.user, password=cfg.password)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute(text, werte)
        erg = cur.fetchall() if cur.description else None
    conn.close()
    return erg


def fingerabdruck(cfg, ab_aktion: int) -> dict:
    """Alles, was die Geometriewerkzeuge verändern – ohne Zeitpunkte, Akteur und Quelle."""
    def q(text, *w):
        return [tuple(float(x) if hasattr(x, "is_finite") else x for x in r) for r in sql(cfg, text, *w)]
    return {
        "lose": q("""SELECT pf.id, v.vertragsnummer, pf.los_bezeichnung, pf.aktiv, pf.nutzungsart_code, pf.auflagen,
                            round(pf.flaeche_gis_m2::numeric, 1), pf.pachtzins_berechnet_eur, pf.ist_teilflaeche,
                            round(ST_Area(pf.geom)::numeric, 0)
                     FROM pacht.pacht_flaeche pf JOIN pacht.vertrag v ON v.id = pf.vertrag_id ORDER BY pf.id;"""),
        "bezuege": q("""SELECT pacht_flaeche_id, trim(alkis_gml_id), status_zuordnung, round(anteil_prozent::numeric, 1),
                               round(flaeche_schnitt_gis_m2::numeric, 0), ist_teilflaeche_von_fs
                        FROM pacht.pacht_flurstueck_ref ORDER BY pacht_flaeche_id, alkis_gml_id, status_zuordnung;"""),
        "gliederung": q("""SELECT trim(alkis_gml_id), bezeichnung, aktiv, pacht_flaeche_id, round(ST_Area(geom)::numeric, 0)
                           FROM pacht.teilflaeche ORDER BY alkis_gml_id, round(ST_Area(geom)::numeric, 0), bezeichnung;"""),
        "protokoll": q("""SELECT pacht_flaeche_id, ereignis_typ, round(alt_flaeche_m2::numeric, 0),
                                 round(neu_flaeche_m2::numeric, 0), bemerkung
                          FROM pacht.fortfuehrung_historie ORDER BY pacht_flaeche_id, id;"""),
        "umrisse": dict(sql(cfg, "SELECT id, ST_AsText(geom) FROM pacht.pacht_flaeche ORDER BY id;")),
        "vertraege": q("""SELECT vertragsnummer, pachtzins_pauschal_eur FROM pacht.vertrag ORDER BY id;"""),
        "vorgaenge": q("""SELECT v.objekt_art, v.objekt_schluessel, a.aktion, a.grund FROM pacht.vorgang_aktion a
                          JOIN pacht.vorgang v ON v.id = a.vorgang_id WHERE a.id > %s ORDER BY a.id;""", ab_aktion),
    }


class Plugin:
    """Das Plugin am Arbeitsplatz: eigener DatabaseManager, Quelle „QGIS (Paralleltest)“."""

    def __init__(self, cfg):
        self.db = DatabaseManager(cfg)

    def mit(self, f, *a, **k):
        with self.db.sitzung(quelle=QUELLE):
            return f(*a, **k)


@pytest.fixture(scope="module")
def zwei():
    """(Plugin-Seite, Web-Seite): zwei Mandanten aus demselben Demobestand."""
    with ExitStack() as stapel:
        _, cfg_plugin = stapel.enter_context(wegwerf.wegwerf_mandant())
        kennung, cfg_web = stapel.enter_context(wegwerf.wegwerf_mandant())
        e = dataclasses.replace(Einstellungen.aus_umgebung(), umgebung="test")
        c = stapel.enter_context(TestClient(create_app(e, anmeldung=tokens.anmeldung())))
        yield cfg_plugin, (c, f"/api/m/{kennung}", cfg_web)


def test_gleicher_ausgangsstand(zwei):
    cfg_p, (_, _, cfg_w) = zwei
    assert fingerabdruck(cfg_p, 0)["lose"] == fingerabdruck(cfg_w, 0)["lose"]


def test_geometriewerkzeuge_wie_im_plugin(zwei):
    cfg_p, (c, m, cfg_w) = zwei
    p = Plugin(cfg_p)
    repo, fp = PachtRepository(p.db), FlaechenProtokollService(p.db)
    status, gls = PachtflaecheStatusService(p.db), gl.GliederungService(p.db)
    start = {cfg.database: sql(cfg, "SELECT coalesce(max(id), 0) FROM pacht.vorgang_aktion;")[0][0] for cfg in (cfg_p, cfg_w)}
    assert start[cfg_p.database] == start[cfg_w.database]

    # 1 Pachtfläche aus ganzem Flurstück anlegen
    r = c.post(f"{m}/vertraege/PV-2024-001/pachtflaechen", headers=grund("Pachtantrag vom 1.11."),
               json={"daten": {"los_bezeichnung": "Los 1c - Nordwiese", "nutzungsart_code": "GRUENLAND",
                               "flurstueck_gml_ids": [F104]}})
    assert r.status_code == 201, r.text
    neu = r.json()["id"]
    preis = float(sql(cfg_w, "SELECT preis_pro_einheit_eur FROM pacht.pacht_flaeche WHERE id = %s;", neu)[0][0])
    with p.db.sitzung(quelle=QUELLE, grund="Pachtantrag vom 1.11."):
        assert repo.create_pacht_flaechen_from_alkis([{
            "vertrag_id": 1, "los_bezeichnung": "Los 1c - Nordwiese", "nutzungsart_code": "GRUENLAND",
            "preis_pro_einheit_eur": preis, "flurstueck_gml_ids": [F104]}])[0] == neu

    # 2 gemeinsame Grenze Los 1b (2) / Los 2a (3) 10 m nach Norden – im Plugin: beide Umrisse setzen
    n = {x["id"]: x for x in c.get(f"{m}/pachtflaechen/2/nachbarn", headers=MARIA).json()}
    r = c.post(f"{m}/pachtflaechen/2/grenze", headers=grund("Grenze nach Vermessung"),
               json={"nachbar_id": 3, "geometrie": rechteck(405200, 5755000, 405400, 5755130),
                     "version": c.get(f"{m}/pachtflaechen/2", headers=MARIA).json()["version"],
                     "nachbar_version": n[3]["version"]})
    assert r.status_code == 200, r.text
    p.mit(fp.geometrie_aendern, 3, rechteck_wkt(405200, 5755130, 405400, 5755200), grund="Grenze nach Vermessung",
          bearbeiter=AKTEUR)  # zuerst die kleiner werdende Fläche – wie die Web-Anwendung
    p.mit(fp.geometrie_aendern, 2, rechteck_wkt(405200, 5755000, 405400, 5755130), grund="Grenze nach Vermessung",
          bearbeiter=AKTEUR)

    # 3 Umriss des neuen Loses: Westrand 10 m zurücknehmen (aus dem Umriss der Web-Seite berechnet)
    [(wkt_neu,)] = sql(cfg_w, """SELECT ST_AsText(ST_Intersection(geom, ST_MakeEnvelope(ST_XMin(geom) + 10, ST_YMin(geom),
                                    ST_XMax(geom), ST_YMax(geom), 25832))) FROM pacht.pacht_flaeche WHERE id = %s;""", neu)
    [(geojson,)] = sql(cfg_w, "SELECT ST_AsGeoJSON(ST_GeomFromText(%s, 25832), 6);", wkt_neu)
    stand = c.get(f"{m}/pachtflaechen/{neu}", headers=MARIA).json()
    r = c.patch(f"{m}/pachtflaechen/{neu}", headers=grund("Weg ausgespart"),
                json={"version": stand["version"], "geometrie": json.loads(geojson)})
    assert r.status_code == 200, r.text
    p.mit(fp.geometrie_aendern, neu, wkt_neu, grund="Weg ausgespart", bearbeiter=AKTEUR)

    # 4 Losangaben
    stand = c.get(f"{m}/pachtflaechen/1", headers=MARIA).json()
    r = c.patch(f"{m}/pachtflaechen/1", headers=grund("Auflage aus Bescheid"), json={"version": stand["version"],
                "angaben": {"los_bezeichnung": "Los 1a - Westacker", "nutzungsart_code": stand["angaben"]["nutzungsart_code"],
                            "auflagen": "5 m Gewässerrandstreifen"}})
    assert r.status_code == 200, r.text
    p.mit(status.angaben_aendern, 1, "Los 1a - Westacker", stand["angaben"]["nutzungsart_code"],
          "5 m Gewässerrandstreifen", "Auflage aus Bescheid", bearbeiter=AKTEUR)

    # 5 beenden und wieder aktivieren
    for aktion, text in (("beenden", "Kündigung"), ("reaktivieren", "Kündigung zurückgenommen")):
        r = c.post(f"{m}/pachtflaechen/status", headers=grund(text), json={"ids": [4], "aktion": aktion})
        assert r.status_code == 200, (aktion, r.text)
        p.mit(status.ausfuehren, [4], aktion, text, bearbeiter=AKTEUR)

    # 6 Flurstück 102 aufteilen: Linie x = 405300 → vier Teile; Südwest bleibt Los 1b, Nordwest Los 2a,
    #   Südost wird ein neues Los am Vertrag PV-2023-003, Nordost bleibt unverpachtet
    linie = "LINESTRING(405300 5754990, 405300 5755210)"
    r = c.post(f"{m}/gliederung/teile", headers=MARIA, json={"gml_ids": [F102], "linien": [[[405300, 5754990], [405300, 5755210]]]})
    assert r.status_code == 200, r.text
    teile_web = r.json()["teile"]
    teile_plugin = p.mit(gls.teile_bilden, F102, [linie])
    assert sorted(round(float(t["flaeche_m2"])) for t in teile_web) == sorted(round(float(t["flaeche_m2"])) for t in teile_plugin)

    def ziel(wkt_text):
        x, y = (float(v) for v in sql(cfg_w, "SELECT ST_X(c), ST_Y(c) FROM ST_Centroid(ST_GeomFromText(%s, 25832)) c;",
                                       wkt_text)[0])
        sued, west = y < 5755130, x < 405300
        if west:
            return {"ziel": gl.LOS, "los_id": 2 if sued else 3}
        return ({"ziel": gl.NEUES_LOS, "vertragsnummer": "PV-2023-003", "vertrag_id": 3, "bezeichnung": "Los 3b - Südost"}
                if sued else {"ziel": gl.NICHT_VERPACHTET, "bezeichnung": "Uferstreifen"})

    vorlage = {"nutzungsart_code": "ACKER", "preis_pro_einheit_eur": 0}
    web_teile = [{"nr": t["nr"], "wkt": t["wkt"], "flaeche_m2": t["flaeche_m2"],
                  **{k: v for k, v in ziel(t["wkt"]).items() if k != "vertrag_id"}} for t in teile_web]
    r = c.post(f"{m}/gliederung/aufteilen", headers=grund("Hofstelle abgeteilt"),
               json={"gml_ids": [F102], "teile": web_teile, "vorlage": vorlage})
    assert r.status_code == 200, r.text
    preis = float(sql(cfg_w, "SELECT preis_pro_einheit_eur FROM pacht.pacht_flaeche WHERE los_bezeichnung = 'Los 3b - Südost';")[0][0])
    from pachtkern.dokumente import StammdatenService
    plugin_teile = []
    for t in teile_plugin:
        z = ziel(t["wkt"])
        z.pop("vertragsnummer", None)
        plugin_teile.append({"nr": t["nr"], "wkt": t["wkt"], "flaeche_m2": float(t["flaeche_m2"]), **z,
                             "bezeichnung": z.get("bezeichnung", "")})
    p.mit(gls.aufteilen, F102, plugin_teile, {"nutzungsart_code": "ACKER", "preis_pro_einheit_eur": preis},
          leere_lose=StammdatenService(p.db).leere_lose_aktion(), bearbeiter=AKTEUR, grund="Hofstelle abgeteilt",
          pacht_neu={}, beendet_am=None)

    # 7 angrenzende Lose verschmelzen: Los 1a (Flst. 101) und der Rest von Los 1b
    r = c.post(f"{m}/pachtflaechen/verschmelzen", headers=grund("ein Schlag"), json={"ids": [1, 2], "fuehrend_id": 1})
    assert r.status_code == 200, r.text
    p.mit(status.verschmelzen, [1, 2], 1, "ein Schlag", bearbeiter=AKTEUR)

    # 8 neues Los 1c einem anderen Vertrag zuordnen (Korrektur)
    r = c.post(f"{m}/pachtflaechen/{neu}/vertrag-wechsel", headers=grund("falsch erfasst"), json={"ziel": "PV-2025-002"})
    assert r.status_code == 200, r.text
    p.mit(status.vertrag_wechseln, neu, 2, "falsch erfasst", bearbeiter=AKTEUR)

    vergleichen(cfg_p, cfg_w, start, mindestens=10)


def vergleichen(cfg_p, cfg_w, start: dict, mindestens: int):
    """Beide Datenbanken stimmen seit `start` überein; Prüfspur je Seite (Akteur, Quelle, Kette)."""
    plugin, web = fingerabdruck(cfg_p, start[cfg_p.database]), fingerabdruck(cfg_w, start[cfg_w.database])
    # Umrisse geometrisch: Stützpunkte dürfen anders beginnen oder laufen, die Fläche muss gleich sein (< 0,01 m²)
    assert plugin.pop("umrisse").keys() == (umrisse_web := web.pop("umrisse")).keys()
    for fid, wkt_p in fingerabdruck(cfg_p, 0)["umrisse"].items():
        [(abweichung,)] = sql(cfg_w, "SELECT ST_Area(ST_SymDifference(ST_GeomFromText(%s, 25832), ST_GeomFromText(%s, 25832)));",
                              wkt_p, umrisse_web[fid])
        assert abweichung < 0.01, (fid, abweichung)
    for teil in plugin:
        assert plugin[teil] == web[teil], (teil, [x for x in plugin[teil] if x not in web[teil]],
                                           [x for x in web[teil] if x not in plugin[teil]])
    assert len(web["vorgaenge"]) >= mindestens and len(web["protokoll"]) > 0
    # Prüfspur: Akteur und Quelle je Seite, Kette gültig
    # (im Plugin nennt „Flurstück aufteilen“ sich selbst als Quelle, die übrigen Dienste die Sitzung „QGIS …“)
    for cfg, web in ((cfg_p, False), (cfg_w, True)):
        assert sql(cfg, "SELECT count(*) FROM pacht.fn_vorgang_pruefen();")[0][0] == 0
        quellen = {q for (q,) in sql(cfg, "SELECT DISTINCT quelle FROM pacht.vorgang_aktion WHERE id > %s;",
                                     start[cfg.database])}
        assert quellen and all(q.startswith("Web") == web for q in quellen), quellen
        akteure = {a for (a,) in sql(cfg, "SELECT DISTINCT akteur FROM pacht.vorgang_aktion WHERE id > %s;",
                                     start[cfg.database])}
        assert all(a for a in akteure), akteure


def test_gebiet_aufteilen_wie_im_plugin(zwei):
    """9 (#390): Flst. 101 (Los 1a, reicht seit dem Verschmelzen auf 102) und Flst. 104 (Los 1c, inzwischen PV-2025-002)
    gemeinsam aufteilen – Linie x = 405100 über beide Flurstücke, ohne die vorhandenen Grenzen: der Westteil
    (über die Flurstücksgrenze hinweg) wird ein neues Los in PV-2024-001, der Ostteil geht an Los 1c."""
    from pachtkern.dokumente import StammdatenService
    cfg_p, (c, m, cfg_w) = zwei
    p = Plugin(cfg_p)
    gls = gl.GliederungService(p.db)
    start = {cfg.database: sql(cfg, "SELECT coalesce(max(id), 0) FROM pacht.vorgang_aktion;")[0][0] for cfg in (cfg_p, cfg_w)}
    [(los_1c,)] = sql(cfg_w, "SELECT id FROM pacht.pacht_flaeche WHERE los_bezeichnung = 'Los 1c - Nordwiese';")
    gebiet = [F101, F104]
    z = c.get(f"{m}/gliederung/zusammenhang", headers=MARIA, params={"gml_ids": ",".join(gebiet)}).json()
    assert z["zusammenhaengend"], z

    linie = [[405100, 5754990], [405100, 5755310]]
    r = c.post(f"{m}/gliederung/teile", headers=MARIA, json={"gml_ids": gebiet, "linien": [linie], "mit_gliederung": False})
    assert r.status_code == 200, r.text
    teile_web = r.json()["teile"]
    teile_plugin = p.mit(gls.teile_bilden, gebiet, ["LINESTRING(405100 5754990, 405100 5755310)"], mit_gliederung=False)
    assert sorted(round(float(t["flaeche_m2"])) for t in teile_web) == sorted(
        round(float(t["flaeche_m2"])) for t in teile_plugin) == [22500, 30000]  # West 100 × 300 m, Ost als „L“

    def ziel(wkt_text):
        [(x,)] = sql(cfg_w, "SELECT ST_X(ST_Centroid(ST_GeomFromText(%s, 25832)));", wkt_text)
        if float(x) < 405100:
            return {"ziel": gl.NEUES_LOS, "vertragsnummer": "PV-2024-001", "vertrag_id": 1,
                    "bezeichnung": "Los 1d - Westteil"}
        return {"ziel": gl.LOS, "los_id": los_1c}

    web_teile = [{"nr": t["nr"], "wkt": t["wkt"], "flaeche_m2": t["flaeche_m2"],
                  **{k: v for k, v in ziel(t["wkt"]).items() if k != "vertrag_id"}} for t in teile_web]
    v = c.post(f"{m}/gliederung/vorschau", headers=MARIA, json={"gml_ids": gebiet, "teile": web_teile}).json()
    neu = [lo for x in v["vertraege"] for lo in x["lose"] if lo["art"] == "neu"]
    assert [(lo["los_bezeichnung"], round(lo["nachher_m2"])) for lo in neu] == [("Los 1d - Westteil", 30000)], v
    r = c.post(f"{m}/gliederung/aufteilen", headers=grund("Westteil neu verpachtet"),
               json={"gml_ids": gebiet, "teile": web_teile, "vorlage": {"nutzungsart_code": "GRUENLAND"}})
    assert r.status_code == 200, r.text
    [(preis,)] = sql(cfg_w, "SELECT preis_pro_einheit_eur FROM pacht.pacht_flaeche WHERE los_bezeichnung = 'Los 1d - Westteil';")
    plugin_teile = []
    for t in teile_plugin:
        zz = ziel(t["wkt"])
        zz.pop("vertragsnummer", None)
        plugin_teile.append({"nr": t["nr"], "wkt": t["wkt"], "flaeche_m2": float(t["flaeche_m2"]), **zz,
                             "bezeichnung": zz.get("bezeichnung", "")})
    p.mit(gls.aufteilen, gebiet, plugin_teile, {"nutzungsart_code": "GRUENLAND", "preis_pro_einheit_eur": float(preis)},
          leere_lose=StammdatenService(p.db).leere_lose_aktion(), bearbeiter=AKTEUR, grund="Westteil neu verpachtet",
          pacht_neu={}, beendet_am=None)

    # das neue Los liegt auf beiden Flurstücken
    bezuege = sql(cfg_w, """SELECT trim(r.alkis_gml_id), round(r.flaeche_schnitt_gis_m2::numeric) FROM pacht.pacht_flurstueck_ref r
                            JOIN pacht.pacht_flaeche pf ON pf.id = r.pacht_flaeche_id
                            WHERE pf.los_bezeichnung = 'Los 1d - Westteil' AND r.status_zuordnung = 'AKTIV' ORDER BY 1;""")
    assert [(g, int(f)) for g, f in bezuege] == [(F101, 15000), (F104, 15000)]
    vergleichen(cfg_p, cfg_w, start, mindestens=2)
