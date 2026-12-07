"""Dokumentenordner (#309) auf einem Wegwerf-Mandanten: hochgeladener Ordner (Einzeldateien und ZIP) und
Eingangsordner am Server – prüfen (Simulation), ausführen, liegengebliebene einzeln im Vertragsscan."""
import dataclasses
import io
import os
import zipfile

import psycopg2
import pytest
from fastapi.testclient import TestClient

from pachtserver.config import Einstellungen
from pachtserver.main import create_app
from pachtserver.mandanten import Mandantenverzeichnis
from pachtserver.worker import Worker

import tokens
import wegwerf
from pdf_beispiel import VERTRAG_MUSTERSTADT, pdf_mit_text

pytestmark = pytest.mark.skipif(not wegwerf.VORHANDEN, reason="keine Eigentümer-Zugangsdaten (PACHT_ADMIN_*)")
# Dokumentenordner verarbeiten: Recht „importieren“ (Fachadministration)
MARIA = tokens.kopf(benutzer="v.verwaltung", name="Vera Verwaltung", rollen=("fachadministration",))
FELIX = tokens.kopf(benutzer="f.fach", name="Fiona Fach", rollen=("fachadministration",))
SACHBEARBEITUNG = tokens.kopf()
AUSKUNFT = tokens.kopf(benutzer="a.auskunft", rollen=("auskunft",))
VERTRAG = pdf_mit_text(VERTRAG_MUSTERSTADT)
SCHREIBEN = pdf_mit_text([
    "Stadt Musterstadt - Liegenschaften", "", "Hof Schulze-Berge GbR", "Heinrich Schulze-Berge", "Am Hof 1",
    "48143 Musterstadt", "", "Knickpflege am Pachtgrundstueck", "Gemarkung Musterstadt-Nord, Flur 3, Flurstueck 101",
    "", "Sehr geehrter Herr Schulze-Berge,", "bitte schneiden Sie den Knick am Feldrand bis zum 28.02. zurueck.",
    "Mit freundlichen Gruessen"])
RUNDSCHREIBEN = pdf_mit_text(["Einladung zur Versammlung der Paechter", "am 12.03.2027 im Rathaus Musterstadt."])


@pytest.fixture(scope="module")
def umgebung():
    with wegwerf.wegwerf_mandant() as (kennung, cfg):
        e = dataclasses.replace(Einstellungen.aus_umgebung(), umgebung="test")
        with TestClient(create_app(e, anmeldung=tokens.anmeldung())) as c:
            yield c, f"/api/m/{kennung}", cfg, kennung


def abfrage(cfg, sql_text, *werte):
    conn = psycopg2.connect(host=cfg.host, port=cfg.port, dbname=cfg.database, user=cfg.user, password=cfg.password)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute(sql_text, werte)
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


def hochladen(c, b, stapel, relativ, inhalt, kopf=MARIA):
    return c.post(f"{b}/dokumentenordner/stapel/{stapel}/datei?relativ={relativ}&geaendert=1767225600000",
                  headers={**kopf, "Content-Type": "application/pdf"}, content=inhalt)


def test_rechte_und_vorgaben(umgebung):
    c, b, *_ = umgebung
    v = c.get(f"{b}/dokumentenordner", headers=MARIA).json()
    assert v["eingangsordner"] is False and v["max_mb"] > 0
    assert c.get(f"{b}/dokumentenordner", headers=AUSKUNFT).status_code == 403
    assert c.get(f"{b}/dokumentenordner", headers=SACHBEARBEITUNG).status_code == 403
    assert c.post(f"{b}/auftraege", headers=SACHBEARBEITUNG,
                  json={"art": "dokumentenordner_pruefen", "parameter": {"eingang": True}}).status_code == 403
    arten = {a["art"] for a in c.get(f"{b}/aufgaben-arten", headers=MARIA).json()}
    assert not arten & {"dokumentenordner_pruefen", "dokumentenordner_ausfuehren", "vertragsscan_analysieren"}
    stapel = c.post(f"{b}/dokumentenordner/stapel", headers=MARIA).json()["stapel"]
    assert hochladen(c, b, stapel, "notiz.txt", b"hallo").status_code == 422
    assert hochladen(c, b, stapel, "../../etc/x.pdf", VERTRAG).status_code == 200
    assert abfrage(umgebung[2], "SELECT relativ FROM pacht_job.datei WHERE stapel = %s;", stapel) == [("etc/x.pdf",)]
    assert hochladen(c, b, stapel, "y.pdf", VERTRAG, FELIX).status_code == 404, "fremder Stapel"
    assert c.delete(f"{b}/dokumentenordner/stapel/{stapel}", headers=MARIA).json() == {"geloescht": 1}


def test_hochgeladener_ordner(umgebung):
    c, b, cfg, kennung = umgebung
    stapel = c.post(f"{b}/dokumentenordner/stapel", headers=MARIA).json()["stapel"]
    assert hochladen(c, b, stapel, "Neu/Vertrag Probe.pdf", VERTRAG).status_code == 200
    puffer = io.BytesIO()
    with zipfile.ZipFile(puffer, "w") as z:
        z.writestr("Post/Knickpflege.pdf", SCHREIBEN)
        z.writestr("Post/Rundschreiben.pdf", RUNDSCHREIBEN)
        z.writestr("Post/Notiz.docx", b"PK")
    r = c.post(f"{b}/dokumentenordner/stapel/{stapel}/zip", headers={**MARIA, "Content-Type": "application/zip"},
               content=puffer.getvalue()).json()
    assert r == {"pdf": 2, "uebersprungen": ["Post/Notiz.docx"], "hinweise": []}

    a = c.post(f"{b}/dokumentenordner/pruefen", headers=MARIA,
               json={"stapel": stapel, "uebersprungen": r["uebersprungen"]}).json()
    p = ausfuehren(c, b, kennung, a)
    assert p["status"] == "fertig", p
    e = p["ergebnis"]
    doks = {d["relativ"]: d for d in e["dokumente"]}
    assert doks["Neu/Vertrag Probe.pdf"]["aktion"] == "NEUER_VERTRAG", doks
    assert doks["Neu/Vertrag Probe.pdf"]["vertragsnummer"] == "LP-2026-777"
    assert doks["Post/Knickpflege.pdf"]["aktion"] == "ZUORDNEN" and doks["Post/Knickpflege.pdf"]["vertragsnummer"] == "PV-2024-001"
    assert doks["Post/Rundschreiben.pdf"]["aktion"] == "BLEIBT" and doks["Post/Rundschreiben.pdf"]["gruende"]
    assert e["uebersprungen"] == ["Post/Notiz.docx"] and e["zahlen"]["klassifiziert"] == 2
    assert "text" not in doks["Neu/Vertrag Probe.pdf"], "Text bleibt im Plan, nicht im Auftrag"
    assert abfrage(cfg, "SELECT count(*) FROM pacht.vertrag WHERE vertragsnummer = 'LP-2026-777';")[0][0] == 0, \
        "Prüfen ändert nichts"

    # nur die Person, die geprüft hat, kann ausführen
    fremd = c.post(f"{b}/dokumentenordner/ausfuehren", headers=FELIX, json={"plan_id": e["plan_id"]}).json()
    assert ausfuehren(c, b, kennung, fremd, FELIX)["status"] == "fehler"

    x = c.post(f"{b}/dokumentenordner/ausfuehren", headers=MARIA, json={"plan_id": e["plan_id"]}).json()
    f = ausfuehren(c, b, kennung, x)
    assert f["status"] == "fertig", f
    assert f["ergebnis"]["zahlen"]["erledigt"] == 2 and f["ergebnis"]["zahlen"]["fehler"] == 0
    assert "Vertrag LP-2026-777 angelegt" in f["ergebnis"]["protokoll"]
    assert abfrage(cfg, "SELECT v.status, p.nachname_oder_firma FROM pacht.vertrag v JOIN pacht.partei p "
                        "ON p.id = v.paechter_id WHERE v.vertragsnummer = 'LP-2026-777';") == [("ENTWURF", "Probe")]
    assert abfrage(cfg, """SELECT d.dokument_art_code, t.quelle FROM pacht.dokument d JOIN pacht.vertrag v
                           ON v.id = d.vertrag_id LEFT JOIN pacht.dokument_text t ON t.dokument_id = d.id
                           WHERE v.vertragsnummer = 'PV-2024-001' AND d.titel = 'Knickpflege';""") == \
        [("SONSTIGES", "TEXTEBENE")]
    assert c.get(f"{b}/dokumente-suche?text=Knick", headers=MARIA).json()["gesamt"] == 1
    # im Stapel bleibt nur das Rundschreiben; der Plan ist verbraucht
    rest = abfrage(cfg, "SELECT id, relativ FROM pacht_job.datei WHERE stapel = %s;", stapel)
    assert [r[1] for r in rest] == ["Post/Rundschreiben.pdf"]
    bleibt = next(d for d in f["ergebnis"]["dokumente"] if d["relativ"] == "Post/Rundschreiben.pdf")
    assert bleibt["datei_id"] == rest[0][0]
    nochmal = c.post(f"{b}/dokumentenordner/ausfuehren", headers=MARIA, json={"plan_id": e["plan_id"]}).json()
    assert ausfuehren(c, b, kennung, nochmal)["status"] == "fehler"

    # liegengebliebene Datei einzeln im Vertragsscan
    r = c.post(f"{b}/dokumentenordner/datei/{bleibt['datei_id']}/vertragsscan", headers=MARIA).json()
    assert ausfuehren(c, b, kennung, r["auftrag"])["status"] == "fertig"
    assert c.get(f"{b}/vertragsscan/{bleibt['datei_id']}", headers=MARIA).json()["dateiname"] == "Rundschreiben.pdf"
    assert abfrage(cfg, "SELECT count(*) FROM pacht.fn_vorgang_pruefen();")[0][0] == 0
    assert abfrage(cfg, "SELECT DISTINCT quelle FROM pacht.vorgang_aktion WHERE aktion = 'VERTRAG_ANGELEGT' "
                        "AND akteur LIKE 'Vera%%';") == [("Web-Hintergrund – Vertragsscan",)]


def test_eingangsordner(umgebung, tmp_path):
    c, b, cfg, kennung = umgebung
    (tmp_path / "2026").mkdir()
    (tmp_path / "2026" / "Knickpflege.pdf").write_bytes(SCHREIBEN.replace(b"28.02.", b"15.03."))
    (tmp_path / "Rundschreiben.pdf").write_bytes(RUNDSCHREIBEN)
    (tmp_path / "doppelt.pdf").write_bytes(SCHREIBEN)  # schon im vorigen Test abgelegt
    (tmp_path / "liesmich.txt").write_text("x")
    wegwerf.einstellungen_setzen(kennung, {"eingangsordner": str(tmp_path)})
    c.app.state.verzeichnis.verwerfen(kennung)  # Zwischenspeicher (30 s) der API leeren
    try:
        assert c.get(f"{b}/dokumentenordner", headers=MARIA).json()["eingangsordner"] is True
        a = c.post(f"{b}/dokumentenordner/pruefen", headers=MARIA, json={"eingang": True}).json()
        p = ausfuehren(c, b, kennung, a)
        assert p["status"] == "fertig", p
        assert p["ergebnis"]["uebersprungen"] == ["liesmich.txt"]
        doppelt = next(d for d in p["ergebnis"]["dokumente"] if d["relativ"] == "doppelt.pdf")
        assert doppelt["aktion"] == "BLEIBT" and "bereits am Vertrag PV-2024-001" in doppelt["gruende"][0]
        assert (tmp_path / "2026" / "Knickpflege.pdf").exists(), "Prüfen verschiebt nichts"
        x = c.post(f"{b}/dokumentenordner/ausfuehren", headers=MARIA, json={"plan_id": p["ergebnis"]["plan_id"]}).json()
        f = ausfuehren(c, b, kennung, x)
        assert f["status"] == "fertig" and f["ergebnis"]["zahlen"]["erledigt"] == 1, f
        ziel = tmp_path / "Pachtverwaltung - bearbeitete Dokumente"
        assert (ziel / "PV-2024-001" / "Knickpflege.pdf").exists()
        assert not (tmp_path / "2026" / "Knickpflege.pdf").exists() and (tmp_path / "Rundschreiben.pdf").exists()
        assert len(list(ziel.glob("Protokoll_*.txt"))) == 1
    finally:
        wegwerf.einstellungen_setzen(kennung, {})


def test_dateipruefung_zip_und_eingang(umgebung, tmp_path, monkeypatch):
    """Jedes PDF aus einem ZIP und aus dem Eingangsordner läuft durch die Dateiprüfung (#89)."""
    from pachtserver import dateipruefung

    def scannen(inhalt, name, zweck, t):
        if "Boese" in name:
            raise dateipruefung.Virenfund(name, "Test-Signatur")
        return []

    monkeypatch.setattr(dateipruefung, "_scannen", scannen)
    c, b, cfg, kennung = umgebung
    stapel = c.post(f"{b}/dokumentenordner/stapel", headers=MARIA).json()["stapel"]
    puffer = io.BytesIO()
    with zipfile.ZipFile(puffer, "w") as z:
        z.writestr("Boese.pdf", SCHREIBEN)
        z.writestr("Aktiv.pdf", SCHREIBEN + b"\n/JavaScript\n")
    r = c.post(f"{b}/dokumentenordner/stapel/{stapel}/zip", headers={**MARIA, "Content-Type": "application/zip"},
               content=puffer.getvalue()).json()
    assert r["pdf"] == 1 and len(r["uebersprungen"]) == 1 and r["uebersprungen"][0].startswith("Boese.pdf (")
    assert "Test-Signatur" in r["uebersprungen"][0], r
    assert any("Aktiv.pdf" in h and "JavaScript" in h for h in r["hinweise"]), r
    assert [x[0] for x in abfrage(cfg, "SELECT relativ FROM pacht_job.datei WHERE stapel = %s;", stapel)] == ["Aktiv.pdf"]
    c.delete(f"{b}/dokumentenordner/stapel/{stapel}", headers=MARIA)

    (tmp_path / "Boese.pdf").write_bytes(SCHREIBEN.replace(b"28.02.", b"20.03."))
    wegwerf.einstellungen_setzen(kennung, {"eingangsordner": str(tmp_path)})
    c.app.state.verzeichnis.verwerfen(kennung)
    try:
        a = c.post(f"{b}/dokumentenordner/pruefen", headers=MARIA, json={"eingang": True}).json()
        p = ausfuehren(c, b, kennung, a)
        assert p["status"] == "fertig", p
        d = next(x for x in p["ergebnis"]["dokumente"] if x["relativ"] == "Boese.pdf")
        assert d["aktion"] == "BLEIBT" and any(g.startswith("Dateiprüfung:") for g in d["gruende"]), d
        assert p["ergebnis"]["zahlen"]["klassifiziert"] == 0
        assert (tmp_path / "Boese.pdf").exists()
    finally:
        wegwerf.einstellungen_setzen(kennung, {})


def test_eingangsordner_automatisch(umgebung, tmp_path):
    """Takt eingestellt: Der Worker legt selbst einen Auftrag an, verarbeitet nur Eindeutiges und liest unveränderte
    liegengebliebene Dateien nicht erneut."""
    c, b, cfg, kennung = umgebung
    (tmp_path / "Graben.pdf").write_bytes(SCHREIBEN.replace(b"den Knick am", b"die Hecke am"))  # gleich lang
    (tmp_path / "Rundschreiben.pdf").write_bytes(RUNDSCHREIBEN)
    wegwerf.einstellungen_setzen(kennung, {"eingangsordner": str(tmp_path), "eingangsordner_takt_minuten": 60})
    c.app.state.verzeichnis.verwerfen(kennung)
    v = Mandantenverzeichnis(os.environ["PACHT_STEUER_DSN"], os.environ["PACHT_APP_DB_USER"],
                             os.environ["PACHT_APP_DB_PASSWORT"])
    try:
        w, m = Worker(v, name="test-worker", frist_s=60), v.mandant(kennung)
        w._eingang_planen(m)
        auftrag = w._naechster(m)
        assert auftrag and auftrag["art"] == "eingangsordner_verarbeiten"
        assert w.ausfuehren(m, auftrag) == "fertig"
        ziel = tmp_path / "Pachtverwaltung - bearbeitete Dokumente"
        assert (ziel / "PV-2024-001" / "Graben.pdf").exists() and (tmp_path / "Rundschreiben.pdf").exists()
        assert abfrage(cfg, "SELECT DISTINCT akteur FROM pacht.vorgang_aktion WHERE quelle LIKE 'Web-Hintergrund%%' "
                            "AND akteur LIKE 'Eingangsordner%%';") == [("Eingangsordner automatisch (eingangsordner)",)]
        # innerhalb des Takts nichts; danach nur, wenn sich etwas geändert hat
        w._eingang_planen(m)
        assert w._naechster(m) is None
        abfrage(cfg, "UPDATE pacht_job.auftrag SET angelegt_am = now() - interval '2 hours' "
                     "WHERE art = 'eingangsordner_verarbeiten';")
        w._eingang_planen(m)
        assert w._naechster(m) is None, "Rundschreiben unverändert – kein neuer Lauf"
        (tmp_path / "neu.pdf").write_bytes(RUNDSCHREIBEN.replace(b"12.03.2027", b"19.03.2027"))
        w._eingang_planen(m)
        assert w._naechster(m)["art"] == "eingangsordner_verarbeiten"
        info = c.get(f"{b}/dokumentenordner", headers=MARIA).json()["automatisch"]
        assert info["takt_minuten"] == 60 and info["letzter"]["status"] == "laeuft"
    finally:
        v.schliessen()
        wegwerf.einstellungen_setzen(kennung, {})
        abfrage(cfg, "DELETE FROM pacht_job.auftrag WHERE art = 'eingangsordner_verarbeiten';")
