"""Stammdaten der Vertragstexte (#310) auf einem Wegwerf-Mandanten: Textbausteine mit Versionen und Konfliktschutz,
Vorlagen, Verpächter, Vorschau mit Musterwerten; Umstellung – Qt-HTML ins Web-Format, Plugin gesperrt, Rückweg."""
import dataclasses

import psycopg2
import pypdfium2 as pdfium
import pytest
from fastapi.testclient import TestClient

from pachtkern import vertragstext as vt
from pachtkern.db import DatabaseManager
from pachtserver.config import Einstellungen
from pachtserver.main import create_app

import tokens
import wegwerf

pytestmark = pytest.mark.skipif(not wegwerf.VORHANDEN, reason="keine Eigentümer-Zugangsdaten (PACHT_ADMIN_*)")
VERA = tokens.kopf(benutzer="v.verwaltung", name="Vera Verwaltung", rollen=("fachadministration",))
MARIA = tokens.kopf()
QT = ('<html><head><style>p {}</style></head><body><p align="center"><span style=" font-weight:600;">Pacht</span> '
      '«Pächter.Name»</p></body></html>')


@pytest.fixture(scope="module")
def umgebung():
    with wegwerf.wegwerf_mandant() as (kennung, cfg):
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


def text(pdf: bytes) -> str:
    doc = pdfium.PdfDocument(pdf)
    return "\n".join(doc[i].get_textpage().get_text_bounded() for i in range(len(doc)))


def test_bausteine_und_vorlagen(umgebung):
    c, b, cfg = umgebung
    assert c.get(f"{b}/vertragsbausteine", headers=MARIA).status_code == 403
    daten = {"bezeichnung": "Pachtzins jährlich", "abschnitt_typ": "PACHTZINS", "vertragsarten": ["LANDPACHT"],
             "aktiv": True, "inhalt_html": '<p>Der Pachtzins beträgt «Vertrag.Jahrespacht» €.</p><script>x</script>'}
    r = c.post(f"{b}/vertragsbausteine", headers=VERA, json={"daten": daten})
    assert r.status_code == 201, r.text
    bst = r.json()
    assert bst["version"] == 1 and bst["inhalt_html"] == "<p>Der Pachtzins beträgt «Vertrag.Jahrespacht» €.</p>"
    geaendert = dict(daten, inhalt_html="<p>Der Pachtzins beträgt <strong>«Vertrag.Jahrespacht»</strong> €.</p>")
    r = c.put(f"{b}/vertragsbausteine/{bst['id']}", headers=VERA, json={"daten": geaendert, "version": 1})
    assert r.json()["version"] == 2 and [v["version"] for v in r.json()["versionen"]] == [2, 1]
    assert c.put(f"{b}/vertragsbausteine/{bst['id']}", headers=VERA,
                 json={"daten": daten, "version": 1}).status_code == 409, "veralteter Stand"
    assert [x["bezeichnung"] for x in c.get(f"{b}/vertragsbausteine?typ=PACHTZINS", headers=VERA).json()] == \
        ["Pachtzins jährlich"]
    r = c.post(f"{b}/vertragsbausteine/vorschau", headers=VERA, json={"inhalt_html": geaendert["inhalt_html"]})
    assert "1.520,00" in text(r.content), "Musterwerte"

    # Verpächter
    vp = {"name": "Stadt Musterstadt", "anschrift": "Rathausplatz 1, 48143 Musterstadt", "ort": "Musterstadt",
          "vertreten": "vertreten durch den Bürgermeister"}
    assert c.put(f"{b}/vertragstext-verpaechter", headers=VERA, json={"angaben": vp}).json() == vp

    # Vorlage
    vorlage = {"bezeichnung": "Landpacht Standard", "vertragsart_code": "LANDPACHT", "titel": "Landpachtvertrag",
               "aktiv": True, "layout": {"fuss_html": "<p>Seite «Seite.Nummer» von «Seite.Anzahl»</p>", "rand_links_mm": 30},
               "abschnitte": [{"titel": "Pachtzins", "abschnitt_typ": "PACHTZINS", "pflicht": True, "nummeriert": True,
                               "standard_baustein_id": bst["id"]}]}
    r = c.post(f"{b}/vertragsvorlagen", headers=VERA, json={"daten": vorlage})
    assert r.status_code == 201, r.text
    v = r.json()
    assert v["layout"]["rand_links_mm"] == 30 and v["abschnitte"][0]["bausteine"][0]["id"] == bst["id"]
    vorlage["abschnitte"].append({"titel": "Schluss", "abschnitt_typ": "SCHLUSS", "pflicht": False, "nummeriert": True})
    r = c.put(f"{b}/vertragsvorlagen/{v['id']}", headers=VERA, json={"daten": vorlage, "version": v["version"]})
    assert len(r.json()["abschnitte"]) == 2
    assert c.put(f"{b}/vertragsvorlagen/{v['id']}", headers=VERA,
                 json={"daten": vorlage, "version": v["version"]}).status_code == 409
    r = c.post(f"{b}/vertragsvorlagen/vorschau", headers=VERA, json={"vorlage": vorlage})
    t = text(r.content)
    assert "§ 1 Pachtzins" in t and "§ 2 Schluss" in t and "Stadt Musterstadt" in t and "Seite 1 von 1" in t
    assert c.delete(f"{b}/vertragsvorlagen/{v['id']}", headers=VERA).status_code == 200
    assert v["id"] not in [x["id"] for x in c.get(f"{b}/vertragsvorlagen?inaktive=true", headers=VERA).json()]


def test_umstellung(umgebung):
    c, b, cfg = umgebung
    plugin = vt.VertragstextService(DatabaseManager(cfg))
    plugin.grundgerueste_anlegen("Plugin")
    bid = plugin.baustein_speichern(None, "Alt aus dem Plugin", "SONSTIGES", QT, bearbeiter="Plugin")
    (vid,) = abfrage(cfg, "SELECT id FROM pacht.vertrag WHERE vertragsnummer = 'PV-2024-001'")[0]
    plugin.entwurf_speichern(vid, {"titel": "Alt", "layout": {"fuss_html": QT},
                                   "abschnitte": [{"titel": "A", "html": QT, "nummeriert": True}]}, "Plugin")
    stand = c.get(f"{b}/vertragstext-umstellung", headers=VERA).json()
    assert stand["nur_im_web"] is False and stand["bausteine"] >= 1 and stand["entwuerfe"] == 1

    r = c.post(f"{b}/vertragstext-umstellung", headers=VERA, json={"aktiv": True}).json()
    assert r["nur_im_web"] is True and r["bausteine"] == 0 and r["entwuerfe"] == 0 and r["umgestellt"]["entwuerfe"] == 1
    neu = c.get(f"{b}/vertragsbausteine/{bid}", headers=VERA).json()
    assert neu["version"] == 2 and neu["inhalt_html"] == '<p style="text-align: center"><strong>Pacht</strong> «Pächter.Name»</p>'
    assert "Umstellung Web-Format" in neu["versionen"][0]["bearbeiter"]
    e = abfrage(cfg, "SELECT inhalt FROM pacht.vertragstext_entwurf WHERE vertrag_id = %s", vid)[0][0]
    assert e["format"] == "web-1" and "<style" not in e["abschnitte"][0]["html"]

    # Plugin gesperrt, Web nicht
    plugin = vt.VertragstextService(DatabaseManager(cfg))
    assert plugin.nur_im_web()
    for aufruf in (lambda: plugin.entwurf_speichern(vid, e, "Plugin"), lambda: plugin.entwurf_loeschen(vid),
                   lambda: plugin.baustein_speichern(bid, "x", "SONSTIGES", "<p>x</p>"),
                   lambda: plugin.set_verpaechter({"name": "x"}), lambda: plugin.vorlage_loeschen(1)):
        with pytest.raises(vt.VertragstextGesperrt):
            aufruf()
    v = c.get(f"{b}/vertraege/PV-2024-001/vertragstext", headers=MARIA).json()
    assert c.put(f"{b}/vertraege/PV-2024-001/vertragstext", headers=MARIA,
                 json={"version": v["version"], "inhalt": v["entwurf"]}).status_code == 200

    # Rückweg im Parallelbetrieb
    assert c.post(f"{b}/vertragstext-umstellung", headers=VERA, json={"aktiv": False}).json()["nur_im_web"] is False
    vt.VertragstextService(DatabaseManager(cfg)).set_verpaechter({"name": "wieder im Plugin"})
    assert c.post(f"{b}/vertragstext-umstellung", headers=MARIA, json={"aktiv": True}).status_code == 403
    assert abfrage(cfg, "SELECT count(*) FROM pacht.fn_vorgang_pruefen();")[0][0] == 0
