"""
Live-Aktualisierung (#289): Trigger meldet Änderungen per NOTIFY (frische Datenbank, danach gelöscht); die API
leitet Meldungen als Server-Sent Events weiter (Demo-Umgebung, nur pg_notify – es werden keine Daten geändert).
"""
import asyncio
import json
import os
import select
import threading
import time
import uuid

import psycopg2
import pytest
from fastapi.testclient import TestClient

from pachtkern import schema as kernschema
from pachtserver import live, migration
from pachtserver.config import Einstellungen
from pachtserver.main import create_app
from pachtserver.mandanten import Mandantenverzeichnis

import tokens
from test_migration import ADMIN, HOST, _ausfuehren, admin_cfg

STEUER_DSN = os.environ.get("PACHT_STEUER_DSN", "")
mit_db = pytest.mark.skipif(not (ADMIN and HOST), reason="keine Eigentümer-Zugangsdaten (PACHT_ADMIN_*)")
B = "/api/m/musterstadt"


@pytest.fixture(scope="module")
def frisch():
    name = f"pacht_live_{uuid.uuid4().hex[:8]}"
    _ausfuehren(admin_cfg("postgres"), f'CREATE DATABASE "{name}";')
    c = admin_cfg(name)
    try:
        migration.hochziehen(c, ausgabe=lambda _t: None)
        _ausfuehren(c, kernschema.DEMODATEN.read_text(encoding="utf-8"))
        yield c
    finally:
        _ausfuehren(admin_cfg("postgres"), "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s;",
                    name)
        _ausfuehren(admin_cfg("postgres"), f'DROP DATABASE IF EXISTS "{name}";')


def _verbinden(c):
    return psycopg2.connect(host=c.host, port=c.port, dbname=c.database, user=c.user, password=c.password)


def _meldungen(conn, sekunden=2.0) -> list[dict]:
    ende, erg = time.time() + sekunden, []
    while time.time() < ende:
        if select.select([conn], [], [], 0.2)[0]:
            conn.poll()
            while conn.notifies:
                erg.append(json.loads(conn.notifies.pop(0).payload))
    return erg


@mit_db
def test_trigger_meldet_nach_commit(frisch):
    hoerer = _verbinden(frisch)
    hoerer.autocommit = True
    with hoerer.cursor() as cur:
        cur.execute("LISTEN pacht_aenderung;")
    schreiber = _verbinden(frisch)
    with schreiber.cursor() as cur:
        cur.execute("SELECT set_config('pacht.quelle', 'Test', false);")
        cur.execute("SELECT id FROM pacht.partei ORDER BY id LIMIT 1;")
        pid = cur.fetchone()[0]
        cur.execute("UPDATE pacht.partei SET telefon = '0000-1' WHERE id = %s;", (pid,))
    assert _meldungen(hoerer, 0.5) == [], "vor dem Commit wird nichts gemeldet"
    schreiber.commit()
    m = _meldungen(hoerer)
    assert m, "nach dem Commit kommt eine Meldung"
    objekte = [o for x in m for o in x["objekte"]]
    assert {"art": "PAECHTER", "schluessel": str(pid)} in [{k: o[k] for k in ("art", "schluessel")} for o in objekte]
    assert m[0]["quelle"] == "Test" and m[0]["ebenen"]
    # zurückgerollte Änderung wird nie gemeldet
    with schreiber.cursor() as cur:
        cur.execute("UPDATE pacht.partei SET telefon = '0000-2' WHERE id = %s;", (pid,))
    schreiber.rollback()
    assert _meldungen(hoerer, 1.0) == []
    schreiber.close()
    hoerer.close()


@mit_db
def test_vertragsaenderung_meldet_vertrag(frisch):
    hoerer = _verbinden(frisch)
    hoerer.autocommit = True
    with hoerer.cursor() as cur:
        cur.execute("LISTEN pacht_aenderung;")
    schreiber = _verbinden(frisch)
    with schreiber.cursor() as cur:
        cur.execute("UPDATE pacht.vertrag SET aktenzeichen = 'AZ-LIVE' WHERE vertragsnummer = 'PV-2024-001' "
                    "RETURNING id;")
        vid = cur.fetchone()[0]
    schreiber.commit()
    objekte = [o for x in _meldungen(hoerer) for o in x["objekte"]]
    assert any(o["art"] == "VERTRAG" and o["schluessel"] == str(vid) and o["bezeichnung"] == "PV-2024-001"
               for o in objekte), objekte
    schreiber.close()
    hoerer.close()


def test_lauscher_verbindet_neu_und_meldet_neu_laden():
    """Nach einem Verbindungsabbruch verbindet der Lauscher neu und lässt die Oberflächen einmal alles neu laden."""
    versuche = []

    class Kaputt(psycopg2.OperationalError):
        pass

    def verbinden():
        versuche.append(1)
        raise Kaputt("weg")

    async def ablauf():
        l = live.Lauscher("test", verbinden)
        a = live.Abonnent(asyncio.get_running_loop())
        l.anmelden(a)
        l.verteilen({"art": "neu_laden"})
        e = await asyncio.wait_for(a.schlange.get(), 1)
        l.abmelden(a)
        return e, l.anzahl

    e, anzahl = asyncio.run(ablauf())
    assert e == {"art": "neu_laden"} and anzahl == 0
    l = live.Lauscher("test", verbinden)
    l.start()
    time.sleep(1.5)
    l.stoppen()
    l.join(3)
    assert len(versuche) >= 2 and not l.verbunden.is_set(), "versucht es erneut, ohne abzustürzen"


def test_langsamer_leser_bekommt_neu_laden():
    async def ablauf():
        a = live.Abonnent(asyncio.get_running_loop())
        for i in range(250):
            a.zustellen({"art": "aenderung", "n": i})
        await asyncio.sleep(0.05)
        return [a.schlange.get_nowait() for _ in range(a.schlange.qsize())]

    erg = asyncio.run(ablauf())
    assert {"art": "neu_laden"} in erg and len(erg) <= 200


@pytest.mark.skipif(not (STEUER_DSN and ADMIN), reason="keine Demo-Umgebung")
def test_sse_leitet_meldung_weiter():
    e = Einstellungen(STEUER_DSN, os.environ["PACHT_APP_DB_USER"], os.environ["PACHT_APP_DB_PASSWORT"], "test")
    v = Mandantenverzeichnis(STEUER_DSN, os.environ["PACHT_APP_DB_USER"], os.environ["PACHT_APP_DB_PASSWORT"])
    cfg = v.config(v.mandant("musterstadt"))
    v.schliessen()
    nutzlast = json.dumps({"objekte": [{"art": "VERTRAG", "schluessel": "1", "bezeichnung": "PV-2024-001"}],
                           "akteur": "Test", "quelle": "Test", "ebenen": ["FACHLICH"]})
    with TestClient(create_app(e, anmeldung=tokens.anmeldung())) as c:
        assert c.get(f"{B}/aenderungen").status_code == 401
        assert c.get(f"{B}/aenderungen", headers=tokens.kopf(rollen=())).status_code == 403
        antwort = {}

        def lesen():
            antwort["r"] = c.get(f"{B}/aenderungen?hoechstens=1", headers=tokens.kopf())

        t = threading.Thread(target=lesen)
        t.start()
        sender = psycopg2.connect(host=cfg.host, port=cfg.port, dbname=cfg.database, user=cfg.user,
                                  password=cfg.password)
        sender.autocommit = True
        for _ in range(100):  # senden, bis der Strom die Meldung abgeholt hat (Abonnement braucht einen Moment)
            if not t.is_alive():
                break
            with sender.cursor() as cur:
                cur.execute("SELECT pg_notify('pacht_aenderung', %s);", (nutzlast,))
            t.join(0.2)
        sender.close()
        t.join(5)
        r = antwort["r"]
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    daten = [json.loads(z[6:]) for z in r.text.splitlines() if z.startswith("data: ")]
    assert daten and daten[0]["art"] == "aenderung" and daten[0]["objekte"][0]["bezeichnung"] == "PV-2024-001"


def test_strom_endet_zur_frist():
    """Web #18: der Strom endet zur Frist (Ablauf des Tokens) mit „erneuern“, sonst Herzschlag."""
    async def ablauf():
        teile = []
        class Stumm:  # Lauscher ohne Datenbank
            def anmelden(self, _a): pass

            def abmelden(self, _a): pass

        async for t in live.strom(Stumm(), herzschlag=0.05, bis=time.time() + 0.3):
            teile.append(t)
        return teile

    beginn = time.time()
    teile = asyncio.run(ablauf())
    assert time.time() - beginn < 2
    assert teile[0] == ": verbunden\n\n" and teile[-1] == 'data: {"art": "erneuern"}\n\n'
    assert any(t.startswith(": 1") for t in teile[1:-1])


@pytest.mark.skipif(not (STEUER_DSN and ADMIN), reason="keine Demo-Umgebung")
def test_sse_endet_mit_dem_token():
    """Web #18: der Strom läuft nicht über den Ablauf des Tokens hinaus."""
    e = Einstellungen(STEUER_DSN, os.environ["PACHT_APP_DB_USER"], os.environ["PACHT_APP_DB_PASSWORT"], "test")
    with TestClient(create_app(e, anmeldung=tokens.anmeldung())) as c:
        beginn = time.time()
        r = c.get(f"{B}/aenderungen", headers=tokens.kopf(gueltig=2))
        assert r.status_code == 200 and time.time() - beginn < 10
        assert r.text.rstrip().endswith('data: {"art": "erneuern"}')
