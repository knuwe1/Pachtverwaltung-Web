"""
Statistik – eigene Auswertungen pflegen, Export, Bericht, Stichtage, Kartenthemen (Phase 4.8, #374) auf einem
Wegwerf-Mandanten:

- Baukasten und SQL: Vorschau = Ergebnis der Plugin-Bausteine (`statistik_eigene.baukasten`); SQL nur lesend über den
  Auswertungsbenutzer, nur eine SELECT-Abfrage; anlegen, ändern (Titel eindeutig), löschen; im Katalog
- Export CSV/XLSX wie `statistik_export.tabelle` (Einheit im Spaltentitel, Summenzeile, Zahlen als Zahlen)
- Stichtage speichern und löschen, Vergleich der Kennzahlen; monatliche Sicherung des Workers (einmal je Monat)
- Bericht als PDF (Hintergrundaufgabe) mit Überblick, Diagrammen (SVG) und Tabellen
- Kartenthemen: Legende = Abfrage des Plugins, Vektorkacheln, Eigentümer der Kommune, GeoPackage mit QGIS-Stil
- Rechte: pflegen `eigene_auswertungen`, Export und GeoPackage `personendaten_exportieren`, Bericht `drucken`,
  Eigentümer `stammdaten_pflegen`
"""
import csv
import dataclasses
import io
import os
import sqlite3
import tempfile
import xml.etree.ElementTree as ET
from datetime import date, timedelta
from pathlib import Path

import psycopg2
import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from psycopg2.extras import RealDictCursor

from pachtkern import statistik as st
from pachtkern import statistik_eigene as se
from pachtkern import statistik_karte as sk
from pachtserver import statistik, statistik_bericht
from pachtserver.config import Einstellungen
from pachtserver.karte import AUFLOESUNGEN, KACHEL_PX, URSPRUNG
from pachtserver.main import create_app
from pachtserver.mandanten import Mandantenverzeichnis
from pachtserver.worker import Worker

import tokens
import wegwerf

pytestmark = pytest.mark.skipif(not wegwerf.VORHANDEN, reason="keine Eigentümer-Zugangsdaten (PACHT_ADMIN_*)")
MARIA = tokens.kopf()  # Sachbearbeitung: drucken, Personendaten exportieren, nicht pflegen
AUSKUNFT = tokens.kopf(benutzer="a.auskunft", name="Anna Auskunft", rollen=("auskunft",))
FACH = tokens.kopf(benutzer="v.fach", name="Vera Fach", rollen=("fachadministration",))
BAUKASTEN = {"art": "BAUKASTEN", "titel": "Verträge je Status (Test)", "diagramm": "balken",
             "definition": {"abfrage": {"objekt": "VERTRAG", "verknuepfung": "UND", "bedingungen": []},
                            "gruppe": "status", "wert": "objekte"}}
SQL = {"art": "SQL", "titel": "Lose je Nutzungsart (SQL)", "diagramm": "kreis",
       "sql_text": "SELECT nutzungsart_code AS nutzungsart, count(*) AS lose, round(sum(flaeche_gis_m2) / 10000, 4) "
                   "AS flaeche_ha FROM pacht.pacht_flaeche WHERE aktiv GROUP BY 1 ORDER BY 1;"}


@pytest.fixture(scope="module")
def umgebung():
    with wegwerf.wegwerf_mandant("statistik") as (kennung, cfg):
        e = dataclasses.replace(Einstellungen.aus_umgebung(), umgebung="test")
        with TestClient(create_app(e, anmeldung=tokens.anmeldung())) as c:
            yield c, kennung, cfg


def sql(cfg, text, *werte):
    conn = psycopg2.connect(host=cfg.host, port=cfg.port, dbname=cfg.database, user=cfg.user, password=cfg.password,
                            cursor_factory=RealDictCursor)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute(text, werte or None)
        erg = [dict(r) for r in cur.fetchall()] if cur.description else None
    conn.close()
    return erg


def worker_ausfuehren(c, kennung, auftrag):
    v = Mandantenverzeichnis(os.environ["PACHT_STEUER_DSN"], os.environ["PACHT_APP_DB_USER"],
                             os.environ["PACHT_APP_DB_PASSWORT"])
    try:
        w, mand = Worker(v, name="test-worker", frist_s=1), v.mandant(kennung)
        w.ausfuehren(mand, w._naechster(mand))
    finally:
        v.schliessen()
    return c.get(f"/api/m/{kennung}/auftraege/{auftrag['id']}", headers=MARIA).json()


def test_rechte(umgebung):
    c, k, _ = umgebung
    m = f"/api/m/{k}"
    assert c.get(f"{m}/statistik/eigene", headers=MARIA).status_code == 403
    assert c.post(f"{m}/statistik/eigene/vorschau", headers=MARIA, json={"daten": BAUKASTEN}).status_code == 403
    assert c.post(f"{m}/statistik/stichtage", headers=MARIA, json={}).status_code == 403
    assert c.get(f"{m}/statistik/auswertungen/flaeche_nutzungsart/export?format=csv", headers=AUSKUNFT).status_code == 403
    assert c.post(f"{m}/statistik/bericht", headers=AUSKUNFT, json={"codes": []}).status_code == 403
    assert c.post(f"{m}/statistik/themen.gpkg", headers=AUSKUNFT, json={"codes": ["nutzungsart"]}).status_code == 403
    assert c.get(f"{m}/statistik/eigentuemer", headers=MARIA).status_code == 403
    assert c.get(f"{m}/statistik/themen", headers=AUSKUNFT).status_code == 200
    assert c.get(f"{m}/statistik/stichtage", headers=AUSKUNFT).status_code == 200


def test_baukasten_wie_plugin(umgebung):
    c, k, cfg = umgebung
    m = f"/api/m/{k}"
    v = c.get(f"{m}/statistik/baukasten", headers=FACH).json()
    assert {o["code"] for o in v["objektarten"]} == {"VERTRAG", "PAECHTER", "PACHTLOS"}
    assert any(g["code"] == "status" for g in v["gruppen"]["VERTRAG"])
    assert v["werte"]["VERTRAG"][0]["code"] == "objekte" and {d["code"] for d in v["diagramme"]} >= {"balken", "kreis"}
    r = c.post(f"{m}/statistik/eigene/vorschau", headers=FACH, json={"daten": BAUKASTEN})
    assert r.status_code == 200, r.text
    erg = r.json()
    b = se.baukasten(BAUKASTEN["definition"])
    soll = sql(cfg, b["sql"], *b["werte"])
    namen = {"AKTIV": "Aktiv", "ENTWURF": "Entwurf", "GEKUENDIGT": "Gekündigt", "ABGELAUFEN": "Abgelaufen",
             "RUHEND": "Ruhend"}
    assert sorted((z["gruppe"], z["objekte"]) for z in erg["zeilen"]) == sorted(
        (namen.get(z["gruppe"], z["gruppe"]), z["objekte"]) for z in soll)
    assert erg["diagramm"]["art"] == "balken" and erg["summen"]["objekte"] == sum(z["objekte"] for z in soll)
    # ohne Gruppe: Liste der Treffer
    ohne = dict(BAUKASTEN, definition={**BAUKASTEN["definition"], "gruppe": ""})
    liste = c.post(f"{m}/statistik/eigene/vorschau", headers=FACH, json={"daten": ohne}).json()
    assert len(liste["zeilen"]) == sum(z["objekte"] for z in soll) and liste["spalten"][0]["name"] == "bezeichnung"
    # Fehler
    falsch = dict(BAUKASTEN, definition={"abfrage": {"objekt": "GIBTS_NICHT"}})
    assert c.post(f"{m}/statistik/eigene/vorschau", headers=FACH, json={"daten": falsch}).status_code == 422
    assert c.post(f"{m}/statistik/eigene/vorschau", headers=FACH,
                  json={"daten": {**BAUKASTEN, "passwort": "x"}}).status_code == 422


def test_sql_nur_lesend(umgebung):
    c, k, cfg = umgebung
    m = f"/api/m/{k}"
    r = c.post(f"{m}/statistik/eigene/vorschau", headers=FACH, json={"daten": SQL})
    assert r.status_code == 200, r.text
    erg = r.json()
    assert [s["typ"] for s in erg["spalten"]] == ["text", "zahl", "ha"]
    assert sum(z["lose"] for z in erg["zeilen"]) == sql(cfg, "SELECT count(*) AS n FROM pacht.pacht_flaeche WHERE aktiv;")[0]["n"]
    vorher = sql(cfg, "SELECT count(*) AS n FROM pacht.einstellung;")[0]["n"]
    for text, meldung in (("DELETE FROM pacht.einstellung", "SELECT"), ("SELECT 1; SELECT 2", "Semikolon"),
                          ("WITH x AS (DELETE FROM pacht.einstellung RETURNING 1) SELECT count(*) FROM x", "")):
        r = c.post(f"{m}/statistik/eigene/vorschau", headers=FACH, json={"daten": {**SQL, "sql_text": text}})
        assert r.status_code == 422 and meldung in r.json()["detail"], (text, r.text)
    assert sql(cfg, "SELECT count(*) AS n FROM pacht.einstellung;")[0]["n"] == vorher



def test_mehrfach_anweisung_scheitert_in_der_datenbank(umgebung):
    """Core #6: Auch an der Prüfung im Client vorbei lässt die Datenbank nur eine einzelne Abfrage zu."""
    _c, _k, cfg = umgebung
    vorher = sql(cfg, "SELECT count(*) AS n FROM pacht.einstellung;")[0]["n"]
    boese = "SELECT $$'$$; COMMIT; DELETE FROM pacht.einstellung; --'"
    conn = psycopg2.connect(host=cfg.host, port=cfg.port, dbname=cfg.database, user=cfg.user, password=cfg.password,
                            cursor_factory=RealDictCursor)
    try:
        with conn.cursor() as cur, pytest.raises(psycopg2.Error, match="einzelne"):
            st.fremdes_sql_vorbereiten(cur, boese, rolle=None)
    finally:
        conn.rollback()
        conn.close()
    assert sql(cfg, "SELECT count(*) AS n FROM pacht.einstellung;")[0]["n"] == vorher
    with pytest.raises(ValueError):
        se.sql_pruefen(boese)

def test_anlegen_aendern_loeschen(umgebung):
    c, k, cfg = umgebung
    m = f"/api/m/{k}"
    r = c.post(f"{m}/statistik/eigene", headers=FACH, json={"daten": BAUKASTEN})
    assert r.status_code == 201, r.text
    neu = r.json()
    r2 = c.post(f"{m}/statistik/eigene", headers=FACH, json={"daten": SQL})
    assert r2.status_code == 201, r2.text
    assert c.post(f"{m}/statistik/eigene", headers=FACH, json={"daten": BAUKASTEN}).status_code == 422  # Titel doppelt
    assert c.post(f"{m}/statistik/eigene", headers=FACH, json={"daten": {**BAUKASTEN, "titel": " "}}).status_code == 422
    liste = c.get(f"{m}/statistik/eigene", headers=FACH).json()
    eintrag = next(x for x in liste if x["id"] == neu["id"])
    assert eintrag["erstellt_von"] == "Vera Fach (v.fach)" and "gruppiert nach Status" in eintrag["kurz"]
    katalog = c.get(f"{m}/statistik/auswertungen", headers=AUSKUNFT).json()
    eigene = next(g for g in katalog if g["gruppe"] == se.GRUPPE)["auswertungen"]
    assert {a["titel"] for a in eigene} == {BAUKASTEN["titel"], SQL["titel"]}
    assert c.get(f"{m}/statistik/auswertungen/{neu['code']}", headers=AUSKUNFT).json()["summen"]["objekte"] > 0
    r = c.put(f"{m}/statistik/eigene/{neu['id']}", headers=FACH, json={"daten": {**BAUKASTEN, "titel": "Umbenannt"}})
    assert r.status_code == 200, r.text
    assert sql(cfg, "SELECT titel, geaendert_von FROM pacht.statistik_auswertung WHERE id = %s;", neu["id"]) == [
        {"titel": "Umbenannt", "geaendert_von": "Vera Fach (v.fach)"}]
    assert c.put(f"{m}/statistik/eigene/999999", headers=FACH, json={"daten": BAUKASTEN}).status_code == 404
    assert c.delete(f"{m}/statistik/eigene/{neu['id']}", headers=FACH).json() == {"geloescht": "Umbenannt"}
    assert c.delete(f"{m}/statistik/eigene/{neu['id']}", headers=FACH).status_code == 404


def test_export(umgebung):
    c, k, _ = umgebung
    m = f"/api/m/{k}"
    erg = c.get(f"{m}/statistik/auswertungen/flaeche_nutzungsart", headers=MARIA).json()
    r = c.get(f"{m}/statistik/auswertungen/flaeche_nutzungsart/export?format=csv", headers=MARIA)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert "Statistik_Flaeche_nach_Nutzungsart" in r.headers["content-disposition"] or "Statistik_" in \
        r.headers["content-disposition"]
    zeilen = list(csv.reader(io.StringIO(r.content.decode("utf-8-sig")), delimiter=";"))
    spalten = {s["name"]: s for s in erg["spalten"]}
    assert len(zeilen) == len(erg["zeilen"]) + 2 and zeilen[-1][0] == "Summe"
    assert any("(ha)" in t for t in zeilen[0]) and len(zeilen[0]) == len(spalten)
    r = c.get(f"{m}/statistik/auswertungen/flaeche_nutzungsart/export?format=xlsx", headers=MARIA)
    ws = load_workbook(io.BytesIO(r.content)).active
    assert ws.max_row == len(erg["zeilen"]) + 2 and ws.cell(ws.max_row, 1).value == "Summe"
    ha_spalte = next(i for i, c_ in enumerate(ws[1], start=1) if "(ha)" in str(c_.value))
    assert isinstance(ws.cell(2, ha_spalte).value, float) and ws.cell(ws.max_row, ha_spalte).font.bold
    assert c.get(f"{m}/statistik/auswertungen/flaeche_nutzungsart/export?format=pdf", headers=MARIA).status_code == 422
    assert c.get(f"{m}/statistik/auswertungen/gibts_nicht/export?format=csv", headers=MARIA).status_code == 404


def test_stichtage(umgebung):
    c, k, cfg = umgebung
    m = f"/api/m/{k}"
    vor = (date.today() - timedelta(days=40)).isoformat()
    r = c.post(f"{m}/statistik/stichtage", headers=FACH, json={"stichtag": vor})
    assert r.status_code == 201 and r.json()["werte"] == len(st.KENNZAHLEN)
    assert c.post(f"{m}/statistik/stichtage", headers=FACH,
                  json={"stichtag": (date.today() + timedelta(days=1)).isoformat()}).status_code == 422
    tage = c.get(f"{m}/statistik/stichtage", headers=AUSKUNFT).json()
    assert tage[0]["stichtag"] == vor and tage[0]["von"] == "Vera Fach (v.fach)"
    assert c.get(f"{m}/statistik/kennzahlen", headers=AUSKUNFT).json()["vergleich_stichtag"] == vor
    # Worker: einmal im Monat
    conn = psycopg2.connect(host=cfg.host, port=cfg.port, dbname=cfg.database, user=cfg.user, password=cfg.password)
    conn.autocommit = True
    try:
        assert statistik.monatlich_sichern(conn) is True
        assert statistik.monatlich_sichern(conn) is False
    finally:
        conn.close()
    heute = sql(cfg, "SELECT DISTINCT erstellt_von FROM pacht.statistik_stichtag WHERE stichtag = CURRENT_DATE;")
    assert heute == [{"erstellt_von": "Web-Hintergrund"}]
    assert c.delete(f"{m}/statistik/stichtage/{vor}", headers=FACH).json() == {"geloescht": vor}
    assert c.delete(f"{m}/statistik/stichtage/{vor}", headers=FACH).status_code == 404


def test_diagramme_svg():
    """Jede Diagrammart ergibt gültiges SVG; ohne Werte kein Diagramm."""
    zeilen = [{"x": f"Klasse {i}", "y": float(i * 3 + 1)} for i in range(6)]
    for art in (st.BALKEN, st.BALKEN_QUER, st.KREIS, st.LINIE):
        a = st.Auswertung("t", "Test", "G", "", [st.Spalte("x", "X"), st.Spalte("y", "Y", st.HA, True)],
                          diagramm=art, x="x", y=["y"])
        svg = statistik_bericht.diagramm_svg(st.Ergebnis(a, zeilen, None))
        assert ET.fromstring(svg).tag.endswith("svg") and "Klasse 5" in svg, art
    a = st.Auswertung("t", "Test", "G", "", [st.Spalte("x", "X"), st.Spalte("y", "Y")], diagramm=st.BALKEN, x="x",
                      y=["y"])
    assert statistik_bericht.diagramm_svg(st.Ergebnis(a, [{"x": "a", "y": 0}], None)) is None


def test_bericht(umgebung):
    import pypdfium2 as pdfium

    c, k, _ = umgebung
    m = f"/api/m/{k}"
    v = c.get(f"{m}/statistik/bericht", headers=MARIA).json()
    assert v["standard"] and v["katalog"]
    assert c.post(f"{m}/statistik/bericht", headers=MARIA, json={"codes": ["gibts_nicht"]}).status_code == 422
    assert c.post(f"{m}/statistik/bericht", headers=MARIA, json={"codes": [], "ueberblick": False}).status_code == 422
    eigen = c.post(f"{m}/statistik/eigene", headers=FACH, json={"daten": {**SQL, "titel": "SQL für den Bericht"}}).json()
    codes = ["flaeche_nutzungsart", "vertraege_ende_jahr", eigen["code"]]
    a = c.post(f"{m}/statistik/bericht", headers=MARIA, json={"codes": codes}).json()
    a = worker_ausfuehren(c, k, a)
    assert a["status"] == "fertig", a
    assert a["ergebnis"]["auswertungen"] == 3 and a["ergebnis"]["fehler"] == []
    r = c.get(f"{m}/statistik/bericht/{a['id']}.pdf", headers=MARIA)
    assert r.status_code == 200 and r.content.startswith(b"%PDF")
    pdf = pdfium.PdfDocument(r.content)
    text = "".join(pdf[i].get_textpage().get_text_bounded() for i in range(len(pdf)))
    assert len(pdf) >= 4  # Überblick + je Auswertung eine Seite
    for teil in ("Statistik der Pachtverwaltung", "Überblick", "SQL für den Bericht", "Seite 1 von"):
        assert teil in text, teil
    assert c.get(f"{m}/statistik/bericht/{a['id']}.pdf", headers=FACH).status_code == 404  # fremder Auftrag


def _kachel(punkt, z=12):
    breite = KACHEL_PX * AUFLOESUNGEN[z]
    return z, int((punkt[0] - URSPRUNG[0]) // breite), int((URSPRUNG[1] - punkt[1]) // breite)


def test_kartenthemen(umgebung):
    c, k, cfg = umgebung
    m = f"/api/m/{k}"
    t = c.get(f"{m}/statistik/themen", headers=AUSKUNFT).json()
    bereit = {x["code"]: x["bereit"] for x in t["themen"]}
    assert bereit == {"nutzungsart": True, "pachtpreis": True, "restlaufzeit": True, "kommunal": False}
    assert c.get(f"{m}/statistik/themen/kommunal", headers=AUSKUNFT).status_code == 422
    assert c.get(f"{m}/statistik/themen/gibts_nicht", headers=AUSKUNFT).status_code == 404
    for code in ("nutzungsart", "pachtpreis", "restlaufzeit"):
        leg = c.get(f"{m}/statistik/themen/{code}", headers=AUSKUNFT).json()
        soll = sql(cfg, f"SELECT count(*) AS n FROM ({sk.thema(code).sql}) q;")[0]["n"]
        assert leg["anzahl"] == soll > 0 and all(x["farbe"].startswith("#") for x in leg["klassen"]), code
    # Kachel an einer Pachtfläche
    p = sql(cfg, "SELECT ST_X(ST_PointOnSurface(geom)) AS x, ST_Y(ST_PointOnSurface(geom)) AS y FROM "
                 "pacht.pacht_flaeche WHERE aktiv ORDER BY id LIMIT 1;")[0]
    z, x, y = _kachel((p["x"], p["y"]))
    r = c.get(f"{m}/statistik/themen/nutzungsart/kacheln/{z}/{x}/{y}.mvt", headers=AUSKUNFT)
    assert r.status_code == 200 and b"thema" in r.content and b"klasse" in r.content
    # Eigentümer der Kommune
    e = c.get(f"{m}/statistik/eigentuemer", headers=FACH).json()
    assert e["eigentuemer"] == "" and e["vorschlaege"]
    name = e["vorschlaege"][0]["name"]
    assert c.put(f"{m}/statistik/eigentuemer", headers=MARIA, json={"eigentuemer": name}).status_code == 403
    assert c.put(f"{m}/statistik/eigentuemer", headers=FACH, json={"eigentuemer": name}).json()["eigentuemer"] == name
    leg = c.get(f"{m}/statistik/themen/kommunal", headers=AUSKUNFT).json()
    assert [x["klasse"] for x in leg["klassen"]] == ["nicht verpachtet", "teilweise verpachtet", "verpachtet"]
    assert leg["anzahl"] == e["vorschlaege"][0]["anzahl"]
    # GeoPackage mit Darstellung
    r = c.post(f"{m}/statistik/themen.gpkg", headers=MARIA, json={"codes": ["nutzungsart", "kommunal"]})
    assert r.status_code == 200 and r.content[:16] == b"SQLite format 3\x00"
    with tempfile.TemporaryDirectory() as ordner:
        pfad = Path(ordner) / "t.gpkg"
        pfad.write_bytes(r.content)
        con = sqlite3.connect(pfad)
        try:
            inhalt = dict(con.execute("SELECT table_name, identifier FROM gpkg_contents;").fetchall())
            assert inhalt == {"nutzungsart": "Pachtflächen nach Nutzungsart",
                              "kommunal": "Flurstücke der Kommune: verpachtet oder nicht"}
            assert con.execute("SELECT count(*) FROM kommunal;").fetchone()[0] == leg["anzahl"]
            g = con.execute("SELECT geom, klasse FROM nutzungsart LIMIT 1;").fetchone()
            assert g[0][:2] == b"GP" and g[1]
            qml = dict(con.execute("SELECT f_table_name, styleQML FROM layer_styles WHERE useAsDefault;").fetchall())
            assert set(qml) == {"nutzungsart", "kommunal"} and "categorizedSymbol" in qml["kommunal"]
            ET.fromstring(qml["kommunal"].split("'SYSTEM'>", 1)[1])
        finally:
            con.close()
    assert c.post(f"{m}/statistik/themen.gpkg", headers=MARIA, json={"codes": []}).status_code == 422
