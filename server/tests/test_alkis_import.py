"""
ALKIS-Import aus NAS (Phase 4.3, #369) über API und Worker auf einem Wegwerf-Mandanten, mit erfundenen NAS-Dateien
aus dem Demobestand (scripts/demo_nas.py → server/tests/daten/alkis_musterstadt*.xml):

- Rundlauf: der aktuelle Stand als NAS eingespielt → ALKIS-Bestand unverändert, Fachdaten unberührt
- Fortführung: Flst. 102 geteilt, Flst. 104 mit Kreisbogen – der Prüflauf nennt neue, entfallene und fortgeführte
  Flurstücke und die betroffenen Lose; nach dem Import sind sie offene Fortführungen
- Rechte: nur Mandantenadministration; der Worker arbeitet mit der Rolle pacht_bestand
"""
import dataclasses
import os
from pathlib import Path

import psycopg2
import pytest
from fastapi.testclient import TestClient

from pachtserver.config import Einstellungen
from pachtserver.main import create_app
from pachtserver.mandanten import Mandantenverzeichnis
from pachtserver.worker import Worker

import tokens
import wegwerf

pytestmark = [
    pytest.mark.skipif(not wegwerf.VORHANDEN, reason="keine Eigentümer-Zugangsdaten (PACHT_ADMIN_*)"),
    pytest.mark.skipif(not os.environ.get("PACHT_BESTAND_DB_USER"), reason="kein Benutzer für Bestandsaufgaben"),
]
DATEN = Path(__file__).parent / "daten"
MARIA = tokens.kopf()
FACH = tokens.kopf(benutzer="v.fach", name="Vera Fach", rollen=("fachadministration",))
MANDA = tokens.kopf(benutzer="m.mandant", name="Manda Mandant", rollen=("mandantenadministration",))


def sql(cfg, text, *werte):
    conn = psycopg2.connect(host=cfg.host, port=cfg.port, dbname=cfg.database, user=cfg.user, password=cfg.password)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute(text, werte)
        erg = cur.fetchall() if cur.description else None
    conn.close()
    return erg


@pytest.fixture(scope="module")
def umgebung():
    with wegwerf.wegwerf_mandant() as (kennung, cfg):
        e = dataclasses.replace(Einstellungen.aus_umgebung(), umgebung="test")
        with TestClient(create_app(e, anmeldung=tokens.anmeldung())) as c:
            yield c, kennung, cfg


def worker_ausfuehren(c, kennung, auftrag):
    v = Mandantenverzeichnis(os.environ["PACHT_STEUER_DSN"], os.environ["PACHT_APP_DB_USER"],
                             os.environ["PACHT_APP_DB_PASSWORT"])
    try:
        w, mand = Worker(v, name="test-worker", frist_s=1), v.mandant(kennung)
        w.ausfuehren(mand, w._naechster(mand))
    finally:
        v.schliessen()
    return c.get(f"/api/m/{kennung}/auftraege/{auftrag['id']}", headers=MANDA).json()


def alkis(cfg):
    return sql(cfg, """SELECT trim(gml_id), flurstueckskennzeichen, amtlicheflaeche::text, round(ST_Area(wkb_geometry)),
                              eigentuemer_cache, nutzungsarten_cache
                       FROM public.ax_flurstueck WHERE endet IS NULL ORDER BY 1;""")


def fachdaten(cfg):
    return sql(cfg, """SELECT (SELECT count(*) FROM pacht.vertrag), (SELECT count(*) FROM pacht.pacht_flaeche),
                              (SELECT count(*) FROM pacht.pacht_flurstueck_ref), (SELECT count(*) FROM pacht.partei),
                              (SELECT md5(string_agg(ST_AsText(geom), ',' ORDER BY id)) FROM pacht.pacht_flaeche);""")[0]


def pruefen(c, kennung, datei):
    m = f"/api/m/{kennung}"
    r = c.post(f"{m}/import/alkis/datei?dateiname={datei}", headers=MANDA, content=(DATEN / datei).read_bytes())
    assert r.status_code == 200, r.text
    r = c.post(f"{m}/import/alkis/pruefen", headers=MANDA, json={"datei_id": r.json()["datei_id"]})
    assert r.status_code == 202, r.text
    a = worker_ausfuehren(c, kennung, r.json())
    assert a["status"] == "fertig", a.get("fehler")
    return a


def importieren(c, kennung, pruefung):
    r = c.post(f"/api/m/{kennung}/import/alkis/import", headers=MANDA, json={"pruef_auftrag_id": pruefung["id"]})
    assert r.status_code == 202, r.text
    a = worker_ausfuehren(c, kennung, r.json())
    assert a["status"] == "fertig", a.get("fehler")
    return a["ergebnis"]


def test_rechte(umgebung):
    c, kennung, _ = umgebung
    m = f"/api/m/{kennung}"
    inhalt = (DATEN / "alkis_musterstadt.xml").read_bytes()
    for kopf in (MARIA, FACH):
        assert c.post(f"{m}/import/alkis/datei?dateiname=a.xml", headers=kopf, content=inhalt).status_code == 403
    r = c.post(f"{m}/import/alkis/datei?dateiname=a.xml", headers=MANDA, content=b"<xml>kein ALKIS</xml>")
    assert r.status_code == 422 and "NAS" in r.json()["detail"]
    r = c.post(f"{m}/import/alkis/datei?dateiname=a.pdf", headers=MANDA, content=inhalt)
    assert r.status_code == 422


def test_rundlauf_ohne_aenderung(umgebung):
    c, kennung, cfg = umgebung
    alkis_vorher, fach_vorher = alkis(cfg), fachdaten(cfg)
    offen_vorher = sql(cfg, "SELECT count(*) FROM pacht.v_alkis_fortfuehrung_konflikte;")[0][0]
    a = pruefen(c, kennung, "alkis_musterstadt.xml")
    p = a["ergebnis"]
    assert p["zaehler"]["flurstuecke"] == 5 and p["zaehler"]["landwirtschaft"] == 2 and p["zaehler"]["personen"] == 1
    assert (p["hinzu"], p["entfallen"], p["fortgefuehrt"], p["betroffen_anzahl"]) == (0, 0, 0, 0), p
    assert p["fortfuehrungen_bereits_offen"] == offen_vorher  # Los 3a auf dem untergegangenen 103/1 (Demobestand)
    erg = importieren(c, kennung, a)
    assert erg["pruefkette_befunde"] == 0 and erg["fortfuehrungen_offen"] == offen_vorher
    assert alkis(cfg) == alkis_vorher
    assert fachdaten(cfg) == fach_vorher


def test_fortfuehrung(umgebung):
    c, kennung, cfg = umgebung
    fach_vorher = fachdaten(cfg)
    offen_vorher = sql(cfg, "SELECT count(*) FROM pacht.v_alkis_fortfuehrung_konflikte;")[0][0]
    a = pruefen(c, kennung, "alkis_musterstadt_fortfuehrung.xml")
    p = a["ergebnis"]
    assert (p["hinzu"], p["entfallen"], p["fortgefuehrt"]) == (2, 1, 1), p
    assert sorted(p["hinzu_liste"]) == ["102/1", "102/2"] and p["entfallen_liste"] == ["102"]
    assert p["fortgefuehrt_liste"] == ["104"]
    assert sorted(b["los"][:6] for b in p["betroffen"]) == ["Los 1b", "Los 2a"] and p["vertraege_betroffen"] == 2
    erg = importieren(c, kennung, a)
    assert (erg["hinzu"], erg["entfallen"], erg["fortgefuehrt"]) == (2, 1, 1)
    assert erg["fortfuehrungen_offen"] == offen_vorher + 2 and erg["pruefkette_befunde"] == 0
    # Kreisbogen der Nordgrenze von 104: Rechteck 22.500 m² + Kreissegment (Sehne 150 m, Stich 6 m, exakt ≈ 600 m²),
    # wie bei GDAL mit 7 Sehnen angenähert (≈ 588 m²)
    flaeche = sql(cfg, "SELECT ST_Area(wkb_geometry) FROM public.ax_flurstueck WHERE zaehler = 104 AND endet IS NULL;")[0][0]
    assert 23085 < flaeche < 23092, flaeche
    assert sql(cfg, "SELECT count(*) FROM public.ax_flurstueck WHERE zaehler = 102;")[0][0] == 2
    assert fachdaten(cfg) == fach_vorher  # Fachdaten bleiben – die Lose sind jetzt offene Fortführungen
    assert {r[0] for r in sql(cfg, "SELECT vertragsnummer FROM pacht.v_alkis_fortfuehrung_konflikte;")} >= \
        {"PV-2024-001", "PV-2025-002"}
    # die hochgeladene Datei ist entfernt
    assert sql(cfg, "SELECT count(*) FROM pacht_job.datei;")[0][0] == 0
