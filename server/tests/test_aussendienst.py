"""
Außendienst auf einem Wegwerf-Mandanten (Demobestand Musterstadt):

- #397 Verträge in der Nähe eines Punkts
- #398 Einstellungen je Kommune, Außendienst-Aufträge, Umfang und Obergrenzen, Paket packen (Grundkarte als Attrappe),
  in Blöcken herunterladen, Inhalt prüfen (keine Bankverbindung), erhalten (Blöcke weg), Status, Widerruf, Ablauf

Flst. 101 (405000–405200 × 5755000–5755150) trägt Los 1a (PV-2024-001), Flst. 102 Los 1b (PV-2024-001, Süd) und
Los 2a (PV-2025-002, Nord), Flst. 103/2 und 103/3 Los 3a (PV-2023-003, 405400–405600).
"""
import dataclasses
import io
import json
import os
import struct
import time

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
ANTON = tokens.kopf(benutzer="a.auskunft", name="Anton Auskunft", rollen=("auskunft",))
MARIA = tokens.kopf()  # Sachbearbeitung: hat das Recht „aussendienst“
ALEX = tokens.kopf(benutzer="a.aussen", name="Alex Außendienst", rollen=("aussendienst",))
FRIDA = tokens.kopf(benutzer="f.fach", name="Frida Fach", rollen=("fachadministration",))
BERTA = tokens.kopf(benutzer="b.aussen", name="Berta Außendienst", rollen=("aussendienst",))


@pytest.fixture(scope="module")
def umgebung():
    with wegwerf.wegwerf_mandant() as (kennung, cfg):
        e = dataclasses.replace(Einstellungen.aus_umgebung(), umgebung="test")
        with TestClient(create_app(e, anmeldung=tokens.anmeldung())) as c:
            c.kennung, c.cfg = kennung, cfg
            yield c, f"/api/m/{kennung}"


def naehe(c, m, x, y, radius=250, kopf=ANTON):
    return c.get(f"{m}/aussendienst/naehe", params={"x": x, "y": y, "radius": radius}, headers=kopf)


def test_vertraege_in_der_naehe(umgebung):
    c, m = umgebung
    # mitten auf Los 1a: PV-2024-001 „hier“ (0 m), dann PV-2025-002 (Los 2a beginnt bei 405200/5755120)
    r = naehe(c, m, 405100, 5755075)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["radius"] == 250 and not d["begrenzt"]
    nummern = [v["vertragsnummer"] for v in d["vertraege"]]
    assert nummern[0] == "PV-2024-001" and d["vertraege"][0]["entfernung_m"] == 0
    assert "PV-2025-002" in nummern and "PV-2023-003" not in nummern  # 103/2 beginnt 300 m östlich
    v1 = d["vertraege"][0]
    assert [lo["entfernung_m"] for lo in v1["lose"]] == sorted(lo["entfernung_m"] for lo in v1["lose"])
    assert v1["lose"][0]["los_bezeichnung"].startswith("Los 1a") and v1["paechter_name"]
    # Abstände der übrigen: nach Entfernung sortiert
    entf = [v["entfernung_m"] for v in d["vertraege"]]
    assert entf == sorted(entf)
    # größerer Umkreis erreicht Los 3a
    assert "PV-2023-003" in [v["vertragsnummer"] for v in naehe(c, m, 405100, 5755075, 500).json()["vertraege"]]
    # weit weg: nichts
    assert naehe(c, m, 410000, 5760000).json()["vertraege"] == []


def test_eingaben_pruefen(umgebung):
    c, m = umgebung
    assert naehe(c, m, 405100, 5755075, 300).status_code == 422  # Umkreis nur aus der Liste
    r = naehe(c, m, 8.5, 52.0)  # Grad statt Meter – falsch umgerechnet
    assert r.status_code == 422 and "Deutschland" in r.json()["detail"]
    assert c.get(f"{m}/aussendienst/naehe", params={"x": 405100, "y": 5755075}).status_code == 401


# --- #398 Außendienst-Aufträge und Pakete -------------------------------------------------------------------------
def sql(cfg, text, *werte):
    conn = psycopg2.connect(host=cfg.host, port=cfg.port, dbname=cfg.database, user=cfg.user, password=cfg.password)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute(text, werte)
        erg = cur.fetchall() if cur.description else None
    conn.close()
    return erg


def worker_ausfuehren(c, auftrag, kopf):
    v = Mandantenverzeichnis(os.environ["PACHT_STEUER_DSN"], os.environ["PACHT_APP_DB_USER"],
                             os.environ["PACHT_APP_DB_PASSWORT"])
    try:
        w, mand = Worker(v, name="test-worker", frist_s=1), v.mandant(c.kennung)
        w.ausfuehren(mand, w._naechster(mand))
    finally:
        v.schliessen()
    return c.get(f"/api/m/{c.kennung}/auftraege/{auftrag['id']}", headers=kopf).json()


def lesen(daten: bytes) -> dict[str, tuple[str, bytes]]:
    """Paketformat: PACHTPAKET1, dann Datensätze (4 Byte Kopflänge, Kopf-JSON, Inhalt) bis „ende“."""
    f = io.BytesIO(daten)
    assert f.read(12) == b"PACHTPAKET1\n"
    saetze = {}
    while True:
        kopf = json.loads(f.read(struct.unpack(">I", f.read(4))[0]))
        if kopf["n"] == "ende":
            assert f.read() == b""
            return saetze
        saetze[kopf["n"]] = (kopf["t"], f.read(kopf["l"]))


def herunterladen(c, m, paket_id, kopf=ALEX):
    info = c.get(f"{m}/aussendienst/pakete/{paket_id}", headers=kopf)
    assert info.status_code == 200, info.text
    i = info.json()
    daten = b"".join(c.get(f"{m}/aussendienst/pakete/{paket_id}/bloecke/{nr}", headers=kopf).content
                     for nr in range(i["bloecke"]))
    assert len(daten) == i["groesse"]
    return i, daten


def test_einstellungen(umgebung):
    c, m = umgebung
    e = c.get(f"{m}/aussendienst/einstellungen", headers=ANTON).json()
    assert e == {"gueltig_tage": 14, "max_mb": 500, "max_km2": 25.0, "max_vertraege": 500, "max_pakete_geraet": 3,
                 "fotos_je_auftrag": 50, "fotos_je_feststellung": 10, "foto_kante_px": 2048, "pin_min": 12, "sicherheit": "pin",
                 "kategorien": ["Bewirtschaftung", "Grenze/Fläche", "Schaden", "Auflagen", "Sonstiges"]}
    assert c.put(f"{m}/aussendienst/einstellungen", headers=MARIA, json={"gueltig_tage": 7}).status_code == 403
    r = c.put(f"{m}/aussendienst/einstellungen", headers=FRIDA, json={"gueltig_tage": 91})
    assert r.status_code == 422 and "zwischen 1 und 90" in r.json()["detail"]
    r = c.put(f"{m}/aussendienst/einstellungen", headers=FRIDA, json={"sicherheit": "mdm", "gueltig_tage": 7})
    assert r.status_code == 200 and r.json()["sicherheit"] == "mdm" and r.json()["gueltig_tage"] == 7
    r = c.put(f"{m}/aussendienst/einstellungen", headers=FRIDA, json={"kategorien": ["Zaun", " Zaun", "Weg", ""]})
    assert r.json()["kategorien"] == ["Zaun", "Weg"]
    assert c.put(f"{m}/aussendienst/einstellungen", headers=FRIDA, json={"kategorien": []}).status_code == 422
    assert c.put(f"{m}/aussendienst/einstellungen", headers=FRIDA, json={"fotos_je_feststellung": 51}).status_code == 422
    # PIN-Länge (#16): 6 bis 20 Ziffern
    assert c.put(f"{m}/aussendienst/einstellungen", headers=FRIDA, json={"pin_min": 5}).status_code == 422
    assert c.put(f"{m}/aussendienst/einstellungen", headers=FRIDA, json={"pin_min": 8}).json()["pin_min"] == 8
    c.put(f"{m}/aussendienst/einstellungen", headers=FRIDA, json={"sicherheit": "pin", "gueltig_tage": 14, "pin_min": 12})
    sql(c.cfg, "DELETE FROM pacht.einstellung WHERE schluessel = 'aussendienst.kategorien';")


def test_auftrag_umfang_und_grenzen(umgebung):
    c, m = umgebung
    assert c.get(f"{m}/aussendienst/auftraege", headers=ANTON).status_code == 403
    r = c.post(f"{m}/aussendienst/umfang", headers=ALEX,
               json={"art": "vertraege", "auswahl": {"nummern": ["PV-2024-001", "PV-0000-999"]}})
    assert r.status_code == 422 and "PV-0000-999" in r.json()["detail"]
    u = c.post(f"{m}/aussendienst/umfang", headers=ALEX, json={"art": "gebiet", "hintergrund": "basemap_grau",
               "auswahl": {"bbox": [405000, 5755000, 405200, 5755150]}}).json()
    # Flst. 101 mit Los 1a (PV-2024-001); Los 1b/2a auf 102 berühren den Rand x = 405200 → drei Verträge? nur berührt
    assert u["vertraege"] >= 1 and u["kacheln"] > 0 and u["km2"] > 0.1 and not u["probleme"], u
    # Obergrenze Fläche
    c.put(f"{m}/aussendienst/einstellungen", headers=FRIDA, json={"max_km2": 0.5})
    u = c.post(f"{m}/aussendienst/umfang", headers=ALEX, json={"art": "gebiet", "hintergrund": "",
               "auswahl": {"bbox": [404000, 5754000, 406000, 5756000]}}).json()
    assert any("km²" in p for p in u["probleme"]), u
    c.put(f"{m}/aussendienst/einstellungen", headers=FRIDA, json={"max_km2": 25})
    r = c.post(f"{m}/aussendienst/auftraege", headers=ALEX, json={"titel": "Begehung", "art": "vertraege",
               "auswahl": {"nummern": ["PV-2024-001"]}, "hintergrund": "esri_luftbild"})
    assert r.status_code == 422 and "basemap.de" in r.json()["detail"]


@pytest.fixture
def basemap_attrappe(monkeypatch):
    """Grundkarte ohne Netz: Kachelgitter wie basemap.de (AdV), jede Kachel ein kleines PNG."""
    from pachtserver import karte, kartendienste as kd

    stufen = [kd.Stufe(f"{z:02d}", karte.AUFLOESUNGEN[z], karte.URSPRUNG[0], karte.URSPRUNG[1], 256, 256, 2 ** z, 2 ** z)
              for z in range(karte.STUFEN)]
    gitter = kd.Kachelgitter("https://basemap.invalid/{TileMatrix}/{TileRow}/{TileCol}.png", False, stufen, "image/png",
                             "default", "DE_EPSG_25832_ADV")
    abrufe = []
    def frist_pruefen(frist):  # wie kartendienste.abrufen: monotone Endzeit in der Zukunft, keine Dauer
        assert frist > time.monotonic() + 1, frist

    monkeypatch.setattr(kd, "_gitter", lambda d, frist, frisch=False: frist_pruefen(frist) or gitter)
    monkeypatch.setattr(kd, "abrufen", lambda url, frist, bild=True, zwischenspeicher=True, streng=False: frist_pruefen(frist) or
                        abrufe.append(url) or b"\x89PNG\r\n\x1a\n" + url.encode())
    return abrufe


def test_paket_packen_herunterladen_widerrufen(umgebung, basemap_attrappe):
    c, m = umgebung
    a = c.post(f"{m}/aussendienst/auftraege", headers=ALEX, json={"titel": "Begehung Westacker", "termin": "2026-12-03",
               "art": "vertraege", "auswahl": {"nummern": ["PV-2024-001"]}, "hintergrund": "basemap_grau"})
    assert a.status_code == 201, a.text
    a = a.json()
    assert a["zustaendig_kennung"] == "a.aussen" and a["umfang"]["vertraege"] == 1 and a["umfang"]["kacheln"] > 0
    liste = c.get(f"{m}/aussendienst/auftraege", params={"nur_meine": True}, headers=ALEX).json()
    assert [x["id"] for x in liste] == [a["id"]] and liste[0]["paket"] is None
    assert c.get(f"{m}/aussendienst/auftraege", params={"nur_meine": True}, headers=MARIA).json() == []

    r = c.post(f"{m}/aussendienst/auftraege/{a['id']}/paket", headers=ALEX)
    assert r.status_code == 202, r.text
    paket_id = r.json()["paket_id"]
    # vor dem Packen: noch nicht fertig
    assert c.get(f"{m}/aussendienst/pakete/{paket_id}", headers=ALEX).status_code == 409
    job = worker_ausfuehren(c, r.json()["auftrag"], ALEX)
    assert job["status"] == "fertig", job
    assert job["ergebnis"]["vertraege"] == 1 and job["ergebnis"]["kacheln"] == len(basemap_attrappe) > 0

    # in der Datenbank verschlüsselt (#89): kein Klartext, kein Vertragsbezug in den Blöcken
    roh = b"".join(bytes(r[0]) for r in sql(c.cfg, "SELECT inhalt FROM pacht.aussendienst_paket_block "
                                                   "WHERE paket_id = %s ORDER BY nr;", paket_id))
    assert roh.startswith(b"\x00PVAG1\x00\x01") and b"PACHTPAKET1" not in roh and b"PV-2024-001" not in roh
    info, daten = herunterladen(c, m, paket_id)
    assert daten.startswith(b"PACHTPAKET1\n")
    saetze = lesen(daten)
    kopf = json.loads(saetze["kopf.json"][1])
    assert kopf["paket_id"] == paket_id and kopf["auftrag"]["titel"] == "Begehung Westacker"
    assert kopf["sicherheit"] == "pin" and kopf["hintergrund"]["quelle"].startswith("© basemap.de")
    assert kopf["erfassen"]["fotos_je_auftrag"] == 50 and "Schaden" in kopf["erfassen"]["kategorien"]
    assert kopf["kachelgitter"]["stufen"][0] == 6 and len(kopf["kachelgitter"]["aufloesungen"]) == 8
    d = json.loads(saetze["daten.json"][1])
    [v] = d["vertraege"]
    assert v["vertragsnummer"] == "PV-2024-001" and v["paechter"]["nachname_oder_firma"]
    assert "iban" not in v["paechter"] and "kassenzeichen_hkr" not in v["paechter"]
    assert "IBAN" not in daten.decode("latin-1").upper().replace("IBAN_", "")
    assert v["lose"] and all(lo["flurstuecke"] for lo in v["lose"])
    pf = json.loads(saetze["pachtflaechen.geojson"][1])
    assert {f["properties"]["vertragsnummer"] for f in pf["features"]} == {"PV-2024-001"}
    assert json.loads(saetze["flurstuecke.geojson"][1])["features"]
    kacheln = [n for n in saetze if n.startswith("k/")]
    assert len(kacheln) == job["ergebnis"]["kacheln"] and saetze[kacheln[0]][0] == "image/png"
    assert json.loads(saetze["index.json"][1])["inhalt"]["vertraege"] == 1
    assert list(saetze)[0] == "kopf.json" and list(saetze)[-1] == "index.json"

    # erhalten: Blöcke auf dem Server gelöscht, kein zweites Herunterladen
    assert c.post(f"{m}/aussendienst/pakete/{paket_id}/erhalten", headers=ALEX, json={"geraet": "Tablet 1"}).status_code == 200
    assert sql(c.cfg, "SELECT count(*) FROM pacht.aussendienst_paket_block WHERE paket_id = %s;", paket_id)[0][0] == 0
    assert c.get(f"{m}/aussendienst/pakete/{paket_id}", headers=ALEX).status_code == 409
    assert c.post(f"{m}/aussendienst/pakete/status", headers=ALEX, json={"ids": [paket_id, 999999]}).json() == {
        str(paket_id): "gueltig", "999999": "widerrufen"}
    # Ablauf und Widerruf
    sql(c.cfg, "UPDATE pacht.aussendienst_paket SET gueltig_bis = now() - interval '1 minute' WHERE id = %s;", paket_id)
    assert c.post(f"{m}/aussendienst/pakete/status", headers=ALEX, json={"ids": [paket_id]}).json() == {
        str(paket_id): "abgelaufen"}
    assert c.post(f"{m}/aussendienst/pakete/{paket_id}/widerrufen", headers=MARIA).status_code == 200
    assert c.post(f"{m}/aussendienst/pakete/status", headers=ALEX, json={"ids": [paket_id]}).json() == {
        str(paket_id): "widerrufen"}

    # ohne Hintergrund, aus einer Aufgabenliste; erledigen widerruft
    [(aufgabe,)] = sql(c.cfg, "SELECT id FROM pacht.aufgabe ORDER BY id LIMIT 1;") or [(None,)]
    if aufgabe:
        u = c.post(f"{m}/aussendienst/umfang", headers=ALEX, json={"art": "aufgabe", "auswahl": {"aufgabe_id": aufgabe}})
        assert u.status_code == 200, u.text
    assert c.post(f"{m}/aussendienst/auftraege/{a['id']}/erledigt", headers=ALEX).status_code == 204
    assert c.get(f"{m}/aussendienst/auftraege", headers=ALEX).json() == []
    assert c.post(f"{m}/aussendienst/auftraege/{a['id']}/paket", headers=ALEX).status_code == 422


# --- #400 Abgleich und Übernahme ----------------------------------------------------------------------------------
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 200 + b"\xff\xd9"


def test_abgleich_und_uebernahme(umgebung):
    c, m = umgebung
    cfg = c.cfg
    [(vid,)] = sql(cfg, "SELECT id FROM pacht.vertrag WHERE vertragsnummer = 'PV-2024-001';")
    [(los,)] = sql(cfg, "SELECT id FROM pacht.pacht_flaeche WHERE vertrag_id = %s AND aktiv ORDER BY id LIMIT 1;", vid)
    [(aufgabe,)] = sql(cfg, "INSERT INTO pacht.aufgabe (titel, vertrag_id, bezug) VALUES ('Kontrolle (Test)', %s, 'OHNE') RETURNING id;", vid)
    [(o1,)] = sql(cfg, "INSERT INTO pacht.aufgabe_objekt (aufgabe_id, vertrag_id, bezeichnung) VALUES (%s, %s, 'Zaun') RETURNING id;", aufgabe, vid)
    [(o2,)] = sql(cfg, "INSERT INTO pacht.aufgabe_objekt (aufgabe_id, pacht_flaeche_id, bezeichnung, erledigt, erledigt_am, erledigt_von) "
                       "VALUES (%s, %s, 'Graben', true, now(), 'Büro') RETURNING id;", aufgabe, los)
    start = sql(cfg, "SELECT coalesce(max(id), 0) FROM pacht.vorgang_aktion;")[0][0]
    a = c.post(f"{m}/aussendienst/auftraege", headers=ALEX, json={"titel": "Abgleich", "art": "vertraege",
               "auswahl": {"nummern": ["PV-2024-001"]}, "hintergrund": ""}).json()
    r = c.post(f"{m}/aussendienst/auftraege/{a['id']}/paket", headers=ALEX).json()
    paket = r["paket_id"]
    assert worker_ausfuehren(c, r["auftrag"], ALEX)["status"] == "fertig"
    url = f"{m}/aussendienst/pakete/{paket}/erfassungen"

    def senden(e, kopf=ALEX):
        return c.post(url, headers=kopf, json={"erfassung": {"fotos": [], "erstellt_am": "2026-12-01T09:30:00Z", **e},
                                               "geraet": "Android, Chrome"})

    fest = {"id": "11111111-1111-4111-8111-111111111111", "art": "feststellung", "kategorie": "Schaden",
            "text": "Wildschaden am Südrand", "vertrag_id": vid, "los_id": los, "punkt": [405100, 5755075],
            "genauigkeit": 8, "fotos": [{"id": "f1"}]}
    assert senden(fest, MARIA).status_code == 403  # nicht der eigene Auftrag
    r1 = senden(fest)
    assert r1.status_code == 200 and r1.json()["neu"] and r1.json()["status"] == "neu", r1.text
    nochmal = senden(fest).json()  # wiederholter Abgleich: nichts doppelt
    assert not nochmal["neu"] and nochmal["id"] == r1.json()["id"]
    fk = "22222222-2222-4222-8222-222222222222"
    rf = c.put(f"{m}/aussendienst/erfassungen/{fest['id']}/fotos/{fk}", headers=ALEX, content=JPEG,
               params={"aufgenommen_am": "2026-12-01T09:31:00Z", "x": 405100, "y": 5755075})
    assert rf.status_code == 200 and rf.json()["neu"], rf.text
    assert not c.put(f"{m}/aussendienst/erfassungen/{fest['id']}/fotos/{fk}", headers=ALEX, content=JPEG).json()["neu"]
    assert c.put(f"{m}/aussendienst/erfassungen/{fest['id']}/fotos/33333333-3333-4333-8333-333333333333",
                 headers=ALEX, content=b"PNG").status_code == 422

    # abgehakt: offener Eintrag direkt übernommen, schon erledigter → Hinweis im Eingang
    r = senden({"id": "44444444-4444-4444-8444-444444444444", "art": "aufgabe_objekt", "aufgabe_id": aufgabe,
                "objekt_id": o1, "vertrag_id": vid, "erledigt": True, "text": "zwei Pfähle locker"})
    assert r.json()["status"] == "uebernommen", r.text
    assert sql(cfg, "SELECT erledigt, notiz, erledigt_von FROM pacht.aufgabe_objekt WHERE id = %s;", o1)[0] == (
        True, "zwei Pfähle locker", "Alex Außendienst (a.aussen)")
    r = senden({"id": "55555555-5555-4555-8555-555555555555", "art": "aufgabe_objekt", "aufgabe_id": aufgabe,
                "objekt_id": o2, "vertrag_id": vid, "erledigt": True, "text": ""})
    assert r.json()["status"] == "neu" and "schon abgehakt" in r.json()["hinweis"]

    # Flächenvorschlag: Los seit dem Paketstand geändert → Konflikt
    paketstand = {"type": "Polygon", "coordinates": [[[405000, 5755000], [405190, 5755000], [405190, 5755150],
                                                      [405000, 5755150], [405000, 5755000]]]}
    vorschlag = {"type": "Polygon", "coordinates": [[[405010, 5755010], [405180, 5755010], [405180, 5755140],
                                                     [405010, 5755140], [405010, 5755010]]]}
    rv = senden({"id": "66666666-6666-4666-8666-666666666666", "art": "flaeche", "vertrag_id": vid, "los_id": los,
                 "geometrie": vorschlag, "geometrie_paket": paketstand, "flaeche_m2": 22100, "text": "bewirtschaftet"})
    notiz = senden({"id": "77777777-7777-4777-8777-777777777777", "art": "notiz", "vertrag_id": vid,
                    "text": "Pächter angetroffen"}).json()["id"]

    assert c.get(f"{m}/aussendienst/eingang/anzahl", headers=MARIA).json() == {"neu": 4}
    assert c.get(f"{m}/aussendienst/eingang", headers=ANTON).status_code == 403
    ein = c.get(f"{m}/aussendienst/eingang", headers=MARIA).json()
    assert {x["art"] for x in ein} == {"feststellung", "aufgabe_objekt", "flaeche", "notiz"}
    f = c.get(f"{m}/aussendienst/erfassungen/{rv.json()['id']}", headers=MARIA).json()
    assert any("seit dem Stand des Pakets geändert" in k for k in f["konflikte"]), f["konflikte"]
    assert f["geometrie_heute"] and f["geometrie_paket"] and f["flurstuecke"][0]["nr"] == "101"
    fe = c.get(f"{m}/aussendienst/erfassungen/{r1.json()['id']}", headers=MARIA).json()
    assert len(fe["fotos"]) == 1 and fe["fotos_erwartet"] == 1
    assert c.get(f"{m}/aussendienst/fotos/{fe['fotos'][0]['id']}", headers=MARIA).content == JPEG

    # Übernahme: nur mit „bearbeiten“; Feststellung → Vorgangsakte und Foto am Vertrag
    u = f"{m}/aussendienst/erfassungen/{r1.json()['id']}/uebernehmen"
    assert c.post(u, headers=ALEX, json={"aktion": "vorgang"}).status_code == 403
    assert c.post(u, headers=MARIA, json={"aktion": "erledigen"}).status_code == 422
    r = c.post(u, headers=MARIA, json={"aktion": "vorgang", "daten": {"fotos_zum_vertrag": [fe["fotos"][0]["id"]]}})
    assert r.status_code == 200 and r.json()["status"] == "uebernommen", r.text
    assert "Foto(s) am Vertrag" in r.json()["ergebnis"]
    assert c.post(u, headers=MARIA, json={"aktion": "vorgang"}).status_code == 409
    assert sql(cfg, "SELECT count(*) FROM pacht.dokument WHERE vertrag_id = %s AND titel LIKE 'Foto Außendienst%%';", vid)[0][0] == 1
    # Notiz → neue Aufgabe geht nicht; „vorgang“ geht; Hinweis-Eintrag verwerfen nur mit Grund
    assert c.post(f"{m}/aussendienst/erfassungen/{notiz}/uebernehmen", headers=MARIA, json={"aktion": "aufgabe"}).status_code == 422
    assert c.post(f"{m}/aussendienst/erfassungen/{notiz}/uebernehmen", headers=MARIA, json={"aktion": "vorgang"}).status_code == 200
    hin = next(x for x in ein if x["art"] == "aufgabe_objekt")["id"]
    assert c.post(f"{m}/aussendienst/erfassungen/{hin}/verwerfen", headers=MARIA, json={"grund": " "}).status_code == 422
    assert c.post(f"{m}/aussendienst/erfassungen/{hin}/verwerfen", headers=MARIA,
                  json={"grund": "im Büro schon erledigt"}).json()["status"] == "verworfen"
    # Flächenvorschlag: Ergebnis aus der Bearbeitung vermerken
    r = c.post(f"{m}/aussendienst/erfassungen/{rv.json()['id']}/uebernehmen", headers=MARIA,
               json={"aktion": "flaeche", "daten": {"ergebnis": "Umriss von Los 1a angepasst"}})
    assert r.json()["ergebnis"] == "Umriss von Los 1a angepasst"
    assert c.get(f"{m}/aussendienst/eingang/anzahl", headers=MARIA).json() == {"neu": 0}
    assert len(c.get(f"{m}/aussendienst/eingang", params={"status": "erledigt"}, headers=MARIA).json()) == 5

    # Vorgangsakte: Erfassungen mit Quelle „Web-Außendienst (offline)“, Übernahmen; Kette gültig
    aktionen = sql(cfg, "SELECT aktion, quelle FROM pacht.vorgang_aktion WHERE id > %s ORDER BY id;", start)
    arten = [x for x, _ in aktionen]
    assert arten.count("AUSSENDIENST_ERFASST") == 5 and "AUSSENDIENST_VERMERK" in arten
    assert "AUSSENDIENST_UEBERNOMMEN" in arten and "AUSSENDIENST_VERWORFEN" in arten
    assert all(q == "Web-Außendienst (offline)" for a_, q in aktionen if a_ == "AUSSENDIENST_ERFASST")
    assert sql(cfg, "SELECT count(*) FROM pacht.fn_vorgang_pruefen();")[0][0] == 0
    sql(cfg, "DELETE FROM pacht.aufgabe WHERE id = %s;", aufgabe)


def test_nur_eigene_pakete_und_nur_ihr_umfang(umgebung):
    """Sicherheit #16: andere Außendienstkräfte laden und steuern fremde Pakete nicht; Erfassungen verweisen nur auf
    Verträge und Aufgaben des Pakets."""
    c, m = umgebung
    cfg = c.cfg
    [(eigen,)] = sql(cfg, "SELECT id FROM pacht.vertrag WHERE vertragsnummer = 'PV-2024-001';")
    [(fremd,)] = sql(cfg, "SELECT id FROM pacht.vertrag WHERE vertragsnummer = 'PV-2025-002';")
    [(fremd_los,)] = sql(cfg, "SELECT id FROM pacht.pacht_flaeche WHERE vertrag_id = %s AND aktiv LIMIT 1;", fremd)
    [(aufg,)] = sql(cfg, "INSERT INTO pacht.aufgabe (titel, vertrag_id, bezug) VALUES ('Fremd (Test)', %s, 'OHNE') "
                         "RETURNING id;", fremd)
    [(obj,)] = sql(cfg, "INSERT INTO pacht.aufgabe_objekt (aufgabe_id, vertrag_id, bezeichnung) VALUES (%s, %s, 'Tor') "
                        "RETURNING id;", aufg, fremd)
    start = sql(cfg, "SELECT coalesce(max(id), 0) FROM pacht.vorgang_aktion;")[0][0]
    a = c.post(f"{m}/aussendienst/auftraege", headers=ALEX, json={"titel": "Nur PV-2024-001", "art": "vertraege",
               "auswahl": {"nummern": ["PV-2024-001"]}, "hintergrund": ""}).json()
    assert c.post(f"{m}/aussendienst/auftraege/{a['id']}/paket", headers=BERTA).status_code == 403
    r = c.post(f"{m}/aussendienst/auftraege/{a['id']}/paket", headers=ALEX).json()
    paket = r["paket_id"]
    assert worker_ausfuehren(c, r["auftrag"], ALEX)["status"] == "fertig"
    # laden nur die Beteiligten – auch nicht der Innendienst (das Paket gehört auf das Gerät der zuständigen Person)
    for kopf in (BERTA, MARIA):
        assert c.get(f"{m}/aussendienst/pakete/{paket}", headers=kopf).status_code == 403
        assert c.get(f"{m}/aussendienst/pakete/{paket}/bloecke/0", headers=kopf).status_code == 403
        assert c.post(f"{m}/aussendienst/pakete/{paket}/erhalten", headers=kopf, json={"geraet": "x"}).status_code == 403
    assert c.post(f"{m}/aussendienst/pakete/{paket}/widerrufen", headers=BERTA).status_code == 403
    assert c.post(f"{m}/aussendienst/auftraege/{a['id']}/erledigt", headers=BERTA).status_code == 403
    assert c.get(f"{m}/aussendienst/pakete/{paket}", headers=ALEX).status_code == 200

    def senden(e):
        return c.post(f"{m}/aussendienst/pakete/{paket}/erfassungen", headers=ALEX,
                      json={"erfassung": {"fotos": [], "erstellt_am": "2026-12-01T09:30:00Z", **e}, "geraet": "Test"})

    r = senden({"id": "a1111111-1111-4111-8111-111111111111", "art": "notiz", "vertrag_id": fremd,
                "los_id": fremd_los, "text": "frei erfundener Eintrag"})
    assert r.status_code == 200 and "gehört nicht zum Paket" in r.json()["hinweis"], r.text
    assert sql(cfg, "SELECT vertrag_id, pacht_flaeche_id FROM pacht.aussendienst_erfassung WHERE id = %s;",
               r.json()["id"])[0] == (None, None)
    r = senden({"id": "a2222222-2222-4222-8222-222222222222", "art": "aufgabe_objekt", "aufgabe_id": aufg,
                "objekt_id": obj, "erledigt": True, "text": ""})
    assert r.json()["status"] == "neu" and "Aufgabe gehört nicht zum Paket" in r.json()["hinweis"], r.text
    assert sql(cfg, "SELECT erledigt FROM pacht.aufgabe_objekt WHERE id = %s;", obj)[0][0] is False
    r = senden({"id": "a3333333-3333-4333-8333-333333333333", "art": "notiz", "vertrag_id": eigen, "text": "passt"})
    assert r.json()["hinweis"] is None
    # kein Vorgangseintrag am fremden Vertrag
    assert sql(cfg, "SELECT count(*) FROM pacht.vorgang_aktion a JOIN pacht.vorgang v ON v.id = a.vorgang_id "
                    "WHERE a.id > %s AND v.objekt_art = 'VERTRAG' AND v.objekt_schluessel = %s;", start, str(fremd))[0][0] == 0
    assert c.post(f"{m}/aussendienst/pakete/{paket}/widerrufen", headers=MARIA).status_code == 200  # Innendienst
    sql(cfg, "DELETE FROM pacht.aufgabe WHERE id = %s;", aufg)


def test_bildart():
    """Fotos als JPEG, auf Geräten ohne JPEG-Ausgabe als PNG (#401); alles andere nicht"""
    from pachtserver.aussendienst import bildart
    assert bildart(JPEG) == "jpg"
    assert bildart(b"\x89PNG\r\n\x1a\n" + b"\x00" * 20) == "png"
    assert bildart(b"PNG") is None and bildart(b"GIF89a") is None and bildart(b"") is None
