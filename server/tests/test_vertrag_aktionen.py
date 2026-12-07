"""Verträge kopieren, vervielfältigen, Klon-Kennzeichen, zusammenführen (#306) – auf einem Wegwerf-Mandanten."""
import dataclasses
from urllib.parse import quote

import psycopg2
import pytest
from fastapi.testclient import TestClient

from pachtserver.config import Einstellungen
from pachtserver.main import create_app

import tokens
import wegwerf

pytestmark = pytest.mark.skipif(not wegwerf.VORHANDEN, reason="keine Eigentümer-Zugangsdaten (PACHT_ADMIN_*)")
MARIA = tokens.kopf()
VOLKER = tokens.kopf(benutzer="v.fach", name="Volker Fach", rollen=("fachadministration",))
GRUND = {"X-Pacht-Begruendung": quote("Test – Folgevertrag")}


@pytest.fixture(scope="module")
def umgebung(tmp_path_factory):
    ablage = tmp_path_factory.mktemp("ablage")
    with wegwerf.wegwerf_mandant() as (kennung, cfg):
        e = dataclasses.replace(Einstellungen.aus_umgebung(), umgebung="test", ablage_zuordnung=f"Z:\\Pacht={ablage}")
        with TestClient(create_app(e, anmeldung=tokens.anmeldung())) as c:
            yield c, f"/api/m/{kennung}", cfg, ablage


def abfrage(cfg, sql_text, *werte):
    conn = psycopg2.connect(host=cfg.host, port=cfg.port, dbname=cfg.database, user=cfg.user, password=cfg.password)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute(sql_text, werte)
        erg = cur.fetchall() if cur.description else None
    conn.close()
    return erg


def detail(c, b, nr):
    r = c.get(f"{b}/vertraege/{nr}", headers=MARIA)
    return r.json() if r.status_code == 200 else None


def test_vorgaben(umgebung):
    c, b, _, _ = umgebung
    v = c.get(f"{b}/vertrag-kopie?nummer=PV-2024-001&anzahl=3", headers=MARIA).json()
    assert v["ursprung"]["lose"] == 2 and v["nummern"] == ["PV-2024-001-1", "PV-2024-001-2", "PV-2024-001-3"]
    assert {f["code"] for f in v["felder"]} >= {"vertragsart", "laufzeit", "vereinbarungen"}
    assert {x["code"] for x in v["flaechen"]} == {"OHNE", "KOPIERT", "UMGEHAENGT"}


def test_kopie_ohne_flaechen_und_klon(umgebung):
    c, b, cfg, _ = umgebung
    r = c.post(f"{b}/vertrag-kopie", headers=MARIA, json={
        "nummer": "PV-2024-001", "neue": [{"vertragsnummer": "PV-2024-001-1", "paechter_id": 2}],
        "felder": ["vertragsart", "fristen", "vereinbarungen"], "flaechen": "OHNE", "status": "ENTWURF",
        "pachtbeginn": "2026-10-01"})
    assert r.status_code == 201, r.text
    v = detail(c, b, "PV-2024-001-1")
    assert v["klon_pruefen"] and v["kopiert_aus"] == "PV-2024-001" and v["status"] == "ENTWURF"
    assert v["paechter_name"].startswith("Ökohof") and v["anzahl_lose"] == 0
    assert v["besondere_vereinbarungen"] == detail(c, b, "PV-2024-001")["besondere_vereinbarungen"]
    assert abfrage(cfg, "SELECT quelle FROM pacht.vorgang_aktion WHERE aktion = 'VERTRAG_KOPIERT' "
                        "ORDER BY id DESC LIMIT 1;")[0][0] == "Web – Vertrag kopieren"
    assert c.post(f"{b}/vertrag-klon", headers=MARIA, json={"nummer": "PV-2024-001-1"}).status_code == 200
    assert detail(c, b, "PV-2024-001-1")["klon_pruefen"] is False
    c.post(f"{b}/vertrag-klon", headers=MARIA, json={"nummer": "PV-2024-001-1", "erledigt": False})
    assert detail(c, b, "PV-2024-001-1")["klon_pruefen"] is True
    assert c.post(f"{b}/vertrag-klon", headers=MARIA, json={"nummer": "PV-2024-001"}).status_code == 422


def test_vervielfaeltigen(umgebung):
    c, b, _, _ = umgebung
    neue = [{"vertragsnummer": "PV-2023-003-1", "paechter_id": 1}, {"vertragsnummer": "PV-2023-003-2", "paechter_id": 2}]
    r = c.post(f"{b}/vertrag-kopie", headers=MARIA, json={"nummer": "PV-2023-003", "neue": neue, "felder": [],
                                                          "flaechen": "KOPIERT"})
    assert r.status_code == 422 and "keine Pachtflächen" in r.json()["detail"]
    r = c.post(f"{b}/vertrag-kopie", headers=MARIA, json={"nummer": "PV-2023-003", "neue": neue, "felder": [],
                                                          "pachtbeginn": "2027-01-01"})
    assert r.status_code == 201 and r.json()["vertragsnummern"] == ["PV-2023-003-1", "PV-2023-003-2"]
    assert detail(c, b, "PV-2023-003-2")["pachtbeginn"] == "2027-01-01"
    r = c.post(f"{b}/vertrag-kopie", headers=MARIA, json={"nummer": "PV-2023-003", "neue": neue, "felder": []})
    assert r.status_code == 422 and "schon vergeben" in r.json()["detail"]


def test_folgevertrag_mit_flaechen_und_dokumenten(umgebung):
    c, b, cfg, _ = umgebung
    vid = detail(c, b, "PV-2025-002")["id"]
    abfrage(cfg, "SET session_replication_role = replica; INSERT INTO pacht.dokument (vertrag_id, dokument_art_code, "
                 "titel, dateiname, mime_type, ablage, inhalt, groesse_bytes, ist_aktiv) VALUES (%s, 'SONSTIGES', "
                 "'Bescheid', 'b.pdf', 'application/pdf', 'DB', '\\x25504446', 4, TRUE);", vid)
    auftrag = {"nummer": "PV-2025-002", "neue": [{"vertragsnummer": "PV-2025-002-1", "paechter_id": 3}],
               "felder": ["vertragsart", "zahlung"], "flaechen": "UMGEHAENGT", "status": "AKTIV",
               "pachtbeginn": "2027-10-01", "dokument_arten": ["SONSTIGES"]}
    r = c.post(f"{b}/vertrag-kopie", headers=MARIA, json=auftrag)
    if r.status_code == 422 and r.json().get("begruendung_noetig"):  # Pachtfläche anderem Vertrag zugeordnet: Pflicht
        r = c.post(f"{b}/vertrag-kopie", headers={**MARIA, **GRUND}, json=auftrag)
    assert r.status_code == 201, r.text
    neu = detail(c, b, "PV-2025-002-1")
    assert neu["anzahl_lose"] == 1 and neu["pachtbeginn"] == "2027-10-01"
    assert [d["titel"] for d in c.get(f"{b}/vertraege/PV-2025-002-1/dokumente", headers=MARIA).json()] == ["Bescheid"]
    assert c.get(f"{b}/vertraege/PV-2025-002/dokumente", headers=MARIA).json() == []
    alt = detail(c, b, "PV-2025-002")
    assert alt["pachtende"] == "2027-09-30"


def test_zusammenfuehren(umgebung):
    c, b, cfg, ablage = umgebung
    # zweiter Vertrag desselben Pächters (P-2026-001) mit Lageplan in der Dateiablage
    c.post(f"{b}/vertrag-kopie", headers=MARIA, json={"nummer": "PV-2024-001", "felder": ["vertragsart"],
           "neue": [{"vertragsnummer": "PV-2024-001-9", "paechter_id": 1}], "pachtbeginn": "2026-10-01"})
    quelle = detail(c, b, "PV-2024-001-9")["id"]
    (ablage / "PV-2024-001-9").mkdir()
    datei = ablage / "PV-2024-001-9" / "Lageplan.svg"
    datei.write_text("<svg/>")
    abfrage(cfg, "SET session_replication_role = replica; INSERT INTO pacht.dokument (vertrag_id, dokument_art_code, "
                 "titel, dateiname, mime_type, ablage, dateipfad, groesse_bytes, ist_aktiv, version) VALUES (%s, "
                 "'LAGEPLAN', 'Lageplan', 'Lageplan.svg', 'image/svg+xml', 'DATEISYSTEM', %s, 6, TRUE, 1);",
            quelle, "Z:\\Pacht\\PV-2024-001-9\\Lageplan.svg")
    v = c.get(f"{b}/vertrag-zusammenfuehren?nummer=PV-2024-001", headers=VOLKER).json()
    assert {"PV-2024-001", "PV-2024-001-9"} <= {k["vertragsnummer"] for k in v["kandidaten"]}
    p = c.post(f"{b}/vertrag-zusammenfuehren/pruefen", headers=VOLKER,
               json={"ziel": "PV-2024-001", "quellen": ["PV-2024-001-9"]}).json()
    assert not p["fehler"] and p["pauschal"][0]["wert"] is None
    falsch = c.post(f"{b}/vertrag-zusammenfuehren/pruefen", headers=VOLKER,
                    json={"ziel": "PV-2024-001", "quellen": ["PV-2023-003"]}).json()
    assert any("anderen Pächter" in f for f in falsch["fehler"])
    auftrag = {"ziel": "PV-2024-001", "quellen": ["PV-2024-001-9"], "pauschalpacht": None}
    assert c.post(f"{b}/vertrag-zusammenfuehren", headers=MARIA, json=auftrag).status_code == 403
    r = c.post(f"{b}/vertrag-zusammenfuehren", headers=VOLKER, json=auftrag)
    assert r.status_code == 422 and r.json()["begruendung_noetig"], r.text  # Vertrag gelöscht: Pflicht
    assert datei.exists(), "nach Rollback bleibt die Datei"
    r = c.post(f"{b}/vertrag-zusammenfuehren", headers={**VOLKER, **GRUND}, json=auftrag)
    assert r.status_code == 200 and r.json()["geloescht"] == ["PV-2024-001-9"], r.text
    assert r.json()["lageplaene_geloescht"] == 1
    assert detail(c, b, "PV-2024-001-9") is None
    assert not datei.exists(), "Lageplan-Datei nach dem Bestätigen über die Pfadzuordnung gelöscht"
    assert "Zusammengeführt am" in detail(c, b, "PV-2024-001")["besondere_vereinbarungen"]
    assert abfrage(cfg, "SELECT count(*) FROM pacht.fn_vorgang_pruefen();")[0][0] == 0
