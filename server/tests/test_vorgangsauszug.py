"""Vorgangsauszug und Integritätsprüfung (#312) auf einem Wegwerf-Mandanten: PDF und CSV je Objekt mit Sicht und
Zeitraum, Ablage am Vertrag, Rechte; Stand der Integritätsprüfung für den Arbeitskorb der Prüfung."""
import dataclasses
import os
from datetime import date, timedelta

import psycopg2
import pypdfium2 as pdfium
import pytest
from fastapi.testclient import TestClient

from pachtserver.config import Einstellungen
from pachtserver.main import create_app
from pachtserver.mandanten import Mandantenverzeichnis
from pachtserver.worker import Worker

import tokens
import wegwerf

pytestmark = pytest.mark.skipif(not wegwerf.VORHANDEN, reason="keine Eigentümer-Zugangsdaten (PACHT_ADMIN_*)")
RITA = tokens.kopf(benutzer="r.revision", name="Rita Revision", rollen=("pruefung",))
VERA = tokens.kopf(benutzer="v.verwaltung", name="Vera Verwaltung", rollen=("fachadministration",))
MARIA = tokens.kopf()


@pytest.fixture(scope="module")
def umgebung():
    with wegwerf.wegwerf_mandant() as (kennung, cfg):
        abfrage(cfg, "UPDATE pacht.vertrag SET aktenzeichen = 'AZ-312-TEST' WHERE vertragsnummer = 'PV-2024-001';")
        e = dataclasses.replace(Einstellungen.aus_umgebung(), umgebung="test")
        with TestClient(create_app(e, anmeldung=tokens.anmeldung())) as c:
            (vid,) = abfrage(cfg, "SELECT id FROM pacht.vertrag WHERE vertragsnummer = 'PV-2024-001';")[0]
            yield c, f"/api/m/{kennung}", cfg, kennung, vid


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


def test_auszug_pdf_und_csv(umgebung):
    c, b, cfg, _, vid = umgebung
    pfad = f"{b}/vorgaenge/VERTRAG/{vid}/auszug"
    assert c.get(f"{pfad}.pdf", headers=MARIA).status_code == 403
    r = c.get(f"{pfad}.pdf?sicht=bearbeitung", headers=RITA)
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf", r.text
    t = text(r.content)
    nummer = abfrage(cfg, "SELECT vorgangsnummer FROM pacht.vorgang WHERE objekt_art = 'VERTRAG' AND objekt_schluessel = %s",
                     str(vid))[0][0]
    assert f"Vorgangsauszug {nummer}" in t and "Einträge" in t and "Seite 1 von" in t
    assert "Prüfsummen-Kette" in t
    morgen = (date.today() + timedelta(days=1)).isoformat()
    t = text(c.get(f"{pfad}.pdf?von={morgen}", headers=RITA).content)
    assert "Keine Einträge" in t and "ab " in t
    assert c.get(f"{pfad}.pdf?von={morgen}&bis={date.today().isoformat()}", headers=RITA).status_code == 400
    r = c.get(f"{pfad}.csv?sicht=komplett", headers=RITA)
    zeilen = r.content.decode("utf-8").lstrip("﻿").splitlines()
    assert zeilen[0].startswith("Vorgang;Objekt;Zeitpunkt;Ebene;Aktion") and len(zeilen) > 1
    assert all(z.startswith(nummer) for z in zeilen[1:])
    assert c.get(f"{b}/vorgaenge/VERTRAG/999999/auszug.pdf", headers=RITA).status_code == 404


def test_auszug_am_vertrag_ablegen(umgebung):
    c, b, cfg, _, vid = umgebung
    assert c.post(f"{b}/vorgaenge/VERTRAG/{vid}/auszug/ablegen", headers=RITA, json={}).status_code == 403, \
        "Prüfung darf nicht bearbeiten"
    r = c.post(f"{b}/vorgaenge/VERTRAG/{vid}/auszug/ablegen", headers=VERA, json={"sicht": "fachlich"})
    assert r.status_code == 201, r.text
    assert abfrage(cfg, "SELECT dokument_art_code, mime_type FROM pacht.dokument WHERE id = %s",
                   r.json()["dokument_id"]) == [("SONSTIGES", "application/pdf")]
    assert abfrage(cfg, "SELECT count(*) FROM pacht.fn_vorgang_pruefen();")[0][0] == 0


def test_integritaet_im_arbeitskorb(umgebung):
    c, b, cfg, kennung, _ = umgebung
    vorher = c.get(f"{b}/integritaet", headers=RITA).json()
    assert vorher["letzte"] is None and vorher["unversiegelt"] > 0
    assert c.get(f"{b}/integritaet", headers=MARIA).status_code == 403
    a = c.post(f"{b}/auftraege", headers=RITA, json={"art": "integritaet_pruefen", "parameter": {"versiegeln": True}}).json()
    v = Mandantenverzeichnis(os.environ["PACHT_STEUER_DSN"], os.environ["PACHT_APP_DB_USER"],
                             os.environ["PACHT_APP_DB_PASSWORT"])
    try:
        w, m = Worker(v, name="test-worker", frist_s=60), v.mandant(kennung)
        w.ausfuehren(m, w._naechster(m))
    finally:
        v.schliessen()
    stand = c.get(f"{b}/integritaet", headers=VERA).json()
    assert stand["letzte"]["id"] == a["id"] and stand["letzte"]["status"] == "fertig"
    assert stand["letzte"]["ergebnis"]["ok"] is True and stand["unversiegelt"] == 0
    assert stand["letzte"]["angelegt_akteur"] == "Rita Revision (r.revision)"
