"""Hochgeladene Dateien prüfen (Sicherheit #45): Art aus dem Inhalt, aktive PDF-Inhalte, Virenscanner (ClamAV)."""
import dataclasses
import socket
import struct
import threading
from urllib.parse import urlencode

import psycopg2
import pytest
from fastapi.testclient import TestClient

from pachtserver import dateipruefung as dp
from pachtserver import schreiben
from pachtserver.config import Einstellungen
from pachtserver.main import create_app

import tokens
import wegwerf
from pdf_beispiel import pdf_mit_text

PDF = pdf_mit_text(["Bescheid"])
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
PE = b"MZ" + b"\x00" * 58 + struct.pack("<I", 64) + b"PE\x00\x00" + b"\x00" * 64
ELF = b"\x7fELF\x02\x01\x01" + b"\x00" * 32
EICAR = b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"


@pytest.mark.parametrize("inhalt, art", [
    (PDF, "pdf"), (PNG, "png"), (b"\xff\xd8\xff\xe0", "jpeg"), (b"II*\x00", "tiff"), (b"PK\x03\x04", "zip"),
    (b"SQLite format 3\x00", "sqlite"), (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", "ole"), (PE, "programm"),
    (ELF, "programm"), (b"#!/bin/sh\nrm -rf /", "programm"), (b"<!DOCTYPE html><p>x", "html"),
    (b"<?xml version='1.0'?><AX_Bestandsdatenauszug/>", "xml"), (b"<svg xmlns='http://www.w3.org/2000/svg'/>", "svg"),
    (b'{"type": "FeatureCollection"}', "json"), ("Name;Ort\nMüller;Süd\n".encode("cp1252"), "text"),
    # Text, der zufällig wie eine Signatur beginnt, bleibt Text
    (b"BMW;Hof;1\n", "text"), (b"MZ-Nummer;Flur\n4711;3\n", "text"), (b"\x00\x01\x02\x03", "unbekannt"),
])
def test_erkennen(inhalt, art):
    assert dp.erkennen(inhalt) == art


def test_art_endung_und_zweck():
    assert dp.pruefen(PDF, "Bescheid.pdf", "dokument") == []
    assert dp.pruefen(b"Name;Ort\n", "liste.csv", "tabelle") == []
    for inhalt, name, zweck, text in [
        (PE, "Rechnung.pdf", "dokument", "Programm"),
        (PE, "plan.dwg", "dokument", "Programm"),  # unbekannte Endung: trotzdem kein Programm
        (b"<html><script>alert(1)</script>", "notiz.txt", "dokument", "HTML"),
        (PNG, "Bescheid.pdf", "dokument", "passt nicht zur Endung"),
        (PDF, "foto.foto", "foto", "hier gehen nur"),
        (PNG, "scan.png", "pdf", "hier gehen nur"),
        (b"Name;Ort\n", "sicherung.gpkg", "sicherung", "passt nicht zur Endung"),
    ]:
        with pytest.raises(schreiben.Unzulaessig, match=text):
            dp.pruefen(inhalt, name, zweck)


def test_svg_logo():
    illustrator = (b'<?xml version="1.0"?><!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" '
                   b'"http://www.w3.org/Graphics/SVG/1.1/DTD/svg11.dtd"><svg xmlns="http://www.w3.org/2000/svg" '
                   b'xmlns:xlink="http://www.w3.org/1999/xlink"><use xlink:href="#a"/></svg>')
    assert dp.pruefen(illustrator, "logo.svg", "logo") == []
    for boese in (b'<svg><script>alert(1)</script></svg>', b'<svg onload="alert(1)"/>',
                  b'<!DOCTYPE svg [<!ENTITY x SYSTEM "file:///etc/passwd">]><svg>&x;</svg>',
                  b'<svg><image href="http://intern.example/x.png"/></svg>',
                  b'<svg><a xlink:href="javascript:alert(1)"/></svg>'):
        with pytest.raises(schreiben.Unzulaessig, match="SVG"):
            dp.pruefen(boese, "logo.svg", "logo")


def test_aktive_pdf_inhalte_werden_gemeldet():
    aktiv = PDF.replace(b"%%EOF", b"1 0 obj << /OpenAction << /S /JavaScript /JS (app.alert(1)) >> >> endobj\n%%EOF")
    hinweise = dp.pruefen(aktiv, "Formular.pdf", "dokument")
    assert len(hinweise) == 1 and "JavaScript" in hinweise[0]
    assert dp.pdf_aktive_inhalte(PDF) == []


class Clamd:
    """Kleiner clamd für Tests: INSTREAM, meldet EICAR als Fund; `antwort` erzwingt eine Antwort."""

    def __init__(self, antwort: bytes | None = None):
        self.antwort = antwort
        self.server = socket.create_server(("127.0.0.1", 0))
        self.adresse = self.server.getsockname()
        self.empfangen = b""
        threading.Thread(target=self._laufen, daemon=True).start()

    def _laufen(self):
        while True:
            try:
                conn, _ = self.server.accept()
            except OSError:
                return
            with conn:
                datei = conn.makefile("rb")
                assert datei.read(10) == b"zINSTREAM\x00"
                daten = b""
                while (laenge := struct.unpack("!I", datei.read(4))[0]) > 0:
                    daten += datei.read(laenge)
                self.empfangen = daten
                antwort = self.antwort or (b"stream: Eicar-Test-Signature FOUND\x00" if b"EICAR" in daten
                                           else b"stream: OK\x00")
                conn.sendall(antwort)

    def schliessen(self):
        self.server.close()


def test_virenscanner(monkeypatch):
    clamd = Clamd()
    try:
        monkeypatch.setenv("PACHT_VIRENSCANNER", f"{clamd.adresse[0]}:{clamd.adresse[1]}")
        assert dp.pruefen(b"Name;Ort\n" * 20000, "liste.csv", "tabelle") == []
        assert len(clamd.empfangen) == 9 * 20000  # in Teilen übertragen, vollständig angekommen
        with pytest.raises(dp.Virenfund, match="Eicar-Test-Signature"):
            dp.pruefen(EICAR, "test.txt", "dokument")
    finally:
        clamd.schliessen()


def test_scanner_nicht_erreichbar(monkeypatch):
    frei = socket.create_server(("127.0.0.1", 0))
    port = frei.getsockname()[1]
    frei.close()  # nichts lauscht mehr dort
    monkeypatch.setenv("PACHT_VIRENSCANNER", f"tcp://127.0.0.1:{port}")
    monkeypatch.delenv("PACHT_VIRENSCANNER_NICHT_ERREICHBAR", raising=False)
    with pytest.raises(schreiben.Unzulaessig, match="nicht auf Viren prüfen"):
        dp.pruefen(PDF, "a.pdf", "pdf")
    monkeypatch.setenv("PACHT_VIRENSCANNER_NICHT_ERREICHBAR", "annehmen")
    assert "ohne Virenprüfung" in dp.pruefen(PDF, "a.pdf", "pdf")[0]
    # Fehlerantwort des Scanners (z. B. Größengrenze) zählt wie „nicht erreichbar“
    clamd = Clamd(b"INSTREAM size limit exceeded. ERROR\x00")
    try:
        monkeypatch.setenv("PACHT_VIRENSCANNER", f"{clamd.adresse[0]}:{clamd.adresse[1]}")
        monkeypatch.delenv("PACHT_VIRENSCANNER_NICHT_ERREICHBAR")
        with pytest.raises(schreiben.Unzulaessig, match="nicht auf Viren prüfen"):
            dp.pruefen(PDF, "a.pdf", "pdf")
    finally:
        clamd.schliessen()


@pytest.mark.skipif(not wegwerf.VORHANDEN, reason="keine Eigentümer-Zugangsdaten (PACHT_ADMIN_*)")
def test_hochladen_ueber_die_api(monkeypatch, tmp_path):
    """Dokument-Upload: Programm abgelehnt, aktives PDF mit Hinweis angenommen, Virenfund abgelehnt und im
    Zugriffsprotokoll."""
    maria = tokens.kopf()
    clamd = Clamd()
    with wegwerf.wegwerf_mandant("datei") as (kennung, cfg):
        e = dataclasses.replace(Einstellungen.aus_umgebung(), umgebung="test", ablage_zuordnung=f"Z:\\Pacht={tmp_path}")
        b = f"/api/m/{kennung}"

        def hochladen(c, inhalt, name):
            p = {"art": "SONSTIGES", "dateiname": name, "bezeichnung": "Test", "datum": "2026-12-04"}
            return c.post(f"{b}/vertraege/PV-2024-001/dokumente?{urlencode(p)}",
                          headers={**maria, "Content-Type": "application/octet-stream"}, content=inhalt)

        try:
            with TestClient(create_app(e, anmeldung=tokens.anmeldung())) as c:
                r = hochladen(c, PE, "Rechnung.pdf")
                assert r.status_code == 422 and "Programm" in r.json()["detail"]
                aktiv = PDF.replace(b"%%EOF", b"1 0 obj << /JS (app.alert(1)) >> endobj\n%%EOF")
                r = hochladen(c, aktiv, "Formular.pdf")
                assert r.status_code == 201 and "JavaScript" in r.json()["pruefhinweise"][0]
                monkeypatch.setenv("PACHT_VIRENSCANNER", f"{clamd.adresse[0]}:{clamd.adresse[1]}")
                r = hochladen(c, EICAR, "harmlos.txt")
                assert r.status_code == 422 and "Virenscanner" in r.json()["detail"]
            conn = psycopg2.connect(host=cfg.host, port=cfg.port, dbname=cfg.database, user=cfg.user,
                                    password=cfg.password)
            with conn, conn.cursor() as cur:
                cur.execute("SELECT kennung, beschreibung FROM pacht_protokoll.zugriff WHERE aktion = 'virenfund';")
                assert cur.fetchall() == [("m.muster", "dokument: harmlos.txt – Eicar-Test-Signature")]
                cur.execute("SELECT count(*) FROM pacht.dokument WHERE dateiname = 'harmlos.txt';")
                assert cur.fetchone() == (0,)
            conn.close()
        finally:
            clamd.schliessen()
