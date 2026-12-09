"""
Serien-Lagepläne (#342) auf einem Wegwerf-Mandanten: Auswahl (Verträge, Vertragsliste, Grenze), Hintergrundaufgabe
mit ZIP (ein PDF je Vertrag) und Ablage am Vertrag, Verträge ohne Pachtflächen im Ergebnis, Rechte, Abbrechen.
Der Worker wird im Test direkt aufgerufen.
"""
import dataclasses
import io
import os
import zipfile

import psycopg2
import pytest
from fastapi.testclient import TestClient

from pachtserver import serien_lageplaene as sl
from pachtserver.config import Einstellungen
from pachtserver.main import create_app
from pachtserver.mandanten import Mandantenverzeichnis
from pachtserver.worker import Worker

import tokens
import wegwerf

pytestmark = pytest.mark.skipif(not wegwerf.VORHANDEN, reason="keine Eigentümer-Zugangsdaten (PACHT_ADMIN_*)")
MARIA = tokens.kopf()
ANTON = tokens.kopf(benutzer="a.auskunft", name="Anton Auskunft", rollen=("auskunft",))
REVISION = tokens.kopf(benutzer="r.revision", name="Rita Revision", rollen=("revision",))


@pytest.fixture(scope="module")
def umgebung():
    with wegwerf.wegwerf_mandant() as (kennung, cfg):
        e = dataclasses.replace(Einstellungen.aus_umgebung(), umgebung="test")
        with TestClient(create_app(e, anmeldung=tokens.anmeldung())) as c:
            yield c, f"/api/m/{kennung}", cfg, kennung


def sql(cfg, text, *werte):
    conn = psycopg2.connect(host=cfg.host, port=cfg.port, dbname=cfg.database, user=cfg.user, password=cfg.password)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute("SELECT set_config('pacht.quelle', 'QGIS (Test)', false), "
                    "set_config('pacht.aenderungsgrund', 'Test', false);")
        cur.execute(text, werte)
        erg = cur.fetchall() if cur.description else None
    conn.close()
    return erg


def ausfuehren(c, b, kennung, auftrag, kopf=MARIA):
    v = Mandantenverzeichnis(os.environ["PACHT_STEUER_DSN"], os.environ["PACHT_APP_DB_USER"],
                             os.environ["PACHT_APP_DB_PASSWORT"])
    try:
        w, m = Worker(v, name="test-worker", frist_s=60), v.mandant(kennung)
        w.ausfuehren(m, w._naechster(m))
    finally:
        v.schliessen()
    return c.get(f"{b}/auftraege/{auftrag['id']}", headers=kopf).json()


def lageplaene(cfg):
    return sql(cfg, """SELECT v.vertragsnummer, count(*) FROM pacht.dokument d JOIN pacht.vertrag v ON v.id = d.vertrag_id
                       WHERE d.dokument_art_code = 'LAGEPLAN' AND d.ist_aktiv GROUP BY 1 ORDER BY 1;""")


def test_pruefen_und_rechte(umgebung, monkeypatch):
    c, b, _, _ = umgebung
    assert c.post(f"{b}/serien-lageplaene/pruefen", headers=ANTON, json={"daten": {}}).status_code == 403
    alle = c.post(f"{b}/serien-lageplaene/pruefen", headers=MARIA, json={"daten": {}}).json()
    assert alle["anzahl"] >= 3 and alle["beschreibung"] == "alle" and alle["vertraege"] == sorted(alle["vertraege"])
    p = c.post(f"{b}/serien-lageplaene/pruefen", headers=MARIA,
               json={"daten": {"vertraege": ["PV-2024-001", "PV-0000-000"]}}).json()
    assert p["vertraege"] == ["PV-2024-001"] and p["ohne_pachtflaechen"] == ["PV-0000-000"]
    p = c.post(f"{b}/serien-lageplaene/pruefen", headers=MARIA, json={"daten": {"liste": {"suche": "PV-2025"}}}).json()
    assert p["vertraege"] == ["PV-2025-002"] and p["beschreibung"] == "Vertragsliste (Suche „PV-2025“)"
    monkeypatch.setattr(sl, "MAX_VERTRAEGE", 1)
    r = c.post(f"{b}/serien-lageplaene/pruefen", headers=MARIA, json={"daten": {}})
    assert r.status_code == 422 and "höchstens 1 gehen" in r.json()["detail"]
    monkeypatch.undo()
    # Ablage nur mit „bearbeiten“; ohne Ziel geht es nicht
    r = c.post(f"{b}/serien-lageplaene", headers=MARIA, json={"daten": {"zip": False, "ablegen": False}})
    assert r.status_code == 422
    r = c.post(f"{b}/serien-lageplaene", headers=MARIA,
               json={"daten": {"vertraege": ["PV-0000-000"]}})
    assert r.status_code == 422 and "keine Verträge" in r.json()["detail"]


def test_zip_und_ablage(umgebung):
    c, b, cfg, kennung = umgebung
    vorher = lageplaene(cfg)
    try:
        a = c.post(f"{b}/serien-lageplaene", headers=MARIA, json={"daten": {
            "vertraege": ["PV-2024-001", "PV-2025-002"], "zip": True, "ablegen": True}}).json()
        assert a["status"] == "wartend"
        e = ausfuehren(c, b, kennung, a)
        assert e["status"] == "fertig", e
        erg = e["ergebnis"]
        assert (erg["anzahl"], erg["erstellt"], erg["blaetter"], erg["fehler"], erg["abgelegt"]) == (2, 2, 2, [], True)
        # ZIP: ein PDF je Vertrag
        r = c.get(f"{b}/serien-lageplaene/{a['id']}.zip", headers=MARIA)
        assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
        z = zipfile.ZipFile(io.BytesIO(r.content))
        assert sorted(z.namelist()) == ["Lageplan_PV-2024-001.pdf", "Lageplan_PV-2025-002.pdf"]
        assert all(z.read(n)[:5] == b"%PDF-" for n in z.namelist())
        assert c.get(f"{b}/serien-lageplaene/{a['id']}.zip", headers=REVISION).status_code in (403, 404)
        # am Vertrag abgelegt, als Web-Lageplan
        assert dict(lageplaene(cfg))["PV-2024-001"] == 1 and dict(lageplaene(cfg))["PV-2025-002"] == 1
        assert sql(cfg, """SELECT d.metadaten->>'renderer' FROM pacht.dokument d JOIN pacht.vertrag v
                           ON v.id = d.vertrag_id WHERE v.vertragsnummer = 'PV-2025-002'
                           AND d.dokument_art_code = 'LAGEPLAN';""") == [("web",)]
    finally:
        sql(cfg, "DELETE FROM pacht.dokument WHERE dokument_art_code = 'LAGEPLAN';")
    assert lageplaene(cfg) == vorher == []


def test_vertrag_ohne_pachtflaechen_und_nur_zip(umgebung):
    c, b, cfg, kennung = umgebung
    # ein Vertrag verliert seine Pachtflächen erst nach dem Start: steht mit Grund im Ergebnis, der Rest läuft
    a = c.post(f"{b}/serien-lageplaene", headers=MARIA, json={"daten": {
        "vertraege": ["PV-2024-001", "PV-2025-002"]}}).json()
    [(vid,)] = sql(cfg, "SELECT id FROM pacht.vertrag WHERE vertragsnummer = 'PV-2025-002';")
    ids = [r[0] for r in sql(cfg, "SELECT id FROM pacht.pacht_flaeche WHERE vertrag_id = %s AND aktiv;", vid)]
    try:
        # die Auswahl wird beim Ausführen neu bestimmt: ohne aktive Pachtflächen fällt der Vertrag heraus
        sql(cfg, "UPDATE pacht.pacht_flaeche SET aktiv = FALSE WHERE id = ANY(%s);", ids)
        e = ausfuehren(c, b, kennung, a)
        assert e["status"] == "fertig" and (e["ergebnis"]["anzahl"], e["ergebnis"]["erstellt"]) == (1, 1)
        assert not e["ergebnis"]["abgelegt"] and lageplaene(cfg) == []
    finally:
        sql(cfg, "UPDATE pacht.pacht_flaeche SET aktiv = TRUE WHERE id = ANY(%s);", ids)


def test_technischer_fehler_haelt_die_uebrigen_nicht_auf(umgebung, monkeypatch):
    """Scheitert die Ablage eines Vertrags technisch – hier nach dem Speichern seiner Dokumente –, nimmt der
    Sicherungspunkt nur diesen Vertrag zurück; er steht mit Grund im Ergebnis, die übrigen werden abgelegt."""
    from pachtserver import dokumente
    c, b, cfg, kennung = umgebung
    echt, aufrufe = dokumente._arbeitsplatzpfad, []

    def zweiter_scheitert(*args, **kwargs):
        aufrufe.append(1)
        if len(aufrufe) == 2:  # PV-2025-002 (sortiert der zweite, je ein Blatt)
            raise RuntimeError("Ablage nicht erreichbar")
        return echt(*args, **kwargs)
    monkeypatch.setattr(dokumente, "_arbeitsplatzpfad", zweiter_scheitert)
    try:
        a = c.post(f"{b}/serien-lageplaene", headers=MARIA, json={"daten": {
            "vertraege": ["PV-2024-001", "PV-2025-002"], "zip": True, "ablegen": True}}).json()
        e = ausfuehren(c, b, kennung, a)
        assert e["status"] == "fertig", e
        erg = e["ergebnis"]
        assert (erg["anzahl"], erg["erstellt"], erg["blaetter"], erg["abgelegt"]) == (2, 1, 1, True)
        assert erg["fehler"] == [{"vertrag": "PV-2025-002", "text": "Technischer Fehler: Ablage nicht erreichbar"}]
        assert lageplaene(cfg) == [("PV-2024-001", 1)]  # die halbe Ablage von PV-2025-002 ist zurückgenommen
        z = zipfile.ZipFile(io.BytesIO(c.get(f"{b}/serien-lageplaene/{a['id']}.zip", headers=MARIA).content))
        assert z.namelist() == ["Lageplan_PV-2024-001.pdf"]
    finally:
        sql(cfg, "DELETE FROM pacht.dokument WHERE dokument_art_code = 'LAGEPLAN';")


def test_prueflauf(umgebung):
    """Prüflauf: nichts abgelegt, kein ZIP; nennt die Verträge, die gelingen würden, und die übrigen mit Grund –
    hier ein Vertrag, dessen aktives Los eine leere Geometrie hat (bleibt in der Auswahl, ergibt keinen Lageplan)."""
    c, b, cfg, kennung = umgebung
    [(vid,)] = sql(cfg, "SELECT id FROM pacht.vertrag WHERE vertragsnummer = 'PV-2025-002';")
    alt = sql(cfg, "SELECT id, ST_AsText(geom) FROM pacht.pacht_flaeche WHERE vertrag_id = %s AND aktiv;", vid)
    try:
        sql(cfg, "UPDATE pacht.pacht_flaeche SET geom = 'SRID=25832;MULTIPOLYGON EMPTY'::geometry "
                 "WHERE id = ANY(%s);", [r[0] for r in alt])
        a = c.post(f"{b}/serien-lageplaene", headers=MARIA, json={"daten": {
            "vertraege": ["PV-2024-001", "PV-2025-002"], "pruefen": True, "zip": True, "ablegen": True}}).json()
        e = ausfuehren(c, b, kennung, a)
        assert e["status"] == "fertig", e
        erg = e["ergebnis"]
        assert (erg["pruefung"], erg["anzahl"], erg["erstellt"], erg["vertraege_ok"]) == (True, 2, 1, ["PV-2024-001"])
        assert [f["vertrag"] for f in erg["fehler"]] == ["PV-2025-002"]
        assert "keine aktiven Pachtflächen" in erg["fehler"][0]["text"]
        assert not erg["abgelegt"] and "datei_id" not in erg and lageplaene(cfg) == []
        assert c.get(f"{b}/serien-lageplaene/{a['id']}.zip", headers=MARIA).status_code == 404
    finally:
        for fid, w in alt:
            sql(cfg, "UPDATE pacht.pacht_flaeche SET geom = ST_GeomFromText(%s, 25832) WHERE id = %s;", w, fid)


def test_abbrechen(umgebung):
    """Vor dem Start abgebrochen: läuft nicht an, nichts abgelegt, kein ZIP."""
    c, b, cfg, kennung = umgebung
    a = c.post(f"{b}/serien-lageplaene", headers=MARIA, json={"daten": {"ablegen": True}}).json()
    e = c.post(f"{b}/auftraege/{a['id']}/abbrechen", headers=MARIA).json()
    assert e["status"] == "abgebrochen" and lageplaene(cfg) == []
    assert c.get(f"{b}/serien-lageplaene/{a['id']}.zip", headers=MARIA).status_code == 404
