"""
Kartenkopie im Web (#341) auf einem Wegwerf-Mandanten (Demobestand Musterstadt): Auswahl aus Verträgen, Ansicht und
Kartenausschnitt, Planung (Format, Maßstab, Gruppen), Umriss einzeln bzw. zusammengefasst, Textblock mit Platzhaltern,
Ausgabe als SVG/PDF/PNG, Grenzen und Rechte, Einstellungen in den Stammdaten (gemeinsam mit dem Plugin).
"""
import dataclasses
import io
import json
import re
import urllib.parse

import psycopg2
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from pachtserver import kartenkopie as kkd
from pachtserver.config import Einstellungen
from pachtserver.main import create_app

import tokens
import wegwerf

MARIA = tokens.kopf()
ANTON = tokens.kopf(benutzer="a.auskunft", name="Anton Auskunft", rollen=("auskunft",))
VERA = tokens.kopf(benutzer="v.verwaltung", name="Vera Verwaltung", rollen=("fachadministration",))
NR = "PV-2024-001"


@pytest.fixture(scope="module")
def umgebung():
    if not wegwerf.VORHANDEN:
        pytest.skip("keine Eigentümer-Zugangsdaten (PACHT_ADMIN_*)")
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


def test_anfrage_pruefen():
    a = kkd.Anfrage.aus({"vertraege": [NR], "bbox": [1, 2, 3, 4], "papier": "A3", "ausrichtung": "quer"})
    assert (a.vertraege, a.bbox, a.papier, a.ausrichtung, a.pachtflaechen, a.flurstuecke) == \
        ([NR], [1.0, 2.0, 3.0, 4.0], "A3", "quer", True, False)
    for falsch in ({"bbox": [3, 2, 1, 4]}, {"bbox": [1, 2]}, {"papier": "A0"}, {"ausrichtung": "schief"},
                   {"umriss": "x"}, {"pachtflaechen": False, "flurstuecke": False}, {"ansicht": "abc"}, "Unsinn"):
        with pytest.raises(Exception) as exc:
            kkd.Anfrage.aus(falsch)
        assert getattr(exc.value, "status_code", 422) == 422, falsch


def test_gruppen():
    nebeneinander = [{"wkt": "POLYGON((0 0, 10 0, 10 10, 0 10, 0 0))"},
                     {"wkt": "POLYGON((10 0, 20 0, 20 10, 10 10, 10 0))"},
                     {"wkt": "POLYGON((50 0, 60 0, 60 10, 50 10, 50 0))"}]
    g = kkd.gruppen(nebeneinander)
    assert len(g) == 2 and sorted(round(x.area) for x in g) == [100, 200]
    assert len(kkd.umrisse(nebeneinander, "einzeln")) == 3 and len(kkd.umrisse(nebeneinander, "zusammen")) == 2


def test_rechte_und_vorgaben(umgebung):
    c, m, _ = umgebung
    assert c.get(f"{m}/kartenkopie", headers=ANTON).status_code == 403
    assert c.post(f"{m}/kartenkopie/planen", headers=ANTON, json={"daten": {"vertraege": [NR]}}).status_code == 403
    v = c.get(f"{m}/kartenkopie", headers=MARIA).json()
    assert (v["papier"], v["umriss"], v["png_dpi"], v["titel"]) == ("A4", "einzeln", 300, "Kartenkopie")
    assert v["ersteller"] == [] and v["ersteller_ersatz"] == "Maria Muster" and isinstance(v["ansichten"], list)


def test_vertraege_planen_und_ausgeben(umgebung):
    c, m, _ = umgebung
    anfrage = {"vertraege": [NR]}
    p = c.post(f"{m}/kartenkopie/planen", headers=MARIA, json={"daten": anfrage}).json()
    assert (p["anzahl"], p["gruppen"]) == (2, 1)  # die beiden Lose liegen aneinander
    assert p["inhalt"].startswith("2 Pachtflächen") and p["filter"] == f"1 Vertrag ({NR})"
    assert p["format"] in ("DIN A4 hoch", "DIN A4 quer") and p["massstab_text"].startswith("1:")

    r = c.post(f"{m}/kartenkopie/kartenkopie.svg", headers=MARIA, json={"daten": anfrage})
    assert r.status_code == 200 and r.headers["content-disposition"].startswith("attachment")
    svg = r.text
    rot = re.search(r'<g fill="none" stroke="rgb\(220,20,20\)"[^>]*>(.*?)</g>', svg).group(1)
    assert rot.count("<path") == 2  # einzeln umrandet
    for teil in ("Kartenkopie", f"Auswahl: 1 Vertrag ({NR})", "Dargestellt: 2 Pachtflächen", "Gemarkung: Musterstadt",
                 "Ersteller: Maria Muster", "Maßstab 1:", "Los 1a - Westacker"):
        assert teil in svg, teil

    # zusammengefasst, A3 quer, eigener Titel mit Platzhalter, ohne Los-Beschriftung
    svg = c.post(f"{m}/kartenkopie/kartenkopie.svg", headers=MARIA, json={"daten": dict(
        anfrage, umriss="zusammen", papier="A3", ausrichtung="quer", titel="Lose {massstab}",
        beschriften=False)}).text
    assert 'width="420.0mm" height="297.0mm"' in svg
    rot = re.search(r'<g fill="none" stroke="rgb\(220,20,20\)"[^>]*>(.*?)</g>', svg).group(1)
    assert rot.count("<path") == 1 and "Los 1a - Westacker" not in svg
    assert re.search(r">Lose 1:[\d.]+<", svg) and "DIN A3 quer" in svg

    assert c.post(f"{m}/kartenkopie/kartenkopie.pdf", headers=MARIA,
                  json={"daten": anfrage}).content[:5] == b"%PDF-"
    vorschau = c.post(f"{m}/kartenkopie/vorschau.png", headers=MARIA, json={"daten": anfrage})
    bild = Image.open(io.BytesIO(vorschau.content))
    assert vorschau.headers["content-disposition"].startswith("inline") and max(bild.size) < 1000
    assert c.post(f"{m}/kartenkopie/kartenkopie.gif", headers=MARIA, json={"daten": anfrage}).status_code == 404


def test_flurstuecke_ausschnitt_ansicht_und_grenzen(umgebung, monkeypatch):
    c, m, cfg = umgebung
    # Flurstücke der Verträge (aktive Zuordnung) statt der Pachtflächen
    p = c.post(f"{m}/kartenkopie/planen", headers=MARIA, json={"daten": {
        "vertraege": [NR], "pachtflaechen": False, "flurstuecke": True}}).json()
    assert p["inhalt"] == "2 Flurstücke (7,00 ha)"
    # Filter der Vertragsliste: alle Treffer, nicht nur eine Seite
    p = c.post(f"{m}/kartenkopie/planen", headers=MARIA, json={"daten": {"liste": {"suche": "PV-2024"}}}).json()
    assert p["filter"] == "Vertragsliste (Suche „PV-2024“)" and p["anzahl"] == 2
    p = c.post(f"{m}/kartenkopie/planen", headers=MARIA, json={"daten": {"liste": {}}}).json()
    assert p["filter"] == "Vertragsliste" and p["anzahl"] >= 4
    # Kartenausschnitt ohne Treffer
    r = c.post(f"{m}/kartenkopie/planen", headers=MARIA, json={"daten": {"bbox": [0, 0, 10, 10]}})
    assert r.status_code == 422 and "keine Pachtflächen" in r.json()["detail"]
    # alle Flurstücke der Kommune: begrenzt
    monkeypatch.setattr(kkd, "MAX_OBJEKTE", 3)
    r = c.post(f"{m}/kartenkopie/planen", headers=MARIA, json={"daten": {"pachtflaechen": False, "flurstuecke": True}})
    assert r.status_code == 422 and "höchstens 3 gehen" in r.json()["detail"]
    monkeypatch.undo()
    # Ansicht wie in der Karte
    [(ansicht,)] = sql(cfg, "INSERT INTO pacht.alkis_filter_preset (name, rules_json, sql_subset) VALUES "
                            "('Test: aktive Verträge', %s, 'true') RETURNING id;",
                       json.dumps([{"field": "pacht:VERTRAG:status", "operator": "in", "value": ["AKTIV"]}]))
    try:
        p = c.post(f"{m}/kartenkopie/planen", headers=MARIA, json={"daten": {"ansicht": ansicht}}).json()
        assert p["filter"] == "Test: aktive Verträge" and p["anzahl"] >= 2
        p = c.post(f"{m}/kartenkopie/planen", headers=MARIA, json={"daten": {"ansicht": ansicht, "vertraege": [NR]}})
        assert p.json()["filter"] == f"Test: aktive Verträge · 1 Vertrag ({NR})" and p.json()["anzahl"] == 2
        assert c.post(f"{m}/kartenkopie/planen", headers=MARIA,
                      json={"daten": {"ansicht": 999999}}).status_code == 404
    finally:
        sql(cfg, "DELETE FROM pacht.alkis_filter_preset WHERE id = %s;", ansicht)


def test_stammdaten_und_hinweis(umgebung):
    c, m, cfg = umgebung
    b = f"{m}/stammdaten/kartenkopie"
    assert c.get(b, headers=MARIA).status_code == 403
    s = c.get(b, headers=VERA).json()
    assert s["papier"] == "A4" and [e["typ"] for e in s["elemente"]][:3] == ["logo", "titel", "karte"]
    assert {"name": "massstab", "text": "Maßstab, z. B. 1:2.500"} in s["platzhalter"]
    try:
        elemente = [{"typ": "titel", "an": True, "text": "Auszug {datum}"}, {"typ": "karte", "an": True},
                    {"typ": "objekte", "an": True, "zeilen": 1}, {"typ": "text", "an": True, "text": "Az. 123"},
                    {"typ": "unbekannt", "an": True}]
        s = c.put(b, headers=VERA, json={"daten": {"elemente": elemente, "papier": "A3", "umriss": "zusammen",
                                                   "png_dpi": 150}}).json()
        assert [e["typ"] for e in s["elemente"]] == ["titel", "karte", "objekte", "text"]
        assert (s["papier"], s["umriss"], s["png_dpi"]) == ("A3", "zusammen", 150)
        assert c.put(b, headers=VERA, json={"daten": {"papier": "A3"}}).status_code == 422
        # die Kartenkopie folgt den Einstellungen
        svg = c.post(f"{m}/kartenkopie/kartenkopie.svg", headers=MARIA, json={"daten": {"vertraege": [NR]}}).text
        assert "DIN A3" in svg and "Az. 123" in svg and "… und 2 weitere" in svg and "Ersteller:" not in svg
        assert re.search(r">Auszug \d\d\.\d\d\.\d{4}<", svg)
        # eine Kartenebene, die es nicht mehr gibt: Hinweis statt Fehler
        sql(cfg, "INSERT INTO pacht.einstellung (schluessel, wert) VALUES ('lageplan.web_ebenen', %s) "
                 "ON CONFLICT (schluessel) DO UPDATE SET wert = EXCLUDED.wert;", '[{"id": "frueher"}]')
        r = c.post(f"{m}/kartenkopie/vorschau.png", headers=MARIA, json={"daten": {"vertraege": [NR]}})
        assert urllib.parse.unquote(r.headers["x-pacht-hinweis"]) == \
            "Die Kartenebene „frueher“ aus den Stammdaten steht nicht mehr zur Verfügung."
        assert "x-pacht-hinweis" not in c.post(f"{m}/kartenkopie/vorschau.png", headers=MARIA, json={
            "daten": {"vertraege": [NR], "ebenen": False}}).headers
    finally:
        sql(cfg, "DELETE FROM pacht.einstellung WHERE schluessel IN ('kartenkopie.textblock', 'lageplan.web_ebenen');")
