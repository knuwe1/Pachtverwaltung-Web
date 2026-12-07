"""
Räumliche Abfrage ohne QGIS (Phase 4.7, #373) auf einem Wegwerf-Mandanten:

- Auswertung in PostGIS = Auswertung des Plugins (core/raeumliche_abfrage.auswerten, hier wörtlich mit shapely statt
  QgsGeometry nachgebildet, wie in test_raeumliche_abfrage_auswerten_issue_168): schneidet mit und ohne
  Mindestanteil, vollständig, Abstand; Flächen, Linien und Punkte; nur aktive Verträge
- Gebiete aus GeoJSON (EPSG:25832 und WGS 84), GeoPackage, Shape (ZIP, mit .prj) und WFS (GML 3.2), Namensfeld
- Export CSV/XLSX, Vertragsliste und Kartenkopie nach der Abfrage, gespeichertes Gebiet für Ansichten
- Rechte: abfragen mit „lesen“, exportieren mit „personendaten_exportieren“, speichern mit „stammdaten_pflegen“;
  fremde, nicht gespeicherte Gebiete sind nicht sichtbar
"""
import dataclasses
import http.server
import io
import json
import sqlite3
import struct
import tempfile
import threading
import urllib.parse
import zipfile
from pathlib import Path

import psycopg2
import pytest
import shapefile
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from shapely import wkt as swkt
from shapely.geometry import LineString, Point, box, mapping
from shapely.ops import unary_union

from pachtserver.config import Einstellungen
from pachtserver.main import create_app

import tokens
import wegwerf

pytestmark = pytest.mark.skipif(not wegwerf.VORHANDEN, reason="keine Eigentümer-Zugangsdaten (PACHT_ADMIN_*)")
MARIA = tokens.kopf()
AUSKUNFT = tokens.kopf(benutzer="a.auskunft", name="Anna Auskunft", rollen=("auskunft",))
FACH = tokens.kopf(benutzer="v.fach", name="Vera Fach", rollen=("fachadministration",))
UTM32_PRJ = ('PROJCS["ETRS_1989_UTM_Zone_32N",GEOGCS["GCS_ETRS_1989",DATUM["D_ETRS_1989",SPHEROID["GRS_1980",'
             '6378137.0,298.257222101]],PRIMEM["Greenwich",0.0],UNIT["Degree",0.0174532925199433]],'
             'PROJECTION["Transverse_Mercator"],PARAMETER["False_Easting",500000.0],PARAMETER["False_Northing",0.0],'
             'PARAMETER["Central_Meridian",9.0],PARAMETER["Scale_Factor",0.9996],PARAMETER["Latitude_Of_Origin",0.0],'
             'UNIT["Meter",1.0]]')


# --- Nachbildung des Plugins (core/raeumliche_abfrage.auswerten, QgsGeometry → shapely) -----------------------------
def plugin_auswerten(lose, gebiete, modus, abstand_m=0.0, mindestanteil=0.0):
    puffer = max(0.0, float(abstand_m or 0)) if modus == "abstand" else 0.0
    ergebnis = {}
    for lo in lose:
        g = swkt.loads(lo["wkt"])
        x0, y0, x1, y1 = g.bounds
        fenster = box(x0 - puffer - 0.01, y0 - puffer - 0.01, x1 + puffer + 0.01, y1 + puffer + 0.01)
        kandidaten = [gb for gb in gebiete if fenster.intersects(box(*gb[1].bounds))]
        if not kandidaten:
            continue
        flaeche = float(lo["flaeche_m2"] or g.area or 0)
        abstaende = [(gb, g.distance(gb[1])) for gb in kandidaten]
        beruehrt = [gb for gb, d in abstaende if d <= 0.0]
        polygone = [gb[1] for gb in beruehrt if gb[1].geom_type in ("Polygon", "MultiPolygon")]
        im_gebiet = g.intersection(unary_union(polygone)).area if polygone else 0.0
        anteil = 100.0 * im_gebiet / flaeche if flaeche else 0.0
        kleinster = min(d for _gb, d in abstaende)
        if modus == "schneidet":
            ok = bool(beruehrt) and (im_gebiet >= 0.5 or not polygone) and anteil + 1e-9 >= float(mindestanteil or 0)
            namen = [gb[0] for gb in beruehrt]
        elif modus == "vollstaendig":
            ok = bool(polygone) and flaeche - im_gebiet <= max(0.5, 0.0001 * flaeche)
            namen = [gb[0] for gb in beruehrt if gb[1].geom_type in ("Polygon", "MultiPolygon")]
        else:
            ok = kleinster <= puffer
            namen = [gb[0] for gb, d in sorted(abstaende, key=lambda x: x[1]) if d <= puffer]
        if ok:
            ergebnis[lo["pacht_flaeche_id"]] = (round(im_gebiet, 2), round(min(anteil, 100.0), 1), round(kleinster, 1),
                                                sorted(dict.fromkeys(namen)))
    return ergebnis


@pytest.fixture(scope="module")
def umgebung():
    wfs = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Wfs)
    threading.Thread(target=wfs.serve_forever, daemon=True).start()
    with wegwerf.wegwerf_mandant("raum") as (kennung, cfg):
        wegwerf.einstellungen_setzen(kennung, {"wfs": [{"id": "wsg", "titel": "Schutzgebiete (Test)",
                                                        "url": f"http://127.0.0.1:{wfs.server_address[1]}/wfs"}]})
        e = dataclasses.replace(Einstellungen.aus_umgebung(), umgebung="test")
        with TestClient(create_app(e, anmeldung=tokens.anmeldung())) as c:
            yield c, f"/api/m/{kennung}", cfg
    wfs.shutdown()


def sql(cfg, text, *werte):
    conn = psycopg2.connect(host=cfg.host, port=cfg.port, dbname=cfg.database, user=cfg.user, password=cfg.password)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute(text, werte)
        erg = cur.fetchall() if cur.description else None
    conn.close()
    return erg


def lose_laden(cfg, nur_aktive=False):
    """Wie lose_laden im Plugin."""
    return [{"pacht_flaeche_id": r[0], "flaeche_m2": float(r[1] or 0), "wkt": r[2], "status": r[3]} for r in sql(
        cfg, "SELECT pf.id, pf.flaeche_gis_m2, ST_AsText(pf.geom), v.status FROM pacht.pacht_flaeche pf "
             "JOIN pacht.vertrag v ON v.id = pf.vertrag_id WHERE pf.aktiv AND pf.geom IS NOT NULL "
             "AND (NOT %s OR v.status = 'AKTIV');", nur_aktive)]


def gebiet_geojson(c, m, gebiete, kopf=MARIA, srid=25832):
    """Gebiete [(name, shapely)] als GeoJSON-Datei hochladen und übernehmen → Gebiet."""
    fc = {"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {"name": n, "nr": i},
                                                     "geometry": mapping(g)} for i, (n, g) in enumerate(gebiete)]}
    if srid != 4326:
        fc["crs"] = {"type": "name", "properties": {"name": f"urn:ogc:def:crs:EPSG::{srid}"}}
    r = c.post(f"{m}/raum/datei?dateiname=Testgebiete.geojson", headers=kopf, content=json.dumps(fc).encode())
    assert r.status_code == 200, r.text
    e = r.json()["ebenen"][0]
    assert e["namensfeld"] == "name" and e["srid"] == srid and e["anzahl"] == len(gebiete)
    r = c.post(f"{m}/raum/gebiete", headers=kopf, json={"datei_id": r.json()["datei_id"], "namensfeld": "name"})
    assert r.status_code == 201, r.text
    return r.json()


def auswerten(c, m, gebiet_id, modus, kopf=MARIA, **kw):
    r = c.post(f"{m}/raum/auswerten", headers=kopf, json={"gebiet": gebiet_id, "modus": modus, **kw})
    assert r.status_code == 200, r.text
    return r.json()


def als_vergleich(erg):
    return {t["pacht_flaeche_id"]: (t["im_gebiet_m2"], t["anteil"], t["abstand_m"], sorted(t["gebiete"]))
            for t in erg["treffer"]}


@pytest.fixture(scope="module")
def testgebiete(umgebung):
    """Gebiete um echte Pachtflächen des Demobestands, gebaut wie im Plugin-Test: A deckt 30 % der Hülle von Los 1,
    B schließt Los 2 ganz ein, C liegt 300 m nördlich von Los 3; dazu ein Bach (Linie) und ein Brunnen (Punkt)."""
    _c, _m, cfg = umgebung
    lose = lose_laden(cfg)
    assert len(lose) >= 3
    g = [swkt.loads(lo["wkt"]) for lo in lose[:3]]
    x0, y0, x1, y1 = g[0].bounds
    a = box(x0 - 50, y0 - 50, x0 + 0.3 * (x1 - x0), y1 + 50)
    b = g[1].buffer(100)
    x0, y0, x1, y1 = g[2].bounds
    cc = box(x0, y1 + 300, x1, y1 + 400)
    mitte = g[0].representative_point()
    bach = LineString([(mitte.x, mitte.y - 2000), (mitte.x, mitte.y + 2000)])
    brunnen = Point(g[2].representative_point().coords[0])
    return lose, [("A", a), ("B", b), ("C", cc)], [("Bach", bach), ("Brunnen", brunnen)]


def test_rechte_und_vorgaben(umgebung):
    c, m, _ = umgebung
    v = c.get(f"{m}/raum/vorgaben", headers=AUSKUNFT).json()
    assert {x["code"] for x in v["modi"]} == {"schneidet", "vollstaendig", "abstand"}
    assert v["wfs"] == [{"id": "wsg", "titel": "Schutzgebiete (Test)"}]
    assert (v["darf_speichern"], v["darf_exportieren"]) == (False, False)
    assert c.get(f"{m}/raum/vorgaben", headers=FACH).json()["darf_speichern"] is True
    assert c.post(f"{m}/raum/datei?dateiname=x.txt", headers=MARIA, content=b"x").status_code == 422
    assert c.post(f"{m}/raum/datei?dateiname=x.geojson", headers=MARIA, content=b"{kaputt").status_code == 422


def test_wie_im_plugin(umgebung, testgebiete):
    """Dieselben Treffer und Werte wie die Auswertung des Plugins – für alle Bedingungen und Geometriearten."""
    c, m, cfg = umgebung
    lose, flaechen, sonstige = testgebiete
    gf = gebiet_geojson(c, m, flaechen)
    assert gf["teile"] == 3 and gf["typen"] == ["Flächen"] and gf["flaeche_ha"] > 0
    gs = gebiet_geojson(c, m, sonstige)
    assert gs["typen"] == ["Linien", "Punkte"]
    faelle = [("schneidet", {}), ("schneidet", {"mindestanteil": 50}), ("vollstaendig", {}),
              ("abstand", {"abstand_m": 500}), ("abstand", {"abstand_m": 200}), ("abstand", {"abstand_m": 0})]
    for gebiet, teile in ((gf, flaechen), (gs, sonstige)):
        for modus, kw in faelle:
            web = als_vergleich(auswerten(c, m, gebiet["id"], modus, **kw))
            soll = plugin_auswerten(lose, teile, modus, kw.get("abstand_m", 0), kw.get("mindestanteil", 0))
            assert set(web) == set(soll), (gebiet["name"], modus, kw)
            for k, (im, anteil, abstand, namen) in soll.items():
                w = web[k]
                assert w[3] == namen and w[1] == pytest.approx(anteil, abs=0.11), (modus, kw, k)
                assert w[0] == pytest.approx(im, abs=0.02) and w[2] == pytest.approx(abstand, abs=0.11), (modus, k)
    # Erwartungen wie im Plugin-Test: Los 1 zum Teil in A, Los 2 ganz in B, Los 3 300 m von C
    los1, los2, los3 = (lo["pacht_flaeche_id"] for lo in lose[:3])
    t = als_vergleich(auswerten(c, m, gf["id"], "schneidet"))
    assert "A" in t[los1][3] and t[los1][1] > 0
    assert t[los2][1] == 100.0 and "B" in t[los2][3]
    assert los2 in als_vergleich(auswerten(c, m, gf["id"], "vollstaendig"))
    a = als_vergleich(auswerten(c, m, gf["id"], "abstand", abstand_m=500))
    assert a[los3][2] <= 300.0 and "C" in a[los3][3]
    # Linie: schneidet = berührt, ohne Fläche; „ganz darin“ geht nur bei Flächen
    s = als_vergleich(auswerten(c, m, gs["id"], "schneidet"))
    assert s[los1][3][0] == "Bach" and s[los1][0] == 0.0
    assert auswerten(c, m, gs["id"], "vollstaendig")["treffer"] == []
    # nur aktive Verträge
    aktiv = {lo["pacht_flaeche_id"] for lo in lose_laden(cfg, nur_aktive=True)}
    n = auswerten(c, m, gf["id"], "abstand", abstand_m=5000, nur_aktive=True)
    assert {x["pacht_flaeche_id"] for x in n["treffer"]} <= aktiv and n["treffer"]
    assert set(als_vergleich(n)) == set(plugin_auswerten([lo for lo in lose if lo["pacht_flaeche_id"] in aktiv],
                                                         flaechen, "abstand", 5000))
    assert "nur aktive Verträge" in n["text"]
    # Ungültiges
    assert c.post(f"{m}/raum/auswerten", headers=MARIA, json={"gebiet": gf["id"], "modus": "x"}).status_code == 422
    assert c.post(f"{m}/raum/auswerten", headers=MARIA,
                  json={"gebiet": gf["id"], "modus": "abstand", "abstand_m": -1}).status_code == 422


def test_wgs84_und_zeichnung(umgebung, testgebiete):
    c, m, cfg = umgebung
    lose, flaechen, _ = testgebiete
    b = flaechen[1][1]
    wgs = sql(cfg, "SELECT ST_AsGeoJSON(ST_Transform(ST_GeomFromText(%s, 25832), 4326), 9);", b.wkt)[0][0]
    from shapely.geometry import shape
    g = gebiet_geojson(c, m, [("B", shape(json.loads(wgs)))], srid=4326)
    los2 = lose[1]["pacht_flaeche_id"]
    assert als_vergleich(auswerten(c, m, g["id"], "vollstaendig"))[los2][1] == 100.0
    z = c.post(f"{m}/raum/gebiete", headers=MARIA, json={"geometrie": mapping(b), "name": "Skizze"})
    assert z.status_code == 201 and z.json()["name"] == "Skizze" and z.json()["quelle"] == "gezeichnet"
    assert los2 in als_vergleich(auswerten(c, m, z.json()["id"], "vollstaendig"))
    assert c.post(f"{m}/raum/gebiete", headers=MARIA,
                  json={"geometrie": {"type": "Point", "coordinates": [500000, 5400000]}}).status_code == 422
    # falsches Koordinatensystem: liegt nicht in Deutschland
    falsch = {"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {},
                                                         "geometry": mapping(box(1, 1, 2, 2))}]}
    d = c.post(f"{m}/raum/datei?dateiname=f.geojson", headers=MARIA, content=json.dumps(falsch).encode()).json()
    r = c.post(f"{m}/raum/gebiete", headers=MARIA, json={"datei_id": d["datei_id"], "srid": 25832})
    assert r.status_code == 422 and "Deutschland" in r.json()["detail"]


def _gpkg(pfad: Path, gebiete):
    con = sqlite3.connect(pfad)
    con.executescript("""
        CREATE TABLE gpkg_spatial_ref_sys (srs_name TEXT, srs_id INTEGER PRIMARY KEY, organization TEXT,
            organization_coordsys_id INTEGER, definition TEXT, description TEXT);
        CREATE TABLE gpkg_contents (table_name TEXT PRIMARY KEY, data_type TEXT, identifier TEXT);
        CREATE TABLE gpkg_geometry_columns (table_name TEXT, column_name TEXT, geometry_type_name TEXT,
            srs_id INTEGER, z TINYINT, m TINYINT);
        INSERT INTO gpkg_spatial_ref_sys VALUES ('ETRS89 / UTM 32N', 25832, 'EPSG', 25832, '', '');
        INSERT INTO gpkg_contents VALUES ('wasserschutz', 'features', 'wasserschutz');
        INSERT INTO gpkg_geometry_columns VALUES ('wasserschutz', 'geom', 'GEOMETRY', 25832, 0, 0);
        CREATE TABLE wasserschutz (fid INTEGER PRIMARY KEY, geom BLOB, bezeichnung TEXT, zone INTEGER);""")
    for i, (n, g) in enumerate(gebiete):
        x0, y0, x1, y1 = g.bounds
        kopf = b"GP" + bytes([0, 0b00000011]) + struct.pack("<i", 25832) + struct.pack("<4d", x0, x1, y0, y1)
        con.execute("INSERT INTO wasserschutz (geom, bezeichnung, zone) VALUES (?, ?, ?);", (kopf + g.wkb, n, i + 1))
    con.commit()
    con.close()


def test_geopackage_und_shape(umgebung, testgebiete):
    c, m, _ = umgebung
    lose, flaechen, _ = testgebiete
    soll = set(plugin_auswerten(lose, flaechen, "schneidet"))
    with tempfile.TemporaryDirectory() as ordner:
        pfad = Path(ordner) / "schutz.gpkg"
        _gpkg(pfad, flaechen)
        r = c.post(f"{m}/raum/datei?dateiname=schutz.gpkg", headers=MARIA, content=pfad.read_bytes()).json()
    e = r["ebenen"][0]
    assert (e["name"], e["anzahl"], e["srid"], e["namensfeld"]) == ("wasserschutz", 3, 25832, "bezeichnung")
    assert set(e["felder"]) >= {"bezeichnung", "zone"}
    g = c.post(f"{m}/raum/gebiete", headers=MARIA, json={"datei_id": r["datei_id"], "namensfeld": "zone"}).json()
    erg = auswerten(c, m, g["id"], "schneidet")
    assert set(als_vergleich(erg)) == soll
    assert {n for t in erg["treffer"] for n in t["gebiete"]} <= {"1", "2", "3"}

    # Shape im ZIP, Kodierung aus .cpg, Koordinatensystem aus .prj (ESRI-Schreibweise)
    shp, shx, dbf = io.BytesIO(), io.BytesIO(), io.BytesIO()
    with shapefile.Writer(shp=shp, shx=shx, dbf=dbf, shapeType=shapefile.POLYGON, encoding="cp1252") as w:
        w.field("NAME", "C", 40)
        for n, gg in flaechen:
            w.shape(mapping(gg))
            w.record(f"Zone {n} – Süd")
    puffer = io.BytesIO()
    with zipfile.ZipFile(puffer, "w") as z:
        for endung, inhalt in ((".shp", shp), (".shx", shx), (".dbf", dbf)):
            z.writestr(f"daten/Schutz{endung}", inhalt.getvalue())
        z.writestr("daten/Schutz.prj", UTM32_PRJ)
        z.writestr("daten/Schutz.cpg", "1252")
    r = c.post(f"{m}/raum/datei?dateiname=Schutz.zip", headers=MARIA, content=puffer.getvalue()).json()
    e = r["ebenen"][0]
    assert (e["name"], e["srid"], e["namensfeld"], e["anzahl"]) == ("Schutz", 25832, "NAME", 3)
    g = c.post(f"{m}/raum/gebiete", headers=MARIA, json={"datei_id": r["datei_id"], "namensfeld": "NAME"}).json()
    erg = auswerten(c, m, g["id"], "schneidet")
    assert set(als_vergleich(erg)) == soll
    assert "Zone A – Süd" in {n for t in erg["treffer"] for n in t["gebiete"]}
    # ohne .prj: Koordinatensystem wählen
    puffer = io.BytesIO()
    with zipfile.ZipFile(puffer, "w") as z:
        for endung, inhalt in ((".shp", shp), (".shx", shx), (".dbf", dbf)):
            z.writestr(f"Schutz{endung}", inhalt.getvalue())
    r = c.post(f"{m}/raum/datei?dateiname=Schutz.zip", headers=MARIA, content=puffer.getvalue()).json()
    assert r["ebenen"][0]["srid"] is None
    ohne = c.post(f"{m}/raum/gebiete", headers=MARIA, json={"datei_id": r["datei_id"]})
    assert ohne.status_code == 422 and "Koordinatensystem" in ohne.json()["detail"]
    mit = c.post(f"{m}/raum/gebiete", headers=MARIA, json={"datei_id": r["datei_id"], "srid": 25832})
    assert mit.status_code == 201 and mit.json()["teile"] == 3


# --- WFS (GML 3.2, JSON wird abgelehnt wie bei vielen Diensten) ------------------------------------------------------
WFS_GEBIETE: list = []


class _Wfs(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):  # noqa: N802
        q = {k.lower(): v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).items()}
        if q.get("request") == "GetCapabilities":
            text = ('<wfs:WFS_Capabilities xmlns:wfs="http://www.opengis.net/wfs/2.0"><wfs:FeatureTypeList>'
                    '<wfs:FeatureType><wfs:Name>wsg:schutzgebiet</wfs:Name><wfs:Title>Wasserschutzgebiete</wfs:Title>'
                    '</wfs:FeatureType></wfs:FeatureTypeList></wfs:WFS_Capabilities>')
        elif q.get("outputformat"):
            text = ('<ows:ExceptionReport xmlns:ows="http://www.opengis.net/ows/1.1"><ows:Exception>'
                    '<ows:ExceptionText>Unbekanntes Format</ows:ExceptionText></ows:Exception></ows:ExceptionReport>')
        else:
            assert q["srsname"].endswith("25832") and q["typenames"] == "wsg:schutzgebiet"
            mitglieder = "".join(
                f'<wfs:member><wsg:schutzgebiet gml:id="s{i}"><wsg:name>{n}</wsg:name><wsg:geom>'
                f'<gml:Polygon srsName="urn:ogc:def:crs:EPSG::25832"><gml:exterior><gml:LinearRing><gml:posList>'
                + " ".join(f"{x} {y}" for x, y in g.exterior.coords)
                + '</gml:posList></gml:LinearRing></gml:exterior></gml:Polygon></wsg:geom></wsg:schutzgebiet>'
                '</wfs:member>' for i, (n, g) in enumerate(WFS_GEBIETE))
            text = ('<wfs:FeatureCollection xmlns:wfs="http://www.opengis.net/wfs/2.0" '
                    'xmlns:gml="http://www.opengis.net/gml/3.2" xmlns:wsg="http://example.invalid/wsg">'
                    f'{mitglieder}</wfs:FeatureCollection>')
        daten = text.encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/xml")
        self.send_header("Content-Length", str(len(daten)))
        self.end_headers()
        self.wfile.write(daten)


def test_wfs(umgebung, testgebiete):
    c, m, _ = umgebung
    lose, flaechen, _ = testgebiete
    WFS_GEBIETE[:] = flaechen
    assert c.get(f"{m}/raum/wfs/wsg", headers=MARIA).json()["typen"] == [
        {"name": "wsg:schutzgebiet", "titel": "Wasserschutzgebiete"}]
    assert c.get(f"{m}/raum/wfs/fremd", headers=MARIA).status_code == 404
    r = c.post(f"{m}/raum/wfs/wsg", headers=MARIA, json={"typ": "wsg:schutzgebiet"})
    assert r.status_code == 200, r.text
    e = r.json()["ebenen"][0]
    assert (e["anzahl"], e["namensfeld"], e["srid"]) == (3, "name", 25832)
    g = c.post(f"{m}/raum/gebiete", headers=MARIA, json={"datei_id": r.json()["datei_id"], "namensfeld": "name",
                                                         "name": "Wasserschutzgebiete"}).json()
    assert g["name"] == "Wasserschutzgebiete"
    erg = auswerten(c, m, g["id"], "schneidet")
    soll = plugin_auswerten(lose, flaechen, "schneidet")
    assert set(als_vergleich(erg)) == set(soll)


def test_ergebnis_nutzen(umgebung, testgebiete):
    """Export, Vertragsliste und Kartenkopie nach der Abfrage."""
    c, m, cfg = umgebung
    lose, flaechen, _ = testgebiete
    g = gebiet_geojson(c, m, flaechen)
    erg = auswerten(c, m, g["id"], "abstand", abstand_m=500)
    assert erg["treffer"] and all(t["geometrie"] for t in erg["treffer"])
    assert erg["je_gebiet"] and {x["name"] for x in erg["je_gebiet"]} <= {"A", "B", "C"}
    raum = erg["kurz"]
    assert raum == f"{g['id']}:abstand:500:0:0"
    # Export: nur mit personendaten_exportieren
    assert c.get(f"{m}/raum/export?raum={raum}&format=csv", headers=AUSKUNFT).status_code == 403
    r = c.get(f"{m}/raum/export?raum={raum}&format=csv", headers=MARIA)
    zeilen = r.content.decode("utf-8-sig").splitlines()
    assert zeilen[0].split(";")[:3] == ["Vertrag-Nr.", "Pächter", "Pachtlos"] and len(zeilen) == len(erg["treffer"]) + 1
    r = c.get(f"{m}/raum/export?raum={raum}&format=xlsx", headers=MARIA)
    assert r.headers["content-type"].startswith("application/vnd.openxmlformats")
    ws = load_workbook(io.BytesIO(r.content)).active
    assert ws.max_row == len(erg["treffer"]) + 1 and ws["A1"].value == "Vertrag-Nr."
    assert isinstance(ws["H2"].value, float) and ws["A2"].value == erg["treffer"][0]["vertragsnummer"]
    # Vertragsliste nach der Abfrage
    liste = c.get(f"{m}/vertraege?raum={raum}&groesse=200", headers=MARIA)
    assert liste.status_code == 200, liste.text
    liste = liste.json()
    assert {v["vertragsnummer"] for v in liste["eintraege"]} == set(erg["vertragsnummern"])
    assert c.get(f"{m}/vertraege?raum=1:x", headers=MARIA).status_code == 422
    # Kartenkopie der Liste: dieselben Verträge, Filtertext nennt die Lage
    r = c.post(f"{m}/kartenkopie/planen", headers=MARIA,
               json={"daten": {"liste": {"suche": "", "status": "", "filter": "alle", "raum": raum}}})
    assert r.status_code == 200, r.text
    assert "Lage: bis 500 m an „Testgebiete“" in r.json()["filter"]
    anzahl = sql(cfg, "SELECT count(*) FROM pacht.pacht_flaeche pf JOIN pacht.vertrag v ON v.id = pf.vertrag_id "
                      "WHERE pf.aktiv AND pf.geom IS NOT NULL AND v.vertragsnummer = ANY(%s);", erg["vertragsnummern"])
    assert r.json()["anzahl"] == anzahl[0][0]


def test_gebiete_speichern_und_ansicht(umgebung, testgebiete):
    c, m, cfg = umgebung
    lose, flaechen, _ = testgebiete
    g = gebiet_geojson(c, m, flaechen, kopf=FACH)
    # fremde, nicht gespeicherte Gebiete sieht niemand sonst
    assert c.get(f"{m}/raum/gebiete/{g['id']}", headers=MARIA).status_code == 404
    assert c.post(f"{m}/raum/auswerten", headers=MARIA, json={"gebiet": g["id"]}).status_code == 404
    assert c.put(f"{m}/raum/gebiete/{g['id']}", headers=MARIA, json={"name": "x"}).status_code == 403
    assert c.put(f"{m}/raum/gebiete/{g['id']}", headers=FACH, json={"name": " "}).status_code == 422
    r = c.put(f"{m}/raum/gebiete/{g['id']}", headers=FACH, json={"name": "Testschutzgebiete", "beschreibung": "Test"})
    assert r.status_code == 200 and r.json()["gespeichert"] is True
    assert [x["name"] for x in c.get(f"{m}/raum/vorgaben", headers=AUSKUNFT).json()["gebiete"]] == ["Testschutzgebiete"]
    assert auswerten(c, m, g["id"], "schneidet", kopf=AUSKUNFT)["treffer"]
    g2 = gebiet_geojson(c, m, flaechen[:1], kopf=FACH)
    doppelt = c.put(f"{m}/raum/gebiete/{g2['id']}", headers=FACH, json={"name": "testschutzgebiete"})
    assert doppelt.status_code == 422
    # für eine Ansicht: Lage-Regel mit dem gespeicherten Gebiet zählt wie die Abfrage
    a = c.post(f"{m}/raum/gebiete/{g['id']}/ansicht", headers=FACH, json={"lage": "schneidet"}).json()
    assert a["name"] == "Testschutzgebiete" and a["anzahl"] == 3 and a["wkt"].startswith("MULTIPOLYGON")
    regel = {"field": "raum", "operator": "schneidet", "wkt": a["wkt"], "layer": a["name"], "anzahl": a["anzahl"]}
    z = c.post(f"{m}/ansichten/zaehlen", headers=FACH, json={"regeln": [regel]})
    assert z.status_code == 200, z.text
    z = z.json()
    assert z["pachtflaechen"] >= len(auswerten(c, m, g["id"], "schneidet", kopf=FACH)["treffer"]) > 0
    # löschen
    assert c.delete(f"{m}/raum/gebiete/{g['id']}", headers=MARIA).status_code == 403
    assert c.delete(f"{m}/raum/gebiete/{g['id']}", headers=FACH).json() == {"geloescht": "Testschutzgebiete"}
    assert sql(cfg, "SELECT count(*) FROM pacht.gebiet_teil WHERE gebiet_id = %s;", g["id"])[0][0] == 0


# --- Referenz für den Vergleich mit dem Plugin (Abnahme Phase 4, #375) ---------------------------------------------
REFERENZ = Path(__file__).parent / "referenz" / "raeumliche_abfrage.json"
REFERENZ_FAELLE = [("flaechen", "schneidet", 0, 0), ("flaechen", "schneidet", 0, 50), ("flaechen", "vollstaendig", 0, 0),
                   ("flaechen", "abstand", 500, 0), ("flaechen", "abstand", 200, 0), ("flaechen", "abstand", 0, 0),
                   ("sonstige", "schneidet", 0, 0), ("sonstige", "vollstaendig", 0, 0),
                   ("sonstige", "abstand", 300, 0), ("sonstige", "abstand", 1000, 0)]


def test_referenz_mit_dem_plugin(umgebung, testgebiete):
    """Die Web-Auswertung trifft die Werte der Referenzdatei; dieselbe Datei prüft tests/test_raeumliche_abfrage_
    referenz.py mit dem echten Plugin-Code (QgsGeometry). Neu schreiben: PACHT_REFERENZ_NEU=<Pfad>."""
    import os

    c, m, cfg = umgebung
    lose, flaechen, sonstige = testgebiete
    gebiete = {"flaechen": flaechen, "sonstige": sonstige}
    ids = {name: gebiet_geojson(c, m, teile)["id"] for name, teile in gebiete.items()}
    faelle = []
    for gebiet, modus, abstand, mindest in REFERENZ_FAELLE:
        erg = auswerten(c, m, ids[gebiet], modus, abstand_m=abstand, mindestanteil=mindest)
        faelle.append({"gebiet": gebiet, "modus": modus, "abstand_m": abstand, "mindestanteil": mindest,
                       "treffer": {str(k): list(v) for k, v in sorted(als_vergleich(erg).items())}})
    neu = {"hinweis": "Erzeugt von server/tests/test_raeumliche_abfrage.py aus dem Demobestand (Musterstadt); geprüft "
                      "vom Web (dieser Test) und vom Plugin (tests/test_raeumliche_abfrage_referenz.py).",
           "lose": [{"pacht_flaeche_id": lo["pacht_flaeche_id"], "flaeche_m2": lo["flaeche_m2"], "wkt": lo["wkt"]}
                    for lo in lose],
           "gebiete": {name: [[n, g.wkt] for n, g in teile] for name, teile in gebiete.items()},
           "faelle": faelle}
    ziel = os.environ.get("PACHT_REFERENZ_NEU")
    if ziel:
        Path(ziel).write_text(json.dumps(neu, ensure_ascii=False, indent=1), encoding="utf-8")
        pytest.skip(f"Referenz neu geschrieben: {ziel}")
    ref = json.loads(REFERENZ.read_text(encoding="utf-8"))
    # gleicher Bestand wie beim Erzeugen
    assert [lo["pacht_flaeche_id"] for lo in ref["lose"]] == [lo["pacht_flaeche_id"] for lo in lose]
    for a, b in zip(ref["lose"], lose):
        assert swkt.loads(a["wkt"]).symmetric_difference(swkt.loads(b["wkt"])).area < 0.01
    for soll, ist in zip(ref["faelle"], faelle):
        assert set(soll["treffer"]) == set(ist["treffer"]), soll
        for k, (im, anteil, abstand, namen) in soll["treffer"].items():
            w = ist["treffer"][k]
            assert w[3] == namen and w[1] == pytest.approx(anteil, abs=0.11) and w[0] == pytest.approx(im, abs=0.02) \
                and w[2] == pytest.approx(abstand, abs=0.11), (soll["modus"], k)


def test_wie_plugin_test_issue_168(umgebung):
    """Abnahmekriterium (#373): dieselben Treffer wie tests/test_db_workflows.py::test_raeumliche_abfrage_auswerten_
    issue_168 – dieselben Lose und Gebiete, um (500000, 5400000) verschoben (Flächen und Abstände bleiben gleich).
    Die Lose werden ohne Trigger direkt angelegt (Wegwerf-Mandant)."""
    c, m, cfg = umgebung
    dx, dy = 500000, 5400000

    def rechteck(x0, y0, b=100, h=100):
        return box(dx + x0, dy + y0, dx + x0 + b, dy + y0 + h)

    vertrag = sql(cfg, "SELECT id FROM pacht.vertrag ORDER BY id LIMIT 1;")[0][0]
    ids = {}
    for nr, (x0, y0) in {1: (0, 0), 2: (1000, 0), 3: (0, 400)}.items():
        ids[nr] = sql(cfg, "SET session_replication_role = replica; "
                           "INSERT INTO pacht.pacht_flaeche (vertrag_id, los_bezeichnung, flaeche_gis_m2, geom) "
                           "VALUES (%s, %s, 10000, ST_Multi(ST_GeomFromText(%s, 25832))) RETURNING id;",
                      vertrag, f"Los {nr} (Test 168)", rechteck(x0, y0).wkt)[0][0]
    zurueck = {v: k for k, v in ids.items()}
    try:
        a = box(dx - 50, dy - 50, dx + 30, dy + 100)
        b = box(dx + 900, dy - 100, dx + 1200, dy + 200)
        g = gebiet_geojson(c, m, [("A", a), ("B", b)])
        bach = gebiet_geojson(c, m, [("Bach", LineString([(dx + 50, dy - 100), (dx + 50, dy + 600)]))])

        def lauf(gebiet, modus, **kw):
            return {zurueck[t["pacht_flaeche_id"]]: t for t in auswerten(c, m, gebiet["id"], modus, **kw)["treffer"]
                    if t["pacht_flaeche_id"] in zurueck}

        t = lauf(g, "schneidet")
        assert sorted(t) == [1, 2]
        assert (t[1]["im_gebiet_m2"], t[1]["anteil"], t[1]["abstand_m"], t[1]["gebiete"]) == (3000.0, 30.0, 0.0, ["A"])
        assert (t[2]["anteil"], t[2]["gebiete"]) == (100.0, ["B"])
        assert sorted(lauf(g, "schneidet", mindestanteil=50)) == [2]
        assert sorted(lauf(g, "vollstaendig")) == [2]
        a5 = lauf(g, "abstand", abstand_m=500)
        assert sorted(a5) == [1, 2, 3]
        assert (a5[3]["abstand_m"], a5[3]["anteil"], a5[3]["gebiete"]) == (300.0, 0.0, ["A"])
        assert sorted(lauf(g, "abstand", abstand_m=200)) == [1, 2]
        assert sorted(lauf(bach, "schneidet")) == [1, 3]
        assert lauf(bach, "vollstaendig") == {}
        assert sorted(lauf(bach, "abstand", abstand_m=1000)) == [1, 2, 3]
    finally:
        sql(cfg, "SET session_replication_role = replica; DELETE FROM pacht.pacht_flaeche WHERE id = ANY(%s);",
            list(ids.values()))


def test_vorschau_und_teile_fuer_die_karte(umgebung, testgebiete):
    """#389: Objekte der geladenen Datei vor dem Übernehmen in EPSG:25832 (Namen, Art, Lage); falsches
    Koordinatensystem fällt auf; nach dem Übernehmen Teile mit Name, Art, Fläche bzw. Länge und als Objekte."""
    c, m, _ = umgebung
    _lose, flaechen, sonstige = testgebiete
    # Shape ohne .prj: erst mit falschem, dann mit richtigem Koordinatensystem
    shp, shx, dbf = io.BytesIO(), io.BytesIO(), io.BytesIO()
    with shapefile.Writer(shp=shp, shx=shx, dbf=dbf, shapeType=shapefile.POLYGON) as w:
        w.field("NAME", "C", 40)
        for n, g in flaechen:
            w.shape(mapping(g))
            w.record(f"Zone {n}")
    puffer = io.BytesIO()
    with zipfile.ZipFile(puffer, "w") as z:
        for endung, inhalt in ((".shp", shp), (".shx", shx), (".dbf", dbf)):
            z.writestr(f"Schutz{endung}", inhalt.getvalue())
    d = c.post(f"{m}/raum/datei?dateiname=Schutz.zip", headers=MARIA, content=puffer.getvalue()).json()
    ohne = c.post(f"{m}/raum/vorschau", headers=MARIA, json={"datei_id": d["datei_id"], "namensfeld": "NAME"})
    assert ohne.status_code == 422 and "Koordinatensystem" in ohne.json()["detail"]
    falsch = c.post(f"{m}/raum/vorschau", headers=MARIA,
                    json={"datei_id": d["datei_id"], "namensfeld": "NAME", "srid": 31467}).json()
    assert falsch["anzahl"] == 3 and falsch["in_deutschland"] is False
    v = c.post(f"{m}/raum/vorschau", headers=MARIA,
               json={"datei_id": d["datei_id"], "namensfeld": "NAME", "srid": 25832}).json()
    assert v["in_deutschland"] is True and v["vereinfacht"] is False and v["srid"] == 25832
    assert [t["name"] for t in v["teile"]] == ["Zone A", "Zone B", "Zone C"]
    assert {f["properties"]["art"] for f in v["objekte"]["features"]} == {"Fläche"}
    gesamt = unary_union([g for _n, g in flaechen]).bounds
    assert v["bbox"] == pytest.approx([round(x, 1) for x in gesamt], abs=0.2)
    assert sum(t["flaeche_m2"] for t in v["teile"]) == pytest.approx(sum(g.area for _n, g in flaechen), rel=1e-6)
    # nichts gespeichert
    vorher = c.get(f"{m}/raum/vorgaben", headers=FACH).json()["gebiete"]
    assert all(x["name"] != "Schutz" for x in vorher)
    # nach dem Übernehmen: Teile mit Art, Fläche bzw. Länge
    g = gebiet_geojson(c, m, flaechen + sonstige)
    voll = c.get(f"{m}/raum/gebiete/{g['id']}", headers=MARIA).json()
    arten = {t["name"]: t["art"] for t in voll["liste"]}
    assert arten == {"A": "Fläche", "B": "Fläche", "C": "Fläche", "Bach": "Linie", "Brunnen": "Punkt"}
    bach = next(t for t in voll["liste"] if t["name"] == "Bach")
    assert bach["laenge_m"] == pytest.approx(4000, abs=0.5) and bach["flaeche_m2"] is None
    assert len(voll["objekte"]["features"]) == 5
    # große Gebiete werden für die Anzeige vereinfacht (die Teile selbst bleiben vollständig)
    from pachtserver import raeumliche_abfrage as ra
    alt = ra.ANZEIGE_MAX_PUNKTE
    try:
        ra.ANZEIGE_MAX_PUNKTE = 5
        klein = c.get(f"{m}/raum/gebiete/{g['id']}", headers=MARIA).json()
        assert klein["vereinfacht"] is True and klein["liste"] == voll["liste"]
    finally:
        ra.ANZEIGE_MAX_PUNKTE = alt
