"""
GeoPackage-Sicherung und Wiederherstellung je Mandant (Phase 4.1, #367) über die API und den Worker – auf zwei
Wegwerf-Mandanten aus dem Demobestand („quelle“ und „ziel“):

- Sicherung erstellen (Hintergrundaufgabe) und herunterladen; Rechte
- Sicherung prüfen und im Modus „ersetzen“ auf einem anderen Mandanten einspielen – vorher automatisch eine Sicherung
  des Zielbestands, Begründung Pflicht. Danach ist der Bestand gleich der Quelle („Fingerabdruck“: Pächter, Verträge,
  Lose mit Umriss, Bezüge, Gliederung, Dokumente nach Prüfsumme, Vorgänge mit Prüfsummen) und die Prüfkette gültig.
- „zusammenführen“: neue Pächter und Verträge kommen dazu, Vorhandenes bleibt
- Parallelbetrieb: Sicherung des Plugins im Web einspielbar, Sicherung des Webs im Plugin
- Grenzen: Ablage im Dateisystem, Worker ohne Zugang für Bestandsaufgaben
Der Worker arbeitet für das Einspielen mit dem Benutzer der Rolle pacht_bestand (PACHT_BESTAND_DB_USER).
"""
import dataclasses
import os
import tempfile
from contextlib import ExitStack
from pathlib import Path
from urllib.parse import quote

import psycopg2
import pytest
from fastapi.testclient import TestClient

from pachtkern.db import DatabaseManager
from pachtkern.geopackage_transfer import PachtGeoPackageTransfer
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
MARIA = tokens.kopf()  # Sachbearbeitung: darf sichern, nicht einspielen
ANTON = tokens.kopf(benutzer="a.auskunft", name="Anton Auskunft", rollen=("auskunft",))
MANDA = tokens.kopf(benutzer="m.mandant", name="Manda Mandant", rollen=("mandantenadministration",))


def mit_grund(kopf, grund="Wiederherstellung (Test)"):
    return {**kopf, "X-Pacht-Begruendung": quote(grund)}


def sql(cfg, text, *werte):
    conn = psycopg2.connect(host=cfg.host, port=cfg.port, dbname=cfg.database, user=cfg.user, password=cfg.password)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute("SELECT set_config('pacht.quelle', 'QGIS (Test)', false), "
                    "set_config('pacht.aenderungsgrund', 'Test', false);")
        cur.execute(text, werte)
        erg = cur.fetchall() if cur.description else None
    conn.close()
    return erg


@pytest.fixture(scope="module")
def zwei():
    with ExitStack() as stapel:
        quelle = stapel.enter_context(wegwerf.wegwerf_mandant())
        ziel = stapel.enter_context(wegwerf.wegwerf_mandant())
        e = dataclasses.replace(Einstellungen.aus_umgebung(), umgebung="test")
        c = stapel.enter_context(TestClient(create_app(e, anmeldung=tokens.anmeldung())))
        yield c, quelle, ziel


def worker_ausfuehren(c, kennung, auftrag, kopf):
    """Den wartenden Auftrag nur für diesen Mandanten ausführen (wie der Worker) und seinen Stand liefern."""
    v = Mandantenverzeichnis(os.environ["PACHT_STEUER_DSN"], os.environ["PACHT_APP_DB_USER"],
                             os.environ["PACHT_APP_DB_PASSWORT"])
    try:
        w, mand = Worker(v, name="test-worker", frist_s=1), v.mandant(kennung)
        w.ausfuehren(mand, w._naechster(mand))
    finally:
        v.schliessen()
    return c.get(f"/api/m/{kennung}/auftraege/{auftrag['id']}", headers=kopf).json()


def fingerabdruck(cfg) -> dict:
    """Bestand ohne Zeitstempel der Wiederherstellung – gleich, wenn 1:1 wiederhergestellt."""
    q = lambda t: sql(cfg, t)  # noqa: E731
    return {
        "parteien": q("SELECT id, partei_nr, nachname_oder_firma, vorname, iban FROM pacht.partei ORDER BY id;"),
        "vertraege": q("SELECT id, vertragsnummer, paechter_id, status, pachtzins_pauschal_eur::text "
                       "FROM pacht.vertrag ORDER BY id;"),
        "lose": q("SELECT id, vertrag_id, los_bezeichnung, aktiv, round(ST_Area(geom)), md5(ST_AsBinary(geom)) "
                  "FROM pacht.pacht_flaeche ORDER BY id;"),
        "bezuege": q("SELECT pacht_flaeche_id, trim(alkis_gml_id), status_zuordnung FROM pacht.pacht_flurstueck_ref "
                     "ORDER BY id;"),
        "gliederung": q("SELECT trim(alkis_gml_id), bezeichnung, pacht_flaeche_id, aktiv FROM pacht.teilflaeche "
                        "ORDER BY id;"),
        "dokumente": q("SELECT vertrag_id, dokument_art_code, titel, version, ist_aktiv, md5(inhalt) "
                       "FROM pacht.dokument ORDER BY id;"),
        "aufgaben": q("SELECT id, titel, status FROM pacht.aufgabe ORDER BY id;"),
        # Prüfsummen nicht: das Einspielen versiegelt noch offene Einträge (fn_vorgang_versiegeln); die Kette prüft
        # der Test getrennt
        "vorgaenge": q("SELECT id, vorgang_id, aktion, grund, akteur FROM pacht.vorgang_aktion ORDER BY id;"),
    }


def test_sicherung_erstellen_und_rechte(zwei):
    c, (kq, cfg_q), _ = zwei
    m = f"/api/m/{kq}"
    assert c.post(f"{m}/sicherung", headers=ANTON).status_code == 403
    r = c.post(f"{m}/sicherung", headers=MARIA)
    assert r.status_code == 202, r.text
    a = worker_ausfuehren(c, kq, r.json(), MARIA)
    assert a["status"] == "fertig", a.get("fehler")
    erg = a["ergebnis"]
    assert erg["dateiname"].endswith(".gpkg") and erg["zaehler"]["vertraege"] == 3 and erg["zaehler"]["parteien"] >= 3
    d = c.get(f"{m}/sicherung/{a['id']}.gpkg", headers=MARIA)
    assert d.status_code == 200 and d.content.startswith(b"SQLite format 3\x00")
    assert "attachment" in d.headers["content-disposition"]
    # nur die eigene Sicherung; einspielen nur Mandantenadministration
    assert c.get(f"{m}/sicherung/{a['id']}.gpkg", headers=MANDA).status_code == 404
    assert c.post(f"{m}/sicherung/pruefen", headers=MARIA, content=d.content).status_code == 403
    assert c.post(f"{m}/sicherung/einspielen", headers=MARIA, json={"datei_id": 1, "modus": "ersetzen"}).status_code == 403


def test_ersetzen_auf_anderem_mandanten(zwei):
    c, (kq, cfg_q), (kz, cfg_z) = zwei
    # Quelle verändern, damit sich Quelle und Ziel unterscheiden: neuer Pächter, Vertrag geändert, Dokument
    sql(cfg_q, "UPDATE pacht.partei SET vorname = 'Quellwert' WHERE id = 1;")
    sql(cfg_q, "UPDATE pacht.vertrag SET pachtzins_pauschal_eur = 999.5 WHERE id = 2;")
    sql(cfg_q, "INSERT INTO pacht.partei (partei_nr, nachname_oder_firma, ort) VALUES ('Q-1', 'Quellhof GbR', 'Musterstadt');")
    # ein älterer Web-Vorgang ohne Grund, dessen Aktion erst danach begründungspflichtig wurde: Die Geschichte muss sich
    # trotzdem 1:1 zurückschreiben lassen (Pflegemodus, Migration 0013)
    conn = psycopg2.connect(host=cfg_q.host, port=cfg_q.port, dbname=cfg_q.database, user=cfg_q.user,
                            password=cfg_q.password)
    with conn, conn.cursor() as cur:
        cur.execute("UPDATE pacht.vorgang_aktionsart SET begruendung = 'OPTIONAL' WHERE code = 'PAECHTER_GEAENDERT';")
        cur.execute("SELECT set_config('pacht.quelle', 'Web (Test)', true);")
        cur.execute("UPDATE pacht.partei SET telefon = '0000 111' WHERE id = 2;")
    conn.close()
    sql(cfg_q, "UPDATE pacht.vorgang_aktionsart SET begruendung = 'PFLICHT' WHERE code = 'PAECHTER_GEAENDERT';")
    assert sql(cfg_q, "SELECT count(*) FROM pacht.vorgang_aktion WHERE quelle = 'Web (Test)' AND grund IS NULL "
                      "AND aktion = 'PAECHTER_GEAENDERT';")[0][0] == 1
    r = c.post(f"/api/m/{kq}/sicherung", headers=MANDA)
    a = worker_ausfuehren(c, kq, r.json(), MANDA)
    assert a["status"] == "fertig", a.get("fehler")
    datei = c.get(f"/api/m/{kq}/sicherung/{a['id']}.gpkg", headers=MANDA).content
    soll = fingerabdruck(cfg_q)
    assert fingerabdruck(cfg_z) != soll

    # prüfen
    m = f"/api/m/{kz}"
    assert c.post(f"{m}/sicherung/pruefen", headers=MANDA, content=b"kein GeoPackage").status_code == 422
    r = c.post(f"{m}/sicherung/pruefen?dateiname=Test.gpkg", headers=MANDA, content=datei)
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["info"]["count_vertraege"] == 3 and p["info"]["count_parteien"] == len(soll["parteien"])
    assert p["info"]["enthaelt_dokumente"] and p["hinweise"] == []
    # ersetzen: Begründung Pflicht, unbekannter Modus abgewiesen
    r = c.post(f"{m}/sicherung/einspielen", headers=MANDA, json={"datei_id": p["datei_id"], "modus": "ersetzen"})
    assert r.status_code == 422 and r.json()["begruendung_noetig"], r.text
    assert c.post(f"{m}/sicherung/einspielen", headers=mit_grund(MANDA),
                  json={"datei_id": p["datei_id"], "modus": "x"}).status_code == 422
    vorher_ziel = fingerabdruck(cfg_z)
    vorher_ziel_kette = sql(cfg_z, "SELECT count(kette) FROM pacht.vorgang_aktion;")[0][0]
    r = c.post(f"{m}/sicherung/einspielen", headers=mit_grund(MANDA, "Umzug auf neuen Server"),
               json={"datei_id": p["datei_id"], "modus": "ersetzen"})
    assert r.status_code == 202, r.text
    a = worker_ausfuehren(c, kz, r.json(), MANDA)
    assert a["status"] == "fertig", a.get("fehler")
    assert a["ergebnis"]["pruefkette_befunde"] == 0 and a["ergebnis"]["zaehler"]["vertraege"] == 3
    # Ziel = Quelle, Prüfkette gültig
    assert fingerabdruck(cfg_z) == soll
    # Web #18: Wiederherstellung in der Steuerdatenbank festgehalten (Person, Grund, Datei, Stand vorher/nachher)
    assert a["ergebnis"]["pruefspur_festgehalten"] is True and a["ergebnis"]["anker_befund"] is None
    import hashlib
    v = Mandantenverzeichnis(os.environ["PACHT_STEUER_DSN"], os.environ["PACHT_APP_DB_USER"],
                             os.environ["PACHT_APP_DB_PASSWORT"])
    conn = v.steuer_verbindung()
    try:
        with conn, conn.cursor() as cur:
            cur.execute("SELECT kennung, anzahl, details FROM pruefspur_anker WHERE mandant = %s "
                        "AND anlass = 'wiederherstellung' ORDER BY id DESC LIMIT 1;", (kz,))
            kennung, anzahl, details = cur.fetchone()
    finally:
        conn.close()
    assert kennung == "m.mandant" and details["grund"] == "Umzug auf neuen Server" and details["modus"] == "ersetzen"
    assert details["datei_sha256"] == hashlib.sha256(datei).hexdigest() and details["befunde"] == 0
    assert anzahl == sql(cfg_z, "SELECT count(kette) FROM pacht.vorgang_aktion;")[0][0]
    assert details["vorher"]["anzahl"] == vorher_ziel_kette
    assert sql(cfg_z, "SELECT count(*) FROM pacht.fn_vorgang_pruefen();")[0][0] == 0
    # die automatische Sicherung vorher enthält den alten Zielbestand
    vorher = c.get(f"{m}/sicherung/{a['id']}.gpkg?teil=vorher", headers=MANDA)
    assert vorher.status_code == 200 and vorher.content.startswith(b"SQLite format 3\x00")
    with tempfile.TemporaryDirectory() as ordner:
        pfad = Path(ordner) / "vorher.gpkg"
        pfad.write_bytes(vorher.content)
        info = PachtGeoPackageTransfer(DatabaseManager(cfg_z)).inspect_gpkg(pfad)
    assert info["count_parteien"] == len(vorher_ziel["parteien"])
    # die hochgeladene Datei ist aus der Zwischenablage entfernt
    assert sql(cfg_z, "SELECT count(*) FROM pacht_job.datei WHERE id = %s;", p["datei_id"])[0][0] == 0


def test_zusammenfuehren(zwei):
    c, (kq, cfg_q), (kz, cfg_z) = zwei
    # Quelle bekommt einen weiteren Pächter, das Ziel einen eigenen – beide sollen danach im Ziel stehen
    sql(cfg_q, "INSERT INTO pacht.partei (partei_nr, nachname_oder_firma, ort) VALUES ('Q-2', 'Neuhof KG', 'Musterstadt');")
    sql(cfg_z, "INSERT INTO pacht.partei (partei_nr, nachname_oder_firma, ort) VALUES ('Z-1', 'Zielhof', 'Musterstadt');")
    r = c.post(f"/api/m/{kq}/sicherung", headers=MANDA)
    a = worker_ausfuehren(c, kq, r.json(), MANDA)
    datei = c.get(f"/api/m/{kq}/sicherung/{a['id']}.gpkg", headers=MANDA).content
    m = f"/api/m/{kz}"
    p = c.post(f"{m}/sicherung/pruefen", headers=MANDA, content=datei).json()
    r = c.post(f"{m}/sicherung/einspielen", headers=MANDA, json={"datei_id": p["datei_id"], "modus": "zusammenfuehren"})
    assert r.status_code == 202, r.text  # ohne Begründung: ändert nichts Vorhandenes
    a = worker_ausfuehren(c, kz, r.json(), MANDA)
    assert a["status"] == "fertig" and a["ergebnis"]["pruefkette_befunde"] == 0, a.get("fehler") or a["ergebnis"]
    assert "vorher" not in a["ergebnis"]
    nummern = {n for (n,) in sql(cfg_z, "SELECT partei_nr FROM pacht.partei;")}
    assert {"Q-1", "Q-2", "Z-1"} <= nummern
    assert sql(cfg_z, "SELECT count(*) FROM pacht.vertrag;")[0][0] == 3  # über die Vertragsnummer abgeglichen
    assert sql(cfg_z, "SELECT count(*) FROM pacht.vorgang_aktion WHERE quelle = 'GeoPackage-Import';")[0][0] > 0


def test_parallelbetrieb_mit_dem_plugin(zwei):
    c, (kq, cfg_q), (kz, cfg_z) = zwei
    with tempfile.TemporaryDirectory() as ordner:
        # Sicherung aus dem Plugin → im Web ersetzen
        pfad = Path(ordner) / "plugin.gpkg"
        plugin = DatabaseManager(cfg_q)
        with plugin.sitzung(quelle="QGIS (Paralleltest)"):
            PachtGeoPackageTransfer(plugin).export_to_gpkg(pfad)
        m = f"/api/m/{kz}"
        p = c.post(f"{m}/sicherung/pruefen", headers=MANDA, content=pfad.read_bytes()).json()
        r = c.post(f"{m}/sicherung/einspielen", headers=mit_grund(MANDA, "Übernahme aus dem Plugin"),
                   json={"datei_id": p["datei_id"], "modus": "ersetzen"})
        a = worker_ausfuehren(c, kz, r.json(), MANDA)
        assert a["status"] == "fertig" and a["ergebnis"]["pruefkette_befunde"] == 0, a.get("fehler") or a["ergebnis"]
        assert fingerabdruck(cfg_z) == fingerabdruck(cfg_q)
        # Sicherung aus dem Web → im Plugin einspielen (Ziel: Quelle; vorher dort etwas ändern)
        sql(cfg_q, "UPDATE pacht.partei SET vorname = 'geändert' WHERE id = 1;")
        r = c.post(f"{m}/sicherung", headers=MANDA)
        a = worker_ausfuehren(c, kz, r.json(), MANDA)
        web = Path(ordner) / "web.gpkg"
        web.write_bytes(c.get(f"{m}/sicherung/{a['id']}.gpkg", headers=MANDA).content)
        with plugin.sitzung(quelle="QGIS (Paralleltest)"):
            PachtGeoPackageTransfer(plugin).import_from_gpkg(web, replace_existing=True)
    assert fingerabdruck(cfg_q) == fingerabdruck(cfg_z)
    assert sql(cfg_q, "SELECT count(*) FROM pacht.fn_vorgang_pruefen();")[0][0] == 0


def test_grenzen(zwei, monkeypatch):
    c, (kq, cfg_q), (kz, cfg_z) = zwei
    # Worker ohne Zugang für Bestandsaufgaben: Auftrag endet mit verständlichem Fehler, nichts geändert
    r = c.post(f"/api/m/{kq}/sicherung", headers=MANDA)
    datei = c.get(f"/api/m/{kq}/sicherung/{worker_ausfuehren(c, kq, r.json(), MANDA)['id']}.gpkg", headers=MANDA).content
    p = c.post(f"/api/m/{kz}/sicherung/pruefen", headers=MANDA, content=datei).json()
    r = c.post(f"/api/m/{kz}/sicherung/einspielen", headers=mit_grund(MANDA),
               json={"datei_id": p["datei_id"], "modus": "ersetzen"})
    vorher = fingerabdruck(cfg_z)
    monkeypatch.delenv("PACHT_BESTAND_DB_USER")
    a = worker_ausfuehren(c, kz, r.json(), MANDA)
    assert a["status"] == "fehler" and "Bestandsaufgaben" in a["fehler"], a
    assert fingerabdruck(cfg_z) == vorher
    monkeypatch.undo()
    # der App-Benutzer selbst darf weder leeren noch Vorgänge löschen (nur die Rolle pacht_bestand)
    app = dataclasses.replace(cfg_z, user=os.environ["PACHT_APP_DB_USER"], password=os.environ["PACHT_APP_DB_PASSWORT"])
    with pytest.raises(psycopg2.Error):
        sql(app, "TRUNCATE pacht.partei CASCADE;")
    with pytest.raises(psycopg2.Error):
        sql(app, "SELECT set_config('pacht.vorgang_pflege', 'an', false); DELETE FROM pacht.vorgang_aktion;")
    # Dokumente im Dateisystem: Sicherung im Web abgelehnt
    sql(cfg_q, "INSERT INTO pacht.einstellung (schluessel, wert) VALUES ('dokument.ablage', 'DATEISYSTEM') "
               "ON CONFLICT (schluessel) DO UPDATE SET wert = EXCLUDED.wert;")
    try:
        r = c.post(f"/api/m/{kq}/sicherung", headers=MANDA)
        assert r.status_code == 422 and "Dateisystem" in r.json()["detail"], r.text
    finally:
        sql(cfg_q, "DELETE FROM pacht.einstellung WHERE schluessel = 'dokument.ablage';")
