"""Stammdaten im Web (#311, Teil 1) auf einem Wegwerf-Mandanten: Ersteller, Vertragsarten, Nutzungsarten,
Pachtzins, Pachtflächen, Aufgaben – mit Rechten und Konfliktschutz (auch gegen das Plugin)."""
import dataclasses

import psycopg2
import pytest
from fastapi.testclient import TestClient

from pachtserver.config import Einstellungen
from pachtserver.main import create_app

import tokens
import wegwerf

pytestmark = pytest.mark.skipif(not wegwerf.VORHANDEN, reason="keine Eigentümer-Zugangsdaten (PACHT_ADMIN_*)")
VERA = tokens.kopf(benutzer="v.verwaltung", name="Vera Verwaltung", rollen=("fachadministration",))
MARIA = tokens.kopf()


@pytest.fixture(scope="module")
def umgebung():
    with wegwerf.wegwerf_mandant() as (kennung, cfg):
        e = dataclasses.replace(Einstellungen.aus_umgebung(), umgebung="test")
        with TestClient(create_app(e, anmeldung=tokens.anmeldung())) as c:
            yield c, f"/api/m/{kennung}/stammdaten", cfg


def abfrage(cfg, sql_text, *werte):
    conn = psycopg2.connect(host=cfg.host, port=cfg.port, dbname=cfg.database, user=cfg.user, password=cfg.password)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute(sql_text, werte)
        erg = cur.fetchall() if cur.description else None
    conn.close()
    return erg


def test_rechte(umgebung):
    c, b, _ = umgebung
    for pfad in ("ersteller", "vertragsarten", "nutzungsarten", "einstellungen"):
        assert c.get(f"{b}/{pfad}", headers=MARIA).status_code == 403, pfad


def test_ersteller(umgebung):
    c, b, cfg = umgebung
    r = c.post(f"{b}/ersteller", headers=VERA, json={"daten": {"name": "Erika Muster", "dienststelle": "Liegenschaften",
                                                               "anmeldename": "e.muster", "ist_standard": True}})
    assert r.status_code == 201, r.text
    e = r.json()
    assert e["anmeldename"] == "e.muster" and e["ist_standard"]
    assert c.post(f"{b}/ersteller", headers=VERA, json={"daten": {"name": " "}}).status_code == 422
    r = c.put(f"{b}/ersteller/{e['id']}", headers=VERA,
              json={"daten": dict(e, telefon="0251 123"), "version": e["version"]})
    assert r.json()["telefon"] == "0251 123"
    # im Plugin dazwischen geändert → 409
    abfrage(cfg, "UPDATE pacht.ersteller SET email = 'x@musterstadt.example' WHERE id = %s", e["id"])
    assert c.put(f"{b}/ersteller/{e['id']}", headers=VERA,
                 json={"daten": e, "version": r.json()["version"]}).status_code == 409
    assert c.delete(f"{b}/ersteller/{e['id']}", headers=VERA).status_code == 200
    assert e["id"] not in [x["id"] for x in c.get(f"{b}/ersteller", headers=VERA).json()]
    assert e["id"] in [x["id"] for x in c.get(f"{b}/ersteller?inaktive=true", headers=VERA).json()]


def test_vertragsarten(umgebung):
    c, b, _ = umgebung
    r = c.post(f"{b}/vertragsarten", headers=VERA, json={"bezeichnung": "Fischereipacht"})
    assert r.status_code == 201, r.text
    a = r.json()
    assert a["code"] == "FISCHEREIPACHT" and a["anzahl_vertraege"] == 0
    assert c.post(f"{b}/vertragsarten", headers=VERA, json={"bezeichnung": "fischereipacht"}).status_code == 422
    r = c.put(f"{b}/vertragsarten/{a['code']}", headers=VERA,
              json={"bezeichnung": "Fischereipacht (Gewässer)", "aktiv": False, "version": a["version"]})
    assert r.json()["bezeichnung"] == "Fischereipacht (Gewässer)" and r.json()["aktiv"] is False
    assert c.put(f"{b}/vertragsarten/{a['code']}", headers=VERA,
                 json={"bezeichnung": "x", "aktiv": True, "version": a["version"]}).status_code == 409
    codes = [x["code"] for x in c.get(f"{b}/vertragsarten", headers=VERA).json()]
    neu = [a["code"]] + [x for x in codes if x != a["code"]]
    assert [x["code"] for x in c.put(f"{b}/vertragsarten-reihenfolge", headers=VERA, json={"codes": neu}).json()] == neu
    assert c.put(f"{b}/vertragsarten-reihenfolge", headers=VERA, json={"codes": neu[:-1]}).status_code == 422
    landpacht = next(x for x in c.get(f"{b}/vertragsarten", headers=VERA).json() if x["code"] == "LANDPACHT")
    r = c.delete(f"{b}/vertragsarten/LANDPACHT", headers=VERA)
    assert r.status_code == 422 and "deaktivieren" in r.json()["detail"] and landpacht["anzahl_vertraege"] > 0
    assert c.delete(f"{b}/vertragsarten/{a['code']}", headers=VERA).status_code == 200


def test_nutzungsarten(umgebung):
    c, b, _ = umgebung
    r = c.post(f"{b}/nutzungsarten", headers=VERA, json={"daten": {"bezeichnung": "Blühstreifen", "standard_preis_ha": 120.5,
                                                                   "beschreibung": "Ausgleichsfläche"}})
    assert r.status_code == 201, r.text
    n = r.json()
    assert n["herkunft"] == "eigene" and n["standard_preis_ha"] == 120.5
    r = c.put(f"{b}/nutzungsarten/{n['code']}", headers=VERA,
              json={"daten": dict(n, standard_preis_ha=150, ueberlagernd=True), "version": n["version"]})
    assert r.json()["ueberlagernd"] is True and r.json()["standard_preis_ha"] == 150
    acker = next(x for x in c.get(f"{b}/nutzungsarten", headers=VERA).json() if x["code"] == "ACKER")
    assert acker["herkunft"].startswith("ALKIS")
    assert c.delete(f"{b}/nutzungsarten/ACKER", headers=VERA).status_code == 422
    assert c.delete(f"{b}/nutzungsarten/{n['code']}", headers=VERA).status_code == 200


def test_einstellungen(umgebung):
    c, b, cfg = umgebung
    e = c.get(f"{b}/einstellungen", headers=VERA).json()
    assert e["leere_lose"] == "beenden" and "vorlauf_tage" in e["aufgaben"]
    r = c.put(f"{b}/einstellungen", headers=VERA, json={"daten": {
        "pachtzins_berechnet": not e["pachtzins_berechnet"], "leere_lose": "loeschen",
        "aufgaben": {"vorlauf_tage": 30, "vorschlaege": ["Pachtzins prüfen", "Pachtzins prüfen", " "],
                     "kategorien": ["Kontrolle"]}}}).json()
    assert r["pachtzins_berechnet"] is not e["pachtzins_berechnet"] and r["leere_lose"] == "loeschen"
    assert r["aufgaben"] == {"vorlauf_tage": 30, "vorschlaege": ["Pachtzins prüfen"], "kategorien": ["Kontrolle"]}
    assert c.put(f"{b}/einstellungen", headers=VERA, json={"daten": {"leere_lose": "x"}}).status_code == 422
    assert c.put(f"{b}/einstellungen", headers=VERA,
                 json={"daten": {"aufgaben": {"vorlauf_tage": -1}}}).status_code == 422
    assert abfrage(cfg, "SELECT count(*) FROM pacht.fn_vorgang_pruefen();")[0][0] == 0


# --- Teil 2: Dokumente und Abläufe -------------------------------------------------------------------------------
def test_ablage_und_sonstige(umgebung):
    c, b, cfg = umgebung
    a = c.get(f"{b}/ablage", headers=VERA).json()
    assert a["art"] == "DB" and a["server_erreichbar"] is None
    assert c.put(f"{b}/ablage", headers=VERA, json={"art": "DATEISYSTEM", "pfad": ""}).status_code == 422
    # Testumgebung ohne Pfadzuordnung: keine Ablage im Dateisystem wählbar – auch kein Serververzeichnis (#6)
    for pfad in (r"Z:\Pacht", "/usr/local/lib/python3.12/site-packages", "/tmp"):
        r = c.put(f"{b}/ablage", headers=VERA, json={"art": "DATEISYSTEM", "pfad": pfad})
        assert r.status_code == 422 and "PACHT_ABLAGE_ZUORDNUNG" in r.json()["detail"], pfad
    assert c.get(f"{b}/ablage", headers=VERA).json()["art"] == "DB", "nichts gespeichert"
    assert c.put(f"{b}/ablage", headers=VERA, json={"art": "DB"}).json()["art"] == "DB"
    r = c.put(f"{b}/sonstige-dokumente", headers=VERA,
              json={"daten": {"endungen": "pdf, PTH, .sh", "max_mb": 5, "vorschlaege": []}})
    assert r.status_code == 422 and ".pth, .sh" in r.json()["detail"], "Sperrliste unabhängig von den Stammdaten"
    s = c.put(f"{b}/sonstige-dokumente", headers=VERA, json={"daten": {
        "endungen": ".PDF; docx, pdf", "max_mb": 30, "vorschlaege": ["Bescheid", "Bescheid", "Lageplan alt"]}}).json()
    assert s == {"endungen": ["pdf", "docx"], "max_mb": 30.0, "vorschlaege": ["Bescheid", "Lageplan alt"]}
    assert c.put(f"{b}/sonstige-dokumente", headers=VERA,
                 json={"daten": {"endungen": "", "max_mb": 5, "vorschlaege": []}}).status_code == 422
    r = c.put(f"{b}/sonstige-dokumente", headers=VERA, json={"daten": {"endungen": "pdf", "max_mb": 500, "vorschlaege": []}})
    assert r.status_code == 422 and "100 MB" in r.json()["detail"], "Obergrenze des Servers (Web #11)"
    assert c.get(f"/api/m/{b.split('/')[3]}/dokument-vorgaben", headers=VERA).json()["max_mb"] == 30


def test_texterkennung_und_namensregeln(umgebung):
    c, b, _ = umgebung
    t = c.get(f"{b}/texterkennung", headers=VERA).json()
    assert t["kann_lesen"] is True and isinstance(t["tesseract"], bool)
    n = c.get(f"{b}/namensregeln", headers=VERA).json()
    codes = [k["code"] for k in n["kategorien"]]
    assert "organisationen" in codes and all(k["eingebaut"] for k in n["kategorien"])
    eigene = {k: [] for k in codes}
    text = "Angelverein Petri Heil Musterstadt\nAm See 2\n48143 Musterstadt"
    vorher = c.post(f"{b}/namensregeln/probe", headers=VERA, json={"eigene": eigene, "text": text}).json()
    eigene["organisationen"] = ["Petri Heil"]
    r = c.put(f"{b}/namensregeln", headers=VERA, json={"eigene": eigene}).json()
    assert next(k for k in r["kategorien"] if k["code"] == "organisationen")["eigene"] == ["Petri Heil"]
    nachher = c.post(f"{b}/namensregeln/probe", headers=VERA, json={"eigene": eigene, "text": text}).json()
    assert nachher["nachname_oder_firma"].startswith("Angelverein") and nachher["plz"] == "48143"
    assert nachher["art"] in ("VEREIN", "BETRIEB", "EINRICHTUNG") and vorher["ort"] == "Musterstadt"


def test_vertraege_und_aktionskatalog(umgebung):
    c, b, cfg = umgebung
    v = c.get(f"{b}/vertraege", headers=VERA).json()
    assert v["sortierung"] in [s["code"] for s in v["sortierungen"]] and "vertragsart" in v["gewaehlt"]
    andere = next(s["code"] for s in v["sortierungen"] if s["code"] != v["sortierung"])
    r = c.put(f"{b}/vertraege", headers=VERA, json={"daten": {"sortierung": andere, "gewaehlt": ["vertragsart", "x"]}}).json()
    assert r["sortierung"] == andere and r["gewaehlt"] == ["vertragsart"]
    assert c.put(f"{b}/vertraege", headers=VERA, json={"daten": {"sortierung": "quatsch"}}).status_code == 422

    k = c.get(f"{b}/aktionskatalog", headers=VERA).json()
    fachlich = next(a for a in k["aktionen"] if a["ebene"] == "FACHLICH" and a["begruendung"] != "PFLICHT")
    technisch = next(a for a in k["aktionen"] if not a["aenderbar"])
    r = c.put(f"{b}/aktionskatalog", headers=VERA, json={"eintraege": [{"code": fachlich["code"], "begruendung": "PFLICHT"}]})
    assert r.json()["geaendert"] == 1
    assert abfrage(cfg, "SELECT begruendung FROM pacht.vorgang_aktionsart WHERE code = %s", fachlich["code"]) == [("PFLICHT",)]
    assert c.put(f"{b}/aktionskatalog", headers=VERA, json={"eintraege": [
        {"code": technisch["code"], "begruendung": "PFLICHT"}]}).status_code == 422
    assert c.put(f"{b}/aktionskatalog", headers=VERA, json={"eintraege": [
        {"code": fachlich["code"], "bezeichnung": " "}]}).status_code == 422
    c.put(f"{b}/aktionskatalog", headers=VERA, json={"eintraege": [{"code": fachlich["code"],
                                                                    "begruendung": fachlich["begruendung"]}]})
    assert c.get(f"{b}/aktionskatalog", headers=MARIA).status_code == 403
