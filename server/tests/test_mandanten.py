"""
Mandanten, Transaktion und Prüfspur (#269) gegen die Demo-Umgebung (deploy/compose, `einrichten-demo`).
Schreibende Tests bestätigen nie: Sie prüfen innerhalb der Transaktion und verwerfen sie dann.
"""
import os

import pytest
from fastapi.testclient import TestClient
from psycopg2.pool import ThreadedConnectionPool

import pachtkern
from pachtkern.repository import PachtRepository
from pachtserver.config import Einstellungen
from pachtserver.main import create_app
from pachtserver.mandanten import Mandantenverzeichnis
from pachtserver.transaktion import Benutzer, transaktion

import tokens

STEUER_DSN = os.environ.get("PACHT_STEUER_DSN", "")
pytestmark = pytest.mark.skipif(not STEUER_DSN, reason="keine Demo-Umgebung (PACHT_STEUER_DSN)")
ANNA = Benutzer("a.muster", "Anna Muster")
BERND = Benutzer("b.beispiel", "Bernd Beispiel")


class Verwerfen(Exception):
    """Bricht die Transaktion absichtlich ab – nichts bleibt in der Datenbank."""


@pytest.fixture(scope="module")
def verzeichnis():
    v = Mandantenverzeichnis(STEUER_DSN, os.environ["PACHT_APP_DB_USER"], os.environ["PACHT_APP_DB_PASSWORT"])
    yield v
    v.schliessen()


@pytest.fixture(scope="module")
def musterstadt(verzeichnis):
    m = verzeichnis.mandant("musterstadt")
    assert m is not None, "Mandant musterstadt fehlt (einrichten-demo)"
    return m


def einzelpool(verzeichnis, m):
    c = verzeichnis.config(m)
    return ThreadedConnectionPool(1, 1, host=c.host, port=c.port, dbname=c.database, user=c.user,
                                  password=c.password)


def test_pruefspur_akteur_quelle_grund(verzeichnis, musterstadt):
    """Änderung über die Transaktion: Vorgang mit Person, Quelle „Web“ und Begründung aus sitzung()."""
    with pytest.raises(Verwerfen):
        with transaktion(verzeichnis.pool(musterstadt), verzeichnis.config(musterstadt), ANNA, "Web") as db:
            with db.sitzung(grund="Telefonnummer korrigiert"):
                with db.get_cursor(commit=True) as cur:
                    cur.execute("UPDATE pacht.partei SET telefon = COALESCE(telefon, '') || '0' "
                                "WHERE id = (SELECT min(id) FROM pacht.partei) RETURNING id;")
                    pid = cur.fetchone()["id"]
            with db.get_cursor() as cur:
                cur.execute("""SELECT a.akteur, a.quelle, a.grund, a.db_benutzer FROM pacht.vorgang_aktion a
                               JOIN pacht.vorgang v ON v.id = a.vorgang_id
                               WHERE v.objekt_art = 'PAECHTER' AND v.objekt_schluessel = %s
                               ORDER BY a.id DESC LIMIT 1;""", (str(pid),))
                r = cur.fetchone()
            assert r is not None, "kein Vorgang erfasst"
            assert r["akteur"] == "Anna Muster (a.muster)"
            assert r["quelle"] == "Web"
            assert r["grund"] == "Telefonnummer korrigiert"
            assert r["db_benutzer"] == verzeichnis.config(musterstadt).user == "pacht_app_musterstadt"
            raise Verwerfen


def test_keine_durchsickerung_im_pool(verzeichnis, musterstadt):
    """Dieselbe Verbindung, nächste Anfrage eines anderen Benutzers: kein Grund, richtige Person."""
    pool = einzelpool(verzeichnis, musterstadt)
    cfg = verzeichnis.config(musterstadt)
    try:
        with transaktion(pool, cfg, ANNA, "Web", grund="Grund von Anna") as db:
            with db.sitzung(grund="innerer Grund", quelle="Web-Import"), db.get_cursor() as cur:
                cur.execute("SELECT pg_backend_pid() AS pid;")
                pid1 = cur.fetchone()["pid"]
        with transaktion(pool, cfg, BERND, "Web") as db, db.get_cursor() as cur:
            cur.execute("SELECT pg_backend_pid() AS pid, current_setting('pacht.bearbeiter', true) AS b, "
                        "current_setting('pacht.aenderungsgrund', true) AS g, current_setting('pacht.quelle', true) AS q;")
            r = cur.fetchone()
        assert r["pid"] == pid1, "Test setzt dieselbe Verbindung voraus"
        assert r["b"] == "Bernd Beispiel (b.beispiel)"
        assert r["g"] == ""
        assert r["q"] == "Web"
        # außerhalb jeder Transaktion ist nichts gesetzt
        conn = pool.getconn()
        with conn.cursor() as cur:
            cur.execute("SELECT current_setting('pacht.bearbeiter', true), current_setting('pacht.aenderungsgrund', true);")
            assert cur.fetchone() in ((None, None), ("", ""))
        conn.rollback()
        pool.putconn(conn)
    finally:
        pool.closeall()


def test_innerer_grund_endet_mit_dem_block(verzeichnis, musterstadt):
    with transaktion(verzeichnis.pool(musterstadt), verzeichnis.config(musterstadt), ANNA, "Web") as db:
        with db.sitzung(grund="nur innen"), db.get_cursor() as cur:
            cur.execute("SELECT current_setting('pacht.aenderungsgrund', true) AS g;")
            assert cur.fetchone()["g"] == "nur innen"
        with db.get_cursor() as cur:
            cur.execute("SELECT current_setting('pacht.aenderungsgrund', true) AS g;")
            assert cur.fetchone()["g"] == ""


def test_fehler_im_block_laesst_transaktion_nutzbar(verzeichnis, musterstadt):
    """Savepoint je get_cursor: wie im Plugin nimmt ein Fehler nur den eigenen Block zurück."""
    with transaktion(verzeichnis.pool(musterstadt), verzeichnis.config(musterstadt), ANNA, "Web") as db:
        with pytest.raises(Exception):
            with db.get_cursor() as cur:
                cur.execute("SELECT * FROM pacht.gibt_es_nicht;")
        with db.get_cursor() as cur:
            cur.execute("SELECT count(*) AS n FROM pacht.vertrag;")
            assert cur.fetchone()["n"] >= 0


def test_fachdienst_des_plugins_in_der_transaktion(verzeichnis, musterstadt):
    with transaktion(verzeichnis.pool(musterstadt), verzeichnis.config(musterstadt), ANNA, "Web") as db:
        parteien = PachtRepository(db).list_parteien(nur_aktive=False)
    assert parteien and "nachname_oder_firma" in parteien[0]


def einstellungen():
    return Einstellungen(STEUER_DSN, os.environ["PACHT_APP_DB_USER"], os.environ["PACHT_APP_DB_PASSWORT"], "test")


def test_api_mit_mandant():
    with TestClient(create_app(einstellungen(), anmeldung=tokens.anmeldung())) as client:
        assert client.get("/api/bereit").json()["bereit"] is True
        assert {"kennung": "musterstadt", "name": "Musterstadt"} in client.get("/api/mandanten").json()
        maria = tokens.kopf()
        r = client.get("/api/m/musterstadt/bereit", headers=maria).json()
        assert r["schema"] is True and r["bearbeiter"] == "Maria Muster (m.muster)"
        info = client.get("/api/m/musterstadt/info", headers=maria).json()  # „Über die Pachtverwaltung“ (#409)
        assert info["kommune"] == "Musterstadt" and info["postgresql"] and info["postgis"], info
        assert info["kern"] == pachtkern.__version__ and info["version"] != info["kern"]
        assert info["migration"] and info["migration"][:4].isdigit(), info
        assert "© basemap.de / BKG" in info["kartenquellen"], info
        v = client.get("/api/m/musterstadt/vertraege", headers=maria)
        assert v.status_code == 200 and v.json()["eintraege"], v.text
        assert "vertragsnummer" in v.json()["eintraege"][0]
        assert client.get("/api/m/gibtesnicht/vertraege", headers=maria).status_code == 404
        assert client.get("/api/m/Bad Name/vertraege", headers=maria).status_code == 404


def test_api_anmeldung_und_rechte():
    with TestClient(create_app(einstellungen(), anmeldung=tokens.anmeldung())) as client:
        ohne = client.get("/api/m/musterstadt/vertraege")
        assert ohne.status_code == 401 and ohne.headers["www-authenticate"] == "Bearer"
        nachbar = client.get("/api/m/musterstadt/vertraege", headers=tokens.kopf(bereich="nachbarort"))
        assert nachbar.status_code == 401 and "Kommune" in nachbar.json()["detail"]
        ohne_rolle = client.get("/api/m/musterstadt/vertraege", headers=tokens.kopf(rollen=()))
        assert ohne_rolle.status_code == 403 and "Recht" in ohne_rolle.json()["detail"]
        ich = client.get("/api/m/musterstadt/ich", headers=tokens.kopf(benutzer="a.auskunft", name="Anton Auskunft",
                                                                         rollen=("auskunft",))).json()
        assert ich["rollen"] == ["auskunft"] and ich["rechte"] == ["lesen"]
        daten = client.get("/api/m/musterstadt/anmeldung").json()
        assert daten == {"authority": f"{tokens.OIDC_URL}/realms/musterstadt", "client_id": "pachtverwaltung-web"}


KEYCLOAK = os.environ.get("PACHT_OIDC_INTERN_URL", "")


@pytest.mark.skipif(not KEYCLOAK, reason="kein Anmeldedienst (PACHT_OIDC_INTERN_URL)")
def test_echte_anmeldung_ueber_keycloak():
    """Token vom Demo-Keycloak (Testclient mit Passwort-Grant) wird von der API akzeptiert."""
    import urllib.parse
    import urllib.request
    import json

    def hole(benutzer):
        daten = urllib.parse.urlencode({"grant_type": "password", "client_id": "pachtverwaltung-test",
                                        "username": benutzer, "password": "demo"}).encode()
        antwort = urllib.request.urlopen(f"{KEYCLOAK}/realms/musterstadt/protocol/openid-connect/token", daten)
        return {"Authorization": "Bearer " + json.load(antwort)["access_token"]}

    e = Einstellungen(STEUER_DSN, os.environ["PACHT_APP_DB_USER"], os.environ["PACHT_APP_DB_PASSWORT"], "test",
                      oidc_url=os.environ["PACHT_OIDC_URL"], oidc_intern_url=KEYCLOAK,
                      oidc_clients=frozenset({"pachtverwaltung-web", "pachtverwaltung-test"}))
    with TestClient(create_app(e)) as client:
        ich = client.get("/api/m/musterstadt/ich", headers=hole("m.muster")).json()
        assert ich["name"] == "Maria Muster" and ich["rollen"] == ["sachbearbeitung"]
        assert client.get("/api/m/musterstadt/vertraege", headers=hole("r.revision")).status_code == 200
        assert "bearbeiten" not in client.get("/api/m/musterstadt/ich", headers=hole("r.revision")).json()["rechte"]


@pytest.mark.skipif(not os.environ.get("PACHT_AUSWERTUNG_DB_PASSWORT"), reason="kein Auswertungsbenutzer")
def test_anmeldebereich_eindeutig_in_der_steuerdatenbank():
    import psycopg2
    conn = psycopg2.connect(STEUER_DSN)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) > count(DISTINCT coalesce(anmeldebereich, kennung)) FROM mandant;")
            if cur.fetchone()[0]:
                pytest.skip("Steuerdatenbank mit doppeltem Anmeldebereich (alte Pilot-Kopie) – Index noch nicht anlegbar")
            cur.execute("SELECT indexdef FROM pg_indexes WHERE indexname = 'mandant_anmeldebereich_eindeutig';")
            assert "UNIQUE" in cur.fetchone()[0]
    finally:
        conn.close()


def test_auswertungsbenutzer_nur_lesend(verzeichnis, musterstadt):
    """Eigene SQL-Auswertungen (Konzept Kap. 4): lesen ja, schreiben nein, Zeitlimit gesetzt."""
    import psycopg2
    c = verzeichnis.config(musterstadt)
    conn = psycopg2.connect(host=c.host, port=c.port, dbname=c.database, user=os.environ["PACHT_AUSWERTUNG_DB_USER"],
                            password=os.environ["PACHT_AUSWERTUNG_DB_PASSWORT"])
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM pacht.vertrag;")
            assert cur.fetchone()[0] >= 0
            cur.execute("SHOW statement_timeout;")
            assert cur.fetchone()[0] == "30s"
            with pytest.raises(psycopg2.Error):
                cur.execute("UPDATE pacht.vertrag SET status = status WHERE false;")
    finally:
        conn.rollback()
        conn.close()


def test_auswertungsbenutzer_ohne_bankdaten_und_inhalte(verzeichnis, musterstadt):
    """Web #18: keine Bankdaten (IBAN, SEPA-Mandat, Kassenzeichen) und keine Dateiinhalte – die übrigen Spalten ja."""
    import psycopg2
    c = verzeichnis.config(musterstadt)
    conn = psycopg2.connect(host=c.host, port=c.port, dbname=c.database, user=os.environ["PACHT_AUSWERTUNG_DB_USER"],
                            password=os.environ["PACHT_AUSWERTUNG_DB_PASSWORT"])
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT count(*), count(nachname_oder_firma) FROM pacht.partei;")
            assert cur.fetchone()[0] > 0
            cur.execute("SELECT count(titel) FROM pacht.dokument;")
            for befehl in ("SELECT iban FROM pacht.partei;", "SELECT sepa_mandat_ref FROM pacht.partei;",
                           "SELECT kassenzeichen_hkr FROM pacht.partei;", "SELECT * FROM pacht.partei;",
                           "SELECT inhalt FROM pacht.dokument;", "SELECT inhalt FROM pacht.aussendienst_foto;"):
                with pytest.raises(psycopg2.errors.InsufficientPrivilege):
                    cur.execute(befehl)
            # keine Sicht im Schema pacht reicht diese Spalten durch
            cur.execute("""SELECT c.relname, a.attname FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid
                           WHERE c.relnamespace = 'pacht'::regnamespace AND a.attnum > 0 AND NOT a.attisdropped
                             AND (a.atttypid = 'bytea'::regtype OR a.attname IN ('iban', 'sepa_mandat_ref',
                                                                                 'kassenzeichen_hkr'))
                             AND has_column_privilege(c.oid, a.attnum, 'SELECT');""")
            assert cur.fetchall() == []
    finally:
        conn.close()


def test_wartender_pool(verzeichnis, musterstadt):
    """Mehr gleichzeitige Anfragen als Verbindungen: warten statt abbrechen; nach der Wartezeit „ausgelastet“ (#274)."""
    import threading
    import time

    from pachtserver.mandanten import Ausgelastet, WartenderPool

    c = verzeichnis.config(musterstadt)
    pool = WartenderPool(0, 1, host=c.host, port=c.port, dbname=c.database, user=c.user, password=c.password,
                         wartezeit_s=0.5)
    try:
        erste = pool.getconn()
        threading.Timer(0.2, lambda: pool.putconn(erste)).start()
        t = time.monotonic()
        zweite = pool.getconn()  # wartet, bis die erste zurückkommt
        assert 0.1 < time.monotonic() - t < 0.5
        with pytest.raises(Ausgelastet):
            pool.getconn()
        pool.putconn(zweite)
        pool.putconn(pool.getconn())
    finally:
        pool.closeall()
