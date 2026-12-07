"""
Excel/ODS/CSV-Import mit Prüflauf (Phase 4.2, #368) – Referenzvergleich Plugin ↔ Web auf zwei Wegwerf-Mandanten:
dieselbe Demo-Tabelle (server/tests/daten/excel_musterstadt.csv, erfundene Namen, Flurstücke von Musterstadt)
einmal mit dem Fachdienst des Plugins, einmal über API und Worker. Prüflauf (Ampel je Zeile) und Bestand nach dem
Import („ergänzen“ und „ersetzen“) müssen gleich sein.

Dazu: Vorgaben je Kommune, Rechte (ersetzen nur Mandantenadministration, über die Rolle pacht_bestand, vorher eine
Sicherung, Begründung Pflicht), Nacharbeitsliste als CSV, Prüfkette gültig.
"""
import csv
import dataclasses
import io
import os
from contextlib import ExitStack
from pathlib import Path
from urllib.parse import quote

import psycopg2
import pytest
from fastapi.testclient import TestClient

from pachtkern import excel_importer as ei
from pachtkern.db import DatabaseManager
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
TABELLE = Path(__file__).parent / "daten" / "excel_musterstadt.csv"
MARIA = tokens.kopf()  # Sachbearbeitung: kein Import
FACH = tokens.kopf(benutzer="v.fach", name="Vera Fach", rollen=("fachadministration",))
ADMIN = tokens.kopf(benutzer="v.verwaltung", name="Volker Verwaltung",
                    rollen=("fachadministration", "mandantenadministration"))
PRAEFIX, VERTRAG, PAECHTER, ORT = "051245-003-", "IMP-T", "T-", "Musterstadt"


def sql(cfg, text, *werte):
    conn = psycopg2.connect(host=cfg.host, port=cfg.port, dbname=cfg.database, user=cfg.user, password=cfg.password)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute(text, werte)
        erg = cur.fetchall() if cur.description else None
    conn.close()
    return erg


@pytest.fixture(scope="module")
def zwei():
    with ExitStack() as stapel:
        plugin = stapel.enter_context(wegwerf.wegwerf_mandant())
        web = stapel.enter_context(wegwerf.wegwerf_mandant())
        e = dataclasses.replace(Einstellungen.aus_umgebung(), umgebung="test")
        c = stapel.enter_context(TestClient(create_app(e, anmeldung=tokens.anmeldung())))
        yield c, plugin, web


def worker_ausfuehren(c, kennung, auftrag, kopf):
    v = Mandantenverzeichnis(os.environ["PACHT_STEUER_DSN"], os.environ["PACHT_APP_DB_USER"],
                             os.environ["PACHT_APP_DB_PASSWORT"])
    try:
        w, mand = Worker(v, name="test-worker", frist_s=1), v.mandant(kennung)
        w.ausfuehren(mand, w._naechster(mand))
    finally:
        v.schliessen()
    return c.get(f"/api/m/{kennung}/auftraege/{auftrag['id']}", headers=kopf).json()


def plugin_lauf(cfg, ersetzen: bool):
    db = DatabaseManager(cfg)
    zeilen = ei.read_spreadsheet_sheet(TABELLE)
    start, ende, zuordnung = ei.auto_detect_header_and_mapping(zeilen)
    s = ei.PachtExcelImporter(db).run_dry_run(TABELLE, None, start, ende, PRAEFIX, zuordnung, VERTRAG)
    with db.sitzung(quelle="QGIS (Referenz)", grund="Excel-Import (Referenz)"):
        ei.PachtExcelImporter(db).execute_import(s, replace_existing=ersetzen, partei_praefix=PAECHTER, ort=ORT)
    return {r.excel_row: r.status for r in s.rows}


def bestand(cfg) -> dict:
    q = lambda t: sql(cfg, t)  # noqa: E731
    return {
        "parteien": q("SELECT partei_nr, nachname_oder_firma, vorname, ort, kassenzeichen_hkr FROM pacht.partei "
                      "ORDER BY partei_nr;"),
        "vertraege": q("SELECT v.vertragsnummer, p.partei_nr, v.vertragsart, v.status, v.pachtbeginn::text, "
                       "v.pachtzins_pauschal_eur::text, v.aktenzeichen FROM pacht.vertrag v "
                       "JOIN pacht.partei p ON p.id = v.paechter_id ORDER BY 1;"),
        "lose": q("SELECT v.vertragsnummer, pf.los_bezeichnung, pf.nutzungsart_code, pf.ist_teilflaeche, "
                  "round(ST_Area(pf.geom)), pf.flaeche_vertrag_m2::text, pf.pachtzins_berechnet_eur::text "
                  "FROM pacht.pacht_flaeche pf JOIN pacht.vertrag v ON v.id = pf.vertrag_id ORDER BY 1, 2;"),
        "bezuege": q("SELECT v.vertragsnummer, trim(r.alkis_gml_id), r.anteil_prozent::text FROM pacht.pacht_flurstueck_ref r "
                     "JOIN pacht.pacht_flaeche pf ON pf.id = r.pacht_flaeche_id JOIN pacht.vertrag v ON v.id = pf.vertrag_id "
                     "ORDER BY 1, 2;"),
    }


def web_pruefen(c, kennung, kopf):
    m = f"/api/m/{kennung}"
    v = c.get(f"{m}/import/excel/vorgaben", headers=kopf).json()
    assert v["alkis_praefix"] == PRAEFIX, v  # Vorschlag aus dem ALKIS-Bestand
    r = c.post(f"{m}/import/excel/datei?dateiname=Pachtliste.csv", headers=kopf, content=TABELLE.read_bytes())
    assert r.status_code == 200, r.text
    d = r.json()
    assert (d["start"], d["ende"], d["kopf"][4]) == (5, 11, "Flurst.-Nr."), d
    r = c.post(f"{m}/import/excel/pruefen", headers=kopf, json={"angaben": {
        "datei_id": d["datei_id"], "blatt": d["blatt"], "start": d["start"], "ende": d["ende"],
        "zuordnung": d["zuordnung"], "alkis_praefix": PRAEFIX, "vertrags_praefix": VERTRAG}})
    assert r.status_code == 202, r.text
    a = worker_ausfuehren(c, kennung, r.json(), kopf)
    assert a["status"] == "fertig", a.get("fehler")
    return a


def test_rechte_und_vorgaben(zwei):
    c, _, (kw, _) = zwei
    m = f"/api/m/{kw}"
    assert c.get(f"{m}/import/excel/vorgaben", headers=MARIA).status_code == 403
    v = c.get(f"{m}/import/excel/vorgaben", headers=FACH).json()
    assert v["vertrags_praefix"].startswith("IMP-") and not v["darf_ersetzen"]
    assert c.get(f"{m}/import/excel/vorgaben", headers=ADMIN).json()["darf_ersetzen"]
    r = c.post(f"{m}/import/excel/datei?dateiname=liste.pdf", headers=FACH, content=b"%PDF-")
    assert r.status_code == 422 and ".xlsx" in r.json()["detail"]


def test_ergaenzen_wie_im_plugin(zwei):
    c, (kp, cfg_p), (kw, cfg_w) = zwei
    referenz = plugin_lauf(cfg_p, ersetzen=False)
    a = web_pruefen(c, kw, FACH)
    erg = a["ergebnis"]
    assert {z["zeile"]: {"gruen": "GREEN", "gelb": "YELLOW", "rot": "RED"}[z["status"]] for z in erg["zeilen"]} == referenz
    assert (erg["zaehler"]["gruen"], erg["zaehler"]["gelb"], erg["zaehler"]["rot"]) == (2, 3, 2)
    z9 = next(z for z in erg["zeilen"] if z["zeile"] == 9)
    assert "Pächter unbekannt" in z9["hinweise"][0]
    # ersetzen nur Mandantenadministration
    m = f"/api/m/{kw}"
    r = c.post(f"{m}/import/excel/import", headers={**FACH, "X-Pacht-Begruendung": quote("Test")},
               json={"pruef_auftrag_id": a["id"], "modus": "ersetzen", "paechter_praefix": PAECHTER, "ort": ORT})
    assert r.status_code == 403
    r = c.post(f"{m}/import/excel/import", headers=FACH,
               json={"pruef_auftrag_id": a["id"], "modus": "ergaenzen", "paechter_praefix": PAECHTER, "ort": ORT})
    assert r.status_code == 202, r.text
    i = worker_ausfuehren(c, kw, r.json(), FACH)
    assert i["status"] == "fertig", i.get("fehler")
    assert i["ergebnis"]["zaehler"]["vertraege"] == 5 and i["ergebnis"]["pruefkette_befunde"] == 0
    assert [z["zeile"] for z in i["ergebnis"]["nacharbeit"]] == [6, 7, 9, 10, 11]
    assert bestand(cfg_w) == bestand(cfg_p)
    # Quelle in den Vorgängen: Web, mit Grund
    assert sql(cfg_w, "SELECT count(*) FROM pacht.vorgang_aktion WHERE quelle LIKE 'Web%%Excel-Import' "
                      "AND grund LIKE 'Excel-Import%%';")[0][0] > 0
    # Vorgaben gemerkt
    v = c.get(f"{m}/import/excel/vorgaben", headers=FACH).json()
    assert (v["vertrags_praefix"], v["paechter_praefix"], v["ort"]) == (VERTRAG, PAECHTER, ORT)
    # Nacharbeitsliste als CSV
    r = c.get(f"{m}/import/excel/{i['id']}/nacharbeit.csv", headers=FACH)
    assert r.status_code == 200 and r.content.startswith("﻿".encode())
    zeilen = list(csv.reader(io.StringIO(r.content.decode("utf-8-sig")), delimiter=";"))
    assert [z[0] for z in zeilen[1:]] == ["6", "7", "9", "10", "11"] and zeilen[3][1] == "rot" and zeilen[3][2] == "-"
    # die hochgeladene Datei ist entfernt – derselbe Prüflauf lässt sich nicht noch einmal importieren
    r = c.post(f"{m}/import/excel/import", headers=FACH,
               json={"pruef_auftrag_id": a["id"], "modus": "ergaenzen", "paechter_praefix": PAECHTER, "ort": ORT})
    assert r.status_code == 404


def test_ersetzen_wie_im_plugin(zwei):
    c, (kp, cfg_p), (kw, cfg_w) = zwei
    plugin_lauf(cfg_p, ersetzen=True)
    a = web_pruefen(c, kw, ADMIN)
    m = f"/api/m/{kw}"
    daten = {"pruef_auftrag_id": a["id"], "modus": "ersetzen", "paechter_praefix": PAECHTER, "ort": ORT}
    r = c.post(f"{m}/import/excel/import", headers=ADMIN, json=daten)
    assert r.status_code == 422 and r.json()["begruendung_noetig"]
    r = c.post(f"{m}/import/excel/import", headers={**ADMIN, "X-Pacht-Begruendung": quote("Neuaufbau aus der Liste")},
               json=daten)
    assert r.status_code == 202, r.text
    i = worker_ausfuehren(c, kw, r.json(), ADMIN)
    assert i["status"] == "fertig", i.get("fehler")
    assert i["ergebnis"]["vorher"]["dateiname"].endswith(".gpkg") and i["ergebnis"]["pruefkette_befunde"] == 0
    assert bestand(cfg_w) == bestand(cfg_p)
    # nur die Verträge der Liste; neue IDs beginnen wieder bei 1 (wie RESTART IDENTITY)
    assert sql(cfg_w, "SELECT count(*), min(id) FROM pacht.vertrag;")[0] == (5, 1)
    assert sql(cfg_w, "SELECT count(*) FROM pacht.fn_vorgang_pruefen();")[0][0] == 0
    # die Sicherung vorher lässt sich herunterladen
    r = c.get(f"{m}/sicherung/{i['id']}.gpkg?teil=vorher", headers=ADMIN)
    assert r.status_code == 200 and r.content.startswith(b"SQLite format 3\x00")
