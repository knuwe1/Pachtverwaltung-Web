"""Bankverbindung in Vorgangsakte, Journal und Auszug nur mit Recht „bankverbindung_sehen“ (Web #8)."""
import dataclasses

import psycopg2
import pytest
from fastapi.testclient import TestClient

from pachtserver.bankdaten import AUSGEBLENDET, aktionen_schwaerzen, details_schwaerzen, text_schwaerzen
from pachtserver.config import Einstellungen
from pachtserver.main import create_app

import tokens
import wegwerf

IBAN_ALT, IBAN_NEU = "DE02120300000000202051", "DE89370400440532013000"
KZ, SEPA = "KZ-4711-0815", "MANDAT-0042"
GEHEIM = (IBAN_ALT, IBAN_NEU, KZ, SEPA)


def test_text():
    assert text_schwaerzen(f"IBAN: {IBAN_ALT} → {IBAN_NEU}; Kassenzeichen: – → {KZ}; Ort: A → B") == (
        f"IBAN: {AUSGEBLENDET}; Kassenzeichen: {AUSGEBLENDET}; Ort: A → B")
    assert text_schwaerzen(f"Name/Firma: X → Y; SEPA-Mandat: {SEPA} → –") == f"Name/Firma: X → Y; SEPA-Mandat: {AUSGEBLENDET}"
    assert text_schwaerzen("Ort: Biberach → Ulm") == "Ort: Biberach → Ulm"
    assert text_schwaerzen(None) is None


def test_details():
    d = {"tabelle": "partei", "aenderung": {"iban": [IBAN_ALT, IBAN_NEU], "ort": ["A", "B"], "sepa_mandat_ref": [None, SEPA]},
         "zeile": {"id": 7, "kassenzeichen_hkr": KZ, "iban": ""}}
    assert details_schwaerzen(d) == {
        "tabelle": "partei", "aenderung": {"iban": [AUSGEBLENDET, AUSGEBLENDET], "ort": ["A", "B"],
                                          "sepa_mandat_ref": [None, AUSGEBLENDET]},
        "zeile": {"id": 7, "kassenzeichen_hkr": AUSGEBLENDET, "iban": None}}
    a = [{"text": f"IBAN: – → {IBAN_NEU}", "grund": None, "details": {"iban": [None, IBAN_NEU]}}]
    assert aktionen_schwaerzen([dict(x) for x in a], bank=True) == a
    assert IBAN_NEU not in str(aktionen_schwaerzen(a, bank=False))


# --- über die API, auf einem Wegwerf-Mandanten --------------------------------------------------------------------
MARIA = tokens.kopf()  # Sachbearbeitung
AUSKUNFT = tokens.kopf(benutzer="a.auskunft", rollen=("auskunft",))
AUSSEN = tokens.kopf(benutzer="o.aussen", rollen=("aussendienst",))
RITA = tokens.kopf(benutzer="r.revision", name="Rita Revision", rollen=("pruefung",))
ohne_db = pytest.mark.skipif(not wegwerf.VORHANDEN, reason="keine Eigentümer-Zugangsdaten (PACHT_ADMIN_*)")


def abfrage(cfg, sql_text, *werte):
    conn = psycopg2.connect(host=cfg.host, port=cfg.port, dbname=cfg.database, user=cfg.user, password=cfg.password)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute(sql_text, werte)
        erg = cur.fetchall() if cur.description else None
    conn.close()
    return erg


@pytest.fixture(scope="module")
def umgebung():
    with wegwerf.wegwerf_mandant() as (kennung, cfg):
        (pid,) = abfrage(cfg, """INSERT INTO pacht.partei (partei_nr, rolle, nachname_oder_firma, ort, iban)
                                 VALUES ('P-BANK-1', 'PAECHTER', 'Bankprobe', 'Altdorf', %s) RETURNING id;""", IBAN_ALT)[0]
        abfrage(cfg, "UPDATE pacht.partei SET iban = %s, kassenzeichen_hkr = %s, sepa_mandat_ref = %s, ort = 'Neudorf' "
                     "WHERE id = %s;", IBAN_NEU, KZ, SEPA, pid)
        abfrage(cfg, "DELETE FROM pacht.partei WHERE id = %s;", pid)
        e = dataclasses.replace(Einstellungen.aus_umgebung(), umgebung="test")
        with TestClient(create_app(e, anmeldung=tokens.anmeldung())) as c:
            yield c, f"/api/m/{kennung}", pid


@ohne_db
@pytest.mark.parametrize("wer", [AUSKUNFT, AUSSEN])
def test_akte_ohne_recht(umgebung, wer):
    c, b, pid = umgebung
    for sicht in ("fachlich", "bearbeitung"):
        r = c.get(f"{b}/vorgaenge/PAECHTER/{pid}?sicht={sicht}", headers=wer)
        assert r.status_code == 200, r.text
        assert not [g for g in GEHEIM if g in r.text], sicht
    texte = [a["text"] for a in r.json()["aktionen"]]
    assert any("IBAN: (ausgeblendet)" in t and "Ort: Altdorf → Neudorf" in t for t in texte), texte
    geloescht = next(a for a in r.json()["aktionen"] if a["aktion"] == "PAECHTER_GELOESCHT")
    assert geloescht["details"]["zeile"]["iban"] == AUSGEBLENDET
    for sicht in ("komplett", "technisch"):
        assert c.get(f"{b}/vorgaenge/PAECHTER/{pid}?sicht={sicht}", headers=wer).status_code == 403


@ohne_db
def test_akte_mit_recht(umgebung):
    """Seit Core #11 hält das Protokoll Bankverbindungen auch mit Recht nur als „geändert“ fest."""
    c, b, pid = umgebung
    r = c.get(f"{b}/vorgaenge/PAECHTER/{pid}?sicht=bearbeitung", headers=MARIA)
    assert r.status_code == 200 and not [g for g in GEHEIM if g in r.text]
    texte = [a["text"] for a in r.json()["aktionen"]]
    assert any("IBAN: (alter Wert) → (neuer Wert)" in t and "Kassenzeichen: – → (neuer Wert)" in t
               and "Ort: Altdorf → Neudorf" in t for t in texte), texte
    geloescht = next(a for a in r.json()["aktionen"] if a["aktion"] == "PAECHTER_GELOESCHT")
    assert geloescht["details"]["zeile"]["iban"] == "(erfasst)"
    assert c.get(f"{b}/vorgaenge/PAECHTER/{pid}?sicht=komplett", headers=MARIA).status_code == 403
    r = c.get(f"{b}/vorgaenge/PAECHTER/{pid}?sicht=technisch", headers=RITA)
    assert r.status_code == 200 and not [g for g in GEHEIM if g in r.text] and "(neuer Wert)" in r.text
    r = c.get(f"{b}/journal?sicht=bearbeitung&objekt_art=PAECHTER&groesse=50", headers=RITA)
    assert r.status_code == 200 and IBAN_NEU not in r.text
