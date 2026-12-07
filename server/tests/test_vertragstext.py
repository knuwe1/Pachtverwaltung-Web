"""Vertragstext im Web (#310) auf einem Wegwerf-Mandanten: Web-Format (Qt-HTML bereinigt, kein Skript), Entwurf aus
Vorlage, Konfliktschutz gegen das Plugin, Vorschau-PDF mit Kopf-/Fußzeile und Seitenzahlen, ODT, Endfassung als
Version mit den Metadaten des Plugins, Entwurf aus einer Fassung."""
import dataclasses
import io
import zipfile
import xml.etree.ElementTree as ET
from urllib.parse import unquote

import psycopg2
import pypdfium2 as pdfium
import pytest
from fastapi.testclient import TestClient

from pachtkern import vertragstext as vt
from pachtkern.db import DatabaseManager
from pachtserver.config import Einstellungen
from pachtserver.main import create_app
from pachtserver.vertragstext_format import FORMAT, normalisieren

import tokens
import wegwerf

pytestmark = pytest.mark.skipif(not wegwerf.VORHANDEN, reason="keine Eigentümer-Zugangsdaten (PACHT_ADMIN_*)")
MARIA = tokens.kopf()
AUSKUNFT = tokens.kopf(benutzer="a.auskunft", rollen=("auskunft",))
QT = ('<!DOCTYPE HTML PUBLIC "-//W3C//DTD HTML 4.0//EN"><html><head><meta name="qrichtext" content="1" /><style>'
      'p { white-space: pre-wrap; }</style></head><body style=" font-family:\'Sans Serif\';"><p align="center" '
      'style=" margin-top:0px; -qt-block-indent:0;"><span style=" font-weight:600;">Fett</span> «Pächter.Name»</p>'
      '<p style=" page-break-before:always;">Neue Seite</p><script>alert(1)</script>'
      '<img src="https://fremd.example/x.png" onerror="alert(2)"></body></html>')


def test_web_format():
    r = normalisieren(QT)
    assert r == ('<p style="text-align: center"><strong>Fett</strong> «Pächter.Name»</p>'
                 '<p style="page-break-before: always">Neue Seite</p>')
    assert normalisieren(r) == r
    assert normalisieren('<p onclick="x" style="color:red">a<a href="javascript:y">b</a></p>') == "<p>ab</p>"
    assert normalisieren('<p><span style="color: rgb(127, 127, 127)">grau</span></p>') == \
        '<p><span style="color: #7f7f7f">grau</span></p>'


@pytest.fixture(scope="module")
def umgebung():
    with wegwerf.wegwerf_mandant() as (kennung, cfg):
        vt.VertragstextService(DatabaseManager(cfg)).grundgerueste_anlegen("Test")
        e = dataclasses.replace(Einstellungen.aus_umgebung(), umgebung="test")
        with TestClient(create_app(e, anmeldung=tokens.anmeldung())) as c:
            yield c, f"/api/m/{kennung}", cfg


def abfrage(cfg, sql_text, *werte):
    conn = psycopg2.connect(host=cfg.host, port=cfg.port, dbname=cfg.database, user=cfg.user, password=cfg.password)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute(sql_text, werte)
        erg = cur.fetchall() if cur.description else None
    conn.close()
    return erg


def texte(pdf: bytes) -> list[str]:
    doc = pdfium.PdfDocument(pdf)
    return [doc[i].get_textpage().get_text_bounded() for i in range(len(doc))]


def test_entwurf_vorschau_endfassung(umgebung):
    c, b, cfg = umgebung
    assert c.get(f"{b}/vertragstext-platzhalter", headers=AUSKUNFT).json()["gruppen"][0]["gruppe"] == "Vertrag"
    v = c.get(f"{b}/vertraege/PV-2024-001/vertragstext", headers=MARIA).json()
    assert "entwurf" in v, v
    assert v["entwurf"] is None and v["version"] is None and v["fassungen"] == []
    vorlage = next(x for x in v["vorlagen"] if x["vertragsart_code"] == "LANDPACHT")
    detail = c.get(f"{b}/vertragsvorlagen/{vorlage['id']}?vertragsart=LANDPACHT", headers=MARIA).json()
    assert detail["abschnitte"][0]["bausteine"], detail
    assert c.post(f"{b}/vertraege/PV-2024-001/vertragstext", headers=AUSKUNFT,
                  json={"vorlage_id": vorlage["id"]}).status_code == 403
    r = c.post(f"{b}/vertraege/PV-2024-001/vertragstext", headers=MARIA, json={"vorlage_id": vorlage["id"]})
    assert r.status_code == 201, r.text
    v = r.json()
    assert "entwurf" in v, v
    e = v["entwurf"]
    assert e["format"] == FORMAT and e["titel"] == "Landpachtvertrag" and len(e["abschnitte"]) == 10
    assert c.post(f"{b}/vertraege/PV-2024-001/vertragstext", headers=MARIA,
                  json={"vorlage_id": vorlage["id"]}).status_code == 422, "schon vorhanden"

    # bearbeiten: Qt-HTML wird bereinigt, Seitenumbruch und Kopf-/Fußzeile
    e["abschnitte"][-1]["html"] = QT
    e["layout"]["fuss_html"] = "<p>«Vertrag.Nummer» – Seite «Seite.Nummer» von «Seite.Anzahl»</p>"
    e["anlagen"] = ["Lageplan"]
    neu = c.put(f"{b}/vertraege/PV-2024-001/vertragstext", headers=MARIA,
                json={"version": v["version"], "inhalt": e}).json()
    gespeichert = abfrage(cfg, "SELECT inhalt FROM pacht.vertragstext_entwurf")[0][0]
    assert "<script" not in str(gespeichert) and "fremd.example" not in str(gespeichert)
    assert gespeichert["abschnitte"][-1]["html"].startswith('<p style="text-align: center"><strong>Fett</strong>')

    # Konfliktschutz: das Plugin speichert dazwischen
    vt.VertragstextService(DatabaseManager(cfg)).entwurf_speichern(
        abfrage(cfg, "SELECT id FROM pacht.vertrag WHERE vertragsnummer = 'PV-2024-001'")[0][0],
        {**gespeichert, "titel": "Landpachtvertrag (Plugin)"}, "Plugin")
    r = c.put(f"{b}/vertraege/PV-2024-001/vertragstext", headers=MARIA, json={"version": neu["version"], "inhalt": e})
    assert r.status_code == 409 and "Plugin" in r.json()["detail"]
    v = c.get(f"{b}/vertraege/PV-2024-001/vertragstext", headers=MARIA).json()
    assert v["entwurf"]["titel"] == "Landpachtvertrag (Plugin)"
    assert v["entwurf"]["format"] == FORMAT, "Stand des Plugins wird zum Bearbeiten ins Web-Format gebracht"

    # Vorschau (gespeichert und ungespeicherter Editor-Stand)
    assert c.get(f"{b}/vertraege/PV-2024-001/vertragstext.pdf", headers=AUSKUNFT).status_code == 403, "Recht drucken"
    r = c.get(f"{b}/vertraege/PV-2024-001/vertragstext.pdf", headers=MARIA)
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf"
    seiten = texte(r.content)
    assert len(seiten) >= 2 and "Landpachtvertrag (Plugin)" in seiten[0] and "§ 1 Pachtgegenstand" in seiten[0]
    assert f"PV-2024-001 – Seite 1 von {len(seiten)}" in seiten[0]
    assert "Neue Seite" in seiten[-1] and "Fett" not in seiten[-1], "Seitenumbruch vor dem Absatz"
    assert "Hof Schulze-Berge GbR" in seiten[0]
    fehlend = unquote(r.headers["X-Pacht-Fehlend"]).split(",")
    assert "Verpächter.Name" in fehlend
    e2 = dict(v["entwurf"], titel="Ungespeichert")
    r = c.post(f"{b}/vertraege/PV-2024-001/vertragstext/vorschau", headers=MARIA, json={"inhalt": e2})
    assert "Ungespeichert" in texte(r.content)[0]

    # ODT
    r = c.post(f"{b}/vertraege/PV-2024-001/vertragstext/odt", headers=MARIA, json={})
    z = zipfile.ZipFile(io.BytesIO(r.content))
    assert z.read("mimetype") == b"application/vnd.oasis.opendocument.text"
    inhalt = z.read("content.xml").decode()
    ET.fromstring(inhalt)
    ET.fromstring(z.read("styles.xml"))
    assert "Landpachtvertrag (Plugin)" in inhalt and "text:page-number" in z.read("styles.xml").decode()

    # Endfassung: Version 1, Metadaten wie im Plugin, Volltext; zweite Fassung wird Version 2
    r = c.post(f"{b}/vertraege/PV-2024-001/vertragstext/endfassung", headers=MARIA, json={})
    assert r.status_code == 201, r.text
    f = r.json()
    assert f["version"] == 1 and "Verpächter.Name" in f["fehlend"]
    meta = abfrage(cfg, "SELECT metadaten FROM pacht.dokument WHERE id = %s", f["dokument_id"])[0][0]
    assert meta["quelle"]["titel"] == "Landpachtvertrag (Plugin)" and meta["werte"]["Vertrag.Nummer"] == "PV-2024-001"
    assert meta["satz"] == "web" and meta["bausteine"]
    assert c.get(f"{b}/dokumente-suche?text=Pachtgegenstand", headers=MARIA).json()["gesamt"] >= 1
    assert c.post(f"{b}/vertraege/PV-2024-001/vertragstext/endfassung", headers=MARIA, json={}).json()["version"] == 2
    fassungen = c.get(f"{b}/vertraege/PV-2024-001/vertragstext", headers=MARIA).json()["fassungen"]
    assert [x["version"] for x in fassungen] == [2, 1] and fassungen[0]["ist_aktiv"] and fassungen[1]["mit_entwurf"]

    # Entwurf löschen und aus der ersten Fassung zurückholen
    assert c.delete(f"{b}/vertraege/PV-2024-001/vertragstext", headers=MARIA).status_code == 200
    v = c.post(f"{b}/vertraege/PV-2024-001/vertragstext/aus-fassung/{f['dokument_id']}", headers=MARIA).json()
    assert v["entwurf"]["titel"] == "Landpachtvertrag (Plugin)"
    assert abfrage(cfg, "SELECT count(*) FROM pacht.fn_vorgang_pruefen();")[0][0] == 0


def test_kein_entwurf(umgebung):
    c, b, _ = umgebung
    assert c.get(f"{b}/vertraege/PV-2025-002/vertragstext.pdf", headers=MARIA).status_code == 404
    assert c.get(f"{b}/vertraege/GIBT-ES-NICHT/vertragstext", headers=MARIA).status_code == 404
