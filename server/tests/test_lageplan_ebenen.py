"""
Luftbild und Hintergrund im Lageplan, Lageplan-Einstellungen in den Stammdaten (#340) – auf einem Wegwerf-Mandanten.

Die Kartendienste sind ein kleiner WMS/WMTS im Testprozess (kein Netz nötig): einfarbige Bilder, ein Dienst mit
Fehlermeldung, einer, der zu langsam antwortet, und einer, den es nicht gibt. Geprüft werden Einbettung, Reihenfolge
und Deckkraft, Quellenvermerk, Zwischenspeicher, Zeitlimit mit Meldung, Kachelgitter des WMTS und die Stammdaten-Seite
(Inhalt, Übersichtsfenster, Logo, Kartenebenen, Dienst prüfen).
"""
import base64
import dataclasses
import io
import re
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from pachtserver import kartendienste as kd
from pachtserver.karte import OPTIONALE_DIENSTE
from pachtserver.config import Einstellungen
from pachtserver.main import create_app

import tokens
import wegwerf

MARIA = tokens.kopf()
VERA = tokens.kopf(benutzer="v.verwaltung", name="Vera Verwaltung", rollen=("fachadministration",))
NR = "PV-2024-001"

ABRUFE: list[str] = []

CAPS = """<?xml version="1.0" encoding="UTF-8"?>
<Capabilities xmlns="http://www.opengis.net/wmts/1.0" xmlns:ows="http://www.opengis.net/ows/1.1" version="1.0.0">
 <Contents>
  <Layer><ows:Identifier>grund</ows:Identifier><Style isDefault="true"><ows:Identifier>default</ows:Identifier></Style>
   <Format>image/png</Format><TileMatrixSetLink><TileMatrixSet>gitter</TileMatrixSet></TileMatrixSetLink>
   <ResourceURL format="image/png" resourceType="tile"
    template="{basis}/kachel/{{TileMatrixSet}}/{{TileMatrix}}/{{TileRow}}/{{TileCol}}.png"/></Layer>
  <TileMatrixSet><ows:Identifier>gitter</ows:Identifier><ows:SupportedCRS>urn:ogc:def:crs:EPSG::25832</ows:SupportedCRS>
   {stufen}
  </TileMatrixSet>
 </Contents>
</Capabilities>"""
WMS_CAPS = """<?xml version="1.0" encoding="UTF-8"?>
<WMS_Capabilities xmlns="http://www.opengis.net/wms" version="1.3.0">
 <Service><Name>WMS</Name><Title>Test-Land Luftbild</Title><AccessConstraints>dl-de/by-2-0</AccessConstraints></Service>
 <Capability><Layer><Title>Wurzel</Title><CRS>EPSG:25832</CRS>
  <Layer><Name>dop20</Name><Title>DOP 20 cm</Title></Layer>
  <Layer><Name>alt</Name><Title>Nur Web Mercator</Title></Layer>
 </Layer><Layer><Name>fremd</Name><Title>Fremdes Gitter</Title><CRS>EPSG:3857</CRS></Layer></Capability>
</WMS_Capabilities>"""
STUFE = """<TileMatrix><ows:Identifier>{z}</ows:Identifier><ScaleDenominator>{m}</ScaleDenominator>
   <TopLeftCorner>-46133.17 6301219.54</TopLeftCorner><TileWidth>256</TileWidth><TileHeight>256</TileHeight>
   <MatrixWidth>{n}</MatrixWidth><MatrixHeight>{n}</MatrixHeight></TileMatrix>"""


def _png(b: int, h: int, farbe) -> bytes:
    puffer = io.BytesIO()
    Image.new("RGBA" if len(farbe) == 4 else "RGB", (b, h), farbe).save(puffer, format="PNG")
    return puffer.getvalue()


class Dienst(BaseHTTPRequestHandler):
    def log_message(self, *a):  # noqa: D401 – kein Rauschen in der Testausgabe
        pass

    def _senden(self, daten: bytes, art: str, code: int = 200):
        self.send_response(code)
        self.send_header("Content-Type", art)
        self.send_header("Content-Length", str(len(daten)))
        self.end_headers()
        self.wfile.write(daten)

    def do_GET(self):  # noqa: N802
        ABRUFE.append(self.path)
        teile = urllib.parse.urlsplit(self.path)
        q = {k.upper(): v for k, v in urllib.parse.parse_qsl(teile.query)}
        if teile.path == "/wms/luftbild" and q.get("REQUEST") == "GetCapabilities":
            self._senden(WMS_CAPS.encode(), "text/xml")
        elif teile.path == "/wms/luftbild":
            assert q["CRS"] == "EPSG:25832" and q["REQUEST"] == "GetMap"
            self._senden(_png(int(q["WIDTH"]), int(q["HEIGHT"]), (40, 140, 40)), "image/png")
        elif teile.path == "/wms/schutz":  # durchsichtige Überlagerung
            self._senden(_png(int(q["WIDTH"]), int(q["HEIGHT"]), (0, 0, 200, 90)), "image/png")
        elif teile.path == "/arcgis/MapServer/export":
            assert (q["BBOXSR"], q["IMAGESR"], q["F"]) == ("25832", "25832", "image")
            if q["BBOX"].startswith("0.00"):
                self._senden(b'{"error": {"code": 400, "message": "Invalid bbox"}}', "text/plain")
            else:
                b, h = (int(x) for x in q["SIZE"].split(","))
                self._senden(_png(b, h, (90, 110, 60)), "image/png")
        elif teile.path in ("/arcgis-grob/MapServer/export", "/arcgis-tot/MapServer/export"):
            # wie Esri World Imagery: feiner als die Bilder (hier 0,3 m je Pixel) Serverfehler statt eines Bildes
            b, h = (int(x) for x in q["SIZE"].split(","))
            x0, _y0, x1, _y1 = (float(v) for v in q["BBOX"].split(","))
            if teile.path.startswith("/arcgis-tot") or (x1 - x0) / b < 0.3:
                self._senden(b"<html><head><title>Error: bytes</title></head></html>", "text/html", 500)
            else:
                self._senden(_png(b, h, (90, 110, 60)), "image/png")
        elif teile.path == "/wms/kaputt":
            self._senden(b'<?xml version="1.0"?><ServiceExceptionReport><ServiceException code="LayerNotDefined">'
                         b"Layer nicht vorhanden</ServiceException></ServiceExceptionReport>", "text/xml")
        elif teile.path == "/wms/langsam":
            time.sleep(3)
            self._senden(_png(10, 10, (0, 0, 0)), "image/png")
        elif teile.path == "/wmts/caps.xml":
            basis = f"http://127.0.0.1:{self.server.server_port}/wmts"
            stufen = "".join(STUFE.format(z=z, m=17471320.750897426 / 2 ** z, n=2 ** z) for z in range(16))
            self._senden(CAPS.format(basis=basis, stufen=stufen).encode(), "application/xml")
        elif teile.path == "/wms/caps" or (teile.path == "/wms/luftbild" and q.get("REQUEST") == "GetCapabilities"):
            self._senden(WMS_CAPS.encode(), "text/xml")
        elif teile.path == "/umleitung":  # Weiterleitung an einen internen Server (#423)
            self.send_response(302)
            self.send_header("Location", "http://10.255.255.1/wms")
            self.end_headers()
        elif teile.path.startswith("/wmts/kachel/gitter/"):
            self._senden(_png(256, 256, (200, 180, 120)), "image/png")
        else:
            self._senden(b"nicht gefunden", "text/plain", 404)


@pytest.fixture(scope="module")
def server():
    s = ThreadingHTTPServer(("127.0.0.1", 0), Dienst)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{s.server_port}"
    s.shutdown()


def dienste(basis: str) -> list[dict]:
    return [
        {"id": "dop", "titel": "Luftbild", "typ": "wms", "url": f"{basis}/wms/luftbild?MAP=dop", "layer": "dop20",
         "quelle": "© Test-Land DOP"},
        {"id": "schutz", "titel": "Schutzgebiete", "typ": "wms", "url": f"{basis}/wms/schutz", "layer": "nsg",
         "quelle": "© Test-Land Umwelt"},
        {"id": "kaputt", "titel": "Kaputter Dienst", "typ": "wms", "url": f"{basis}/wms/kaputt", "layer": "x"},
        {"id": "langsam", "titel": "Langsamer Dienst", "typ": "wms", "url": f"{basis}/wms/langsam", "layer": "x"},
        {"id": "weg", "titel": "Abgeschalteter Dienst", "typ": "wms", "url": "http://127.0.0.1:9/wms", "layer": "x"},
        {"id": "arcgis", "titel": "ArcGIS-Luftbild", "typ": "arcgis", "url": f"{basis}/arcgis/MapServer/",
         "format": "png", "quelle": "Source: Esri"},
        {"id": "grob", "titel": "Grobes Luftbild", "typ": "arcgis", "url": f"{basis}/arcgis-grob/MapServer",
         "format": "png"},
        {"id": "tot", "titel": "Gestörtes Luftbild", "typ": "arcgis", "url": f"{basis}/arcgis-tot/MapServer",
         "format": "png"},
        {"id": "kacheln", "titel": "Kachelkarte", "typ": "wmts", "url": f"{basis}/wmts/caps.xml", "layer": "grund",
         "quelle": "© Test-Kacheln"},
    ]


@pytest.fixture(autouse=True)
def frisch(tmp_path, monkeypatch):
    monkeypatch.setenv("PACHT_KARTEN_ZWISCHENSPEICHER", str(tmp_path / "karten"))
    monkeypatch.setenv("PACHT_KARTEN_ZEITLIMIT", "1")
    kd.zuruecksetzen()
    ABRUFE.clear()
    yield
    kd.zuruecksetzen()


# --- ohne Datenbank -------------------------------------------------------------------------------------------
def test_dienste_und_pixel():
    alle = kd.dienste({"hintergrund": [{"id": "dop", "titel": "Luftbild", "typ": "wms", "url": "http://x", "layer": "a"},
                                       {"id": "basemap_grau", "typ": "wms", "url": "http://doppelt"},
                                       {"id": "ohne_url", "typ": "wms"}, "Unsinn"]})
    assert [d["id"] for d in alle] == ["basemap_grau", "basemap_farbe", "dop"]  # Esri nur, wenn eingeschaltet
    assert kd.oeffentlich(alle[2]) == {"id": "dop", "titel": "Luftbild", "typ": "wms", "quelle": "", "art": "hintergrund"}
    assert kd.pixel({}, 254.0, 127.0) == (2000, 1000)  # 200 dpi
    assert kd.pixel({"max_px": 1000}, 254.0, 127.0) == (1000, 500)


def test_bild_fuer_svg():
    assert kd.bild_fuer_svg(_png(20, 10, (1, 2, 3)))[0] == "image/jpeg"
    assert kd.bild_fuer_svg(_png(20, 10, (1, 2, 3, 255)))[0] == "image/jpeg"  # Alphakanal, aber deckend
    assert kd.bild_fuer_svg(_png(20, 10, (1, 2, 3, 100)))[0] == "image/png"


def test_wms_zwischenspeicher_und_fehler(server):
    alle = {d["id"]: d for d in dienste(server)}
    bbox = (500000.0, 5400000.0, 500200.0, 5400100.0)
    mime, daten = kd.ausschnitt(alle["dop"], bbox, 50.8, 25.4)
    assert mime == "image/jpeg" and Image.open(io.BytesIO(daten)).size == (400, 200)
    [abruf] = ABRUFE
    q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(abruf).query))
    assert q["MAP"] == "dop" and q["LAYERS"] == "dop20" and q["BBOX"] == "500000.00,5400000.00,500200.00,5400100.00"
    kd.ausschnitt(alle["dop"], bbox, 50.8, 25.4)
    assert len(ABRUFE) == 1  # aus dem Zwischenspeicher

    with pytest.raises(kd.DienstFehler, match="„Kaputter Dienst“: Der Dienst meldet einen Fehler: Layer nicht vorhanden"):
        kd.ausschnitt(alle["kaputt"], bbox, 50.8, 25.4)
    start = time.monotonic()
    with pytest.raises(kd.DienstFehler, match=r"„Langsamer Dienst“ antwortet nicht \(Zeitlimit 1 s\)"):
        kd.ausschnitt(alle["langsam"], bbox, 50.8, 25.4)
    assert time.monotonic() - start < 2.5
    # gilt danach eine Minute als gestört: kein zweites Warten
    start = time.monotonic()
    with pytest.raises(kd.DienstFehler, match="antwortet nicht"):
        kd.ausschnitt(alle["langsam"], bbox, 50.8, 25.4)
    assert time.monotonic() - start < 0.2
    with pytest.raises(kd.DienstFehler, match="„Abgeschalteter Dienst“ ist nicht erreichbar"):
        kd.ausschnitt(alle["weg"], bbox, 50.8, 25.4)
    # Prüfen geht am Gedächtnis und am Zwischenspeicher vorbei
    assert kd.pruefen(alle["dop"], bbox)["ok"] and len([a for a in ABRUFE if "/wms/luftbild" in a]) == 2
    assert kd.pruefen(alle["kaputt"], bbox) == {
        "ok": False, "meldung": "Kartendienst „Kaputter Dienst“: Der Dienst meldet einen Fehler: Layer nicht vorhanden"}


def test_arcgis_export(server):
    d = {x["id"]: x for x in dienste(server)}["arcgis"]
    mime, daten = kd.ausschnitt(d, (500000.0, 5400000.0, 500200.0, 5400100.0), 50.8, 25.4)
    assert mime == "image/jpeg" and Image.open(io.BytesIO(daten)).size == (400, 200)
    [abruf] = ABRUFE
    q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(abruf).query))
    assert q["bbox"] == "500000.00,5400000.00,500200.00,5400100.00" and q["size"] == "400,200" and q["format"] == "png"
    with pytest.raises(kd.DienstFehler, match="„ArcGIS-Luftbild“: Der Dienst meldet einen Fehler: Invalid bbox"):
        kd.ausschnitt(d, (0.0, 0.0, 10.0, 10.0), 50.8, 25.4)


def test_arcgis_in_stuecken(server, monkeypatch):
    """Große Ausschnitte in Stücken (parallel), lückenlos zusammengesetzt."""
    monkeypatch.setattr(kd, "ARCGIS_STUECK_PX", 150)
    d = dict({x["id"]: x for x in dienste(server)}["arcgis"], zeitlimit=5)
    mime, daten = kd.ausschnitt(d, (500000.0, 5400000.0, 500200.0, 5400100.0), 50.8, 25.4)
    bild = Image.open(io.BytesIO(daten)).convert("RGB")
    assert bild.size == (400, 200) and len(ABRUFE) == 6  # 3 × 2 Stücke
    for x in (5, 149, 150, 399):  # keine Lücken an den Nähten (JPEG: Farbe nur ungefähr)
        for y in (5, 149, 150, 199):
            assert bild.getpixel((x, y)) == pytest.approx((90, 110, 60), abs=4), (x, y)
    boxen = sorted(tuple(float(v) for v in dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(a).query))["bbox"]
                         .split(",")) for a in ABRUFE)
    assert boxen[0][:2] == (500000.0, 5400000.0) and max(b[2] for b in boxen) == 500200.0
    assert kd.zeitlimit(d) == 5 and kd.zeitlimit({}) == 1  # je Dienst bzw. aus der Umgebung


def _groessen() -> list[str]:
    return [dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(a).query))["size"] for a in ABRUFE]


def test_arcgis_hoechstens_so_fein_wie_der_dienst(server):
    """Lageplan in großem Maßstab (0,25 m je Pixel) mit einem Dienst, der nur 0,3 m hat (wie Esri World Imagery):
    gröber holen und auf die Druckgröße vergrößern statt „Fehler 500“ ohne Luftbild."""
    d = dict({x["id"]: x for x in dienste(server)}["grob"], min_m_px=0.3)
    mime, daten = kd.ausschnitt(d, (500000.0, 5400000.0, 500100.0, 5400050.0), 50.8, 25.4)
    assert Image.open(io.BytesIO(daten)).size == (400, 200)
    assert _groessen() == ["333,167"]  # 100 m / 0,3 m


def test_arcgis_nach_serverfehler_groeber(server):
    """Ohne Angabe zum Dienst: nach einem Serverfehler mit halber Auflösung erneut; dauerhaft gestört → Meldung."""
    d = {x["id"]: x for x in dienste(server)}["grob"]
    mime, daten = kd.ausschnitt(d, (500000.0, 5400000.0, 500100.0, 5400050.0), 50.8, 25.4)
    assert Image.open(io.BytesIO(daten)).size == (400, 200) and _groessen() == ["400,200", "200,100"]
    ABRUFE.clear()
    with pytest.raises(kd.DienstFehler, match="„Gestörtes Luftbild“ antwortet mit Fehler 500"):
        kd.ausschnitt({x["id"]: x for x in dienste(server)}["tot"], (500000.0, 5400000.0, 500100.0, 5400050.0),
                      50.8, 25.4)
    assert _groessen() == ["400,200", "200,100", "100,50"]
    assert {x["id"]: x for x in OPTIONALE_DIENSTE}["esri_luftbild"]["min_m_px"] == 0.3


def test_wmts_kacheln(server):
    d = {x["id"]: x for x in dienste(server)}["kacheln"]
    bbox = (500000.0, 5400000.0, 500400.0, 5400200.0)
    mime, daten = kd.ausschnitt(d, bbox, 101.6, 50.8)  # 800 × 400 px → 0,5 m je Pixel
    bild = Image.open(io.BytesIO(daten))
    assert mime == "image/jpeg" and bild.size == (800, 400)
    assert bild.convert("RGB").getpixel((400, 200)) == pytest.approx((200, 180, 120), abs=3)
    kacheln = [a for a in ABRUFE if "/kachel/" in a]
    # Stufe: gröbste mit Auflösung ≤ 0,75 m je Pixel; nur die Kacheln über dem Ausschnitt
    stufe = {int(a.split("/")[4]) for a in kacheln}
    assert len(stufe) == 1 and 17471320.750897426 * 0.00028 / 2 ** stufe.pop() <= 0.75
    assert 1 <= len(kacheln) <= 12
    ABRUFE.clear()
    kd.ausschnitt(d, bbox, 101.6, 50.8)
    assert ABRUFE == []  # Capabilities und Kacheln aus dem Zwischenspeicher


def test_capabilities_fehler():
    with pytest.raises(kd.DienstFehler, match="nicht lesbar"):
        kd.lies_capabilities(b"<kaputt", {"layer": "a"})
    caps = CAPS.format(basis="http://x", stufen="").encode()
    with pytest.raises(kd.DienstFehler, match="Ebene „fehlt“ nicht"):
        kd.lies_capabilities(caps, {"layer": "fehlt"})
    g = kd.lies_capabilities(caps.replace(b"<TileMatrixSet><ows", b"<TileMatrixSet><ows"), {"layer": "grund"})
    assert g.matrixset == "gitter" and g.stil == "default" and not g.kvp
    with pytest.raises(kd.DienstFehler, match="EPSG:25832"):
        kd.lies_capabilities(caps.replace(b"EPSG::25832", b"EPSG::4326"), {"layer": "grund"})


# --- mit Datenbank -------------------------------------------------------------------------------------------
@pytest.fixture(scope="module")
def umgebung(server):
    if not wegwerf.VORHANDEN:
        pytest.skip("keine Eigentümer-Zugangsdaten (PACHT_ADMIN_*)")
    with wegwerf.wegwerf_mandant() as (kennung, cfg):
        wegwerf.einstellungen_setzen(kennung, {"hintergrund": dienste(server)})
        e = dataclasses.replace(Einstellungen.aus_umgebung(), umgebung="test")
        with TestClient(create_app(e, anmeldung=tokens.anmeldung())) as c:
            yield c, f"/api/m/{kennung}", cfg


def test_stammdaten_lageplan(umgebung):
    c, m, _ = umgebung
    b = f"{m}/stammdaten/lageplan"
    assert c.get(b, headers=MARIA).status_code == 403  # Sachbearbeitung pflegt keine Stammdaten
    s = c.get(b, headers=VERA).json()
    assert (s["inhalt"], s["uebersicht"], s["logo"], s["ebenen"]) == ("PACHTFLAECHEN", True, None, [])
    assert [d["id"] for d in s["dienste"]][:3] == ["basemap_grau", "basemap_farbe", "dop"]
    assert all("url" not in d for d in s["dienste"])
    try:
        s = c.put(b, headers=VERA, json={"daten": {"inhalt": "FLURSTUECKE", "uebersicht": False, "ebenen": [
            {"id": "dop", "deckkraft": 1}, {"id": "schutz", "deckkraft": 0.5}]}}).json()
        assert (s["inhalt"], s["uebersicht"]) == ("FLURSTUECKE", False)
        assert s["ebenen"] == [{"id": "dop", "deckkraft": 1.0}, {"id": "schutz", "deckkraft": 0.5}]
        for falsch in ([{"id": "gibtsnicht"}], [{"id": "dop", "deckkraft": 0}], [{"id": "dop", "deckkraft": "x"}]):
            r = c.put(b, headers=VERA, json={"daten": {"ebenen": falsch}})
            assert r.status_code == 422, falsch
        assert c.put(b, headers=VERA, json={"daten": {"inhalt": "ALLES"}}).status_code == 422

        # Logo: hochladen (Prüfung wie im Plugin), Vorschau der Logozeile, entfernen
        r = c.post(f"{b}/logo?dateiname=wappen.png", headers=VERA, content=_png(200, 400, (150, 20, 20)))
        assert r.status_code == 200, r.text
        assert r.json()["logo"] == {"name": "wappen.png", "breite": 200, "hoehe": 400, "ausrichtung": "Hochformat",
                                    "bytes": len(_png(200, 400, (150, 20, 20)))}
        zeile = c.get(f"{b}/logozeile.png", headers=VERA)
        assert zeile.status_code == 200 and Image.open(io.BytesIO(zeile.content)).size[0] > 300
        assert c.post(f"{b}/logo?dateiname=wappen.gif", headers=VERA, content=b"GIF89a").status_code == 422
        r = c.post(f"{b}/logo?dateiname=kaputt.png", headers=VERA, content=b"kein Bild")
        assert r.status_code == 422 and "passt nicht zur Endung" in r.json()["detail"]  # Dateiprüfung (#45)
        r = c.post(f"{b}/logo?dateiname=gross.png", headers=VERA, content=b"0" * (1024 * 1024 + 1))
        assert r.status_code == 413
        assert c.delete(f"{b}/logo", headers=VERA).json()["logo"] is None
        assert c.get(f"{b}/logozeile.png", headers=VERA).status_code == 404

        # Dienst prüfen
        r = c.post(f"{b}/dienst-pruefen", headers=VERA, json={"dienst": "dop"}).json()
        assert r["ok"] and "„Luftbild“ liefert ein Bild" in r["meldung"]
        r = c.post(f"{b}/dienst-pruefen", headers=VERA, json={"dienst": "weg"}).json()
        assert r == {"ok": False, "meldung": "Kartendienst „Abgeschalteter Dienst“ ist nicht erreichbar."}
        assert c.post(f"{b}/dienst-pruefen", headers=VERA, json={"dienst": "x"}).status_code == 404
    finally:
        c.put(b, headers=VERA, json={"daten": {"inhalt": "PACHTFLAECHEN", "uebersicht": True, "ebenen": []}})


def sql(cfg, text, *werte):
    import psycopg2

    conn = psycopg2.connect(host=cfg.host, port=cfg.port, dbname=cfg.database, user=cfg.user, password=cfg.password)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute(text, werte)
    conn.close()


def test_lageplan_mit_ebenen(umgebung):
    c, m, cfg = umgebung
    b = f"{m}/stammdaten/lageplan"
    u = f"{m}/vertraege/{NR}/lageplan"
    try:
        c.put(b, headers=VERA, json={"daten": {"ebenen": [{"id": "dop", "deckkraft": 1},
                                                          {"id": "schutz", "deckkraft": 0.5}]}})
        s = c.get(u, headers=MARIA).json()
        assert s["ebenen"] == ["Luftbild", "Schutzgebiete"] and s["hinweise"] == []
        r = c.get(f"{u}/blatt/1.svg", headers=MARIA)
        svg = r.text
        assert "x-pacht-hinweis" not in r.headers
        bilder = re.findall(r'<image x="[\d.]+" y="[\d.]+" width="([\d.]+)" height="([\d.]+)" '
                            r'preserveAspectRatio="none" opacity="([\d.]+)" href="data:(image/\w+);base64,', svg)
        # Luftbild deckend als JPEG, Schutzgebiete durchscheinend als PNG – beide über den ganzen Kartenrahmen
        assert [(x[2], x[3]) for x in bilder] == [("1", "image/jpeg"), ("0.5", "image/png")]
        assert svg.index("image/jpeg") < svg.index("image/png") < svg.index('stroke="rgb(60,60,60)"')
        assert "© Test-Land DOP · © Test-Land Umwelt" in svg
        # Quellenvermerk im Blattrand unter dem Kartenrahmen, nicht im Kartenbild (außerhalb der Beschneidung)
        rahmen = re.search(r'<rect x="([\d.]+)" y="([\d.]+)" width="([\d.]+)" height="([\d.]+)" fill="none"', svg)
        unten = float(rahmen.group(2)) + float(rahmen.group(4))
        vermerk = re.search(r'<text x="[\d.]+" y="([\d.]+)"[^>]*>© Test-Land DOP', svg)
        assert unten < float(vermerk.group(1)) < unten + 10
        assert svg.index('clip-path="url(#karte)"') < svg.index("</g>\n<text") < vermerk.start()
        luftbild = re.search(r'href="data:image/jpeg;base64,([^"]+)"', svg).group(1)
        assert Image.open(io.BytesIO(base64.b64decode(luftbild))).size[0] >= 2000  # Druckauflösung
        abrufe = len(ABRUFE)
        assert c.get(f"{u}/blatt/1.png", headers=MARIA).content[:4] == b"\x89PNG"
        assert c.get(f"{u}.pdf", headers=MARIA).content[:5] == b"%PDF-"
        assert len(ABRUFE) == abrufe  # Vorschau und PDF aus dem Zwischenspeicher
        # ohne Kartenebenen (Schalter im Reiter)
        assert "<image " not in c.get(f"{u}/blatt/1.svg?ebenen=false", headers=MARIA).text

        # Dienst gestört: Plan ohne diese Ebene, verständlicher Hinweis (Kopfzeile bzw. Antwort)
        c.put(b, headers=VERA, json={"daten": {"ebenen": [{"id": "dop"}, {"id": "langsam"}]}})
        r = c.get(f"{u}/blatt/1.svg", headers=MARIA)
        hinweis = urllib.parse.unquote(r.headers["x-pacht-hinweis"])
        assert hinweis == ("Kartendienst „Langsamer Dienst“ antwortet nicht (Zeitlimit 1 s). "
                           "Der Lageplan zeigt diese Ebene nicht.")
        assert r.text.count("<image ") == 1
        a = c.post(u, headers=MARIA, json={}).json()
        assert a["blaetter"] == 1 and a["hinweise"] == [hinweis]

        # Dienst nicht mehr in der Steuerdatenbank (z. B. vom Betrieb entfernt): Hinweis statt Fehler
        sql(cfg, "UPDATE pacht.einstellung SET wert = %s WHERE schluessel = 'lageplan.web_ebenen';",
            '[{"id": "frueher", "deckkraft": 1}]')
        s = c.get(u, headers=MARIA).json()
        assert s["ebenen"] == [] and s["hinweise"] == [
            "Die Kartenebene „frueher“ aus den Stammdaten steht nicht mehr zur Verfügung."]
    finally:
        c.put(b, headers=VERA, json={"daten": {"ebenen": []}})


def test_quellenvermerk_im_blattrand():
    """Lange Vermerke (z. B. dl-de/by-2-0 mit basemap.de) im Hochformat: zwei Zeilen im Rand, rechtsbündig."""
    from pachtserver import lageplan as lp
    r = lp.Kartenrahmen(500000, 5400000, 190, 277, 1000)
    lang = ("Es gelten die Lizenzbedingungen „Datenlizenz Deutschland - Namensnennung - Version 2.0“ bzw. "
            "„dl-de/by-2-0” ( https://www.govdata.de/dl-de/by-2-0 ) mit den dort geforderten Angaben zum "
            "Quellenvermerk. · © basemap.de / BKG")
    svg = lp.quellenvermerk_svg(r, lang)
    zeilen = re.findall(r'<text x="([\d.]+)" y="([\d.]+)"[^>]*text-anchor="end"[^>]*>([^<]+)</text>', svg)
    assert len(zeilen) == 2 and all(float(x) == r.rand + r.rb for x, _, _ in zeilen)
    assert r.rand + r.rh < float(zeilen[0][1]) < float(zeilen[1][1]) < r.rand + r.rh + r.rand
    assert lp.quellenvermerk_svg(r, "") == ""


def test_optionale_dienste_je_kommune(umgebung):
    """Esri-Luftbild: je Kommune in den Stammdaten einschaltbar (Standard aus), dann in Karte und Lageplan wählbar."""
    c, m, cfg = umgebung
    b = f"{m}/stammdaten/kartendienste"
    assert c.get(b, headers=MARIA).status_code == 403
    zeilen = {z["id"]: z for z in c.get(b, headers=VERA).json()["dienste"]}
    assert zeilen["basemap_grau"]["herkunft"] == "standard" and zeilen["dop"]["herkunft"] == "betrieb"
    esri = zeilen["esri_luftbild"]
    assert (esri["herkunft"], esri["an"], esri["typ"]) == ("optional", False, "arcgis") and "Nutzungsbedingungen" in esri["hinweis"]
    assert "esri_luftbild" not in {h["id"] for h in c.get(f"{m}/karte", headers=MARIA).json()["hintergrund"]}
    r = c.put(f"{m}/stammdaten/lageplan", headers=VERA, json={"daten": {"ebenen": [{"id": "esri_luftbild"}]}})
    assert r.status_code == 422  # ausgeschaltet: auch für den Lageplan nicht wählbar
    try:
        assert c.put(b, headers=VERA, json={"an": ["gibtsnicht"]}).status_code == 422
        assert c.put(b, headers=VERA, json={"an": ["basemap_grau"]}).status_code == 422  # immer an, kein Schalter
        zeilen = {z["id"]: z for z in c.put(b, headers=VERA, json={"an": ["esri_luftbild"]}).json()["dienste"]}
        assert zeilen["esri_luftbild"]["an"] is True
        karte = {h["id"]: h for h in c.get(f"{m}/karte", headers=MARIA).json()["hintergrund"]}
        assert karte["esri_luftbild"]["typ"] == "arcgis" and "hinweis" not in karte["esri_luftbild"]
        s = c.get(f"{m}/stammdaten/lageplan", headers=VERA).json()
        assert "esri_luftbild" in [d["id"] for d in s["dienste"]]
        assert c.put(f"{m}/stammdaten/lageplan", headers=VERA,
                     json={"daten": {"ebenen": [{"id": "esri_luftbild"}]}}).status_code == 200
        # wieder aus: der Lageplan nennt die Ebene als nicht mehr verfügbar, statt zu scheitern
        c.put(b, headers=VERA, json={"an": []})
        u = c.get(f"{m}/vertraege/{NR}/lageplan", headers=MARIA).json()
        assert u["ebenen"] == [] and "„esri_luftbild“" in u["hinweise"][0]
    finally:
        sql(cfg, "DELETE FROM pacht.einstellung WHERE schluessel IN ('karte.optionale_dienste', 'lageplan.web_ebenen');")


def test_adressen_eigener_dienste(server, monkeypatch):
    """#423: eigene Dienste nur über https an öffentliche Server; interne nur nach Freigabe durch den Betrieb – auch
    bei Weiterleitungen."""
    monkeypatch.delenv("PACHT_KARTEN_ERLAUBTE_SERVER", raising=False)
    for url, text in [("ftp://karten.example/wms", "https://"), ("http://example.com/wms", "verschlüsselte"),
                      ("https://nutzer:geheim@example.com/wms", "Zugangsdaten"),
                      ("https://127.0.0.1/wms", "interner Server"), ("https://10.1.2.3/wms", "interner Server"),
                      ("https://[::1]/wms", "interner Server"), ("https://gibt-es-nicht.invalid/wms", "nicht auflösbar")]:
        with pytest.raises(kd.DienstFehler, match=text):
            kd.adresse_pruefen(url)
    monkeypatch.setenv("PACHT_KARTEN_ERLAUBTE_SERVER", "127.0.0.1, .kommune.local")
    kd.adresse_pruefen(f"{server}/wms/caps")  # freigegeben, auch ohne https
    assert kd._freigegeben("geo.kommune.local") and not kd._freigegeben("kommune.local.example.com")
    with pytest.raises(kd.DienstFehler, match="gibt der Betrieb frei"):  # Weiterleitung an einen nicht freigegebenen
        kd.abrufen(f"{server}/umleitung", time.monotonic() + 5, bild=False, zwischenspeicher=False, streng=True)


def test_dienst_erkunden(server, monkeypatch):
    monkeypatch.setenv("PACHT_KARTEN_ERLAUBTE_SERVER", "127.0.0.1")
    w = kd.erkunden("wms", f"{server}/wms/caps")
    assert w["titel"] == "Test-Land Luftbild" and w["quelle"] == "dl-de/by-2-0"
    assert {e["name"]: e["passt"] for e in w["ebenen"]} == {"dop20": True, "alt": True, "fremd": False}
    t = kd.erkunden("wmts", f"{server}/wmts/caps.xml")
    assert t["ebenen"] == [{"name": "grund", "titel": "grund", "passt": True, "matrixsets": ["gitter"]}]
    with pytest.raises(kd.DienstFehler, match="kein WMS|keine Dienstbeschreibung|nicht erreichbar|Fehler"):
        kd.erkunden("wms", f"{server}/gibtsnicht")
    with pytest.raises(kd.DienstFehler, match="/MapServer"):
        kd.erkunden("arcgis", f"{server}/irgendwas")


def test_eigene_dienste_je_kommune(umgebung, server, monkeypatch):
    """#423: Fachadministration legt eigene Dienste an (Probebild nötig), sie erscheinen in Karte und Lageplan;
    ausschalten und löschen nehmen sie wieder heraus."""
    c, m, cfg = umgebung
    b = f"{m}/stammdaten/kartendienste"
    neu = {"titel": "Kommunales Luftbild", "typ": "wms", "url": f"{server}/wms/luftbild", "layer": "dop20",
           "quelle": "© Testkommune", "art": "hintergrund", "bestaetigt": True}
    try:
        monkeypatch.delenv("PACHT_KARTEN_ERLAUBTE_SERVER", raising=False)
        r = c.post(f"{b}/eigen", headers=VERA, json={"daten": neu})
        assert r.status_code == 422 and "gibt der Betrieb frei" in r.json()["detail"]  # intern, ohne Freigabe
        monkeypatch.setenv("PACHT_KARTEN_ERLAUBTE_SERVER", "127.0.0.1")
        assert c.post(f"{b}/eigen", headers=MARIA, json={"daten": neu}).status_code == 403
        assert c.post(f"{b}/eigen", headers=VERA, json={"daten": dict(neu, bestaetigt=False)}).status_code == 422
        assert c.post(f"{b}/eigen", headers=VERA, json={"daten": dict(neu, quelle="")}).status_code == 422
        r = c.post(f"{b}/eigen", headers=VERA, json={"daten": dict(neu, url=f"{server}/wms/kaputt")})
        assert r.status_code == 422 and "Nicht gespeichert" in r.json()["detail"]
        assert c.post(f"{b}/erkunden", headers=VERA, json={"typ": "wms", "url": f"{server}/wms/caps"}).json()["ebenen"]

        r = c.post(f"{b}/eigen", headers=VERA, json={"daten": neu})
        assert r.status_code == 201, r.text
        eigen = next(z for z in r.json()["dienste"] if z["herkunft"] == "eigen")
        assert (eigen["id"], eigen["an"], eigen["art"]) == ("eigen_1", True, "hintergrund") and "liefert" in r.json()["meldung"]
        ueber = c.post(f"{b}/eigen", headers=VERA, json={"daten": dict(neu, titel="Schutzgebiete der Kommune",
                       url=f"{server}/wms/schutz", layer="nsg", art="ueberlagerung")}).json()
        assert {z["id"] for z in ueber["dienste"] if z["herkunft"] == "eigen"} == {"eigen_1", "eigen_2"}
        karte = {h["id"]: h for h in c.get(f"{m}/karte", headers=MARIA).json()["hintergrund"]}
        assert karte["eigen_1"]["url"].endswith("/wms/luftbild") and karte["eigen_2"]["art"] == "ueberlagerung"
        assert c.put(f"{m}/stammdaten/lageplan", headers=VERA, json={"daten": {"ebenen": [
            {"id": "eigen_1"}, {"id": "eigen_2", "deckkraft": 0.5}]}}).status_code == 200
        u = c.get(f"{m}/vertraege/{NR}/lageplan", headers=MARIA).json()
        assert u["ebenen"] == ["Kommunales Luftbild", "Schutzgebiete der Kommune"] and u["hinweise"] == []
        assert c.get(f"{m}/vertraege/{NR}/lageplan/blatt/1.svg", headers=MARIA).text.count("<image ") >= 2

        # ändern, ausschalten, löschen
        r = c.put(f"{b}/eigen/eigen_1", headers=VERA, json={"daten": dict(neu, titel="Luftbild 2025")})
        assert next(z for z in r.json()["dienste"] if z["id"] == "eigen_1")["titel"] == "Luftbild 2025"
        c.put(f"{b}/eigen/eigen_2/aktiv", headers=VERA, json={"an": False})
        assert "eigen_2" not in {h["id"] for h in c.get(f"{m}/karte", headers=MARIA).json()["hintergrund"]}
        assert [e["id"] for e in c.get(f"{m}/stammdaten/lageplan", headers=VERA).json()["ebenen"]] == ["eigen_1"]
        assert c.delete(f"{b}/eigen/eigen_1", headers=VERA).status_code == 200
        assert c.delete(f"{b}/eigen/eigen_1", headers=VERA).status_code == 404
        assert c.get(f"{m}/stammdaten/lageplan", headers=VERA).json()["ebenen"] == []
    finally:
        sql(cfg, "DELETE FROM pacht.einstellung WHERE schluessel IN ('karte.eigene_dienste', 'lageplan.web_ebenen');")


def test_freie_dienste_im_katalog():
    """#423: freie Dienste für Deutschland – optional, mit Quellenvermerk, Gruppe und Hinweis zur Lizenz."""
    frei = [d for d in OPTIONALE_DIENSTE if d["id"] != "esri_luftbild"]
    assert len(frei) >= 14 and len({d["id"] for d in OPTIONALE_DIENSTE}) == len(OPTIONALE_DIENSTE)
    for d in frei:
        assert d["url"].startswith("https://") and d["quelle"] and d["gruppe"] and "Lizenz" in d["hinweis"], d["id"]
        assert d["typ"] in kd.TYPEN and d.get("layer"), d["id"]


def test_ebenen_je_druck(umgebung):
    """#423: Lageplan und Kartenkopie – Kartenebenen je Druck wählbar; Vorgabe aus den Stammdaten, Deckkraft von dort
    bzw. Standard, unbekannte Kennungen als Hinweis."""
    c, m, cfg = umgebung
    u = f"{m}/vertraege/{NR}/lageplan"
    try:
        c.put(f"{m}/stammdaten/lageplan", headers=VERA, json={"daten": {"ebenen": [{"id": "schutz", "deckkraft": 0.5}]}})
        s = c.get(u, headers=MARIA).json()
        assert s["ebenen_vorgabe"] == ["schutz"]
        assert {"id": "dop", "titel": "Luftbild", "art": "hintergrund"} in s["ebenen_verfuegbar"]
        bilder = lambda svg: re.findall(r'<image [^>]*opacity="([\d.]+)" href="data:(image/\w+);', svg)  # noqa: E731
        # Vorgabe
        assert len(bilder(c.get(f"{u}/blatt/1.svg", headers=MARIA).text)) >= 1
        # gewählt: Luftbild dazu (unten, Deckkraft 1), Schutzgebiete mit Deckkraft aus den Stammdaten
        r = c.get(f"{u}/blatt/1.svg", params={"auswahl": "schutz,dop"}, headers=MARIA)
        assert r.status_code == 200 and "x-pacht-hinweis" not in r.headers
        b = bilder(r.text)
        assert [x[0] for x in b[:2]] == ["1", "0.5"] and b[0][1] == "image/jpeg", b
        # leer: ohne Kartenebenen; unbekannt: Hinweis
        assert bilder(c.get(f"{u}/blatt/1.svg", params={"auswahl": ""}, headers=MARIA).text) == []
        r = c.get(f"{u}/blatt/1.svg", params={"auswahl": "gibtsnicht"}, headers=MARIA)
        assert "gibtsnicht" in urllib.parse.unquote(r.headers.get("x-pacht-hinweis", ""))
        # Kartenkopie: Vorgaben nennen das Angebot, die Anfrage nimmt eine Liste
        v = c.get(f"{m}/kartenkopie", headers=MARIA).json()
        assert v["ebenen_vorgabe"] == ["schutz"] and any(e["id"] == "dop" for e in v["ebenen_verfuegbar"])
        p = c.post(f"{m}/kartenkopie/planen", headers=MARIA, json={"daten": {"vertraege": [NR], "ebenen": ["dop"]}})
        assert p.status_code == 200 and p.json()["ebenen"] == ["Luftbild"], p.text
        p = c.post(f"{m}/kartenkopie/planen", headers=MARIA, json={"daten": {"vertraege": [NR], "ebenen": []}})
        assert p.json()["ebenen"] == []
    finally:
        c.put(f"{m}/stammdaten/lageplan", headers=VERA, json={"daten": {"ebenen": []}})


def test_antwort_groessengrenze(monkeypatch):
    """Web #18: Antworten der Dienste nur bis PACHT_KARTEN_MAX_MB."""
    import io

    monkeypatch.setenv("PACHT_KARTEN_MAX_MB", "0.001")  # rund 1 KB
    assert kd._lesen(io.BytesIO(b"x" * 1000)) == b"x" * 1000
    with pytest.raises(kd.DienstFehler, match="mehr als"):
        kd._lesen(io.BytesIO(b"x" * 2000))


def test_verbindung_zur_gepruefen_adresse(monkeypatch):
    """Web #18: eigene Dienste werden mit der geprüften Adresse verbunden; löst der Name inzwischen intern auf
    (DNS-Rebinding), kommt keine Verbindung zustande."""
    import socket
    import ssl

    monkeypatch.delenv("PACHT_KARTEN_ERLAUBTE_SERVER", raising=False)
    aufloesung = {"ip": "10.0.0.5"}
    monkeypatch.setattr(socket, "getaddrinfo",
                        lambda host, port, **kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (aufloesung["ip"], port))])
    verbunden = []

    def verbinden(adresse, *a, **kw):
        verbunden.append(adresse)
        raise OSError("Test: keine echte Verbindung")

    monkeypatch.setattr(socket, "create_connection", verbinden)
    conn = kd._GeprueftHTTPS("karten.example.org", 443, context=ssl.create_default_context())
    with pytest.raises(kd.DienstFehler, match="interner Server"):
        conn.connect()
    assert verbunden == []
    aufloesung["ip"] = "93.184.215.14"
    with pytest.raises(OSError, match="Test"):
        conn.connect()
    assert verbunden == [("93.184.215.14", 443)]
