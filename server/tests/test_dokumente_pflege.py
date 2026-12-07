"""Dokumente hochladen, Versionen, Angaben, löschen, Volltext (#308) – auf einem Wegwerf-Mandanten."""
import dataclasses
import os
from urllib.parse import urlencode

import psycopg2
import pytest
from fastapi.testclient import TestClient

from pachtkern.db import DatabaseManager
from pachtkern.dokumente import DokumentService, StammdatenService
from pachtserver.config import Einstellungen
from pachtserver.main import create_app
from pachtserver.mandanten import Mandantenverzeichnis
from pachtserver.worker import Worker

import tokens
import wegwerf
from pdf_beispiel import pdf_mit_text

pytestmark = pytest.mark.skipif(not wegwerf.VORHANDEN, reason="keine Eigentümer-Zugangsdaten (PACHT_ADMIN_*)")
MARIA = tokens.kopf()
AUSKUNFT = tokens.kopf(benutzer="a.auskunft", rollen=("auskunft",))
VERA = tokens.kopf(benutzer="v.verwaltung", name="Vera Verwaltung", rollen=("fachadministration",))
PDF = pdf_mit_text(["Pachtvertrag Musterstadt", "Die Knickpflege an der Westgrenze obliegt dem Paechter."])


@pytest.fixture(scope="module")
def umgebung(tmp_path_factory):
    ablage = tmp_path_factory.mktemp("ablage")
    with wegwerf.wegwerf_mandant() as (kennung, cfg):
        e = dataclasses.replace(Einstellungen.aus_umgebung(), umgebung="test", ablage_zuordnung=f"Z:\\Pacht={ablage}")
        with TestClient(create_app(e, anmeldung=tokens.anmeldung())) as c:
            yield c, f"/api/m/{kennung}", cfg, ablage, kennung


def abfrage(cfg, sql_text, *werte):
    conn = psycopg2.connect(host=cfg.host, port=cfg.port, dbname=cfg.database, user=cfg.user, password=cfg.password)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute(sql_text, werte)
        erg = cur.fetchall() if cur.description else None
    conn.close()
    return erg


def hochladen(c, b, inhalt, kopf=MARIA, nummer="PV-2024-001", **angaben):
    p = {"art": "SONSTIGES", "dateiname": "Bescheid Ä.pdf", "bezeichnung": "Bescheid", "datum": "2026-11-20", **angaben}
    return c.post(f"{b}/vertraege/{nummer}/dokumente?{urlencode(p)}", headers={**kopf, "Content-Type": "application/pdf"},
                  content=inhalt)


def test_vorgaben(umgebung):
    c, b, *_ = umgebung
    v = c.get(f"{b}/dokument-vorgaben", headers=MARIA).json()
    assert {a["code"] for a in v["arten"]} == {"SONSTIGES", "VERTRAG_SCAN"} and v["max_mb"] > 0


def test_hochladen_volltext_und_plugin_liest(umgebung):
    c, b, cfg, *_ = umgebung
    r = hochladen(c, b, PDF)
    assert r.status_code == 201, r.text
    did = r.json()["id"]
    doks = c.get(f"{b}/vertraege/PV-2024-001/dokumente", headers=MARIA).json()
    d = next(x for x in doks if x["id"] == did)
    assert d["titel"] == "Bescheid" and d["dateiname"] == "Bescheid Ä.pdf" and d["dokument_datum"] == "2026-11-20"
    assert c.get(f"{b}/dokumente/{did}/inhalt", headers=MARIA).content == PDF
    # Abnahme: das Plugin liest das Dokument mit seinem eigenen Dienst
    assert DokumentService(DatabaseManager(cfg), StammdatenService(DatabaseManager(cfg))).read_inhalt(did) == PDF
    # Volltext: Stammform („Knickpflege“), Auszug, globale Suche
    s = c.get(f"{b}/dokumente-suche?text=knickpflege", headers=MARIA).json()
    assert s["gesamt"] == 1 and s["treffer"][0]["id"] == did and "«Knickpflege»" in s["treffer"][0]["auszug"]
    g = c.get(f"{b}/suche?text=Knickpflege", headers=MARIA).json()
    assert [x["id"] for x in g["dokumente"]] == [did]
    assert c.get(f"{b}/dokumente-suche?text=Wolkenkratzer", headers=MARIA).json()["gesamt"] == 0


def test_pruefungen(umgebung):
    c, b, cfg, *_ = umgebung
    assert hochladen(c, b, PDF, kopf=AUSKUNFT).status_code == 403
    r = hochladen(c, b, b"MZ...", dateiname="tabelle.xyz")
    assert r.status_code == 422 and "nicht zugelassen" in r.json()["detail"]
    # Sperrliste gilt auch, wenn das Plugin die Endung in den Stammdaten zugelassen hat (#6)
    abfrage(cfg, "UPDATE pacht.einstellung SET wert = wert || ', exe, pth' "
                 "WHERE schluessel = 'dokument.sonstige.endungen';")
    try:
        for name in ("programm.exe", "x.pth", "X.PTH.", "a.b.Pth"):
            r = hochladen(c, b, b"import os", dateiname=name)
            assert r.status_code == 422 and "nie zulässig" in r.json()["detail"], name
        endungen = {a["code"]: a["endungen"] for a in c.get(f"{b}/dokument-vorgaben", headers=MARIA).json()["arten"]}
        assert "pth" not in endungen["SONSTIGES"] and "exe" not in endungen["SONSTIGES"]
    finally:
        abfrage(cfg, "UPDATE pacht.einstellung SET wert = replace(wert, ', exe, pth', '') "
                     "WHERE schluessel = 'dokument.sonstige.endungen';")
    assert hochladen(c, b, PDF, art="LAGEPLAN").status_code == 422
    assert hochladen(c, b, b"").status_code == 422
    assert hochladen(c, b, PDF, bezeichnung=" ").status_code == 422
    abfrage(cfg, "UPDATE pacht.einstellung SET wert = '0.001' WHERE schluessel = 'dokument.sonstige.max_mb';")
    try:
        assert hochladen(c, b, PDF * 3).status_code == 413
    finally:
        abfrage(cfg, "UPDATE pacht.einstellung SET wert = '20' WHERE schluessel = 'dokument.sonstige.max_mb';")


def test_scan_versionen(umgebung):
    c, b, *_ = umgebung
    ids = [hochladen(c, b, PDF, art="VERTRAG_SCAN", dateiname=f"scan{i}.pdf", nummer="PV-2025-002").json()["id"]
           for i in (1, 2)]
    doks = {d["id"]: d for d in c.get(f"{b}/vertraege/PV-2025-002/dokumente", headers=MARIA).json()}
    assert (doks[ids[0]]["version"], doks[ids[1]]["version"]) == (1, 2) and doks[ids[1]]["ist_aktiv"]
    assert c.post(f"{b}/dokumente/{ids[0]}/aktiv", headers=MARIA).status_code == 200
    doks = {d["id"]: d for d in c.get(f"{b}/vertraege/PV-2025-002/dokumente", headers=MARIA).json()}
    assert doks[ids[0]]["ist_aktiv"] and not doks[ids[1]]["ist_aktiv"]
    # aktive Version löschen → die verbleibende wird aktiv
    assert c.delete(f"{b}/dokumente/{ids[0]}", headers=MARIA).status_code == 200
    doks = c.get(f"{b}/vertraege/PV-2025-002/dokumente", headers=MARIA).json()
    assert [(d["id"], d["ist_aktiv"]) for d in doks] == [(ids[1], True)]
    assert c.delete(f"{b}/dokumente/{ids[1]}", headers=AUSKUNFT).status_code == 403
    r = hochladen(c, b, PDF, art="VERTRAG_SCAN", dateiname="scan.docx", nummer="PV-2025-002")
    assert r.status_code == 422


def test_angaben_mit_konflikt(umgebung):
    c, b, cfg, *_ = umgebung
    did = hochladen(c, b, PDF, bezeichnung="Brief").json()["id"]
    a = c.get(f"{b}/dokumente/{did}/angaben", headers=MARIA).json()
    r = c.patch(f"{b}/dokumente/{did}", headers=MARIA, json={"version": a["version"],
                "aenderungen": {"titel": "Brief vom Pächter", "bemerkung": "Eingang 21.11."}, "basis": a})
    assert r.status_code == 200 and sorted(r.json()["geaendert"]) == ["bemerkung", "titel"], r.text
    abfrage(cfg, "UPDATE pacht.dokument SET titel = 'aus QGIS' WHERE id = %s;", did)
    r = c.patch(f"{b}/dokumente/{did}", headers=MARIA, json={"version": r.json()["version"],
                "aenderungen": {"titel": "aus dem Web"}, "basis": {"titel": "Brief vom Pächter"}})
    assert r.status_code == 409


def test_dateiablage_mit_pfad_des_arbeitsplatzes(umgebung):
    c, b, cfg, ablage, _ = umgebung
    abfrage(cfg, "INSERT INTO pacht.einstellung (schluessel, wert) VALUES ('dokument.ablage', 'DATEISYSTEM'), "
                 "('dokument.ablage_pfad', 'Z:\\Pacht') ON CONFLICT (schluessel) DO UPDATE SET wert = EXCLUDED.wert;")
    try:
        did = hochladen(c, b, PDF, dateiname="Ablage.pdf").json()["id"]
        pfad = abfrage(cfg, "SELECT ablage, dateipfad, inhalt IS NULL FROM pacht.dokument WHERE id = %s;", did)[0]
        assert pfad == ("DATEISYSTEM", "Z:\\Pacht\\PV-2024-001\\Ablage.pdf", True), "Pfad, wie das Plugin ihn erwartet"
        datei = ablage / "PV-2024-001" / "Ablage.pdf"
        assert datei.read_bytes() == PDF
        assert c.get(f"{b}/dokumente/{did}/inhalt", headers=MARIA).content == PDF
        assert c.delete(f"{b}/dokumente/{did}", headers=MARIA).status_code == 200
        assert not datei.exists(), "nach dem Bestätigen gelöscht"
    finally:
        abfrage(cfg, "UPDATE pacht.einstellung SET wert = 'DB' WHERE schluessel = 'dokument.ablage';")


def test_ablage_nur_unter_der_freigabe(umgebung):
    """Szenario aus #6: Die Fachadministration stellt die Ablage auf ein Programmverzeichnis des Servers."""
    c, b, cfg, ablage, _ = umgebung
    st = f"{b}/stammdaten/ablage"
    try:
        for pfad in ("/usr/local/lib/python3.12/site-packages", str(ablage), r"Y:\Anderes", r"Z:\Pacht\..\..\etc"):
            r = c.put(st, headers=VERA, json={"art": "DATEISYSTEM", "pfad": pfad})
            assert r.status_code == 422, pfad
        r = c.put(st, headers=VERA, json={"art": "DATEISYSTEM", "pfad": r"Z:\Pacht\Vertraege"})
        assert r.status_code == 200 and r.json()["server_erreichbar"] is True
        # Ein am Web vorbei (Plugin, SQL) gesetzter Pfad außerhalb der Freigabe wird beim Schreiben abgewiesen
        abfrage(cfg, "UPDATE pacht.einstellung SET wert = '/usr/local/lib/python3.12/site-packages' "
                     "WHERE schluessel = 'dokument.ablage_pfad';")
        r = hochladen(c, b, PDF, dateiname="x.pdf")
        assert r.status_code == 422 and "PACHT_ABLAGE_ZUORDNUNG" in r.json()["detail"]
    finally:
        abfrage(cfg, "UPDATE pacht.einstellung SET wert = 'DB' WHERE schluessel = 'dokument.ablage';")


def test_erschliessen_als_hintergrundaufgabe(umgebung):
    c, b, cfg, _, kennung = umgebung
    (vid,) = abfrage(cfg, "SELECT id FROM pacht.vertrag WHERE vertragsnummer = 'PV-2023-003';")[0]
    abfrage(cfg, "INSERT INTO pacht.dokument (vertrag_id, dokument_art_code, titel, dateiname, mime_type, ablage, "
                 "inhalt, groesse_bytes, ist_aktiv) VALUES (%s, 'SONSTIGES', 'Altbestand', 'alt.pdf', 'application/pdf', "
                 "'DB', %s, %s, TRUE);", vid, psycopg2.Binary(pdf_mit_text(["Wegerecht fuer den Nachbarn"])), 100)
    r = c.post(f"{b}/auftraege", headers=MARIA, json={"art": "dokumente_erschliessen", "parameter": {}})
    assert r.status_code == 202, r.text
    v = Mandantenverzeichnis(os.environ["PACHT_STEUER_DSN"], os.environ["PACHT_APP_DB_USER"],
                             os.environ["PACHT_APP_DB_PASSWORT"])
    try:
        w, m = Worker(v, name="test-worker", frist_s=1), v.mandant(kennung)
        w.ausfuehren(m, w._naechster(m))
    finally:
        v.schliessen()
    a = c.get(f"{b}/auftraege/{r.json()['id']}", headers=MARIA).json()
    assert a["status"] == "fertig" and a["ergebnis"]["erschlossen"] >= 1, a
    assert c.get(f"{b}/dokumente-suche?text=Wegerecht", headers=MARIA).json()["gesamt"] == 1
