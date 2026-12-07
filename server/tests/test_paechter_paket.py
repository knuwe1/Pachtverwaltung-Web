"""
Pächter-Paket (Phase 4.5, #371) über API und Worker auf einem Wegwerf-Mandanten:

- Inhalt gleich dem Plugin: das Web-Paket mit dem Passwort aus der Passwortliste entschlüsselt → derselbe Kopf (ohne
  Zeitstempel) und dieselben Dokumente wie `PaechterPaketService.daten` des Plugins
- ZIP mit einer Datei je Pächter, Passwortliste getrennt; Passwörter nie im Auftrag, gemeinsames Passwort danach
  nicht mehr in den Parametern
- E-Mail-Versand an einen Test-Mailserver im Test selbst (keine echten Adressen erreichbar): Anhang ohne Passwort,
  Versandprotokoll, Vorgang PAECHTER_AUSKUNFT; ohne SMTP-Einstellung kein Versand
- Freigabe sonstiger Dokumente; Rechte (Auskunft nicht)
"""
import base64
import csv
import dataclasses
import io
import json
import os
import re
import socketserver
import struct
import threading
import zipfile
import zlib
from email import message_from_bytes, policy

import psycopg2
import pytest
from fastapi.testclient import TestClient

from pachtkern import paechter_paket as pp
from pachtkern import paket_krypto
from pachtkern.db import DatabaseManager
from pachtkern.dokumente import DokumentService, StammdatenService
from pachtserver.config import Einstellungen
from pachtserver.main import create_app
from pachtserver.mandanten import Mandantenverzeichnis
from pachtserver.worker import Worker

import tokens
import wegwerf

pytestmark = pytest.mark.skipif(not wegwerf.VORHANDEN, reason="keine Eigentümer-Zugangsdaten (PACHT_ADMIN_*)")
MARIA = tokens.kopf()
AUSKUNFT = tokens.kopf(benutzer="a.auskunft", name="Anna Auskunft", rollen=("auskunft",))
POST: list[bytes] = []


class _Smtp(socketserver.StreamRequestHandler):
    """Kleinster SMTP-Empfänger: nimmt jede Nachricht an und legt sie in POST ab."""

    def handle(self):
        schreibe = lambda t: self.wfile.write(t.encode() + b"\r\n")  # noqa: E731
        schreibe("220 test")
        while True:
            zeile = self.rfile.readline()
            if not zeile:
                return
            befehl = zeile.decode(errors="replace").strip().upper()
            if befehl.startswith(("EHLO", "HELO")):
                schreibe("250-test")
                schreibe("250 OK")
            elif befehl == "DATA":
                schreibe("354 weiter")
                daten = []
                while (z := self.rfile.readline()) not in (b".\r\n", b""):
                    daten.append(z[1:] if z.startswith(b"..") else z)
                POST.append(b"".join(daten))
                schreibe("250 OK")
            elif befehl == "QUIT":
                schreibe("221 tschuess")
                return
            else:
                schreibe("250 OK")


@pytest.fixture(scope="module")
def umgebung():
    server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), _Smtp)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    with wegwerf.wegwerf_mandant("paket") as (kennung, cfg):
        wegwerf.einstellungen_setzen(kennung, {"smtp": {"host": "127.0.0.1", "port": server.server_address[1],
                                                        "absender": "pacht@musterstadt.invalid"}})
        e = dataclasses.replace(Einstellungen.aus_umgebung(), umgebung="test")
        with TestClient(create_app(e, anmeldung=tokens.anmeldung())) as c:
            yield c, kennung, cfg
    server.shutdown()


def sql(cfg, text, *werte):
    conn = psycopg2.connect(host=cfg.host, port=cfg.port, dbname=cfg.database, user=cfg.user, password=cfg.password)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute(text, werte)
        erg = cur.fetchall() if cur.description else None
    conn.close()
    return erg


def worker_ausfuehren(c, kennung, auftrag):
    v = Mandantenverzeichnis(os.environ["PACHT_STEUER_DSN"], os.environ["PACHT_APP_DB_USER"],
                             os.environ["PACHT_APP_DB_PASSWORT"])
    try:
        w, mand = Worker(v, name="test-worker", frist_s=1), v.mandant(kennung)
        w.ausfuehren(mand, w._naechster(mand))
    finally:
        v.schliessen()
    return c.get(f"/api/m/{kennung}/auftraege/{auftrag['id']}", headers=MARIA).json()


def erzeugen(c, kennung, **rumpf):
    r = c.post(f"/api/m/{kennung}/paechter-paket", headers=MARIA, json=rumpf)
    assert r.status_code == 202, r.text
    a = worker_ausfuehren(c, kennung, r.json())
    assert a["status"] == "fertig", a.get("fehler")
    return a


def herunterladen(c, kennung, a, teil):
    r = c.get(f"/api/m/{kennung}/paechter-paket/{a['id']}/{teil}", headers=MARIA)
    assert r.status_code == 200, r.text
    return r.content


def entschluesseln(html: str, passwort: str) -> tuple[dict, list[bytes]]:
    huelle = json.loads(re.search(r'<script id="huelle" type="application/json">(.*?)</script>', html, re.S).group(1))
    geheim = base64.b64decode(re.search(r'<script id="daten" type="text/plain">(.*?)</script>', html, re.S).group(1))
    roh = zlib.decompress(paket_krypto.entschluesseln(huelle, geheim, passwort))
    assert roh[:3] == b"PP1"
    n = struct.unpack(">I", roh[3:7])[0]
    kopf = json.loads(roh[7:7 + n])
    inhalte, pos = [], 7 + n
    for laenge in kopf.pop("laengen"):
        inhalte.append(roh[pos:pos + laenge])
        pos += laenge
    return kopf, inhalte


def test_rechte_und_vorgaben(umgebung):
    c, kennung, _ = umgebung
    m = f"/api/m/{kennung}"
    assert c.get(f"{m}/paechter-paket/vorgaben", headers=AUSKUNFT).status_code == 403
    assert c.post(f"{m}/paechter-paket", headers=AUSKUNFT, json={"ids": [1]}).status_code == 403
    v = c.get(f"{m}/paechter-paket/vorgaben", headers=MARIA).json()
    assert v["versand_moeglich"] and len(v["paechter"]) >= 2
    assert any(p["email"] for p in v["paechter"])
    r = c.post(f"{m}/paechter-paket", headers=MARIA, json={"ids": [], "versand": False})
    assert r.status_code == 422
    r = c.post(f"{m}/paechter-paket", headers=MARIA, json={"ids": [1], "gemeinsam": True, "passwort": "kurz"})
    assert r.status_code == 422 and "14 Zeichen" in r.json()["detail"]


def test_inhalt_wie_im_plugin(umgebung):
    c, kennung, cfg = umgebung
    ids = [p["id"] for p in c.get(f"/api/m/{kennung}/paechter-paket/vorgaben", headers=MARIA).json()["paechter"]]
    a = erzeugen(c, kennung, ids=ids)
    erg = a["ergebnis"]
    assert erg["erstellt"] == len(ids) and not erg["gemeinsames_passwort"]
    assert "passwort" not in json.dumps(a).lower().replace("passwort_datei_id", "").replace("gemeinsames_passwort", "")
    zipf = zipfile.ZipFile(io.BytesIO(herunterladen(c, kennung, a, "pakete")))
    liste = list(csv.DictReader(io.StringIO(herunterladen(c, kennung, a, "passwoerter").decode("utf-8-sig")),
                                delimiter=";"))
    zweit = c.get(f"/api/m/{kennung}/paechter-paket/{a['id']}/passwoerter", headers=MARIA)
    assert zweit.status_code == 404 and "nur einmal" in zweit.json()["detail"]  # nach dem Abruf gelöscht (#89)
    assert herunterladen(c, kennung, a, "pakete")  # das ZIP bleibt
    assert sorted(zipf.namelist()) == sorted(z["Datei"] for z in liste)
    assert len({z["Passwort"] for z in liste}) == len(liste)  # je Pächter ein eigenes

    db = DatabaseManager(cfg)
    plugin = pp.PaechterPaketService(db, DokumentService(db, StammdatenService(db)))
    for e in erg["eintraege"]:
        zeile = next(z for z in liste if z["Datei"] == e["datei"])
        kopf, inhalte = entschluesseln(zipf.read(e["datei"]).decode("utf-8"), zeile["Passwort"])
        soll_kopf, soll_inhalte = plugin.daten(e["id"])
        soll = json.loads(json.dumps(soll_kopf, ensure_ascii=False, default=str))
        kopf.pop("stand"), soll.pop("stand")
        # Gespeicherte Angaben (#29): seit dem Paket ist die eigene Auskunft als Vorgang hinzugekommen
        ist_vg, soll_vg = kopf.pop("vorgaenge"), soll.pop("vorgaenge")
        assert [v for v in soll_vg if v["aktion"] != "Pächter-Paket (Auskunft) erstellt"] == \
            [v for v in ist_vg if v["aktion"] != "Pächter-Paket (Auskunft) erstellt"], e["paechter"]
        assert kopf["angaben"].keys() >= {"telefon", "email", "iban", "sepa_mandat", "kassenzeichen"}
        assert kopf == soll, e["paechter"]
        assert inhalte == soll_inhalte
        assert e["dokumente"] == sum(1 for d in soll_kopf["dokumente"] if "index" in d)
    with pytest.raises(ValueError):
        entschluesseln(zipf.read(erg["eintraege"][0]["datei"]).decode("utf-8"), "falsches-Passwort")
    vorgaenge = sql(cfg, "SELECT count(*) FROM pacht.vorgang_aktion WHERE aktion = 'PAECHTER_AUSKUNFT';")[0][0]
    assert vorgaenge >= len(ids)
    assert sql(cfg, "SELECT count(*) FROM pacht.fn_vorgang_pruefen();")[0][0] == 0
    # nur die eigene Datei
    andere = tokens.kopf(benutzer="s.andere", name="Sven Andere", rollen=("sachbearbeitung",))
    assert c.get(f"/api/m/{kennung}/paechter-paket/{a['id']}/pakete", headers=andere).status_code == 404


def test_versand_ohne_passwort(umgebung):
    c, kennung, cfg = umgebung
    POST.clear()
    paechter = c.get(f"/api/m/{kennung}/paechter-paket/vorgaben", headers=MARIA).json()["paechter"]
    mit = [p for p in paechter if p["email"]]
    ohne = [p for p in paechter if not p["email"]]
    ids = [p["id"] for p in mit[:2] + ohne[:1]]
    passwort = "Gemeinsam-Test-2026"
    a = erzeugen(c, kennung, ids=ids, gemeinsam=True, passwort=passwort, versand=True)
    erg = a["ergebnis"]
    assert erg["gemeinsames_passwort"] and erg["versendet"] == len(mit[:2])
    assert "passwort" not in a["parameter"]
    assert sql(cfg, "SELECT parameter ? 'passwort' FROM pacht_job.auftrag WHERE id = %s;", a["id"])[0][0] is False
    assert passwort not in json.dumps(a)
    for e in erg["eintraege"]:
        if e["id"] in [p["id"] for p in ohne]:
            assert e["versand"] == "keine E-Mail-Adresse hinterlegt"
        else:
            assert e["versand"].startswith("versendet an ") and "…@" in e["versand"]
    assert len(POST) == len(mit[:2])
    for roh in POST:
        nachricht = message_from_bytes(roh, policy=policy.default)
        text = nachricht.get_body(("plain",)).get_content()
        assert "anderen Weg" in text and passwort not in text
        anhang = next(nachricht.iter_attachments())
        kopf, _ = entschluesseln(anhang.get_content(), passwort)
        assert "@" in str(nachricht["To"]) and kopf["paechter"]["name"]
        assert passwort.encode() not in roh
    protokoll = sql(cfg, """SELECT count(*) FROM pacht.vorgang_aktion
                            WHERE aktion = 'PAECHTER_AUSKUNFT' AND text LIKE '%%per E-Mail versendet%%';""")
    assert protokoll[0][0] == len(mit[:2])


def test_ohne_smtp_kein_versand(umgebung):
    c, kennung, _ = umgebung
    wegwerf.einstellungen_setzen(kennung, {})
    e = dataclasses.replace(Einstellungen.aus_umgebung(), umgebung="test")
    with TestClient(create_app(e, anmeldung=tokens.anmeldung())) as c2:
        v = c2.get(f"/api/m/{kennung}/paechter-paket/vorgaben", headers=MARIA).json()
        assert v["versand_moeglich"] is False
        r = c2.post(f"/api/m/{kennung}/paechter-paket", headers=MARIA, json={"ids": [1], "versand": True})
        assert r.status_code == 422 and "E-Mail-Versand" in r.json()["detail"]


def test_freigabe(umgebung):
    c, kennung, cfg = umgebung
    m = f"/api/m/{kennung}"
    sonstig = sql(cfg, "SELECT id FROM pacht.dokument WHERE dokument_art_code <> ALL(%s) LIMIT 1;", list(pp.IMMER))
    immer = sql(cfg, "SELECT id FROM pacht.dokument WHERE dokument_art_code = ANY(%s) LIMIT 1;", list(pp.IMMER))
    if immer:
        r = c.put(f"{m}/dokumente/{immer[0][0]}/fuer-paechter", headers=MARIA, json={"freigegeben": True})
        assert r.status_code == 422
    assert c.put(f"{m}/dokumente/999999/fuer-paechter", headers=MARIA, json={"freigegeben": True}).status_code == 404
    if sonstig:
        did = sonstig[0][0]
        assert c.put(f"{m}/dokumente/{did}/fuer-paechter", headers=AUSKUNFT, json={"freigegeben": True}).status_code == 403
        r = c.put(f"{m}/dokumente/{did}/fuer-paechter", headers=MARIA, json={"freigegeben": True})
        assert r.status_code == 200 and r.json()["fuer_paechter"] is True
        assert sql(cfg, "SELECT fuer_paechter FROM pacht.dokument WHERE id = %s;", did)[0][0] is True
