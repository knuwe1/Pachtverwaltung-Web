"""
Schreiben mit Konfliktschutz und Begründungspflicht (#302) – auf einem Wegwerf-Mandanten (frische Datenbank mit
Demobestand, danach gelöscht). Paralleländerungen „aus dem Plugin“ laufen über dessen DatabaseManager.
"""
import dataclasses
import json
import select
import time
from urllib.parse import quote

import psycopg2
import pytest
from fastapi.testclient import TestClient

from pachtkern.db import BegruendungFehlt, DatabaseManager
from pachtserver.config import Einstellungen
from pachtserver.main import create_app

import tokens
import wegwerf

pytestmark = pytest.mark.skipif(not wegwerf.VORHANDEN, reason="keine Eigentümer-Zugangsdaten (PACHT_ADMIN_*)")
MARIA = tokens.kopf()
AUSKUNFT = tokens.kopf(benutzer="a.auskunft", rollen=("auskunft",))
AUSSEN = tokens.kopf(benutzer="f.feld", rollen=("aussendienst",))


@pytest.fixture(scope="module")
def umgebung():
    with wegwerf.wegwerf_mandant() as (kennung, cfg):
        e = dataclasses.replace(Einstellungen.aus_umgebung(), umgebung="test")
        with TestClient(create_app(e, anmeldung=tokens.anmeldung())) as c:
            yield c, f"/api/m/{kennung}", cfg


def plugin_aendert(cfg, sql_text: str, *werte, grund: str | None = None):
    """Änderung über den Weg des Plugins (DatabaseManager, Quelle QGIS)."""
    db = DatabaseManager(cfg)
    with db.sitzung(quelle="QGIS (Test)", grund=grund), db.get_cursor(commit=True) as cur:
        cur.execute(sql_text, werte)


def abfrage(cfg, sql_text: str, *werte):
    conn = psycopg2.connect(host=cfg.host, port=cfg.port, dbname=cfg.database, user=cfg.user, password=cfg.password)
    with conn.cursor() as cur:
        cur.execute(sql_text, werte)
        erg = cur.fetchall()
    conn.close()
    return erg


def laden(c, b, pid=1, kopf=MARIA):
    r = c.get(f"{b}/paechter/{pid}", headers=kopf)
    assert r.status_code == 200, r.text
    return r.json()


def test_aendern_nur_geaenderte_felder_mit_vorgang(umgebung):
    c, b, cfg = umgebung
    p = laden(c, b)
    r = c.patch(f"{b}/paechter/1", headers=MARIA, json={
        "version": p["version"], "aenderungen": {"telefon": "0251-111", "ort": p["ort"]},
        "basis": {"telefon": p["telefon"], "ort": p["ort"]}})
    assert r.status_code == 200, r.text
    assert r.json()["geaendert"] == ["telefon"] and r.json()["version"] != p["version"]
    assert r.json()["paechter"]["telefon"] == "0251-111"
    akteur, quelle = abfrage(cfg, """SELECT a.akteur, a.quelle FROM pacht.vorgang_aktion a JOIN pacht.vorgang v
                                     ON v.id = a.vorgang_id WHERE v.objekt_art = 'PAECHTER' AND v.objekt_schluessel = '1'
                                     ORDER BY a.id DESC LIMIT 1;""")[0]
    assert akteur == "Maria Muster (m.muster)" and quelle == "Web"
    # gleicher Inhalt → keine Änderung, keine neue Version (kein Schein-Konflikt für andere)
    neu = r.json()["version"]
    r = c.patch(f"{b}/paechter/1", headers=MARIA, json={"version": neu, "aenderungen": {"telefon": "0251-111 "},
                                                         "basis": {"telefon": "0251-111"}})
    assert r.json() == {**r.json(), "geaendert": [], "version": neu}


def test_konflikt_mit_dem_plugin(umgebung):
    c, b, cfg = umgebung
    p = laden(c, b, 2)
    plugin_aendert(cfg, "UPDATE pacht.partei SET telefon = 'aus QGIS' WHERE id = 2;")
    # dasselbe Feld → Konflikt, nichts überschrieben
    r = c.patch(f"{b}/paechter/2", headers=MARIA, json={
        "version": p["version"], "aenderungen": {"telefon": "aus dem Web"}, "basis": {"telefon": p["telefon"]}})
    assert r.status_code == 409, r.text
    k = r.json()
    assert k["konflikt"] and k["konflikte"] == [{"feld": "telefon", "ihr_wert": "aus dem Web",
                                                 "basis": p["telefon"], "aktuell": "aus QGIS"}]
    assert abfrage(cfg, "SELECT telefon FROM pacht.partei WHERE id = 2;")[0][0] == "aus QGIS"
    # anderes Feld trotz veralteter Version → übernommen, die Änderung aus QGIS bleibt
    r = c.patch(f"{b}/paechter/2", headers=MARIA, json={
        "version": p["version"], "aenderungen": {"email": "neu@example.org"}, "basis": {"email": p["email"]}})
    assert r.status_code == 200, r.text
    assert abfrage(cfg, "SELECT telefon, email FROM pacht.partei WHERE id = 2;")[0] == ("aus QGIS", "neu@example.org")
    # Entscheidung in der Konfliktansicht: mit aktueller Version erneut senden
    r = c.patch(f"{b}/paechter/2", headers=MARIA, json={
        "version": r.json()["version"], "aenderungen": {"telefon": "aus dem Web"}, "basis": {"telefon": "aus QGIS"}})
    assert r.status_code == 200 and r.json()["paechter"]["telefon"] == "aus dem Web"


def test_begruendungspflicht_web_und_plugin(umgebung):
    c, b, cfg = umgebung
    plugin_aendert(cfg, "UPDATE pacht.vorgang_aktionsart SET begruendung = 'PFLICHT' WHERE code = 'PAECHTER_GEAENDERT';")
    try:
        p = laden(c, b, 3)
        auftrag = {"version": p["version"], "aenderungen": {"ort": "Neustadt"}, "basis": {"ort": p["ort"]}}
        r = c.patch(f"{b}/paechter/3", headers=MARIA, json=auftrag)
        assert r.status_code == 422, r.text
        assert r.json()["begruendung_noetig"] and r.json()["aktion"] == "PAECHTER_GEAENDERT"
        assert r.json()["aktion_text"] == "Pächterangaben geändert"
        assert abfrage(cfg, "SELECT ort FROM pacht.partei WHERE id = 3;")[0][0] == p["ort"], "nichts gespeichert"
        grund = "Schreiben des Pächters vom 20.11. – „Umzug“"
        r = c.patch(f"{b}/paechter/3", headers={**MARIA, "X-Pacht-Begruendung": quote(grund)}, json=auftrag)
        assert r.status_code == 200, r.text
        assert abfrage(cfg, """SELECT a.grund FROM pacht.vorgang_aktion a JOIN pacht.vorgang v ON v.id = a.vorgang_id
                               WHERE v.objekt_art = 'PAECHTER' AND v.objekt_schluessel = '3'
                               ORDER BY a.id DESC LIMIT 1;""")[0][0] == grund
        # die Pflicht gilt auch für das Plugin (Kern, QGIS #463): ohne Grund abgelehnt, mit Grund gespeichert
        with pytest.raises(BegruendungFehlt):
            plugin_aendert(cfg, "UPDATE pacht.partei SET ort = 'Altstadt' WHERE id = 3;")
        plugin_aendert(cfg, "UPDATE pacht.partei SET ort = 'Altstadt' WHERE id = 3;", grund="Umzug laut Meldeamt")
    finally:
        plugin_aendert(cfg, "UPDATE pacht.vorgang_aktionsart SET begruendung = 'OPTIONAL' "
                            "WHERE code = 'PAECHTER_GEAENDERT';")


def test_rechte_und_felder(umgebung):
    c, b, _ = umgebung
    p = laden(c, b)
    auftrag = {"version": p["version"], "aenderungen": {"telefon": "x"}, "basis": {}}
    assert c.patch(f"{b}/paechter/1", headers=AUSKUNFT, json=auftrag).status_code == 403
    # Bankverbindung nur mit Recht; Außendienst darf ohnehin nicht bearbeiten
    assert c.patch(f"{b}/paechter/1", headers=AUSSEN, json=auftrag).status_code == 403
    r = c.patch(f"{b}/paechter/1", headers=MARIA, json={**auftrag, "aenderungen": {"partei_nr": "X"}})
    assert r.status_code == 422 and "partei_nr" in r.json()["detail"]
    r = c.patch(f"{b}/paechter/1", headers=MARIA, json={**auftrag, "aenderungen": {"nachname_oder_firma": " "}})
    assert r.status_code == 422
    assert c.patch(f"{b}/paechter/999999", headers=MARIA, json=auftrag).status_code == 404
    # IBAN nur mit Recht bankverbindung_sehen – Sachbearbeitung hat es
    p = laden(c, b)
    r = c.patch(f"{b}/paechter/1", headers=MARIA, json={"version": p["version"],
                                                       "aenderungen": {"iban": "DE02120300000000202051"}, "basis": {}})
    assert r.status_code == 200 and r.json()["paechter"]["iban"] == "DE02120300000000202051"


def test_geschaeftsvorfall_ueber_mehrere_anfragen(umgebung):
    c, b, cfg = umgebung
    gv = c.post(f"{b}/geschaeftsvorfall", headers=MARIA).json()["geschaeftsvorfall"]
    assert gv < 0
    for pid, ort in ((1, "Ort A"), (2, "Ort B")):
        p = laden(c, b, pid)
        r = c.patch(f"{b}/paechter/{pid}", headers={**MARIA, "X-Pacht-Geschaeftsvorfall": str(gv)},
                    json={"version": p["version"], "aenderungen": {"ort": ort}, "basis": {"ort": p["ort"]}})
        assert r.status_code == 200, r.text
    assert abfrage(cfg, "SELECT count(DISTINCT v.objekt_schluessel) FROM pacht.vorgang_aktion a "
                        "JOIN pacht.vorgang v ON v.id = a.vorgang_id WHERE a.geschaeftsvorfall = %s;", gv)[0][0] == 2
    assert c.patch(f"{b}/paechter/1", headers={**MARIA, "X-Pacht-Geschaeftsvorfall": "7"},
                   json={"version": "1", "aenderungen": {"ort": "x"}}).status_code == 400
    # Web #18: nur ausgegebene Kennungen, und keine, unter der schon eine andere Person gespeichert hat
    p = laden(c, b, 1)
    auftrag = {"version": p["version"], "aenderungen": {"ort": "Ort C"}, "basis": {"ort": p["ort"]}}
    r = c.patch(f"{b}/paechter/1", headers={**MARIA, "X-Pacht-Geschaeftsvorfall": str(gv - 10**9)}, json=auftrag)
    assert r.status_code == 400 and "unbekannte oder fremde" in r.json()["detail"]
    anderer = tokens.kopf(benutzer="s.sach", name="Sabine Sach")
    r = c.patch(f"{b}/paechter/1", headers={**anderer, "X-Pacht-Geschaeftsvorfall": str(gv)}, json=auftrag)
    assert r.status_code == 400


def test_wird_gerade_bearbeitet(umgebung):
    c, b, cfg = umgebung
    hoerer = psycopg2.connect(host=cfg.host, port=cfg.port, dbname=cfg.database, user=cfg.user, password=cfg.password)
    hoerer.autocommit = True
    with hoerer.cursor() as cur:
        cur.execute("LISTEN pacht_bearbeitung;")
    r = c.post(f"{b}/bearbeitung", headers=MARIA, json={"objekt_art": "PAECHTER", "schluessel": "1"})
    assert r.status_code == 200
    ende, meldungen = time.time() + 3, []
    while time.time() < ende and not meldungen:
        if select.select([hoerer], [], [], 0.2)[0]:
            hoerer.poll()
            meldungen += [json.loads(n.payload) for n in hoerer.notifies]
    hoerer.close()
    assert meldungen == [{"objekt": {"art": "PAECHTER", "schluessel": "1"},
                          "person": {"kennung": "m.muster", "name": "Maria Muster"}, "aktiv": True}]
    assert c.post(f"{b}/bearbeitung", headers=AUSKUNFT, json={"objekt_art": "PAECHTER", "schluessel": "1"}
                  ).status_code == 403
    assert c.post(f"{b}/bearbeitung", headers=MARIA, json={"objekt_art": "X", "schluessel": "1"}).status_code == 422


def test_entwurf_speichern_und_verwerfen(umgebung):
    c, b, _ = umgebung
    entwurf = {"version": "123", "aenderungen": {"telefon": "halb getippt"}}
    assert c.put(f"{b}/einstellungen/entwurf.paechter.1", headers=MARIA, json={"wert": entwurf}).status_code == 200
    assert c.get(f"{b}/einstellungen/entwurf.paechter.1", headers=MARIA).json()["wert"] == entwurf
    assert c.get(f"{b}/einstellungen/entwurf.paechter.1", headers=AUSKUNFT).json()["wert"] is None, "je Person"
    assert c.delete(f"{b}/einstellungen/entwurf.paechter.1", headers=MARIA).status_code == 200
    assert c.get(f"{b}/einstellungen/entwurf.paechter.1", headers=MARIA).json()["wert"] is None


def test_pruefkette_bleibt_gueltig(umgebung):
    _, _, cfg = umgebung
    assert abfrage(cfg, "SELECT count(*) FROM pacht.fn_vorgang_pruefen();")[0][0] == 0


def test_technischer_fehler_ohne_rohtext():
    """Web #18: Rohtext von Ausnahmen (Feldwerte, Pfade) geht nicht an den Client; ein Zeitlimit wird genannt."""
    import psycopg2.extensions

    from pachtserver import protokoll, schreiben

    marke = protokoll.ANFRAGE.set("abc123")
    try:
        f = schreiben.technischer_fehler("Die Tabelle lässt sich nicht lesen", ValueError("/tmp/geheim.xlsx DE89"))
        assert isinstance(f, schreiben.Unzulaessig)
        assert str(f) == "Die Tabelle lässt sich nicht lesen. Einzelheiten im Protokoll (Anfrage abc123)."
        z = schreiben.technischer_fehler("Die Regeln lassen sich nicht auswerten",
                                         psycopg2.extensions.QueryCanceledError("canceling statement"))
        assert "Zeitlimit überschritten" in str(z) and "canceling" not in str(z)
    finally:
        protokoll.ANFRAGE.reset(marke)
