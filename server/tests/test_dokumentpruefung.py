"""Dokumentprüfung (#309) auf einem Wegwerf-Mandanten: Prüfung als Hintergrundaufgabe → Prüfliste an einer Aufgabe,
Haken und Notiz, neu zuordnen, Art ändern, Pächter des Vertrags ändern (neu angelegt), abgeschlossene Liste."""
import dataclasses
import os

import psycopg2
import pytest
from fastapi.testclient import TestClient

from pachtserver.config import Einstellungen
from pachtserver.main import create_app
from pachtserver.mandanten import Mandantenverzeichnis
from pachtserver.worker import Worker

import tokens
import wegwerf
from pdf_beispiel import VERTRAG_MUSTERSTADT, pdf_mit_text

pytestmark = pytest.mark.skipif(not wegwerf.VORHANDEN, reason="keine Eigentümer-Zugangsdaten (PACHT_ADMIN_*)")
MARIA = tokens.kopf()
AUSKUNFT = tokens.kopf(benutzer="a.auskunft", rollen=("auskunft",))


def schreiben(nr):
    return pdf_mit_text([
        "Stadt Musterstadt - Liegenschaften", "", "Hof Schulze-Berge GbR", "Heinrich Schulze-Berge", "Am Hof 1",
        "48143 Musterstadt", "", f"Knickpflege Nr. {nr}", "Gemarkung Musterstadt-Nord, Flur 3, Flurstueck 101", "",
        "Sehr geehrter Herr Schulze-Berge,", "bitte schneiden Sie den Knick am Feldrand zurueck."])


RICHTIG, FALSCH = schreiben(1), schreiben(2)
RUNDSCHREIBEN = pdf_mit_text(["Einladung zur Versammlung der Paechter", "am 12.03.2027 im Rathaus Musterstadt."])
FREMDER_VERTRAG = pdf_mit_text([z.replace("Flurstueck Nr. 104", "Flurstueck Nr. 101") for z in VERTRAG_MUSTERSTADT])


@pytest.fixture(scope="module")
def umgebung():
    with wegwerf.wegwerf_mandant() as (kennung, cfg):
        for nummer, art, titel, inhalt in (("PV-2024-001", "SONSTIGES", "Knickpflege", RICHTIG),
                                           ("PV-2025-002", "SONSTIGES", "Knickpflege falsch", FALSCH),
                                           ("PV-2023-003", "SONSTIGES", "Rundschreiben", RUNDSCHREIBEN),
                                           ("PV-2024-001", "SONSTIGES", "Vertrag Probe", FREMDER_VERTRAG)):
            abfrage(cfg, """INSERT INTO pacht.dokument (vertrag_id, dokument_art_code, titel, dateiname, mime_type,
                            ablage, inhalt, groesse_bytes, ist_aktiv, dokument_datum)
                            SELECT id, %s, %s, %s, 'application/pdf', 'DB', %s, %s, TRUE, current_date
                            FROM pacht.vertrag WHERE vertragsnummer = %s;""",
                    art, titel, titel + ".pdf", psycopg2.Binary(inhalt), len(inhalt), nummer)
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


def ausfuehren(c, b, kennung, auftrag):
    v = Mandantenverzeichnis(os.environ["PACHT_STEUER_DSN"], os.environ["PACHT_APP_DB_USER"],
                             os.environ["PACHT_APP_DB_PASSWORT"])
    try:
        w, m = Worker(v, name="test-worker", frist_s=60), v.mandant(kennung)
        w.ausfuehren(m, w._naechster(m))
    finally:
        v.schliessen()
    return c.get(f"{b}/auftraege/{auftrag['id']}", headers=MARIA).json()


@pytest.fixture(scope="module")
def liste(umgebung):
    c, b, cfg, kennung = umgebung
    a = c.post(f"{b}/dokumentpruefung", headers=MARIA, json={}).json()
    erg = ausfuehren(c, b, kennung, a)
    assert erg["status"] == "fertig", erg
    return erg["ergebnis"]["aufgabe_id"]


def eintrag(p, titel):
    return next(x for x in p["befunde"] if x["titel"] == titel)


def test_pruefliste_an_aufgabe(umgebung, liste):
    c, b, cfg, _ = umgebung
    assert c.get(f"{b}/dokumentpruefung", headers=AUSKUNFT).status_code == 403
    assert liste in [x["aufgabe_id"] for x in c.get(f"{b}/dokumentpruefung", headers=MARIA).json()]
    assert c.get(f"{b}/aufgaben/{liste}", headers=MARIA).json()["pruefliste"] is True
    p = c.get(f"{b}/dokumentpruefung/{liste}", headers=MARIA).json()
    assert p["titel"].startswith("Dokumentprüfung vom") and p["offen"] == 4
    assert eintrag(p, "Knickpflege")["status"] == "STIMMT"
    falsch = eintrag(p, "Knickpflege falsch")
    assert falsch["status"] == "ABWEICHUNG" and falsch["vorschlag"]["vertragsnummer"] == "PV-2024-001", falsch
    assert eintrag(p, "Rundschreiben")["status"] == "UNKLAR"
    probe = eintrag(p, "Vertrag Probe")
    assert probe["status"] == "ABWEICHUNG" and probe["vorschlag"]["art"] == "VERTRAG_SCAN", probe
    assert probe["vorschlag"]["paechter_neu"] is True and probe["vorschlag"]["paechter_name"] == "Probe, Paul"


def test_haken_notiz_und_korrekturen(umgebung, liste):
    c, b, cfg, _ = umgebung
    p = c.get(f"{b}/dokumentpruefung/{liste}", headers=MARIA).json()
    rund = eintrag(p, "Rundschreiben")["dokument_id"]
    p = c.patch(f"{b}/dokumentpruefung/{liste}/{rund}", headers=MARIA,
                json={"erledigt": True, "notiz": "allgemeines Schreiben, bleibt"}).json()
    assert eintrag(p, "Rundschreiben")["erledigt"] and p["offen"] == 3

    falsch = eintrag(p, "Knickpflege falsch")["dokument_id"]
    p = c.post(f"{b}/dokumentpruefung/{liste}/{falsch}/zuordnen", headers=MARIA,
               json={"vertragsnummer": "PV-2024-001"}).json()
    e = eintrag(p, "Knickpflege falsch")
    assert e["status"] == "STIMMT" and e["vertragsnummer"] == "PV-2024-001"
    assert "neu zugeordnet: PV-2025-002 → PV-2024-001" in e["verlauf"][-1]

    probe = eintrag(p, "Vertrag Probe")["dokument_id"]
    p = c.post(f"{b}/dokumentpruefung/{liste}/{probe}/art", headers=MARIA, json={"art": "VERTRAG_SCAN"}).json()
    e = eintrag(p, "Vertrag Probe")
    assert e["art"] == "VERTRAG_SCAN" and e["vorschlag"]["art"] is None and e["vorschlag"]["paechter_neu"]
    kandidaten = c.get(f"{b}/dokumentpruefung/{liste}/{probe}/paechter", headers=MARIA).json()
    assert isinstance(kandidaten, list)
    r = c.post(f"{b}/dokumentpruefung/{liste}/{probe}/paechter", headers=MARIA, json={"neu": True})
    if r.status_code == 422 and r.json().get("begruendung_noetig"):  # aktiver Vertrag: Begründung vorgeschrieben
        r = c.post(f"{b}/dokumentpruefung/{liste}/{probe}/paechter",
                   headers={**MARIA, "X-Pacht-Begruendung": "Pachtvertrag%20liegt%20vor"}, json={"neu": True})
    assert r.status_code == 200, r.text
    e = eintrag(r.json(), "Vertrag Probe")
    assert e["status"] == "STIMMT" and e["paechter_name"] == "Probe, Paul", e
    assert abfrage(cfg, "SELECT p.nachname_oder_firma FROM pacht.vertrag v JOIN pacht.partei p ON p.id = v.paechter_id "
                        "WHERE v.vertragsnummer = 'PV-2024-001';") == [("Probe",)]
    # was das Plugin liest: dieselbe Liste
    from pachtkern import dokument_pruefung as dp
    daten = abfrage(cfg, "SELECT daten FROM pacht.aufgabe_pruefliste WHERE aufgabe_id = %s;", liste)[0][0]
    assert daten["version"] == dp.SNAPSHOT_VERSION and len(daten["befunde"]) == 4
    assert abfrage(cfg, "SELECT count(*) FROM pacht.fn_vorgang_pruefen();")[0][0] == 0


def test_abgeschlossene_liste(umgebung, liste):
    c, b, cfg, _ = umgebung
    p = c.get(f"{b}/dokumentpruefung/{liste}", headers=MARIA).json()
    dok = p["befunde"][0]["dokument_id"]
    abfrage(cfg, "UPDATE pacht.aufgabe SET status = 'ERLEDIGT', erledigt_am = now() WHERE id = %s;", liste)
    assert c.patch(f"{b}/dokumentpruefung/{liste}/{dok}", headers=MARIA, json={"erledigt": True}).status_code == 422
    assert c.get(f"{b}/dokumentpruefung/{liste}", headers=MARIA).json()["abgeschlossen"] is True
    assert liste not in [x["aufgabe_id"] for x in c.get(f"{b}/dokumentpruefung", headers=MARIA).json()]
    assert c.get(f"{b}/dokumentpruefung/999999", headers=MARIA).status_code == 404
