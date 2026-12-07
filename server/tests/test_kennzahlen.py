"""Kennzahlen für Prometheus (Sicherheit #46): /metrics, ohne personenbezogene Labels, über mehrere Prozesse."""
import dataclasses
import os
import re
import subprocess
import sys

import pytest
from fastapi.testclient import TestClient

from pachtserver import kennzahlen
from pachtserver.anmeldung import AnmeldeFehler
from pachtserver.config import Einstellungen
from pachtserver.main import create_app

import tokens
import wegwerf

OHNE_DB = Einstellungen(steuer_dsn="", app_db_user="", app_db_passwort="", umgebung="test")


def wert(text: str, name: str, **labels) -> float | None:
    """Wert einer Zeile der Ausgabe (Labels in beliebiger Reihenfolge, nur die angegebenen geprüft)."""
    for zeile in text.splitlines():
        treffer = re.fullmatch(re.escape(name) + r'(?:\{(.*)\})? (\S+)', zeile)
        if not treffer:
            continue
        teile = dict(re.findall(r'(\w+)="([^"]*)"', treffer.group(1) or ""))
        if all(teile.get(k) == v for k, v in labels.items()):
            return float(treffer.group(2))
    return None


def test_anfragen_mit_routen_vorlage(monkeypatch):
    monkeypatch.delenv("PACHT_KENNZAHLEN_TOKEN", raising=False)
    with TestClient(create_app(OHNE_DB, anmeldung=tokens.anmeldung())) as c:
        vorher = wert(c.get("/metrics").text, "pacht_http_anfragen_total", route="/api/gesundheit", status="200") or 0
        c.get("/api/gesundheit")
        c.get("/api/m/musterstadt/paechter/4711?suche=M%C3%BCller")  # ohne Steuerdatenbank: Fehler, egal welcher
        c.get("/gibt/es/nicht/12345")
        r = c.get("/metrics")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/plain")
    t = r.text
    assert wert(t, "pacht_http_anfragen_total", route="/api/gesundheit", status="200") == vorher + 1
    assert wert(t, "pacht_http_anfragen_total", route="/api/m/{mandant}/paechter/{partei_id}", methode="GET") >= 1
    assert wert(t, "pacht_http_anfragen_total", route="(unbekannt)", status="404") >= 1
    assert wert(t, "pacht_http_dauer_sekunden_count", route="/api/m/{mandant}/paechter/{partei_id}") >= 1
    # keine Werte aus Pfad oder Abfrage in den Labels; Prüfungen ohne Dauer-Histogramm
    label_werte = " ".join(re.findall(r'="([^"]*)"', t))
    for heikel in ("4711", "Müller", "M%C3%BCller", "12345"):
        assert heikel not in label_werte
    assert wert(t, "pacht_http_dauer_sekunden_count", route="/api/gesundheit") is None


def test_nur_mit_token(monkeypatch):
    monkeypatch.setenv("PACHT_KENNZAHLEN_TOKEN", "geheim-fuer-prometheus")
    with TestClient(create_app(OHNE_DB, anmeldung=tokens.anmeldung())) as c:
        assert c.get("/metrics").status_code == 401
        assert c.get("/metrics", headers={"Authorization": "Bearer falsch"}).status_code == 401
        assert c.get("/metrics", headers={"Authorization": "Bearer geheim-fuer-prometheus"}).status_code == 200
    assert "/metrics" not in create_app(OHNE_DB).openapi()["paths"]


@pytest.mark.parametrize("token, grund", [
    ("", "fehlt"),
    (tokens.token(gueltig=-120), "abgelaufen"),
    (tokens.token(bereich="anderswo"), "aussteller"),
    (tokens.token(schluessel=tokens.FREMD), "ungueltig"),
    (tokens.token(azp="fremde-app"), "client"),
    (tokens.token(typ="Refresh"), "kein_zugriffstoken"),
])
def test_gruende_der_anmeldefehler(token, grund):
    with pytest.raises(AnmeldeFehler) as fehler:
        tokens.anmeldung().pruefe(token, "musterstadt")
    assert fehler.value.grund == grund


def test_mehrere_prozesse(tmp_path):
    """Mit PROMETHEUS_MULTIPROC_DIR zählen die Prozesse von uvicorn zusammen."""
    umgebung = {**os.environ, "PROMETHEUS_MULTIPROC_DIR": str(tmp_path / "kennzahlen")}
    umgebung.pop("PACHT_KENNZAHLEN_TOKEN", None)
    zaehlen = ("from pachtserver import kennzahlen as k; k.anfrage('GET', '/api/m/{mandant}/vertraege', 200, 0.2); "
               "k.POOL_BELEGT.labels('musterstadt').inc(); k.POOL_GROESSE.labels('musterstadt').set(5)")
    for _ in range(2):
        subprocess.run([sys.executable, "-c", zaehlen], env=umgebung, check=True)
    lesen = "from pachtserver import kennzahlen as k; print(k.ausgabe(None)[0].decode())"
    t = subprocess.run([sys.executable, "-c", lesen], env=umgebung, check=True, capture_output=True, text=True).stdout
    assert wert(t, "pacht_http_anfragen_total", route="/api/m/{mandant}/vertraege", status="200") == 2
    # Belegung und Größe: nur lebende Prozesse zählen (livesum) – die beiden sind schon beendet
    assert wert(t, "pacht_db_pool_belegt", mandant="musterstadt") in (None, 0)


@pytest.mark.skipif(not wegwerf.VORHANDEN, reason="keine Eigentümer-Zugangsdaten (PACHT_ADMIN_*)")
def test_pool_auftraege_und_anmeldefehler(monkeypatch):
    monkeypatch.delenv("PACHT_KENNZAHLEN_TOKEN", raising=False)
    with wegwerf.wegwerf_mandant("kennz") as (kennung, cfg):
        e = dataclasses.replace(Einstellungen.aus_umgebung(), umgebung="test")
        b = f"/api/m/{kennung}"
        with TestClient(create_app(e, anmeldung=tokens.anmeldung())) as c:
            vorher = wert(c.get("/metrics").text, "pacht_anmeldung_fehler_total", grund="abgelaufen") or 0
            assert c.get(f"{b}/vertraege?groesse=1", headers=tokens.kopf()).status_code == 200
            abgelaufen = {"Authorization": f"Bearer {tokens.token(gueltig=-120)}"}
            assert c.get(f"{b}/vertraege", headers=abgelaufen).status_code == 401
            t = c.get("/metrics").text
        assert wert(t, "pacht_anmeldung_fehler_total", grund="abgelaufen") == vorher + 1
        assert wert(t, "pacht_db_pool_groesse", mandant=kennung) >= 1
        assert wert(t, "pacht_db_pool_belegt", mandant=kennung) == 0  # alle Verbindungen zurückgegeben
        assert wert(t, "pacht_mandant_erreichbar", mandant=kennung) == 1
        assert wert(t, "pacht_auftraege", mandant=kennung, status="wartend") is not None
        assert wert(t, "pacht_auftrag_wartezeit_max_sekunden", mandant=kennung) is not None
        # keine Personen in den Kennzahlen
        assert "m.muster" not in t and "Maria" not in t
