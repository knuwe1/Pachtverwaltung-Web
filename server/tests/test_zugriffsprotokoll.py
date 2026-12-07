"""Zugriffsprotokoll (Sicherheit #44) – auf einem Wegwerf-Mandanten: Einträge lassen sich nicht löschen."""
import dataclasses

import psycopg2
import pytest
from fastapi.testclient import TestClient

from pachtserver import zugriffsprotokoll
from pachtserver.config import Einstellungen
from pachtserver.main import create_app
from pachtserver.mandanten import Mandantenverzeichnis

import tokens
import wegwerf

pytestmark = pytest.mark.skipif(not wegwerf.VORHANDEN, reason="keine Eigentümer-Zugangsdaten (PACHT_ADMIN_*)")
MARIA = tokens.kopf()  # Sachbearbeitung: Bankverbindung sehen, exportieren
AUSKUNFT = tokens.kopf(benutzer="a.auskunft", rollen=("auskunft",))
RITA = tokens.kopf(benutzer="r.revision", name="Rita Revision", rollen=("pruefung",))


def test_frist_und_einstellung():
    assert zugriffsprotokoll.aufbewahrung_tage(None) == 365
    assert zugriffsprotokoll.aufbewahrung_tage({"zugriffsprotokoll_tage": 7}) == 30
    assert zugriffsprotokoll.aufbewahrung_tage({"zugriffsprotokoll_tage": "730"}) == 730
    assert zugriffsprotokoll.aufbewahrung_tage({"zugriffsprotokoll_tage": "viel"}) == 365
    assert not zugriffsprotokoll.lesen_protokollieren({"zugriffsprotokoll_lesen": "ja"})
    assert zugriffsprotokoll.lesen_protokollieren({"zugriffsprotokoll_lesen": True})


@pytest.fixture(scope="module")
def umgebung():
    with wegwerf.wegwerf_mandant("zugriff") as (kennung, cfg):
        yield kennung, cfg


def _client():
    return TestClient(create_app(dataclasses.replace(Einstellungen.aus_umgebung(), umgebung="test"),
                                 anmeldung=tokens.anmeldung()))


def abfrage(cfg, sql_text, *werte):
    conn = psycopg2.connect(host=cfg.host, port=cfg.port, dbname=cfg.database, user=cfg.user, password=cfg.password)
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            cur.execute(sql_text, werte)
            return cur.fetchall() if cur.description else None
    finally:
        conn.close()


def eintraege(cfg, aktion):
    return abfrage(cfg, "SELECT kennung, objekt_art, objekt_schluessel, beschreibung FROM pacht_protokoll.zugriff "
                        "WHERE aktion = %s ORDER BY id;", aktion)


def test_bankverbindung_export_und_auswertung(umgebung):
    kennung, cfg = umgebung
    b = f"/api/m/{kennung}"
    with _client() as c:
        liste = c.get(f"{b}/paechter?filter=alle&suche=P-2026-001", headers=MARIA).json()["eintraege"]
        assert "iban" not in liste[0], "die Liste trägt keine Bankverbindung mehr (Datensparsamkeit)"
        pid = liste[0]["id"]
        assert c.get(f"{b}/paechter/{pid}", headers=AUSKUNFT).status_code == 200  # ohne Recht: nichts gesehen
        assert eintraege(cfg, "bankverbindung") == []
        d = c.get(f"{b}/paechter/{pid}", headers=MARIA).json()
        assert d["iban"]
        assert eintraege(cfg, "bankverbindung") == [("m.muster", "PAECHTER", str(pid), "Pächter angesehen")]
        # Lesezugriffe sind ohne Einstellung aus
        assert eintraege(cfg, "lesen") == []

        r = c.get(f"{b}/journal.csv", headers=RITA)
        assert r.status_code == 200
        assert eintraege(cfg, "export")[-1] == ("r.revision", "", "", "Vorgangsjournal (CSV)")

        # Auswertung nur mit Recht vorgaenge_pruefen
        assert c.get(f"{b}/zugriffe", headers=MARIA).status_code == 403
        s = c.get(f"{b}/zugriffe?aktion=bankverbindung", headers=RITA).json()
        assert s["gesamt"] == 1 and s["eintraege"][0]["aktion_text"] == "Bankverbindung angesehen"
        assert s["eintraege"][0]["rollen"] == "sachbearbeitung" and not s["lesen_protokolliert"]
        assert {"m.muster", "r.revision"} <= set(s["personen"])
        assert c.get(f"{b}/zugriffe?von=gestern", headers=RITA).status_code == 400
        # gescheiterte Anfrage: kein Zugriff, kein Eintrag
        vorher = len(eintraege(cfg, "bankverbindung"))
        assert c.get(f"{b}/paechter/999999", headers=MARIA).status_code == 404
        assert len(eintraege(cfg, "bankverbindung")) == vorher


def test_lesezugriffe_je_kommune(umgebung):
    kennung, cfg = umgebung
    wegwerf.einstellungen_setzen(kennung, {"zugriffsprotokoll_lesen": True})
    b = f"/api/m/{kennung}"
    with _client() as c:  # neues Verzeichnis: liest die Einstellung frisch
        liste = c.get(f"{b}/vertraege?groesse=1", headers=AUSKUNFT).json()["eintraege"]
        v = c.get(f"{b}/vertraege/{liste[0]['vertragsnummer']}", headers=AUSKUNFT).json()
        assert ("a.auskunft", "VERTRAG", str(v["id"]), "") in eintraege(cfg, "lesen")
        assert c.get(f"{b}/zugriffe?aktion=lesen", headers=RITA).json()["lesen_protokolliert"]


def test_nur_anfuegbar_und_bereinigung(umgebung):
    kennung, cfg = umgebung
    # als technischer Benutzer der API (Rolle pacht_protokoll): Ändern und Löschen verweigert
    e = Einstellungen.aus_umgebung()
    v = Mandantenverzeichnis(e.steuer_dsn, e.app_db_user, e.app_db_passwort)
    try:
        app_cfg = v.config(v.mandant(kennung))
    finally:
        v.schliessen()
    for befehl in ("UPDATE pacht_protokoll.zugriff SET kennung = 'x';", "DELETE FROM pacht_protokoll.zugriff;"):
        with pytest.raises(psycopg2.errors.InsufficientPrivilege):
            abfrage(app_cfg, befehl)
    # selbst der Eigentümer: der Trigger verweigert Ändern, Löschen und Leeren
    for befehl in ("UPDATE pacht_protokoll.zugriff SET kennung = 'x';", "DELETE FROM pacht_protokoll.zugriff;",
                   "TRUNCATE pacht_protokoll.zugriff;"):
        with pytest.raises(psycopg2.errors.InsufficientPrivilege, match="nicht ändern oder löschen"):
            abfrage(cfg, befehl)
    # QGIS-Arbeitsplätze (pacht_arbeitsplatz) sehen das Protokoll nicht
    assert abfrage(cfg, "SELECT has_table_privilege('pacht_arbeitsplatz', 'pacht_protokoll.zugriff', 'SELECT');") \
        == [(False,)]
    # Bereinigung: nur Einträge nach Ablauf der Frist, mindestens 30 Tage
    abfrage(cfg, "INSERT INTO pacht_protokoll.zugriff (zeit, kennung, aktion) VALUES "
                 "(now() - interval '400 days', 'alt', 'export'), (now() - interval '20 days', 'jung', 'export');")
    conn = psycopg2.connect(host=cfg.host, port=cfg.port, dbname=cfg.database, user=cfg.user, password=cfg.password)
    conn.autocommit = True
    try:
        assert zugriffsprotokoll.bereinigen(conn, {"zugriffsprotokoll_tage": 1}) == 1  # wirkt wie 30 Tage
        assert zugriffsprotokoll.bereinigen(conn, None) == 0
    finally:
        conn.close()
    personen = [r[0] for r in abfrage(cfg, "SELECT kennung FROM pacht_protokoll.zugriff;")]
    assert "alt" not in personen and "jung" in personen
