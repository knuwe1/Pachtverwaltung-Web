"""
Dokumente, Aufgaben, Vorgänge und Statistik lesen (#288) gegen die Demo-Umgebung (Musterstadt).

Die Demodaten enthalten weder Dokumente noch Aufgaben. Die Testdaten werden als Eigentümer ohne Trigger angelegt
(session_replication_role = replica) und danach wieder entfernt – so entstehen keine Vorgangseinträge, die die
Prüfkette dauerhaft behalten müsste, und die Demo-Datenbank bleibt unverändert.
"""
import dataclasses
import os

import psycopg2
import pytest
from fastapi.testclient import TestClient
from psycopg2.extras import RealDictCursor

from pachtserver.config import Einstellungen
from pachtserver.main import create_app
from pachtserver.mandanten import Mandantenverzeichnis

import tokens

STEUER_DSN = os.environ.get("PACHT_STEUER_DSN", "")
ADMIN = os.environ.get("PACHT_ADMIN_USER", "")
pytestmark = pytest.mark.skipif(not (STEUER_DSN and ADMIN), reason="keine Demo-Umgebung mit Eigentümer-Zugang")
B = "/api/m/musterstadt"
MARIA = tokens.kopf()  # Sachbearbeitung, Anmeldename m.muster
RITA = tokens.kopf(benutzer="r.revision", rollen=("pruefung",))
PDF = b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj 2 0 obj<</Type/Pages/Count 0/Kids[]>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF"
TITEL = "TEST-288"


def _e(**zusatz) -> Einstellungen:
    return dataclasses.replace(Einstellungen.aus_umgebung(), umgebung="test", **zusatz)


@pytest.fixture(scope="module")
def c():
    with TestClient(create_app(_e(), anmeldung=tokens.anmeldung())) as client:
        yield client


@pytest.fixture(scope="module")
def daten():
    v = Mandantenverzeichnis(STEUER_DSN, os.environ["PACHT_APP_DB_USER"], os.environ["PACHT_APP_DB_PASSWORT"])
    cfg = v.config(v.mandant("musterstadt"))
    v.schliessen()
    conn = psycopg2.connect(host=cfg.host, port=cfg.port, dbname=cfg.database, user=ADMIN,
                            password=os.environ["PACHT_ADMIN_PASSWORT"], cursor_factory=RealDictCursor)
    ids = {}
    with conn.cursor() as cur:
        cur.execute("SET session_replication_role = replica;")
        cur.execute("SELECT id FROM pacht.vertrag WHERE vertragsnummer = 'PV-2024-001' ORDER BY version DESC LIMIT 1;")
        vid = cur.fetchone()["id"]
        cur.execute("INSERT INTO pacht.ersteller (name, anmeldename) VALUES ('Maria Muster (Test)', 'M.Muster') "
                    "RETURNING id;")
        ids["ersteller"] = cur.fetchone()["id"]
        cur.execute("""INSERT INTO pacht.aufgabe (titel, beschreibung, prioritaet, zustaendig, vertrag_id, bezug,
                                                  faellig_am, vorlauf_tage)
                       VALUES (%s, 'Testaufgabe', 'HOCH', 'Maria Muster (Test)', %s, 'FEST', CURRENT_DATE - 3, 14),
                              (%s, 'fremde Aufgabe', 'NORMAL', 'Jemand anderes', NULL, 'FEST', CURRENT_DATE + 200, 14)
                       RETURNING id;""", (f"{TITEL} Pachtzins prüfen", vid, f"{TITEL} später"))
        ids["aufgaben"] = [r["id"] for r in cur.fetchall()]
        cur.execute("INSERT INTO pacht.aufgabe_notiz (aufgabe_id, text, erstellt_von) VALUES (%s, 'erste Notiz', 'test');",
                    (ids["aufgaben"][0],))
        cur.execute("""INSERT INTO pacht.dokument (vertrag_id, dokument_art_code, titel, dateiname, mime_type, ablage,
                                                   inhalt, dateipfad, groesse_bytes, ist_aktiv)
                       VALUES (%s, 'SONSTIGES', %s, 'Bescheid Ä.pdf', 'application/pdf', 'DB', %s, NULL, %s, TRUE),
                              (%s, 'SONSTIGES', %s, 'seite.html', 'text/html', 'DB', %s, NULL, 30, TRUE),
                              (%s, 'SONSTIGES', %s, 'fern.pdf', 'application/pdf', 'DATEISYSTEM', NULL,
                               'Z:\\Pacht\\PV-2024-001\\fern.pdf', 10, TRUE)
                       RETURNING id;""",
                    (vid, f"{TITEL} PDF", psycopg2.Binary(PDF), len(PDF),
                     vid, f"{TITEL} HTML", psycopg2.Binary(b"<script>alert(1)</script>"),
                     vid, f"{TITEL} Datei"))
        ids["dokumente"] = [r["id"] for r in cur.fetchall()]
        cur.execute("""INSERT INTO pacht.statistik_auswertung (titel, art, sql_text) VALUES
                       (%s, 'SQL', 'SELECT status, count(*) AS anzahl FROM pacht.vertrag GROUP BY status'),
                       (%s, 'SQL', 'WITH x AS (DELETE FROM pacht.aufgabe_notiz RETURNING 1) SELECT count(*) FROM x')
                       RETURNING id;""", (f"{TITEL} Status", f"{TITEL} Schreibversuch"))
        ids["auswertungen"] = [r["id"] for r in cur.fetchall()]
    conn.commit()
    try:
        yield ids
    finally:
        with conn.cursor() as cur:
            cur.execute("SET session_replication_role = replica;")
            cur.execute("DELETE FROM pacht.statistik_auswertung WHERE id = ANY(%s);", (ids["auswertungen"],))
            cur.execute("DELETE FROM pacht.dokument WHERE id = ANY(%s);", (ids["dokumente"],))
            cur.execute("DELETE FROM pacht.aufgabe_notiz WHERE aufgabe_id = ANY(%s);", (ids["aufgaben"],))
            cur.execute("DELETE FROM pacht.aufgabe WHERE id = ANY(%s);", (ids["aufgaben"],))
            cur.execute("DELETE FROM pacht.ersteller WHERE id = %s;", (ids["ersteller"],))
        conn.commit()
        conn.close()


# --- Dokumente ----------------------------------------------------------------------------------------------------
def test_dokument_vorschau_und_herunterladen(c, daten):
    pdf, html, fern = daten["dokumente"]
    r = c.get(f"{B}/dokumente/{pdf}/inhalt", headers=MARIA)
    assert r.status_code == 200 and r.content == PDF
    assert r.headers["content-type"] == "application/pdf"
    assert r.headers["content-disposition"].startswith("inline;")
    assert "filename*=UTF-8''Bescheid%20%C3%84.pdf" in r.headers["content-disposition"]
    assert r.headers["x-content-type-options"] == "nosniff"
    r = c.get(f"{B}/dokumente/{pdf}/inhalt?herunterladen=true", headers=MARIA)
    assert r.headers["content-disposition"].startswith("attachment;")
    # HTML wird nie angezeigt, nur heruntergeladen
    r = c.get(f"{B}/dokumente/{html}/inhalt", headers=MARIA)
    assert r.headers["content-disposition"].startswith("attachment;") and "sandbox" in r.headers["content-security-policy"]
    # Dateiablage ohne Zuordnung: verständliche Meldung
    r = c.get(f"{B}/dokumente/{fern}/inhalt", headers=MARIA)
    assert r.status_code == 409 and "PACHT_ABLAGE_ZUORDNUNG" in r.json()["detail"]
    assert c.get(f"{B}/dokumente/999999/inhalt", headers=MARIA).status_code == 404
    assert c.get(f"{B}/dokumente/{pdf}/inhalt").status_code == 401


def test_dokument_aus_dateiablage_mit_zuordnung(daten, tmp_path):
    ordner = tmp_path / "PV-2024-001"
    ordner.mkdir()
    (ordner / "fern.pdf").write_bytes(PDF)
    app = create_app(_e(ablage_zuordnung=f"Z:\\Pacht={tmp_path}"), anmeldung=tokens.anmeldung())
    with TestClient(app) as client:
        r = client.get(f"{B}/dokumente/{daten['dokumente'][2]}/inhalt", headers=MARIA)
    assert r.status_code == 200 and r.content == PDF


# --- Aufgaben -----------------------------------------------------------------------------------------------------
def test_arbeitskorb_und_meine(c, daten):
    korb = c.get(f"{B}/aufgaben?ansicht=faellig", headers=MARIA).json()
    assert korb["ich"] == "Maria Muster (Test)"  # Anmeldename ohne Groß-/Kleinschreibung
    titel = [a["titel"] for a in korb["eintraege"]]
    assert f"{TITEL} Pachtzins prüfen" in titel and f"{TITEL} später" not in titel  # noch nicht fällig
    meine = c.get(f"{B}/aufgaben?ansicht=meine", headers=MARIA).json()["eintraege"]
    erste = next(a for a in meine if a["titel"].startswith(TITEL))
    assert erste["ueberfaellig"] and erste["status_text"] == "offen" and erste["prioritaet_text"] == "hoch"
    alle = c.get(f"{B}/aufgaben?ansicht=offen&suche=test-288", headers=MARIA).json()
    assert alle["gesamt"] == 2
    fremd = c.get(f"{B}/aufgaben?ansicht=meine", headers=tokens.kopf(benutzer="a.auskunft", rollen=("auskunft",)))
    assert fremd.json()["ich"] is None and fremd.json()["eintraege"] == []
    assert c.get(f"{B}/aufgaben?ansicht=xyz", headers=MARIA).status_code == 400


def test_aufgabe_detail_und_am_vertrag(c, daten):
    d = c.get(f"{B}/aufgaben/{daten['aufgaben'][0]}", headers=MARIA).json()
    assert d["vertragsnummer"] == "PV-2024-001" and [n["text"] for n in d["notizen"]] == ["erste Notiz"]
    am_vertrag = c.get(f"{B}/vertraege/PV-2024-001/aufgaben", headers=MARIA).json()
    assert any(a["id"] == daten["aufgaben"][0] for a in am_vertrag)
    assert c.get(f"{B}/aufgaben/999999", headers=MARIA).status_code == 404


# --- Vorgänge -----------------------------------------------------------------------------------------------------
def test_akte_paechter_und_flurstueck(c):
    p = c.get(f"{B}/vorgaenge/PAECHTER/1", headers=MARIA).json()
    assert p["vorgang"]["vorgangsnummer"].startswith("VG-P-") and p["aktionen"]
    assert any(v["objekt_art"] == "VERTRAG" for v in p["verknuepfte"])
    f = c.get(f"{B}/vorgaenge/flurstueck/DEALKS0000000102", headers=MARIA).json()
    assert f["vorgang"]["objekt_art"] == "FLURSTUECK"
    assert c.get(f"{B}/vorgaenge/PAECHTER/999999", headers=MARIA).json()["vorgang"] is None
    assert c.get(f"{B}/vorgaenge/XYZ/1", headers=MARIA).status_code == 404
    assert c.get(f"{B}/vorgaenge/PAECHTER/1?sicht=xyz", headers=MARIA).status_code == 400


def test_journal_nur_mit_recht(c):
    assert c.get(f"{B}/journal", headers=MARIA).status_code == 403  # Sachbearbeitung prüft keine Vorgänge
    j = c.get(f"{B}/journal?objekt_art=FLURSTUECK", headers=RITA).json()
    assert j["gesamt"] > 0 and all(z["objekt_art"] == "FLURSTUECK" for z in j["eintraege"])
    assert "details" not in j["eintraege"][0]
    zeiten = [z["zeitpunkt"] for z in c.get(f"{B}/journal", headers=RITA).json()["eintraege"]]
    assert zeiten == sorted(zeiten, reverse=True)
    assert c.get(f"{B}/journal?von=gestern", headers=RITA).status_code == 400
    assert c.get(f"{B}/journal?von=2000-01-01&bis=2000-01-02", headers=RITA).json()["gesamt"] == 0
    f = c.get(f"{B}/journal-filter", headers=RITA).json()
    assert {o["code"] for o in f["objektarten"]} == {"VERTRAG", "PAECHTER", "FLURSTUECK"}


def test_journal_csv(c):
    r = c.get(f"{B}/journal.csv?objekt_art=PAECHTER", headers=RITA)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert "attachment" in r.headers["content-disposition"]
    zeilen = r.content.decode("utf-8-sig").splitlines()
    assert zeilen[0].startswith("Zeitpunkt;Vorgang;Objekt") and len(zeilen) > 1
    assert all(";Pächter;" in z for z in zeilen[1:])
    assert c.get(f"{B}/journal.csv", headers=MARIA).status_code == 403


# --- Statistik ----------------------------------------------------------------------------------------------------
def test_kennzahlen(c):
    k = c.get(f"{B}/statistik/kennzahlen", headers=tokens.kopf(rollen=("auskunft",))).json()
    codes = {x["code"]: x for x in k["kennzahlen"]}
    assert codes["vertraege_aktiv"]["wert"] >= 1 and codes["flaeche_ha"]["text"].endswith("ha")


def test_eingebaute_auswertungen(c):
    katalog = c.get(f"{B}/statistik/auswertungen", headers=MARIA).json()
    codes = [a["code"] for g in katalog for a in g["auswertungen"] if not a["code"].startswith("eigen:")]
    assert len(codes) >= 20
    for code in codes:
        r = c.get(f"{B}/statistik/auswertungen/{code}", headers=MARIA)
        assert r.status_code == 200, (code, r.text)
    r = c.get(f"{B}/statistik/auswertungen/flaeche_nutzungsart", headers=MARIA).json()
    assert r["zeilen"] and r["spalten"] and r["diagramm"]["labels"]
    assert c.get(f"{B}/statistik/auswertungen/gibt_es_nicht", headers=MARIA).status_code == 404


def test_eigene_sql_auswertung_nur_lesend(c, daten):
    ok, schreib = (f"eigen:{i}" for i in daten["auswertungen"])
    katalog = c.get(f"{B}/statistik/auswertungen", headers=MARIA).json()
    eigene = next(g for g in katalog if g["gruppe"] == "Eigene Auswertungen")["auswertungen"]
    assert {ok, schreib} <= {a["code"] for a in eigene}
    r = c.get(f"{B}/statistik/auswertungen/{ok}", headers=MARIA)
    assert r.status_code == 200, r.text
    assert {s["name"] for s in r.json()["spalten"]} == {"status", "anzahl"}
    # Schreibversuch im SQL: schreibgeschützte Verbindung des Auswertungsbenutzers → abgelehnt, nichts gelöscht
    r = c.get(f"{B}/statistik/auswertungen/{schreib}", headers=MARIA)
    assert r.status_code == 422 and "fehlgeschlagen" in r.json()["detail"]
    d = c.get(f"{B}/aufgaben/{daten['aufgaben'][0]}", headers=MARIA).json()
    assert d["notizen"], "Notizen sind noch da"


def test_eigene_sql_ohne_auswertungsbenutzer(daten):
    app = create_app(_e(auswertung_db_user="", auswertung_db_passwort=""), anmeldung=tokens.anmeldung())
    with TestClient(app) as client:
        r = client.get(f"{B}/statistik/auswertungen/eigen:{daten['auswertungen'][0]}", headers=MARIA)
    assert r.status_code == 503 and "PACHT_AUSWERTUNG_DB_USER" in r.json()["detail"]
