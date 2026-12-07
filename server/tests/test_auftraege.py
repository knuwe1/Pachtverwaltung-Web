"""Hintergrundaufgaben (#272) gegen die Demo-Umgebung. Der Worker wird im Test direkt aufgerufen (einmal()),
damit nichts vom laufenden Worker-Dienst abhängt: Tests legen ihre Aufträge an und führen genau diese aus."""
import json
import os
import threading
import time

import pytest
from fastapi.testclient import TestClient

from pachtserver import auftraege
from pachtserver.config import Einstellungen
from pachtserver.main import create_app
from pachtserver.mandanten import Mandantenverzeichnis
from pachtserver.worker import Worker

import tokens

STEUER_DSN = os.environ.get("PACHT_STEUER_DSN", "")
pytestmark = pytest.mark.skipif(not STEUER_DSN, reason="keine Demo-Umgebung (PACHT_STEUER_DSN)")
MARIA = tokens.kopf()
RITA = tokens.kopf(benutzer="r.revision", name="Rita Revision", rollen=("pruefung",))
ANTON = tokens.kopf(benutzer="a.auskunft", name="Anton Auskunft", rollen=("auskunft",))


@pytest.fixture(scope="module")
def client():
    e = Einstellungen(STEUER_DSN, os.environ["PACHT_APP_DB_USER"], os.environ["PACHT_APP_DB_PASSWORT"], "test")
    with TestClient(create_app(e, anmeldung=tokens.anmeldung())) as c:
        yield c


@pytest.fixture(scope="module")
def worker():
    v = Mandantenverzeichnis(STEUER_DSN, os.environ["PACHT_APP_DB_USER"], os.environ["PACHT_APP_DB_PASSWORT"])
    yield Worker(v, name="test-worker", frist_s=1)
    v.schliessen()


def ausfuehren(worker, client, auftrag_id, kopf):
    """Nur diesen Auftrag ausführen (andere wartende Aufträge bleiben unberührt)."""
    m = worker.verzeichnis.mandant("musterstadt")
    pool = worker.verzeichnis.pool(m)
    conn = pool.getconn()
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute("UPDATE pacht_job.auftrag SET status = 'laeuft', begonnen_am = now(), herzschlag = now(), "
                    "worker = 'test-worker' WHERE id = %s AND status = 'wartend' RETURNING *;", (auftrag_id,))
        spalten = [d[0] for d in cur.description]
        zeile = cur.fetchone()
    conn.autocommit = False
    pool.putconn(conn)
    assert zeile, "Auftrag nicht wartend"
    worker.ausfuehren(m, dict(zip(spalten, zeile)))
    return client.get(f"/api/m/musterstadt/auftraege/{auftrag_id}", headers=kopf).json()


def test_integritaetspruefung(client, worker):
    r = client.post("/api/m/musterstadt/auftraege", headers=RITA,
                    json={"art": "integritaet_pruefen", "parameter": {"versiegeln": False}})
    assert r.status_code == 202, r.text
    a = r.json()
    assert a["status"] == "wartend" and a["titel"] == "Integrität der Vorgänge prüfen"
    assert a["angelegt_akteur"] == "Rita Revision (r.revision)"
    fertig = ausfuehren(worker, client, a["id"], RITA)
    assert fertig["status"] == "fertig", fertig
    assert fertig["ergebnis"]["ok"] is True and fertig["ergebnis"]["befunde_anzahl"] == 0
    assert (fertig["fortschritt_i"], fertig["fortschritt_n"]) == (2, 2)


def _app_sql(worker, sql, werte=None):
    """Als technischer Benutzer der Web-Anwendung (Rolle pacht_arbeitsplatz) in der Datenbank der Kommune."""
    m = worker.verzeichnis.mandant("musterstadt")
    pool = worker.verzeichnis.pool(m)
    conn = pool.getconn()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, werte)
            zeilen = cur.fetchall() if cur.description else None
        conn.commit()
        return zeilen
    except Exception:
        conn.rollback()
        raise
    finally:
        pool.putconn(conn)


def test_integritaet_mit_anker(client, worker):
    """Core #8, Web #18: die Prüfung vergleicht mit dem Anker in der Steuerdatenbank (nur anfügbar, außerhalb der
    Datenbank der Kommune) und hält nach Erfolg den neuen Stand dort fest."""
    import psycopg2

    def pruefen():
        a = client.post("/api/m/musterstadt/auftraege", headers=RITA,
                        json={"art": "integritaet_pruefen", "parameter": {"versiegeln": True}}).json()
        return a["id"], ausfuehren(worker, client, a["id"], RITA)["ergebnis"]

    _erster, e1 = pruefen()
    assert e1["ok"] is True and e1["anker_quelle"] in ("steuerdatenbank", "auftraege")
    _zweiter, e2 = pruefen()
    assert e2["ok"] is True and e2["versiegelt"] >= e1["versiegelt"] and e2["anker_quelle"] == "steuerdatenbank"
    ablage = worker.verzeichnis.pruefspur("musterstadt")
    letzter = ablage.letzter()
    assert (letzter["anlass"], letzter["anzahl"], letzter["letzte"]) == ("pruefung", e2["versiegelt"],
                                                                         e2["letzte_pruefsumme"])
    # nur anfügbar: der technische Benutzer darf weder ändern noch löschen
    conn = worker.verzeichnis.steuer_verbindung()
    try:
        for befehl in ("UPDATE pruefspur_anker SET letzte = 'x' WHERE mandant = 'musterstadt';",
                       "DELETE FROM pruefspur_anker WHERE mandant = 'musterstadt';"):
            with pytest.raises(psycopg2.errors.InsufficientPrivilege), conn, conn.cursor() as cur:
                cur.execute(befehl)
    finally:
        conn.close()
    # festgehaltener Stand passt nicht mehr zur Kette -> Befund
    ablage.festhalten("pruefung", "test", e2["versiegelt"], "0" * 64)
    try:
        _dritter, e3 = pruefen()
        assert e3["ok"] is False and "Anker" in e3["befunde"][-1]["befund"]
    finally:  # wieder den tatsächlichen Stand festhalten, damit spätere Prüfungen ohne Befund bleiben
        anzahl, letzte = _app_sql(worker, "SELECT COUNT(kette)::int, (SELECT pruefsumme FROM pacht.vorgang_aktion "
                                          "WHERE kette IS NOT NULL ORDER BY kette DESC LIMIT 1) "
                                          "FROM pacht.vorgang_aktion;")[0]
        ablage.festhalten("pruefung", "test", anzahl, letzte)


def test_protokoll_nicht_direkt_schreibbar(worker):
    """Core #8: die Web-Anwendung schreibt Einträge nur über pacht.fn_vorgang_aktion; Abschalten wirkt nicht."""
    import psycopg2

    with pytest.raises(psycopg2.errors.InsufficientPrivilege):
        _app_sql(worker, "INSERT INTO pacht.vorgang_aktion (vorgang_id, akteur, aktion, ebene) "
                         "SELECT id, 'x', 'DB_INSERT', 'TECHNISCH' FROM pacht.vorgang LIMIT 1;")
    with pytest.raises(psycopg2.errors.InsufficientPrivilege):
        _app_sql(worker, "DELETE FROM pacht.fortfuehrung_historie WHERE FALSE;")
    aus = _app_sql(worker, "SELECT set_config('pacht.vorgang', 'aus', true), pacht.fn_protokoll_aus('pacht.vorgang');")
    assert aus[0][1] is False


def test_rechte_und_sichtbarkeit(client):
    assert client.post("/api/m/musterstadt/auftraege", headers=ANTON,
                       json={"art": "integritaet_pruefen"}).status_code == 403
    assert client.post("/api/m/musterstadt/auftraege", headers=RITA, json={"art": "gibt_es_nicht"}).status_code == 400
    arten = {a["art"] for a in client.get("/api/m/musterstadt/aufgaben-arten", headers=ANTON).json()}
    assert "integritaet_pruefen" not in arten
    eigen = client.post("/api/m/musterstadt/auftraege", headers=MARIA, json={"art": "probelauf"}).json()
    assert client.get(f"/api/m/musterstadt/auftraege/{eigen['id']}", headers=ANTON).status_code == 404
    assert eigen["id"] in [a["id"] for a in client.get("/api/m/musterstadt/auftraege", headers=MARIA).json()]
    # wartend abbrechen: sofort beendet, kein Worker nötig
    weg = client.post(f"/api/m/musterstadt/auftraege/{eigen['id']}/abbrechen", headers=MARIA).json()
    assert weg["status"] == "abgebrochen"


def test_fehler_wird_festgehalten(client, worker):
    a = client.post("/api/m/musterstadt/auftraege", headers=MARIA,
                    json={"art": "probelauf", "parameter": {"schritte": 3, "pause": 0, "fehler_bei": 1}}).json()
    fertig = ausfuehren(worker, client, a["id"], MARIA)
    assert fertig["status"] == "fehler" and "Schritt 2" in fertig["fehler"]


def test_laufenden_auftrag_abbrechen(client, worker):
    a = client.post("/api/m/musterstadt/auftraege", headers=MARIA,
                    json={"art": "probelauf", "parameter": {"schritte": 40, "pause": 0.1}}).json()
    ergebnis = {}
    lauf = threading.Thread(target=lambda: ergebnis.update(ausfuehren(worker, client, a["id"], MARIA)))
    lauf.start()
    for _ in range(100):
        stand = client.get(f"/api/m/musterstadt/auftraege/{a['id']}", headers=MARIA).json()
        if stand["status"] == "laeuft" and stand["fortschritt_i"] >= 3:
            break
        time.sleep(0.05)
    assert stand["fortschritt_n"] == 40, stand
    client.post(f"/api/m/musterstadt/auftraege/{a['id']}/abbrechen", headers=MARIA)
    lauf.join(timeout=30)
    assert ergebnis["status"] == "abgebrochen" and ergebnis["fortschritt_i"] < 40, ergebnis


def test_verlauf_als_ereignisstrom(client, worker):
    a = client.post("/api/m/musterstadt/auftraege", headers=MARIA,
                    json={"art": "probelauf", "parameter": {"schritte": 2, "pause": 0}}).json()
    ausfuehren(worker, client, a["id"], MARIA)
    with client.stream("GET", f"/api/m/musterstadt/auftraege/{a['id']}/verlauf", headers=MARIA) as antwort:
        assert antwort.headers["content-type"].startswith("text/event-stream")
        ereignisse = [json.loads(z[6:]) for z in antwort.iter_lines() if z.startswith("data: ")]
    assert ereignisse and ereignisse[-1]["status"] == "fertig" and ereignisse[-1]["ergebnis"] == {"schritte": 2}
    assert client.get(f"/api/m/musterstadt/auftraege/{a['id']}/verlauf", headers=ANTON).status_code == 404


def test_zeitlimit_ueber_den_fortschritt(client):
    """Web #11: Ein Auftrag, der länger läuft als das Zeitlimit, bricht an der nächsten Fortschrittsmeldung ab."""
    v = Mandantenverzeichnis(STEUER_DSN, os.environ["PACHT_APP_DB_USER"], os.environ["PACHT_APP_DB_PASSWORT"])
    try:
        knapp = Worker(v, name="test-worker", frist_s=1, zeitlimit_s=0.5)
        a = client.post("/api/m/musterstadt/auftraege", headers=MARIA,
                        json={"art": "probelauf", "parameter": {"schritte": 40, "pause": 0.1}}).json()
        fertig = ausfuehren(knapp, client, a["id"], MARIA)
        assert fertig["status"] == "fehler" and "Zeitlimit" in fertig["fehler"], fertig
        assert fertig["fortschritt_i"] < 40
    finally:
        v.schliessen()


def test_zeitlimit_fuer_lange_datenbankbefehle(client, monkeypatch):
    """Web #11: Ein einzelner langer Datenbankbefehl ohne Fortschrittsmeldung endet über statement_timeout."""
    def schlafen(db, _parameter, _fortschritt):
        with db.get_cursor() as cur:
            cur.execute("SELECT pg_sleep(30);")
        return {}

    monkeypatch.setitem(auftraege.AUFGABEN, "test_schlafen",
                        auftraege.Aufgabe("test_schlafen", "Test: schlafen", "lesen", schlafen))
    v = Mandantenverzeichnis(STEUER_DSN, os.environ["PACHT_APP_DB_USER"], os.environ["PACHT_APP_DB_PASSWORT"])
    try:
        knapp = Worker(v, name="test-worker", frist_s=1, zeitlimit_s=1.5)
        a = client.post("/api/m/musterstadt/auftraege", headers=MARIA, json={"art": "test_schlafen"}).json()
        beginn = time.monotonic()
        fertig = ausfuehren(knapp, client, a["id"], MARIA)
        assert time.monotonic() - beginn < 15
        assert fertig["status"] == "fehler" and "Zeitlimit" in fertig["fehler"], fertig
    finally:
        v.schliessen()


def test_zeitlimit_aus_der_umgebung(monkeypatch):
    from pachtserver import worker as worker_modul
    monkeypatch.setenv("PACHT_AUFTRAG_MAX_MIN", "30")
    assert worker_modul._zeitlimit_s() == 1800
    monkeypatch.setenv("PACHT_AUFTRAG_MAX_MIN", "unsinn")
    assert worker_modul._zeitlimit_s() == worker_modul.AUFTRAG_MAX_MIN * 60
    monkeypatch.setenv("PACHT_AUFTRAG_MAX_MIN", "0")
    assert worker_modul._zeitlimit_s() == 60  # mindestens eine Minute


def test_unterbrochener_auftrag(client, worker):
    """Ein Auftrag ohne Herzschlag (Worker abgestürzt) wird beim nächsten Durchlauf als Fehler beendet."""
    a = client.post("/api/m/musterstadt/auftraege", headers=MARIA, json={"art": "probelauf"}).json()
    m = worker.verzeichnis.mandant("musterstadt")
    pool = worker.verzeichnis.pool(m)
    conn = pool.getconn()
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute("UPDATE pacht_job.auftrag SET status = 'laeuft', herzschlag = now() - interval '1 hour' "
                    "WHERE id = %s;", (a["id"],))
    conn.autocommit = False
    pool.putconn(conn)
    time.sleep(0.1)
    assert worker.aufraeumen(m) >= 1
    stand = client.get(f"/api/m/musterstadt/auftraege/{a['id']}", headers=MARIA).json()
    assert stand["status"] == "fehler" and "unterbrochen" in stand["fehler"]


def test_nicht_erreichbare_kommune_haelt_den_worker_nicht_auf():
    """Eine Kommune ohne Datenbank (z. B. gerade entfernt) bricht den Durchlauf nicht ab; ihr Pool wird verworfen."""
    from pachtserver.mandanten import Mandant

    class Verzeichnis(Mandantenverzeichnis):
        def alle(self, frisch=False):
            echt = super().alle(frisch)["musterstadt"]
            return {"weg": Mandant("weg", "Weg", echt.db_host, echt.db_port, "pacht_gibt_es_nicht")}

    v = Verzeichnis(STEUER_DSN, os.environ["PACHT_APP_DB_USER"], os.environ["PACHT_APP_DB_PASSWORT"])
    try:
        assert Worker(v, name="test-worker").einmal() == 0
        assert "weg" not in v._pools
    finally:
        v.schliessen()


def test_meldungen_ausblenden(client, worker):
    """#415: beendete Meldungen aus- und wieder einblenden; laufende nicht; „Erledigte ausblenden“ lässt Fehler stehen."""
    b = "/api/m/musterstadt"
    ok = client.post(f"{b}/auftraege", headers=MARIA, json={"art": "probelauf", "parameter": {"schritte": 1, "pause": 0}}).json()
    kaputt = client.post(f"{b}/auftraege", headers=MARIA,
                         json={"art": "probelauf", "parameter": {"schritte": 2, "pause": 0, "fehler_bei": 0}}).json()
    wartet = client.post(f"{b}/auftraege", headers=MARIA, json={"art": "probelauf"}).json()
    try:
        assert ausfuehren(worker, client, ok["id"], MARIA)["status"] == "fertig"
        assert ausfuehren(worker, client, kaputt["id"], MARIA)["status"] == "fehler"
        assert client.post(f"{b}/auftraege/{wartet['id']}/ausblenden", headers=MARIA).status_code == 409
        assert client.post(f"{b}/auftraege/{ok['id']}/ausblenden", headers=ANTON).status_code == 404

        r = client.post(f"{b}/auftraege/{kaputt['id']}/ausblenden", headers=MARIA)
        assert r.status_code == 200 and r.json()["ausgeblendet_am"]
        ohne = [a["id"] for a in client.get(f"{b}/auftraege?ausgeblendete=ohne", headers=MARIA).json()]
        nur = [a["id"] for a in client.get(f"{b}/auftraege?ausgeblendete=nur", headers=MARIA).json()]
        alle = [a["id"] for a in client.get(f"{b}/auftraege", headers=MARIA).json()]
        assert kaputt["id"] in nur and kaputt["id"] not in ohne and kaputt["id"] in alle and ok["id"] in ohne
        assert client.get(f"{b}/auftraege-ausgeblendet", headers=MARIA).json()["anzahl"] >= 1

        r = client.post(f"{b}/auftraege/{kaputt['id']}/ausblenden", headers=MARIA, json={"aus": False})
        assert r.json()["ausgeblendet_am"] is None
        assert client.post(f"{b}/auftraege/erledigte-ausblenden", headers=MARIA).json()["ausgeblendet"] >= 1
        ohne = [a["id"] for a in client.get(f"{b}/auftraege?ausgeblendete=ohne", headers=MARIA).json()]
        assert ok["id"] not in ohne and kaputt["id"] in ohne and wartet["id"] in ohne
    finally:
        client.post(f"{b}/auftraege/{wartet['id']}/abbrechen", headers=MARIA)


def test_parameter_werden_geprueft(client):
    """Der allgemeine Endpunkt nimmt nur bekannte Parameter mit passendem Typ (Web #10)."""
    starten = lambda art, p: client.post("/api/m/musterstadt/auftraege", headers=RITA, json={"art": art, "parameter": p})
    assert starten("integritaet_pruefen", {"versiegeln": "ja"}).status_code == 400
    assert starten("integritaet_pruefen", {"versiegeln": False, "datei_id": 1}).status_code == 400
    assert starten("integritaet_pruefen", []).status_code in (400, 422)
    r = client.post("/api/m/musterstadt/auftraege", headers=MARIA, json={"art": "probelauf", "parameter": {"pause": True}})
    assert r.status_code == 400
    for art in ("paechter_paket", "vertragsscan_analysieren"):  # nur über ihre eigenen Endpunkte (Web #9)
        r = client.post("/api/m/musterstadt/auftraege", headers=MARIA, json={"art": art, "parameter": {}})
        assert r.status_code == 400, (art, r.text)
    a = starten("integritaet_pruefen", {"versiegeln": False, "grund": "Stichprobe"})
    assert a.status_code == 202, a.text
    client.post(f"/api/m/musterstadt/auftraege/{a.json()['id']}/abbrechen", headers=RITA)


def test_probelauf_nicht_im_betrieb(monkeypatch):
    registriert = {}
    monkeypatch.setattr(auftraege, "AUFGABEN", registriert)
    for umgebung in ("pilot", "betrieb"):
        monkeypatch.setenv("PACHT_UMGEBUNG", umgebung)
        auftraege.aufgabe("nur_zum_testen", "x", "lesen", nur_entwicklung=True)(lambda *a: {})
        assert "nur_zum_testen" not in registriert, umgebung
    monkeypatch.setenv("PACHT_UMGEBUNG", "entwicklung")
    auftraege.aufgabe("nur_zum_testen", "x", "lesen", nur_entwicklung=True)(lambda *a: {})
    assert "nur_zum_testen" in registriert
    assert auftraege.parameter_pruefen(registriert["nur_zum_testen"], {"grund": "g"}) is None
