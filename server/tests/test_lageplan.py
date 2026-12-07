"""
Lageplan ohne QGIS (#339): Umbruch und Verkleinerung langer Beschriftungen, Vorschau als SVG/PNG/PDF, Ersteller,
Einstellungen „Flurstücke“ und Logo, Ablage am Vertrag – auf einem Wegwerf-Mandanten (Demobestand Musterstadt).
"""
import base64
import dataclasses
import io
import json

import psycopg2
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from pachtserver import lageplan as lp
from pachtserver.config import Einstellungen
from pachtserver.main import create_app

import tokens
import wegwerf

MARIA = tokens.kopf()
ANTON = tokens.kopf(benutzer="a.auskunft", name="Anton Auskunft", rollen=("auskunft",))
NR = "PV-2024-001"


# --- ohne Datenbank -------------------------------------------------------------------------------------------
def test_umbrechen_und_verkleinern():
    # passt: eine Zeile, Größe bleibt
    assert lp.umbrechen("Los 1a", 8, 40, True) == (["Los 1a"], 8)
    # zu breit: an Leerzeichen umbrochen, geschützte Leerzeichen bleiben beisammen
    zeilen, pt = lp.umbrechen("Los 7 - Wiese am langen Graben Nord", 8, 30, True, min_pt=6)
    assert len(zeilen) > 1 and pt == 8 and "Graben Nord" in " ".join(zeilen)
    assert all(lp.breite_mm(z, pt, True) <= 30 for z in zeilen)
    # zu viele Zeilen: erst verkleinern …
    lang = "Los 12 - Streuobstwiese hinter dem alten Sportplatz an der Kreisstraße"
    zeilen, pt = lp.umbrechen(lang, 8, 35, True, min_pt=6, max_zeilen=2)
    assert len(zeilen) <= 2 and 6 <= pt < 8 and all(lp.breite_mm(z, pt, True) <= 35 for z in zeilen)
    # … und wenn auch die kleinste Größe nicht reicht, die letzte Zeile mit „…“ kürzen
    zeilen, pt = lp.umbrechen(lang * 3, 8, 30, True, min_pt=6, max_zeilen=2)
    assert len(zeilen) == 2 and pt == 6 and zeilen[-1].endswith("…")
    assert all(lp.breite_mm(z, pt, True) <= 30 + 1e-6 for z in zeilen)
    # ein einzelnes zu breites Wort wird nach „-“ getrennt
    zeilen, _ = lp.umbrechen("Gemarkung-Musterstadt-Nord-Ost", 8, 25, False, min_pt=8)
    assert zeilen[0].endswith("-") and len(zeilen) > 1
    # Titel: erst verkleinern, nur wenn das nicht reicht, umbrechen
    titel = "Lageplan zum Pachtvertrag PV-2024-001"
    assert lp.umbrechen(titel, 9, 72, True, min_pt=7, max_zeilen=2, einzeilig_bis=8)[0] == [titel]
    assert len(lp.umbrechen(titel + "-Nachtrag-2", 9, 72, True, min_pt=7, max_zeilen=2, einzeilig_bis=8)[0]) == 2


def test_textblock_passt_in_die_hoehe():
    absaetze = ["Gemarkung: Musterstadt-Nord", "\n".join(f"Los {i} - Acker am Weg, Fläche: 1234 m²" for i in range(6)),
                "Pachtvertrag: PV-1", "Ersteller: –", "Datum: 28.11.2026"]
    zeilen, pt = lp.textblock(absaetze, 7, 86, 34, 5.5)
    assert pt == 7 and len(zeilen) == 10
    zeilen, pt = lp.textblock(absaetze * 2, 7, 86, 34, 5.5)
    assert pt < 7 and len(zeilen) * pt * lp.PT * lp.ZEILE <= 34 + 1e-6
    zeilen, pt = lp.textblock(absaetze * 4, 7, 86, 34, 5.5)
    assert pt == 5.5 and zeilen[-1] == "…" and len(zeilen) * pt * lp.PT * lp.ZEILE <= 34 + 1e-6


def test_logo_groesse():
    puffer = io.BytesIO()
    Image.new("RGB", (300, 100), "white").save(puffer, format="PNG")
    assert lp.logo_groesse(puffer.getvalue(), "png") == (300.0, 100.0)
    assert lp.logo_groesse(b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 80"/>', "svg") == (40.0, 80.0)
    assert lp.logo_groesse(b'<svg width="20" height="10"/>', "svg") == (20.0, 10.0)
    assert lp.logo_groesse(b"kaputt", "png") is None


# --- mit Datenbank -------------------------------------------------------------------------------------------
@pytest.fixture(scope="module")
def umgebung():
    if not wegwerf.VORHANDEN:
        pytest.skip("keine Eigentümer-Zugangsdaten (PACHT_ADMIN_*)")
    with wegwerf.wegwerf_mandant() as (kennung, cfg):
        e = dataclasses.replace(Einstellungen.aus_umgebung(), umgebung="test")
        with TestClient(create_app(e, anmeldung=tokens.anmeldung())) as c:
            yield c, f"/api/m/{kennung}", cfg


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


def test_vorschau_und_rechte(umgebung):
    c, m, _ = umgebung
    assert c.get(f"{m}/vertraege/{NR}/lageplan", headers=ANTON).status_code == 403  # Auskunft druckt nicht
    u = c.get(f"{m}/vertraege/{NR}/lageplan", headers=MARIA).json()
    assert (u["inhalt"], u["uebersicht"], u["logo"]) == ("PACHTFLAECHEN", True, False)
    [b] = u["blaetter"]
    assert (b["nr"], b["format"], b["massstab_text"]) == (1, "quer", "1:2.000") and len(b["eintraege"]) == 2
    assert u["ersteller"] == [] and u["ersteller_id"] is None and u["ersteller_ersatz"] == "Maria Muster"
    assert u["vorhanden"] == []

    r = c.get(f"{m}/vertraege/{NR}/lageplan/blatt/1.svg", headers=MARIA)
    assert r.status_code == 200 and r.headers["content-type"].startswith("image/svg+xml")
    svg = r.text
    for teil in ("Lageplan zum Pachtvertrag PV-2024-001", "Maßstab 1:2.000", "Ersteller: Maria Muster",
                 "Los 1a - Westacker (Flst. 101 ganz)", "Flst. 104", "2,25 ha", "Gemarkung: Musterstadt-Nord"):
        assert teil in svg, teil
    assert c.get(f"{m}/vertraege/{NR}/lageplan/blatt/1.png", headers=MARIA).content[:8] == b"\x89PNG\r\n\x1a\n"
    assert c.get(f"{m}/vertraege/{NR}/lageplan/blatt/1.pdf", headers=MARIA).content[:5] == b"%PDF-"
    assert c.get(f"{m}/vertraege/{NR}/lageplan.pdf", headers=MARIA).content[:5] == b"%PDF-"
    assert c.get(f"{m}/vertraege/{NR}/lageplan/blatt/2.svg", headers=MARIA).status_code == 404
    assert c.get(f"{m}/vertraege/{NR}/lageplan/blatt/1.gif", headers=MARIA).status_code == 404
    assert c.get(f"{m}/vertraege/PV-0000-000/lageplan", headers=MARIA).status_code == 404


def test_ersteller_einstellungen_und_umbruch(umgebung):
    c, m, cfg = umgebung
    [(standard,)] = sql(cfg, "INSERT INTO pacht.ersteller (name, dienststelle, ist_standard) "
                             "VALUES ('Erika Beispiel', 'Liegenschaftsamt', TRUE) RETURNING id;")
    [(eigen,)] = sql(cfg, "INSERT INTO pacht.ersteller (name, dienststelle, anmeldename) "
                          "VALUES ('Maria Muster', 'Bauamt', 'M.Muster') RETURNING id;")
    try:
        u = c.get(f"{m}/vertraege/{NR}/lageplan", headers=MARIA).json()
        assert u["ersteller_id"] == eigen  # Anmeldename vor Standard
        assert "Ersteller: Maria Muster, Bauamt" in c.get(f"{m}/vertraege/{NR}/lageplan/blatt/1.svg",
                                                          headers=MARIA).text
        svg = c.get(f"{m}/vertraege/{NR}/lageplan/blatt/1.svg?ersteller_id={standard}", headers=MARIA).text
        assert "Ersteller: Erika Beispiel, Liegenschaftsamt" in svg
        assert c.get(f"{m}/vertraege/{NR}/lageplan/blatt/1.svg?ersteller_id=999999",
                     headers=MARIA).status_code == 422

        # Einstellung „Flurstücke“: Umriss und Textblock nach Flurstücken, Gliederung der Teilflächen
        sql(cfg, "INSERT INTO pacht.einstellung (schluessel, wert) VALUES ('lageplan.inhalt', 'FLURSTUECKE') "
                 "ON CONFLICT (schluessel) DO UPDATE SET wert = EXCLUDED.wert;")
        u = c.get(f"{m}/vertraege/{NR}/lageplan", headers=MARIA).json()
        assert u["inhalt"] == "FLURSTUECKE" and u["blaetter"][0]["eintraege"] == ["Flst. 101", "Flst. 102"]
        svg = c.get(f"{m}/vertraege/{NR}/lageplan/blatt/1.svg", headers=MARIA).text
        assert "Flur 3, Flst. 101, Fläche: 30000 m²" in svg and ">TF 1<" in svg and ">TF 2<" in svg

        # Logo: eine Logozeile über dem Schriftfeld, das Bild darin
        puffer = io.BytesIO()
        Image.new("RGB", (300, 100), (20, 60, 120)).save(puffer, format="PNG")
        logo = json.dumps({"name": "logo.png", "endung": "png",
                           "daten": base64.b64encode(puffer.getvalue()).decode("ascii")})
        sql(cfg, "INSERT INTO pacht.einstellung (schluessel, wert) VALUES ('lageplan.logo', %s), "
                 "('lageplan.inhalt', 'PACHTFLAECHEN'), ('lageplan.uebersicht', '0') "
                 "ON CONFLICT (schluessel) DO UPDATE SET wert = EXCLUDED.wert;", logo)
        u = c.get(f"{m}/vertraege/{NR}/lageplan", headers=MARIA).json()
        assert u["logo"] and not u["uebersicht"]
        svg = c.get(f"{m}/vertraege/{NR}/lageplan/blatt/1.svg", headers=MARIA).text
        assert svg.count("<image ") == 1 and "data:image/png;base64," in svg

        # lange Los-Bezeichnung: umbrochen statt über die Fläche hinaus
        lang = "Los 1a - Westacker am alten Feldweg hinter der Kläranlage bis zum Waldrand (Flst. 101 ganz)"
        sql(cfg, "UPDATE pacht.pacht_flaeche SET los_bezeichnung = %s WHERE id = 1;", lang)
        svg = c.get(f"{m}/vertraege/{NR}/lageplan/blatt/1.svg", headers=MARIA).text
        assert lang not in svg and "Los 1a - Westacker am alten Feldweg" in svg
    finally:
        sql(cfg, "UPDATE pacht.pacht_flaeche SET los_bezeichnung = 'Los 1a - Westacker (Flst. 101 ganz)' "
                 "WHERE id = 1;")
        sql(cfg, "DELETE FROM pacht.einstellung WHERE schluessel LIKE 'lageplan.%%';")
        sql(cfg, "DELETE FROM pacht.ersteller;")


def test_ablegen(umgebung):
    c, m, cfg = umgebung
    assert c.post(f"{m}/vertraege/{NR}/lageplan", headers=ANTON, json={}).status_code == 403
    for _ in range(2):  # ersetzt den vorhandenen Lageplan
        r = c.post(f"{m}/vertraege/{NR}/lageplan", headers=MARIA, json={})
        assert r.status_code == 201, r.text
        assert r.json()["blaetter"] == 1 and r.json()["dokumente"][0]["titel"] == "Lageplan PV-2024-001"
    zeilen = sql(cfg, "SELECT d.mime_type, d.ersteller, d.metadaten, d.blatt_nr FROM pacht.dokument d "
                      "JOIN pacht.vertrag v ON v.id = d.vertrag_id "
                      "WHERE v.vertragsnummer = %s AND d.dokument_art_code = 'LAGEPLAN';", NR)
    [(mime, ersteller, meta, blatt)] = zeilen
    assert (mime, ersteller, blatt) == ("image/svg+xml", "Maria Muster", 1)
    assert meta["renderer"] == "web" and meta["massstab"] == 2000 and len(meta["pachtflaechen"]) == 2
    u = c.get(f"{m}/vertraege/{NR}/lageplan", headers=MARIA).json()
    assert [d["titel"] for d in u["vorhanden"]] == ["Lageplan PV-2024-001"]
    # das abgelegte Blatt lässt sich wie jedes Dokument öffnen
    inhalt = c.get(f"{m}/dokumente/{r.json()['dokumente'][0]['id']}/inhalt", headers=ANTON)
    assert inhalt.status_code == 200 and b"Lageplan zum Pachtvertrag PV-2024-001" in inhalt.content
