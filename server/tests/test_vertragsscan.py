"""Vertragsscan mit Texterkennung (#309): hochladen, Analyse im Worker, neuer Vertrag bzw. Zuordnung – auf einem
Wegwerf-Mandanten. Der Scan ohne Textebene prüft die echte Texterkennung (Tesseract im Container)."""
import dataclasses
import os

import psycopg2
import pytest
from fastapi.testclient import TestClient

from pachtkern.pdf_lesen import ocr_status
from pachtserver.config import Einstellungen
from pachtserver.main import create_app
from pachtserver.mandanten import Mandantenverzeichnis
from pachtserver.worker import Worker

import tokens
import wegwerf
from pdf_beispiel import VERTRAG_MUSTERSTADT, bild_pdf, pdf_mit_text

pytestmark = pytest.mark.skipif(not wegwerf.VORHANDEN, reason="keine Eigentümer-Zugangsdaten (PACHT_ADMIN_*)")
MARIA = tokens.kopf()
AUSKUNFT = tokens.kopf(benutzer="a.auskunft", rollen=("auskunft",))
TEXT_PDF = pdf_mit_text(VERTRAG_MUSTERSTADT)


@pytest.fixture(scope="module")
def umgebung():
    with wegwerf.wegwerf_mandant() as (kennung, cfg):
        e = dataclasses.replace(Einstellungen.aus_umgebung(), umgebung="test")
        with TestClient(create_app(e, anmeldung=tokens.anmeldung())) as c:
            yield c, f"/api/m/{kennung}", cfg, kennung


def abfrage(cfg, sql_text, *werte):
    conn = psycopg2.connect(host=cfg.host, port=cfg.port, dbname=cfg.database, user=cfg.user, password=cfg.password)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute(sql_text, werte)
        erg = cur.fetchall() if cur.description else None
    conn.close()
    return erg


def scannen(c, b, kennung, inhalt, name="Scan.pdf"):
    r = c.post(f"{b}/vertragsscan?dateiname={name}", headers={**MARIA, "Content-Type": "application/pdf"}, content=inhalt)
    assert r.status_code == 202, r.text
    v = Mandantenverzeichnis(os.environ["PACHT_STEUER_DSN"], os.environ["PACHT_APP_DB_USER"],
                             os.environ["PACHT_APP_DB_PASSWORT"])
    try:
        w, m = Worker(v, name="test-worker", frist_s=60), v.mandant(kennung)
        w.ausfuehren(m, w._naechster(m))
    finally:
        v.schliessen()
    a = c.get(f"{b}/auftraege/{r.json()['auftrag']['id']}", headers=MARIA).json()
    assert a["status"] == "fertig", a
    return r.json()["datei_id"], c.get(f"{b}/vertragsscan/{r.json()['datei_id']}", headers=MARIA).json()


def test_vorgaben_und_rechte(umgebung):
    c, b, *_ = umgebung
    v = c.get(f"{b}/vertragsscan-vorgaben", headers=MARIA).json()
    assert v["ocr"] is ocr_status()["kann_ocr"] and v["vertragsnummer"].startswith("PV-") and v["nutzungsarten"]
    assert c.post(f"{b}/vertragsscan?dateiname=x.pdf", headers=AUSKUNFT, content=TEXT_PDF).status_code == 403
    r = c.post(f"{b}/vertragsscan?dateiname=x.docx", headers=MARIA, content=b"PK..")
    assert r.status_code == 422


def test_neuer_vertrag_aus_scan(umgebung):
    c, b, cfg, kennung = umgebung
    datei, a = scannen(c, b, kennung, TEXT_PDF)
    f = a["felder"]
    assert f["vertragsnummer"]["wert"] == "LP-2026-777" and f["paechter"]["wert"]["nachname_oder_firma"] == "Probe"
    assert f["pachtbeginn"]["wert"] == "2026-10-01" and f["pachtzins"]["wert"] == {"betrag": 250.0, "bezug": "JAHR"}
    flst = a["flurstuecke"][0]
    assert flst["status"] == "GEFUNDEN" and flst["gml_id"] == "DEALKS0000000104"
    assert not flst["kandidaten"][0]["verpachtet_in"], "Flurstück 104 ist in den Demodaten frei"
    assert a["vertrag_vorschlaege"] == [], "kein Vertrag mit dieser Nummer oder diesem Flurstück"
    assert c.get(f"{b}/vertragsscan/{datei}/inhalt", headers=MARIA).content == TEXT_PDF
    daten = {"vertragsnummer": "LP-2026-777", "pachtbeginn": "2026-10-01", "pachtende": "2032-09-30",
             "aktenzeichen": "23.4-9001/2026", "kuendigungsfrist_monate": 6, "zahlungsweise": "JAEHRLICH",
             "pachtzins": {"betrag": 250, "bezug": "JAHR"},
             "neuer_paechter": {"partei_nr": "P-SCAN-1", "anrede": "Herr", "vorname": "Paul",
                                "nachname_oder_firma": "Probe", "strasse_hausnr": "Feldweg 3", "plz": "48143",
                                "ort": "Musterstadt"},
             "flurstuecke": [{"gml_id": "DEALKS0000000104", "los_bezeichnung": "Los 1 – Flst. 104",
                              "nutzungsart_code": "ACKER"}]}
    r = c.post(f"{b}/vertragsscan/{datei}/anlegen", headers=MARIA, json={"daten": daten})
    assert r.status_code == 201, r.text
    v = c.get(f"{b}/vertraege/LP-2026-777", headers=MARIA).json()
    assert v["status"] == "ENTWURF" and v["anzahl_lose"] == 1 and v["paechter_name"] == "Probe, Paul"
    assert v["jahrespacht_eur"] == 250 or v["pachtzins_pauschal_eur"] == 250
    doks = c.get(f"{b}/vertraege/LP-2026-777/dokumente", headers=MARIA).json()
    assert [(d["dokument_art_code"], d["ist_aktiv"]) for d in doks] == [("VERTRAG_SCAN", True)]
    assert c.get(f"{b}/dokumente-suche?text=Pachtverhaeltnis", headers=MARIA).json()["gesamt"] == 1
    assert c.get(f"{b}/vertragsscan/{datei}", headers=MARIA).status_code == 404, "Zwischenablage geleert"
    assert abfrage(cfg, "SELECT quelle FROM pacht.vorgang_aktion WHERE aktion = 'VERTRAG_ANGELEGT' "
                        "ORDER BY id DESC LIMIT 1;")[0][0] == "Web – Vertragsscan"
    r = c.post(f"{b}/vertragsscan/{datei}/anlegen", headers=MARIA, json={"daten": daten})
    assert r.status_code == 404


@pytest.mark.skipif(not ocr_status()["kann_ocr"], reason="ohne Tesseract")
def test_scan_ohne_textebene_zuordnen(umgebung):
    c, b, cfg, kennung = umgebung
    datei, a = scannen(c, b, kennung, bild_pdf(TEXT_PDF), "Vertrag gescannt.pdf")
    assert a["ocr_seiten"] == 1 and a["felder"]["vertragsnummer"]["wert"] == "LP-2026-777"
    werte = {"aktenzeichen": "23.4-9001/2026", "pachtende": "2032-09-30"}
    diffs = c.post(f"{b}/vertragsscan/{datei}/vergleich", headers=MARIA,
                   json={"vertragsnummer": "PV-2023-003", "werte": werte}).json()
    assert {d["feld"] for d in diffs} == {"aktenzeichen", "pachtende"}
    r = c.post(f"{b}/vertragsscan/{datei}/zuordnen", headers=MARIA,
               json={"vertragsnummer": "PV-2023-003", "aktiv": False, "uebernehmen": {"aktenzeichen": "23.4-9001/2026"}})
    assert r.status_code == 200, r.text
    v = c.get(f"{b}/vertraege/PV-2023-003", headers=MARIA).json()
    assert v["aktenzeichen"] == "23.4-9001/2026"
    doks = c.get(f"{b}/vertraege/PV-2023-003/dokumente", headers=MARIA).json()
    scan = [d for d in doks if d["dokument_art_code"] == "VERTRAG_SCAN"]
    assert len(scan) == 1 and scan[0]["ist_aktiv"], "erste Version wird aktiv, auch wenn nicht verlangt"
    assert abfrage(cfg, "SELECT quelle FROM pacht.dokument_text WHERE dokument_id = %s;", scan[0]["id"]) == \
        [("TEXTERKENNUNG",)]
    assert c.post(f"{b}/vertragsscan/{datei}/zuordnen", headers=MARIA,
                  json={"vertragsnummer": "PV-2023-003", "uebernehmen": {"status": "AKTIV"}}).status_code == 404


def test_verwerfen_und_aufraeumen(umgebung):
    c, b, cfg, kennung = umgebung
    datei, _ = scannen(c, b, kennung, TEXT_PDF)
    assert c.delete(f"{b}/vertragsscan/{datei}", headers=MARIA).status_code == 200
    assert c.get(f"{b}/vertragsscan/{datei}", headers=MARIA).status_code == 404
    abfrage(cfg, "INSERT INTO pacht_job.datei (dateiname, inhalt, groesse, angelegt_kennung, angelegt_am) VALUES "
                 "('alt.pdf', '\\x00', 1, 'x', now() - interval '8 days');")
    from pachtserver import vertragsscan

    conn = psycopg2.connect(host=cfg.host, port=cfg.port, dbname=cfg.database, user=cfg.user, password=cfg.password)
    conn.autocommit = True
    assert vertragsscan.aufraeumen(conn) == 1
    conn.close()
    assert abfrage(cfg, "SELECT count(*) FROM pacht.fn_vorgang_pruefen();")[0][0] == 0


@pytest.mark.skipif(not ocr_status()["kann_ocr"], reason="ohne Tesseract")
def test_erschliessen_mit_texterkennung(umgebung):
    c, b, cfg, kennung = umgebung
    (vid,) = abfrage(cfg, "SELECT id FROM pacht.vertrag WHERE vertragsnummer = 'PV-2024-001';")[0]
    scan = bild_pdf(pdf_mit_text(["Vereinbarung ueber die Wegenutzung", "Zufahrt ueber den Wirtschaftsweg"]))
    abfrage(cfg, "INSERT INTO pacht.dokument (vertrag_id, dokument_art_code, titel, dateiname, mime_type, ablage, "
                 "inhalt, groesse_bytes, ist_aktiv) VALUES (%s, 'SONSTIGES', 'Altscan', 'altscan.pdf', "
                 "'application/pdf', 'DB', %s, %s, TRUE);", vid, psycopg2.Binary(scan), len(scan))
    r = c.post(f"{b}/auftraege", headers=MARIA, json={"art": "dokumente_erschliessen", "parameter": {}})
    v = Mandantenverzeichnis(os.environ["PACHT_STEUER_DSN"], os.environ["PACHT_APP_DB_USER"],
                             os.environ["PACHT_APP_DB_PASSWORT"])
    try:
        w, m = Worker(v, name="test-worker", frist_s=60), v.mandant(kennung)
        w.ausfuehren(m, w._naechster(m))
    finally:
        v.schliessen()
    a = c.get(f"{b}/auftraege/{r.json()['id']}", headers=MARIA).json()
    assert a["status"] == "fertig" and a["ergebnis"]["davon_texterkennung"] >= 1, a
    t = c.get(f"{b}/dokumente-suche?text=Wirtschaftsweg", headers=MARIA).json()
    assert [x["titel"] for x in t["treffer"]] == ["Altscan"]


def test_nur_eigene_dateien(umgebung):
    """Fremde Dateien der Zwischenablage (Sicherung, Scan einer anderen Person) bleiben unsichtbar (Web #9)."""
    c, b, cfg, _ = umgebung
    sicherung = abfrage(cfg, "INSERT INTO pacht_job.datei (dateiname, inhalt, groesse, angelegt_kennung) "
                             "VALUES ('sicherung.gpkg', 'geheim', 6, 'v.verwaltung') RETURNING id;")[0][0]
    fremd = abfrage(cfg, "INSERT INTO pacht_job.datei (dateiname, inhalt, groesse, angelegt_kennung, zweck, ergebnis) "
                         "VALUES ('Scan.pdf', '%%PDF geheim', 11, 's.andere', 'vertragsscan', '{\"felder\": {}}') "
                         "RETURNING id;")[0][0]
    for d in (sicherung, fremd):
        assert c.get(f"{b}/vertragsscan/{d}", headers=MARIA).status_code == 404
        assert c.get(f"{b}/vertragsscan/{d}/inhalt", headers=MARIA).status_code == 404
        assert c.post(f"{b}/vertragsscan/{d}/zuordnen", headers=MARIA,
                      json={"vertragsnummer": "PV-2024-001", "aktiv": False}).status_code == 404
        assert c.post(f"{b}/vertragsscan/{d}/vergleich", headers=MARIA,
                      json={"vertragsnummer": "PV-2024-001", "werte": {}}).status_code == 404
        c.delete(f"{b}/vertragsscan/{d}", headers=MARIA)
    assert abfrage(cfg, "SELECT count(*) FROM pacht_job.datei WHERE id IN (%s, %s);", sicherung, fremd) == [(2,)]
    # die Analyse eines fremden Uploads lässt sich auch nicht über den allgemeinen Auftrags-Endpunkt starten
    r = c.post(f"{b}/auftraege", headers=MARIA, json={"art": "vertragsscan_analysieren",
                                                      "parameter": {"datei_id": sicherung}})
    assert r.status_code == 400, r.text
    abfrage(cfg, "DELETE FROM pacht_job.datei WHERE id IN (%s, %s);", sicherung, fremd)
