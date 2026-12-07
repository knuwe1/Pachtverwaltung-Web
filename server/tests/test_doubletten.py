"""Pächter-Doubletten: Suchlauf als Auftrag, Arbeitsliste, Vergleich, keine Doublette, Vereinigen (#304) –
auf einem Wegwerf-Mandanten."""
import dataclasses
import os
from urllib.parse import quote

import psycopg2
import pytest
from fastapi.testclient import TestClient

from pachtserver.config import Einstellungen
from pachtserver.main import create_app
from pachtserver.mandanten import Mandantenverzeichnis
from pachtserver.worker import Worker

import tokens
import wegwerf

pytestmark = pytest.mark.skipif(not wegwerf.VORHANDEN, reason="keine Eigentümer-Zugangsdaten (PACHT_ADMIN_*)")
MARIA = tokens.kopf()
VOLKER = tokens.kopf(benutzer="v.fach", name="Volker Fach", rollen=("fachadministration",))
AUSKUNFT = tokens.kopf(benutzer="a.auskunft", rollen=("auskunft",))


@pytest.fixture(scope="module")
def umgebung():
    with wegwerf.wegwerf_mandant() as (kennung, cfg):
        e = dataclasses.replace(Einstellungen.aus_umgebung(), umgebung="test")
        with TestClient(create_app(e, anmeldung=tokens.anmeldung())) as c:
            b = f"/api/m/{kennung}"
            for daten in ({"partei_nr": "D-1", "nachname_oder_firma": "Hof Schulze Berge GbR", "vorname": "Heinrich",
                           "ort": "Musterstadt"},
                          {"partei_nr": "D-2", "nachname_oder_firma": "Brinkmann Ökohof", "vorname": "K.",
                           "betriebsnummer_lw": "276-05-445566"}):
                assert c.post(f"{b}/paechter", headers=MARIA, json={"daten": daten}).status_code == 201
            yield c, b, kennung, cfg


def abfrage(cfg, sql_text, *werte):
    conn = psycopg2.connect(host=cfg.host, port=cfg.port, dbname=cfg.database, user=cfg.user, password=cfg.password)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute(sql_text, werte)
        erg = cur.fetchall() if cur.description else None
    conn.close()
    return erg


def suchlauf(c, b, kennung):
    """Auftrag erteilen und nur für diesen Mandanten ausführen (andere Kommunen bleiben unberührt)."""
    r = c.post(f"{b}/auftraege", headers=MARIA, json={"art": "paechter_doubletten", "parameter": {}})
    assert r.status_code == 202, r.text
    v = Mandantenverzeichnis(os.environ["PACHT_STEUER_DSN"], os.environ["PACHT_APP_DB_USER"],
                             os.environ["PACHT_APP_DB_PASSWORT"])
    try:
        w, m = Worker(v, name="test-worker", frist_s=1), v.mandant(kennung)
        w.ausfuehren(m, w._naechster(m))
    finally:
        v.schliessen()
    return c.get(f"{b}/auftraege/{r.json()['id']}", headers=MARIA).json()


def test_suchlauf_und_arbeitsliste(umgebung):
    c, b, kennung, _ = umgebung
    assert c.get(f"{b}/doubletten", headers=MARIA).json()["kandidaten"] == []
    a = suchlauf(c, b, kennung)
    assert a["status"] == "fertig", a
    liste = c.get(f"{b}/doubletten", headers=MARIA).json()
    paare = {tuple(sorted((k["a"]["partei_nr"], k["b"]["partei_nr"]))): k for k in liste["kandidaten"]}
    assert ("D-1", "P-2026-001") in paare and ("D-2", "P-2026-002") in paare, list(paare)
    assert "gleiche Betriebsnummer" in paare[("D-2", "P-2026-002")]["gruende"]
    assert liste["von"] == "Maria Muster (m.muster)" and liste["stand"]
    assert c.get(f"{b}/doubletten", headers=AUSKUNFT).status_code == 403


def test_vergleich_und_vorschau(umgebung):
    c, b, _, _ = umgebung
    ids = [r["id"] for r in c.get(f"{b}/paechter?filter=alle&suche=schulze", headers=MARIA).json()["eintraege"]]
    v = c.post(f"{b}/doubletten/vergleich", headers=MARIA, json={"ids": ids}).json()
    assert len(v["parteien"]) == 2 and v["begruendung_pflicht"] is True  # PAECHTER_VEREINIGT: Pflicht (Katalog)
    alt = next(p for p in v["parteien"] if p["partei_nr"] == "P-2026-001")
    assert v["ziel_vorschlag"] == alt["id"], "der mit Vertrag ist Ziel-Vorschlag"
    assert v["werte_vorschlag"]["iban"] == "DE89370400440532013000"
    neu = next(p for p in v["parteien"] if p["partei_nr"] == "D-1")
    vs = c.post(f"{b}/doubletten/vorschau", headers=MARIA, json={"ziel": neu["id"], "quellen": [alt["id"]]}).json()
    assert [x["vertragsnummer"] for x in vs["vertraege"]] == ["PV-2024-001"]


def test_keine_doublette(umgebung):
    c, b, _, cfg = umgebung
    paar = next(k for k in c.get(f"{b}/doubletten", headers=MARIA).json()["kandidaten"]
                if "D-2" in (k["a"]["partei_nr"], k["b"]["partei_nr"]))
    r = c.post(f"{b}/doubletten/keine", headers=MARIA, json={"a": paar["a"]["id"], "b": paar["b"]["id"]})
    assert r.status_code == 200
    rest = c.get(f"{b}/doubletten", headers=MARIA).json()
    assert all("D-2" not in (k["a"]["partei_nr"], k["b"]["partei_nr"]) for k in rest["kandidaten"])
    assert rest["erledigt"] == 1
    assert abfrage(cfg, "SELECT count(*) FROM pacht.vorgang_aktion WHERE aktion = 'PAECHTER_KEINE_DOUBLETTE';")[0][0] == 2


def test_vereinigen(umgebung):
    c, b, _, cfg = umgebung
    alt = c.get(f"{b}/paechter?filter=alle&suche=P-2026-001", headers=MARIA).json()["eintraege"][0]["id"]
    neu = c.get(f"{b}/paechter?filter=alle&suche=D-1", headers=MARIA).json()["eintraege"][0]["id"]
    auftrag = {"ziel": neu, "quellen": [alt], "werte": {"iban": "DE89370400440532013000", "vorname": "Heinrich"},
               "behandlung": "loeschen"}
    assert c.post(f"{b}/doubletten/vereinigen", headers=MARIA, json=auftrag).status_code == 403  # nur Fachadmin
    r = c.post(f"{b}/doubletten/vereinigen", headers=VOLKER, json=auftrag)
    assert r.status_code == 422 and r.json()["begruendung_noetig"], r.text
    r = c.post(f"{b}/doubletten/vereinigen", headers={**VOLKER, "X-Pacht-Begruendung": quote("doppelt erfasst")},
               json=auftrag)
    assert r.status_code == 200, r.text
    assert r.json()["vertraege"] == ["PV-2024-001"]
    assert c.get(f"{b}/paechter/{alt}", headers=MARIA).status_code == 404
    d = c.get(f"{b}/paechter/{neu}", headers=MARIA).json()
    assert d["iban"] == "DE89370400440532013000" and [v["vertragsnummer"] for v in d["vertraege"]] == ["PV-2024-001"]
    quelle, grund = abfrage(cfg, "SELECT quelle, grund FROM pacht.vorgang_aktion WHERE aktion = 'PAECHTER_VEREINIGT' "
                                 "ORDER BY id DESC LIMIT 1;")[0]
    assert quelle == "Web – Pächter vereinigen" and grund == "doppelt erfasst"
    # erledigt: das Paar ist aus der Arbeitsliste verschwunden
    assert not c.get(f"{b}/doubletten", headers=MARIA).json()["kandidaten"]
    assert abfrage(cfg, "SELECT count(*) FROM pacht.fn_vorgang_pruefen();")[0][0] == 0


def test_vereinigt_mit_deaktivieren_faellt_aus_der_liste(umgebung):
    c, b, kennung, _ = umgebung
    pid = c.post(f"{b}/paechter", headers=MARIA, json={"daten": {"partei_nr": "D-3", "nachname_oder_firma":
                                                                 "Westhoff Agrar KG", "vorname": "Markus"}}).json()["id"]
    suchlauf(c, b, kennung)
    paar = next(k for k in c.get(f"{b}/doubletten", headers=MARIA).json()["kandidaten"]
                if pid in (k["a"]["id"], k["b"]["id"]))
    ziel = paar["b"]["id"] if paar["a"]["id"] == pid else paar["a"]["id"]
    r = c.post(f"{b}/doubletten/vereinigen", headers={**MARIA, "X-Pacht-Begruendung": "doppelt"},
               json={"ziel": ziel, "quellen": [pid], "behandlung": "deaktivieren"})
    assert r.status_code == 200, r.text
    assert c.get(f"{b}/paechter/{pid}", headers=MARIA).json()["aktiv"] is False
    assert all(pid not in (k["a"]["id"], k["b"]["id"]) for k in c.get(f"{b}/doubletten", headers=MARIA).json()["kandidaten"])
