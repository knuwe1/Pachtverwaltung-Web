"""
Lasttest-Grundlage (Prüfauftrag #274): synthetischer Bestand in der Größe der Pilotkommune, 20 gleichzeitige Benutzer.

    make web-lasttest

1. Legt eine Wegwerf-Datenbank an (Migrationen), füllt sie mit erfundenen Daten: 8.500 Flurstücke, 400 Pächter,
   1.000 Verträge, ~1.300 Pachtflächen (Trigger rechnen Fläche, Pachtzins und Flurstücksbezüge wie im Betrieb).
2. Misst Datenbankabfragen, die Phase 1 braucht: Vertragsliste, Vektorkachel der Flurstücke (ST_AsMVT, EPSG:25832).
3. Startet die API mit Test-Anmeldung (1 und 4 Prozesse) und lässt 20 Benutzer 30 s lang lesen – Vertragsliste
   als große Seite (500) und seitenweise (50), mit 2 s Denkpause sowie als Überlast ohne Pause (#283).
4. Abnahme Phase 1 (#290), API mit 4 Prozessen: 20 Benutzer klicken mit 2 s Denkpause durch alle Ansichten der
   Auskunft (Listen, Details mit Reitern, Suche, Karte, Aufgaben, Auswertungen, Journal); Ziel: jede unter 1 s
   (95 %). Dazu: Änderung über den Schreibweg des Plugins (DatabaseManager + PachtRepository.save_vertrag) bis zur
   Meldung im Ereignisstrom /aenderungen.
5. Räumt auf (Mandant aus der Steuerdatenbank, Datenbank gelöscht).

5. Abnahme Phase 2 (#313), API mit 4 Prozessen: dieselben 20 Benutzer lesen und schreiben abwechselnd – Pächter
   ändern (mit Version), Kopfdaten des eigenen Vertrags ändern, Dokument hochladen – mit 2 s Denkpause; Ziel: Lesen
   und Schreiben unter 1 s (95 %), keine Fehler, Prüfkette danach gültig.

    make web-lasttest                   # alles
    make web-lasttest ARGS=--abnahme    # nur Schritt 4
    make web-lasttest ARGS=--abnahme2   # nur Schritt 5
    make web-lasttest ARGS=--abnahme3   # nur Schritt 6
    make web-lasttest ARGS=--abnahme4   # nur Schritt 7

6. Abnahme Phase 3 (#343), API mit 4 Prozessen: 20 Benutzer bearbeiten je eine eigene Pachtfläche – Kacheln der
   Arbeitsstufe, Ausschnitt zum Fangen, Prüfung vor dem Speichern (Probelauf über die Trigger), Umriss speichern –
   und lassen zwischendurch die Lageplan-Vorschau erzeugen; 2 s Denkpause. Ziel: Bearbeiten 95 % unter 1 s,
   Lageplan-Vorschau 95 % unter 5 s, keine Fehler, Prüfkette danach gültig.

7. Abnahme Phase 4 (#375), API mit 4 Prozessen und einem Worker: Hintergrundaufgaben mit großen Dateien, während
   20 Benutzer mit 2 s Denkpause lesen – Sicherung des ganzen Bestands erstellen, prüfen und auf demselben Mandanten
   wieder einspielen (Rundlauf), Excel-Prüflauf mit 1.000 Zeilen, NAS-Prüflauf und -Import des ganzen ALKIS-Bestands
   (8.500 Flurstücke), Statistikbericht mit allen Auswertungen, räumliche Abfrage mit einem Gebiet aus 500 Teilen.
   Ziel: jede Aufgabe fertig (ohne Fehler) und unter 5 min, Lesen weiter 95 % unter 1 s, Bestand nach dem Rundlauf
   gleich, Prüfkette gültig. Ausnahme „ersetzen“: der Bestand wird in einer Transaktion getauscht, Leser warten auf
   die Sperren (kein Fehler, kein halber Bestand) – höchstens so lange, wie das Ersetzen dauert.
"""
from __future__ import annotations

import asyncio
import os
import statistics
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

import httpx
import psycopg2
from cryptography.hazmat.primitives import serialization

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))

import tokens  # noqa: E402
from pachtkern.db import DbConfig  # noqa: E402
from pachtserver import migration  # noqa: E402

FLURSTUECKE, PAECHTER, VERTRAEGE = 8500, 400, 1000
BENUTZER, DAUER_S, PORT = 20, 30, 8099
HOST = os.environ["PACHT_STEUER_HOST"]
ADMIN, ADMIN_PW = os.environ["PACHT_ADMIN_USER"], os.environ["PACHT_ADMIN_PASSWORT"]

BESTAND_SQL = f"""
SELECT set_config('pacht.vorgang', 'aus', false);
INSERT INTO public.ax_gemarkung (gml_id, beginnt, land, gemarkungsnummer, bezeichnung)
VALUES ('DE_GEM_05_009999', '2015-01-01T00:00:00Z', '05', '9999', 'Lastdorf') ON CONFLICT DO NOTHING;
INSERT INTO public.ax_flurstueck (gml_id, beginnt, land, gemarkungsnummer, flurnummer, zaehler, flurstueckskennzeichen,
                                  amtlicheflaeche, zeitpunktderentstehung, istgebucht, wkb_geometry)
SELECT 'DELAST' || lpad(n::text, 10, '0'), '2018-01-01T00:00:00Z', '05', '9999', 1 + n / 1000, n,
       '059999' || lpad((1 + n / 1000)::text, 3, '0') || lpad(n::text, 5, '0') || '______', 3600, '2018-01-01',
       'DE_BST_LAST', ST_Multi(ST_MakeEnvelope(500000 + (n % 100) * 60, 5400000 + (n / 100) * 60,
                                               500060 + (n % 100) * 60, 5400060 + (n / 100) * 60, 25832))
FROM generate_series(0, {FLURSTUECKE - 1}) AS n;
INSERT INTO pacht.partei (partei_nr, nachname_oder_firma, vorname, ort)
SELECT 'LT-P-' || n, 'Lastpächter ' || n, 'Erika', 'Lastdorf' FROM generate_series(1, {PAECHTER}) AS n;
INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, vertragsart, status, pachtbeginn, pachtende)
SELECT 'LT-' || lpad(n::text, 5, '0'), (SELECT id FROM pacht.partei WHERE partei_nr = 'LT-P-' || (1 + n % {PAECHTER})),
       'LANDPACHT', 'AKTIV', DATE '2024-10-01', DATE '2030-09-30'
FROM generate_series(1, {VERTRAEGE}) AS n;
-- je Vertrag ein ganzes Flurstück, jeder dritte eine zusätzliche Teilfläche
INSERT INTO pacht.pacht_flaeche (vertrag_id, los_bezeichnung, nutzungsart_code, berechnungsmodus, preis_pro_einheit_eur, geom)
SELECT v.id, 'Los ' || v.id || 'a', 'ACKER', 'HEKTARPREIS', 380,
       (SELECT wkb_geometry FROM public.ax_flurstueck WHERE gml_id = 'DELAST' || lpad((v.id * 7 % {FLURSTUECKE})::text, 10, '0'))
FROM pacht.vertrag v;
INSERT INTO pacht.pacht_flaeche (vertrag_id, los_bezeichnung, nutzungsart_code, berechnungsmodus, preis_pro_einheit_eur, geom)
SELECT v.id, 'Los ' || v.id || 'b', 'GRUENLAND', 'HEKTARPREIS', 200,
       ST_Multi(ST_Buffer((SELECT ST_Centroid(wkb_geometry) FROM public.ax_flurstueck
                           WHERE gml_id = 'DELAST' || lpad(((v.id * 7 + 1) % {FLURSTUECKE})::text, 10, '0')), 20))
FROM pacht.vertrag v WHERE v.id % 3 = 0;
ANALYZE;
"""

#: Vektorkachel in EPSG:25832 – ganze Gemarkung (Übersicht) und ein 1-km-Ausschnitt (Arbeitsmaßstab)
KACHEL_SQL = """
SELECT length(ST_AsMVT(t, 'flurstuecke', 4096, 'geom')) AS bytes, count(*) AS n FROM (
    SELECT gml_id, flurstueckskennzeichen,
           ST_AsMVTGeom(wkb_geometry, ST_MakeEnvelope(%s, %s, %s, %s, 25832), 4096, 64, true) AS geom
    FROM public.ax_flurstueck
    WHERE endet IS NULL AND wkb_geometry && ST_MakeEnvelope(%s, %s, %s, %s, 25832)) t;
"""


def admin(db: str):
    conn = psycopg2.connect(host=HOST, dbname=db, user=ADMIN, password=ADMIN_PW)
    conn.autocommit = True
    return conn


def zeit(conn, sql, werte=None, wdh=5) -> tuple[float, object]:
    dauer = []
    for _ in range(wdh):
        t = time.perf_counter()
        with conn.cursor() as cur:
            cur.execute(sql, werte)
            erg = cur.fetchone()
        dauer.append((time.perf_counter() - t) * 1000)
    return statistics.median(dauer), erg


async def last(basis: str, kopf: dict, pfade: list[str], pause_s: float = 0.0, dauer_s: int = DAUER_S) -> dict:
    werte: dict[str, list[float]] = {p: [] for p in pfade}
    fehler = 0
    ende = time.monotonic() + dauer_s

    async def benutzer(nr: int):
        nonlocal fehler
        async with httpx.AsyncClient(base_url=basis, headers=kopf, timeout=30) as c:
            i = nr
            while time.monotonic() < ende:
                pfad = pfade[i % len(pfade)]
                i += 1
                t = time.perf_counter()
                r = await c.get(pfad)
                werte[pfad].append((time.perf_counter() - t) * 1000)
                if r.status_code != 200:
                    fehler += 1
                if pause_s:
                    await asyncio.sleep(pause_s)  # Denkpause zwischen zwei Klicks

    await asyncio.gather(*(benutzer(n) for n in range(BENUTZER)))
    return {"werte": werte, "fehler": fehler}


ZIEL_MS = 1000
ABNAHME_S = 60
#: Vorgänge wie im Betrieb: jeder Vertrag und Pächter einmal geändert (Journal, Akten, Prüfkette gefüllt)
VORGAENGE_SQL = """
SELECT set_config('pacht.quelle', 'Lasttest', false);
UPDATE pacht.vertrag SET aktenzeichen = 'AZ-LT-' || id;
UPDATE pacht.partei SET telefon = '0000-' || id WHERE partei_nr LIKE 'LT-P-%';
"""


def abnahme_pfade() -> list[tuple[str, str]]:
    """(Ansicht, Pfad) – je Bereich, was ein Klick in der Oberfläche lädt."""
    from pachtserver import karte

    def kachel(z: int, x: float, y: float) -> str:
        breite = karte.KACHEL_PX * karte.AUFLOESUNGEN[z]
        return f"{z}/{int((x - karte.URSPRUNG[0]) // breite)}/{int((karte.URSPRUNG[1] - y) // breite)}"

    return [
        ("Vertragsliste", "/vertraege?groesse=50"),
        ("Vertragsliste gesucht", "/vertraege?groesse=50&suche=Lastpächter%2012"),
        ("Vertrag Übersicht", "/vertraege/LT-00123"),
        ("Vertrag Pachtflächen", "/vertraege/LT-00123/pachtflaechen"),
        ("Vertrag Dokumente", "/vertraege/LT-00123/dokumente"),
        ("Vertrag Aufgaben", "/vertraege/LT-00123/aufgaben"),
        ("Vertrag Vorgang", "/vorgaenge/VERTRAG/123"),
        ("Pächterliste", "/paechter?groesse=50"),
        ("Pächter Detail", "/paechter/17"),
        ("Flurstückssuche", "/flurstuecke?suche=Flur%202%201500"),
        ("Flurstück Detail", "/flurstuecke/DELAST0000001500"),
        ("Globale Suche", "/suche?text=LT-001"),
        ("Aufgaben", "/aufgaben?ansicht=faellig"),
        ("Kennzahlen", "/statistik/kennzahlen"),
        ("Auswertung Nutzungsart", "/statistik/auswertungen/flaeche_nutzungsart"),
        ("Auswertung Pächter", "/statistik/auswertungen/paechter_flaeche"),
        ("Journal", "/journal?groesse=50"),
        ("Karte Ausdehnung", "/vertraege/LT-00123/ausdehnung"),
        ("Kachel Flurstücke (Gemarkung)", f"/kacheln/flurstuecke/{kachel(9, 503000, 5402500)}.mvt"),
        ("Kachel Flurstücke (Arbeit)", f"/kacheln/flurstuecke/{kachel(12, 503000, 5402500)}.mvt"),
        ("Kachel Pachtflächen (Arbeit)", f"/kacheln/pachtflaechen/{kachel(12, 503000, 5402500)}.mvt"),
    ]


async def live_latenz(basis: str, kopf: dict, cfg, runden: int = 5) -> list[float]:
    """Änderung über den Schreibweg des Plugins → Meldung im Ereignisstrom (ms je Runde)."""
    import json

    from pachtkern.db import DatabaseManager
    from pachtkern.repository import PachtRepository

    db = DatabaseManager(cfg)
    repo = PachtRepository(db)
    with db.get_cursor() as cur:
        cur.execute("SELECT * FROM pacht.vertrag WHERE vertragsnummer = 'LT-00042';")
        vertrag = dict(cur.fetchone())
    dauer = []
    async with httpx.AsyncClient(base_url=basis, headers=kopf, timeout=None) as c:
        async with c.stream("GET", "/aenderungen") as strom:
            zeilen = strom.aiter_lines()
            assert (await zeilen.__anext__()).startswith(": verbunden")
            for i in range(runden):
                vertrag["aktenzeichen"] = f"AZ-LIVE-{i}"
                t = time.perf_counter()
                with db.sitzung(quelle="QGIS-Plugin (Lasttest)"):
                    await asyncio.to_thread(repo.save_vertrag, vertrag)
                while True:
                    z = await asyncio.wait_for(zeilen.__anext__(), 10)
                    if z.startswith("data: ") and any(o["bezeichnung"] == "LT-00042"
                                                      for o in json.loads(z[6:]).get("objekte", [])):
                        break
                dauer.append((time.perf_counter() - t) * 1000)
    return dauer


def abnahme(basis: str, kopf: dict, cfg) -> bool:
    """Abnahme Phase 1: alle Ansichten unter Last, Live-Meldung aus dem Plugin."""
    ansichten = abnahme_pfade()
    pfade = [pf for _, pf in ansichten]
    erg = asyncio.run(last(basis, kopf, pfade, 2.0, ABNAHME_S))
    gesamt = sum(len(v) for v in erg["werte"].values())
    print(f"\nAbnahme Phase 1 – {BENUTZER} Benutzer, 2 s Denkpause, {ABNAHME_S} s, alle Ansichten: "
          f"{gesamt} Anfragen (je Ansicht ~{gesamt // len(pfade)}), Fehler {erg['fehler']}")
    ok = erg["fehler"] == 0
    for name, pfad in ansichten:
        w = erg["werte"][pfad]
        q95 = p(w, 95)
        ok &= q95 < ZIEL_MS
        print(f"  {name:<32} Median {statistics.median(w):5.0f} ms   95 % {q95:5.0f} ms   max {max(w):5.0f} ms"
              f"   {'ok' if q95 < ZIEL_MS else 'ÜBER 1 s'}")
    live = asyncio.run(live_latenz(basis, kopf, cfg))
    print(f"  Änderung im Plugin → Meldung im Web: Median {statistics.median(live):.0f} ms, max {max(live):.0f} ms "
          f"({len(live)} Runden)")
    ok &= max(live) < ZIEL_MS
    print(f"  Ergebnis: {'bestanden' if ok else 'NICHT bestanden'} (Ziel: jede Ansicht 95 % unter {ZIEL_MS} ms, "
          f"keine Fehler, Live-Meldung unter {ZIEL_MS} ms)")
    return ok


async def schreiblast(basis: str, kopf: dict, dauer_s: int = ABNAHME_S) -> dict:
    """Je Benutzer: Lesen aus allen Ansichten im Wechsel mit Schreiben am eigenen Pächter bzw. Vertrag."""
    from urllib.parse import quote

    from pdf_beispiel import pdf_mit_text

    lesen = [pf for _, pf in abnahme_pfade()]
    werte: dict[str, list[float]] = {"Lesen (alle Ansichten)": [], "Pächter ändern": [], "Vertrag ändern": [],
                                     "Dokument hochladen": []}
    fehler: list[str] = []
    ende = time.monotonic() + dauer_s
    schreibkopf = {**kopf, "X-Pacht-Begruendung": quote("Lasttest Phase 2")}
    pdf = pdf_mit_text(["Lasttest Phase 2", "Bescheid zur Knickpflege"])

    async def benutzer(nr: int):
        pid = nr + 1
        nummer = f"LT-{nr + 1:05d}"
        async with httpx.AsyncClient(base_url=basis, headers=schreibkopf, timeout=30) as c:
            i = 0
            while time.monotonic() < ende:
                art = ("Lesen (alle Ansichten)", "Pächter ändern", "Lesen (alle Ansichten)", "Vertrag ändern",
                       "Lesen (alle Ansichten)", "Dokument hochladen")[i % 6]
                i += 1
                if art.startswith("Lesen"):
                    t = time.perf_counter()
                    r = await c.get(lesen[(nr + i) % len(lesen)])
                elif art == "Pächter ändern":
                    stand = (await c.get(f"/paechter/{pid}")).json()
                    t = time.perf_counter()
                    r = await c.patch(f"/paechter/{pid}", json={"version": stand["version"],
                                                                "aenderungen": {"telefon": f"0000-{nr}-{i}"},
                                                                "basis": {"telefon": stand["telefon"]}})
                elif art == "Vertrag ändern":
                    stand = (await c.get(f"/vertraege/{nummer}")).json()
                    t = time.perf_counter()
                    r = await c.patch(f"/vertraege/{nummer}", json={"version": stand["zeilenversion"],
                                                                    "aenderungen": {"aktenzeichen": f"AZ-LT2-{nr}-{i}"},
                                                                    "basis": {"aktenzeichen": stand["aktenzeichen"]}})
                else:
                    t = time.perf_counter()
                    r = await c.post(f"/vertraege/{nummer}/dokumente?art=SONSTIGES&dateiname=Last{i}.pdf"
                                     f"&bezeichnung=Lasttest%20{i}", content=pdf,
                                     headers={"Content-Type": "application/pdf"})
                werte[art].append((time.perf_counter() - t) * 1000)
                if r.status_code >= 400:
                    fehler.append(f"{art}: {r.status_code} {r.text[:120]}")
                await asyncio.sleep(2.0)

    await asyncio.gather(*(benutzer(n) for n in range(BENUTZER)))
    return {"werte": werte, "fehler": fehler}


def abnahme2(basis: str, kopf: dict, cfg) -> bool:
    """Abnahme Phase 2: Lesen und Schreiben gemischt unter Last; danach Prüfkette gültig."""
    erg = asyncio.run(schreiblast(basis, kopf))
    print(f"\nAbnahme Phase 2 – {BENUTZER} Benutzer, 2 s Denkpause, {ABNAHME_S} s, Lesen und Schreiben im Wechsel: "
          f"{sum(len(v) for v in erg['werte'].values())} Anfragen, Fehler {len(erg['fehler'])}")
    for f in erg["fehler"][:5]:
        print(f"  Fehler: {f}")
    ok = not erg["fehler"]
    for name, w in erg["werte"].items():
        q95 = p(w, 95)
        ok &= q95 < ZIEL_MS
        print(f"  {name:<24} {len(w):5d} ×   Median {statistics.median(w):5.0f} ms   95 % {q95:5.0f} ms   "
              f"max {max(w):5.0f} ms   {'ok' if q95 < ZIEL_MS else 'ÜBER 1 s'}")
    conn = psycopg2.connect(host=cfg.host, port=cfg.port, dbname=cfg.database, user=cfg.user, password=cfg.password)
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM pacht.fn_vorgang_pruefen();")
        befunde = cur.fetchone()[0]
        cur.execute("SELECT count(*) FROM pacht.vorgang_aktion WHERE quelle LIKE 'Web%';")
        web = cur.fetchone()[0]
    conn.close()
    ok &= befunde == 0
    print(f"  Vorgänge aus dem Web: {web}, Befunde der Prüfkette: {befunde}")
    print(f"  Ergebnis: {'bestanden' if ok else 'NICHT bestanden'} (Ziel: Lesen und Schreiben 95 % unter {ZIEL_MS} ms, "
          "keine Fehler, Prüfkette gültig)")
    return ok


LAGEPLAN_ZIEL_MS = 5000


def kachel_pfad(z: int, x: float, y: float) -> str:
    from pachtserver import karte

    breite = karte.KACHEL_PX * karte.AUFLOESUNGEN[z]
    return f"{z}/{int((x - karte.URSPRUNG[0]) // breite)}/{int((karte.URSPRUNG[1] - y) // breite)}"


async def geometrielast(basis: str, kopf: dict, dauer_s: int = ABNAHME_S) -> dict:
    """Je Benutzer eine eigene Pachtfläche: Kacheln, Ausschnitt, Prüfung, Speichern; dazwischen Lageplan."""
    from urllib.parse import quote

    namen = ("Kachel Flurstücke", "Kachel Pachtflächen", "Ausschnitt (Fangen)", "Prüfung vor dem Speichern",
             "Umriss speichern", "Lageplan-Vorschau")
    werte: dict[str, list[float]] = {n: [] for n in namen}
    fehler: list[str] = []
    ende = time.monotonic() + dauer_s
    schreibkopf = {**kopf, "X-Pacht-Begruendung": quote("Lasttest Phase 3")}

    def umfang(g: dict) -> tuple[float, float, float, float]:
        punkte = [pt for poly in (g["coordinates"] if g["type"] == "MultiPolygon" else [g["coordinates"]])
                  for ring in poly for pt in ring]
        xs, ys = [pt[0] for pt in punkte], [pt[1] for pt in punkte]
        return min(xs), min(ys), max(xs), max(ys)

    def rechteck(x1, y1, x2, y2):
        return {"type": "Polygon", "coordinates": [[[x1, y1], [x2, y1], [x2, y2], [x1, y2], [x1, y1]]]}

    async def benutzer(nr: int):
        nummer = f"LT-{nr + 1:05d}"
        async with httpx.AsyncClient(base_url=basis, headers=schreibkopf, timeout=60) as c:
            lose = (await c.get(f"/vertraege/{nummer}/pachtflaechen")).json()
            lo = next(x for x in lose if x.get("aktiv", True))
            pid = lo.get("pacht_flaeche_id") or lo.get("id")
            start = (await c.get(f"/pachtflaechen/{pid}")).json()
            x1, y1, x2, y2 = umfang(start["geometrie"])
            mx, my = (x1 + x2) / 2, (y1 + y2) / 2
            formen = [rechteck(x1 + 2, y1 + 2, x2 - 2, y2 - 2), rechteck(x1, y1, x2, y2)]
            gespeichert = 0
            # nicht im Gleichschritt: versetzt beginnen, Denkpausen streuen (sonst drucken alle im selben Moment)
            i = nr % 12
            await asyncio.sleep(nr * 0.1)
            while time.monotonic() < ende:
                art = namen[i % len(namen)] if i % 12 != 11 else "Lageplan-Vorschau"
                if art == "Lageplan-Vorschau" and i % 12 != 11:
                    art = "Prüfung vor dem Speichern"  # Lageplan nur jeden 12. Schritt
                i += 1
                form = formen[i % 2]
                if art == "Umriss speichern":
                    form = formen[gespeichert % 2]  # abwechselnd kleiner und wieder voll – jede Speicherung ändert
                    gespeichert += 1
                    stand = (await c.get(f"/pachtflaechen/{pid}")).json()
                t = time.perf_counter()
                if art == "Kachel Flurstücke":
                    r = await c.get(f"/kacheln/flurstuecke/{kachel_pfad(13, mx, my)}.mvt")
                elif art == "Kachel Pachtflächen":
                    r = await c.get(f"/kacheln/pachtflaechen/{kachel_pfad(13, mx, my)}.mvt")
                elif art == "Ausschnitt (Fangen)":
                    r = await c.get(f"/karte/ausschnitt?bbox={mx - 150},{my - 150},{mx + 150},{my + 150}")
                elif art == "Prüfung vor dem Speichern":
                    r = await c.post("/geometrie/pruefen", json={"geometrie": form, "pacht_flaeche_id": pid})
                elif art == "Umriss speichern":
                    r = await c.patch(f"/pachtflaechen/{pid}", json={"version": stand["version"], "geometrie": form})
                else:
                    r = await c.get(f"/vertraege/{nummer}/lageplan/blatt/1.png")
                werte[art].append((time.perf_counter() - t) * 1000)
                if r.status_code >= 400:
                    fehler.append(f"{art}: {r.status_code} {r.text[:120]}")
                await asyncio.sleep(1.5 + (nr * 7 + i) % 11 / 10)  # 1,5–2,5 s

    await asyncio.gather(*(benutzer(n) for n in range(BENUTZER)))
    return {"werte": werte, "fehler": fehler}


def abnahme3(basis: str, kopf: dict, cfg) -> bool:
    """Abnahme Phase 3: Bearbeiten von Geometrie und Lageplan unter Last; danach Prüfkette gültig."""
    ohne = []
    for _ in range(4):  # Lageplan-Vorschau ohne Last (der erste Aufruf je Prozess lädt die Schrift)
        t = time.perf_counter()
        httpx.get(f"{basis}/vertraege/LT-00500/lageplan/blatt/1.png", headers=kopf, timeout=60)
        ohne.append((time.perf_counter() - t) * 1000)
    print(f"\nLageplan-Vorschau ohne Last: {', '.join(f'{x:.0f}' for x in ohne)} ms")

    async def alle_zugleich() -> list[float]:  # ungünstigster Fall: alle Benutzer drucken im selben Moment
        async with httpx.AsyncClient(base_url=basis, headers=kopf, timeout=120) as c:
            async def eins(n):
                t = time.perf_counter()
                await c.get(f"/vertraege/LT-{n + 1:05d}/lageplan/blatt/1.png")
                return (time.perf_counter() - t) * 1000
            return await asyncio.gather(*(eins(n) for n in range(BENUTZER)))
    zugleich = asyncio.run(alle_zugleich())
    print(f"Lageplan-Vorschau, {BENUTZER} Benutzer im selben Moment: Median {statistics.median(zugleich):.0f} ms, "
          f"längste {max(zugleich):.0f} ms (Kennzahl, kein Abnahmeziel)")
    erg = asyncio.run(geometrielast(basis, kopf))
    print(f"\nAbnahme Phase 3 – {BENUTZER} Benutzer, 2 s Denkpause, {ABNAHME_S} s, Geometrie bearbeiten und Lageplan: "
          f"{sum(len(v) for v in erg['werte'].values())} Anfragen, Fehler {len(erg['fehler'])}")
    for f in erg["fehler"][:5]:
        print(f"  Fehler: {f}")
    ok = not erg["fehler"]
    for name, w in erg["werte"].items():
        if not w:
            continue
        ziel = LAGEPLAN_ZIEL_MS if name == "Lageplan-Vorschau" else ZIEL_MS
        q95 = p(w, 95)
        ok &= q95 < ziel
        print(f"  {name:<28} {len(w):5d} ×   Median {statistics.median(w):5.0f} ms   95 % {q95:5.0f} ms   "
              f"max {max(w):5.0f} ms   {'ok' if q95 < ziel else f'ÜBER {ziel / 1000:g} s'}")
    conn = psycopg2.connect(host=cfg.host, port=cfg.port, dbname=cfg.database, user=cfg.user, password=cfg.password)
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM pacht.fn_vorgang_pruefen();")
        befunde = cur.fetchone()[0]
        cur.execute("SELECT count(*) FROM pacht.fortfuehrung_historie WHERE bemerkung = 'Lasttest Phase 3';")
        protokoll = cur.fetchone()[0]
    conn.close()
    gespeichert = len(erg["werte"]["Umriss speichern"])
    ok &= befunde == 0 and protokoll == gespeichert
    print(f"  Umrisse gespeichert: {gespeichert}, im Flächenprotokoll (mit Begründung): {protokoll}, "
          f"Befunde der Prüfkette: {befunde}")
    print(f"  Ergebnis: {'bestanden' if ok else 'NICHT bestanden'} (Ziel: Bearbeiten 95 % unter {ZIEL_MS} ms, "
          f"Lageplan-Vorschau 95 % unter {LAGEPLAN_ZIEL_MS} ms, keine Fehler, jede Speicherung im Flächenprotokoll, Prüfkette gültig)")
    return ok

#: Worker nur für den Mandanten „lasttest“ (eigener Prozess)
WORKER_SKRIPT = """
import os, time
from pachtserver.mandanten import Mandantenverzeichnis
from pachtserver.worker import Worker
v = Mandantenverzeichnis(os.environ["PACHT_STEUER_DSN"], os.environ["PACHT_APP_DB_USER"], os.environ["PACHT_APP_DB_PASSWORT"])
w, m = Worker(v, name="lasttest-worker"), v.mandant("lasttest")
while True:
    a = w._naechster(m)
    if a:
        w.ausfuehren(m, a)
    else:
        time.sleep(0.3)
"""

#: Abnahme Phase 4: jede Hintergrundaufgabe unter dieser Zeit (Sekunden)
AUFGABE_ZIEL_S = 300


def _warten(c: httpx.Client, a: dict, frist_s: float = 900) -> dict:
    ende = time.monotonic() + frist_s
    while time.monotonic() < ende:
        a = c.get(f"/auftraege/{a['id']}").json()
        if a["status"] in ("fertig", "fehler", "abgebrochen"):
            return a
        time.sleep(0.5)
    raise TimeoutError(f"Auftrag {a['id']} nicht fertig")


def _fingerabdruck(cfg) -> tuple:
    conn = psycopg2.connect(host=cfg.host, port=cfg.port, dbname=cfg.database, user=cfg.user, password=cfg.password)
    with conn.cursor() as cur:
        cur.execute("""SELECT (SELECT count(*) FROM pacht.partei), (SELECT count(*) FROM pacht.vertrag),
                              (SELECT count(*) FROM pacht.pacht_flaeche WHERE aktiv),
                              (SELECT round(sum(ST_Area(geom))::numeric, 1) FROM pacht.pacht_flaeche WHERE aktiv),
                              (SELECT round(sum(pachtzins_berechnet_eur)::numeric, 2) FROM pacht.pacht_flaeche WHERE aktiv),
                              (SELECT count(*) FROM pacht.pacht_flurstueck_ref),
                              (SELECT count(*) FROM public.ax_flurstueck WHERE endet IS NULL);""")
        erg = cur.fetchone()
    conn.close()
    return erg


def _excel_csv(zeilen: int = 1000) -> bytes:
    kopf = ["Pachtliste Lastdorf (erfunden);;;;;;;;;", ";;;;;;;;;",
            "Name;Buchungszeichen;Bezeichnung;Nutzung;Flurst.-Nr.;Größe (Ar);Pacht/Ar;Pachtzins;Pacht ab;Bemerkung"]
    daten = [f"Lastpächter {n % 400 + 1};{5000 + n};Schlag {n};Acker;{n};36;3,80;136,80;01.10.2024;"
             for n in range(zeilen)]
    return "\n".join(kopf + daten).encode("utf-8")


def _nas(cfg) -> bytes:
    import io

    sys.path.insert(0, "/app/scripts")
    import demo_nas
    from psycopg2.extras import RealDictCursor

    conn = psycopg2.connect(host=cfg.host, port=cfg.port, dbname=cfg.database, user=cfg.user, password=cfg.password,
                            cursor_factory=RealDictCursor)
    with conn.cursor() as cur:
        baum = demo_nas.datei(cur, False)
    conn.close()
    puffer = io.BytesIO()
    baum.write(puffer, encoding="utf-8", xml_declaration=True)
    return puffer.getvalue()


def _gebiet(teile: int = 500) -> bytes:
    import json

    features = [{"type": "Feature", "properties": {"name": f"Zone {i}"}, "geometry": {"type": "Polygon", "coordinates": [[
        [500000 + (i % 25) * 240 + dx, 5400000 + (i // 25) * 255 + dy] for dx, dy in
        ((0, 0), (90, 0), (120, 60), (90, 120), (0, 120), (0, 0))]]}} for i in range(teile)]
    return json.dumps({"type": "FeatureCollection", "crs": {"type": "name", "properties": {"name": "EPSG:25832"}},
                       "features": features}).encode()


#: Name der gerade laufenden Aufgabe (für die Lesezeiten je Aufgabe)
LAEUFT = {"name": "vor den Aufgaben"}


def aufgaben_folge(basis: str, kopf: dict, cfg) -> list[dict]:
    """Die Aufgaben nacheinander; je Aufgabe Name, Dauer, Ergebnis, ok."""
    ergebnisse = []
    with httpx.Client(base_url=basis, headers=kopf, timeout=600) as c:
        def schritt(name: str, f):
            LAEUFT["name"] = name
            t = time.perf_counter()
            try:
                info, ok = f()
            except Exception as exc:  # noqa: BLE001 – im Bericht als Fehler
                info, ok = f"Fehler: {exc}", False
            dauer = time.perf_counter() - t
            ergebnisse.append({"name": name, "s": dauer, "info": info, "ok": ok and dauer < AUFGABE_ZIEL_S})
            print(f"  {name:<34} {dauer:7.1f} s   {info}", flush=True)

        vorher = _fingerabdruck(cfg)
        sicherung = {}

        def sichern():
            a = _warten(c, c.post("/sicherung").json())
            r = c.get(f"/sicherung/{a['id']}.gpkg")
            sicherung["daten"] = r.content
            return f"{a['status']}, {len(r.content) / 1024 / 1024:.1f} MB", a["status"] == "fertig" and r.status_code == 200

        def einspielen():
            d = c.post("/sicherung/pruefen?dateiname=Lastdorf.gpkg", content=sicherung["daten"]).json()
            a = _warten(c, c.post("/sicherung/einspielen", json={"datei_id": d["datei_id"], "modus": "ersetzen"},
                                  headers={"X-Pacht-Begruendung": "Lasttest%20Phase%204"}).json())
            nachher = _fingerabdruck(cfg)
            return f"{a['status']}, Bestand {'gleich' if nachher == vorher else f'ANDERS {vorher} → {nachher}'}", \
                a["status"] == "fertig" and nachher == vorher

        def excel():
            daten = _excel_csv()
            d = c.post("/import/excel/datei?dateiname=Lastdorf.csv", content=daten).json()
            a = _warten(c, c.post("/import/excel/pruefen", json={"angaben": {
                "datei_id": d["datei_id"], "blatt": d["blatt"], "start": d["start"], "ende": d["ende"],
                "zuordnung": d["zuordnung"], "alkis_praefix": "059999-001-", "vertrags_praefix": "IMP-LAST"}}).json())
            z = (a.get("ergebnis") or {}).get("zaehler") or {}
            return (f"{a['status']}, {z.get('zeilen')} Zeilen: {z.get('gruen')} grün, {z.get('gelb')} gelb, "
                    f"{z.get('rot')} rot"), a["status"] == "fertig" and z.get("zeilen") == 1000

        def nas():
            daten = _nas(cfg)
            d = c.post("/import/alkis/datei?dateiname=Lastdorf.xml", content=daten).json()
            p = _warten(c, c.post("/import/alkis/pruefen", json={"datei_id": d["datei_id"]}).json())
            if p["status"] != "fertig":
                return f"Prüflauf {p['status']}: {p.get('fehler')}", False
            a = _warten(c, c.post("/import/alkis/import", json={"pruef_auftrag_id": p["id"]}).json())
            nachher = _fingerabdruck(cfg)
            return (f"{len(daten) / 1024 / 1024:.1f} MB, Prüflauf und Import {a['status']}, Bestand "
                    f"{'gleich' if nachher == vorher else 'ANDERS'}"), a["status"] == "fertig" and nachher == vorher

        def bericht():
            codes = [x["code"] for g in c.get("/statistik/auswertungen").json() for x in g["auswertungen"]]
            a = _warten(c, c.post("/statistik/bericht", json={"codes": codes}).json())
            r = c.get(f"/statistik/bericht/{a['id']}.pdf")
            e = a.get("ergebnis") or {}
            return (f"{a['status']}, {e.get('auswertungen')} Auswertungen, {len(r.content) / 1024:.0f} KB PDF"), \
                a["status"] == "fertig" and not e.get("fehler")

        def raum():
            d = c.post("/raum/datei?dateiname=Zonen.geojson", content=_gebiet()).json()
            g = c.post("/raum/gebiete", json={"datei_id": d["datei_id"], "namensfeld": "name"}).json()
            t = time.perf_counter()
            e = c.post("/raum/auswerten", json={"gebiet": g["id"], "modus": "abstand", "abstand_m": 50}).json()
            auswertung = time.perf_counter() - t
            x = c.get(f"/raum/export?raum={e['kurz']}&format=xlsx")
            return (f"{g['teile']} Teile, {len(e['treffer'])} Lose; Auswertung {auswertung:.1f} s, XLSX "
                    f"{len(x.content) / 1024:.0f} KB"), x.status_code == 200 and bool(e["treffer"])

        # das Einspielen („ersetzen“) zuletzt: danach haben Pächter und Verträge neue IDs
        for name, f in (("Sicherung erstellen", sichern), ("Excel-Prüflauf (1.000 Zeilen)", excel),
                        ("NAS-Prüflauf und -Import", nas), ("Statistikbericht (alle)", bericht),
                        ("Räumliche Abfrage (500 Teile)", raum), ("Sicherung einspielen (Rundlauf)", einspielen)):
            schritt(name, f)
    LAEUFT["name"] = "nach den Aufgaben"
    return ergebnisse


def abnahme4(basis: str, cfg) -> bool:
    """Abnahme Phase 4: Hintergrundaufgaben mit großen Dateien, dabei 20 lesende Benutzer."""
    kopf = tokens.kopf(benutzer="last.admin", name="Last Admin", bereich="lasttest", gueltig=3600,
                       rollen=("fachadministration", "mandantenadministration", "sachbearbeitung"))
    # Worker als eigener Prozess (wie im Betrieb): im selben Prozess würde seine Rechenlast über das GIL auch die
    # Zeitmessung der Leser verfälschen
    worker = subprocess.Popen([sys.executable, "-c", WORKER_SKRIPT])
    pfade = [p for _n, p in abnahme_pfade()]
    namen = dict((p, n) for n, p in abnahme_pfade())

    async def zusammen():
        ende = asyncio.Event()
        werte: dict[str, list[float]] = {p: [] for p in pfade}
        fehler, fehlt = [], [0]
        je_aufgabe: dict[str, list[float]] = {}

        async def benutzer(nr: int):
            async with httpx.AsyncClient(base_url=basis, headers=kopf, timeout=30) as c:
                i = nr
                while not ende.is_set():
                    pfad = pfade[i % len(pfade)]
                    i += 1
                    t = time.perf_counter()
                    try:
                        r = await c.get(pfad)
                    except httpx.HTTPError as exc:
                        fehler.append(f"{pfad}: {exc!r}")
                        continue
                    werte[pfad].append((time.perf_counter() - t) * 1000)
                    je_aufgabe.setdefault(LAEUFT["name"], []).append(werte[pfad][-1])
                    if r.status_code == 404:  # während „ersetzen“ gibt es kurz keine bzw. neue IDs
                        fehlt[0] += 1
                    elif r.status_code != 200:
                        fehler.append(f"{pfad}: {r.status_code}")
                    await asyncio.sleep(2)

        leser = [asyncio.create_task(benutzer(n)) for n in range(BENUTZER)]
        try:
            aufgaben = await asyncio.to_thread(aufgaben_folge, basis, kopf, cfg)
        finally:
            ende.set()
            await asyncio.gather(*leser)
        return aufgaben, werte, fehler, fehlt[0], je_aufgabe

    print(f"\nAbnahme Phase 4 – Hintergrundaufgaben, dabei {BENUTZER} lesende Benutzer (2 s Denkpause):", flush=True)
    try:
        aufgaben, werte, fehler, fehlt, je_aufgabe = asyncio.run(zusammen())
    finally:
        worker.terminate()
        worker.wait(timeout=30)
    alle = [w for v in werte.values() for w in v]
    # „ersetzen“ tauscht den ganzen Bestand in einer Transaktion: Leser warten auf die Sperren (sehen nie einen halben
    # Bestand). Ziel dort: kein Fehler, Wartezeit höchstens so lang wie das Ersetzen. Sonst 95 % unter 1 s.
    ERSETZEN = ("Sicherung einspielen (Rundlauf)", "nach den Aufgaben")
    sonst = [w for n, v in je_aufgabe.items() if n not in ERSETZEN for w in v]
    beim_ersetzen = [w for n, v in je_aufgabe.items() if n in ERSETZEN for w in v]
    ersetzen_s = next((a["s"] for a in aufgaben if a["name"] == ERSETZEN[0]), 0)
    q95 = p(sonst, 95)
    ok = (all(a["ok"] for a in aufgaben) and not fehler and q95 < ZIEL_MS
          and (not beim_ersetzen or max(beim_ersetzen) <= ersetzen_s * 1000 + 1000))
    print(f"  Lesen während der Aufgaben: {len(alle)} Anfragen, Fehler {len(fehler)}, „nicht gefunden“ {fehlt}; "
          f"ohne „ersetzen“: Median {statistics.median(sonst):.0f} ms, 95 % {q95:.0f} ms, max {max(sonst):.0f} ms")
    if beim_ersetzen:
        print(f"  beim Ersetzen des Bestands ({ersetzen_s:.1f} s): Leser warten auf die Sperren, längste Wartezeit "
              f"{max(beim_ersetzen):.0f} ms")
    langsam = sorted(((p(v, 95), namen[k]) for k, v in werte.items() if len(v) > 1), reverse=True)[:3]
    print("  langsamste Ansichten (95 %): " + ", ".join(f"{n} {q:.0f} ms" for q, n in langsam))
    for name, w in je_aufgabe.items():
        print(f"    Lesen während „{name}“: {len(w)} ×, Median {statistics.median(w):.0f} ms, 95 % {p(w, 95):.0f} ms, "
              f"max {max(w):.0f} ms")
    for f in fehler[:5]:
        print(f"  Fehler: {f}")
    conn = psycopg2.connect(host=cfg.host, port=cfg.port, dbname=cfg.database, user=cfg.user, password=cfg.password)
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM pacht.fn_vorgang_pruefen();")
        befunde = cur.fetchone()[0]
    conn.close()
    ok &= befunde == 0
    print(f"  Befunde der Prüfkette: {befunde}")
    print(f"  Ergebnis: {'bestanden' if ok else 'NICHT bestanden'} (Ziel: jede Aufgabe fertig und unter "
          f"{AUFGABE_ZIEL_S // 60} min, Lesen 95 % unter {ZIEL_MS} ms – beim Ersetzen höchstens so lange wie das "
          "Ersetzen –, keine Fehler, Prüfkette gültig)")
    return ok



def p(werte: list[float], q: float) -> float:
    # „inclusive“: Quantil liegt zwischen den gemessenen Werten (keine Extrapolation bei wenigen Messungen)
    return statistics.quantiles(werte, n=100, method="inclusive")[int(q) - 1] if len(werte) >= 2 else werte[0]


def main() -> None:
    nur_abnahme4 = "--abnahme4" in sys.argv
    nur_abnahme3 = "--abnahme3" in sys.argv
    nur_abnahme2 = "--abnahme2" in sys.argv
    nur_abnahme = "--abnahme" in sys.argv or nur_abnahme2 or nur_abnahme3 or nur_abnahme4
    name = f"pacht_last_{uuid.uuid4().hex[:6]}"
    steuer = admin(os.environ.get("PACHT_STEUER_DB", "pacht_steuerung"))
    with admin("postgres").cursor() as cur:
        cur.execute(f'CREATE DATABASE "{name}";')
    cfg = DbConfig(host=HOST, port=5432, database=name, user=ADMIN, password=ADMIN_PW)
    try:
        t = time.perf_counter()
        migration.hochziehen(cfg, ausgabe=lambda _t: None)
        print(f"Migrationen (leere Datenbank):     {time.perf_counter() - t:6.1f} s")
        conn = admin(name)
        t = time.perf_counter()
        with conn.cursor() as cur:
            cur.execute(BESTAND_SQL)
            cur.execute("SELECT (SELECT count(*) FROM public.ax_flurstueck), (SELECT count(*) FROM pacht.vertrag), "
                        "(SELECT count(*) FROM pacht.pacht_flaeche), (SELECT count(*) FROM pacht.pacht_flurstueck_ref), "
                        "pg_size_pretty(pg_database_size(current_database()));")
            n = cur.fetchone()
        print(f"Bestand anlegen (mit Triggern):    {time.perf_counter() - t:6.1f} s  → {n[0]} Flurstücke, {n[1]} Verträge, "
              f"{n[2]} Pachtflächen, {n[3]} Flurstücksbezüge, {n[4]}")
        t = time.perf_counter()
        vorgaenge = admin(name)  # neue Sitzung: Vorgänge eingeschaltet
        with vorgaenge.cursor() as cur:
            cur.execute(VORGAENGE_SQL)
            cur.execute("SELECT count(*) FROM pacht.vorgang_aktion;")
            print(f"Vorgänge erzeugen:                 {time.perf_counter() - t:6.1f} s  → {cur.fetchone()[0]} Einträge")
        vorgaenge.close()
        x0, y0 = 500000, 5400000
        ms, erg = zeit(conn, KACHEL_SQL, (x0, y0, x0 + 6000, y0 + 5100) * 2)
        print(f"Kachel ganze Gemarkung (6 × 5 km): {ms:6.1f} ms  ({erg[1]} Flurstücke, {erg[0] / 1024:.0f} KB)")
        ms, erg = zeit(conn, KACHEL_SQL, (x0 + 2000, y0 + 2000, x0 + 3000, y0 + 3000) * 2)
        print(f"Kachel 1 × 1 km:                   {ms:6.1f} ms  ({erg[1]} Flurstücke, {erg[0] / 1024:.0f} KB)")
        from pachtkern.repository import PachtRepository
        from pachtserver.transaktion import Benutzer, transaktion
        from psycopg2.pool import ThreadedConnectionPool
        pool = ThreadedConnectionPool(1, 1, host=HOST, dbname=name, user=ADMIN, password=ADMIN_PW)
        dauer = []
        for _ in range(5):
            with transaktion(pool, cfg, Benutzer("last", "Last")) as db:
                t = time.perf_counter()
                anzahl = len(PachtRepository(db).list_vertraege())
                dauer.append((time.perf_counter() - t) * 1000)
        pool.closeall()
        print(f"Vertragsliste (Fachdienst, SQL):   {statistics.median(dauer):6.1f} ms  ({anzahl} Verträge)")
        conn.close()

        with steuer.cursor() as cur:
            cur.execute("INSERT INTO mandant (kennung, name, db_host, db_port, db_name, anmeldebereich) "
                        "VALUES ('lasttest', 'Lastdorf', %s, 5432, %s, 'lasttest');", (HOST, name))
        pem = tempfile.NamedTemporaryFile("wb", suffix=".pem", delete=False)
        pem.write(tokens.SCHLUESSEL.public_key().public_bytes(serialization.Encoding.PEM,
                                                              serialization.PublicFormat.SubjectPublicKeyInfo))
        pem.close()
        umgebung = dict(os.environ, PACHT_UMGEBUNG="test", PACHT_OIDC_URL=tokens.OIDC_URL,
                        PACHT_TEST_PRUEFSCHLUESSEL_DATEI=pem.name)
        kopf = tokens.kopf(bereich="lasttest", gueltig=1800, rollen=("sachbearbeitung", "pruefung"))
        basis = f"http://127.0.0.1:{PORT}/api/m/lasttest"
        bestanden = True
        for prozesse in ((4,) if nur_abnahme else (1, 4)):
            api = subprocess.Popen(["uvicorn", "pachtserver.main:app", "--host", "127.0.0.1", "--port", str(PORT),
                                    "--workers", str(prozesse), "--log-level", "warning"], env=umgebung)
            try:
                for _ in range(100):
                    try:
                        if httpx.get(basis + "/bereit", headers=kopf, timeout=5).status_code == 200:
                            break
                    except httpx.HTTPError:
                        pass
                    time.sleep(0.2)
                print(f"\nAPI mit {prozesse} Prozess(en):")
                if prozesse == 4 and not (nur_abnahme2 or nur_abnahme3 or nur_abnahme4):
                    bestanden = abnahme(basis, kopf, cfg)
                if prozesse == 4 and (nur_abnahme2 or not nur_abnahme):
                    bestanden &= abnahme2(basis, kopf, cfg)
                if prozesse == 4 and (nur_abnahme3 or not nur_abnahme):
                    bestanden &= abnahme3(basis, kopf, cfg)
                if prozesse == 4 and (nur_abnahme4 or not nur_abnahme):
                    bestanden &= abnahme4(basis, cfg)
                if nur_abnahme:
                    continue
                for groesse in (500, 50):
                    dauer = []
                    for _ in range(10):
                        t = time.perf_counter()
                        httpx.get(f"{basis}/vertraege?groesse={groesse}", headers=kopf, timeout=30)
                        dauer.append((time.perf_counter() - t) * 1000)
                    print(f"  ohne Last, Liste {groesse:>3} Zeilen: Median {statistics.median(dauer):6.0f} ms")
                szenarien = [(500, 2.0), (50, 2.0), (50, 0.0)]
                for groesse, pause in szenarien:
                    pfade = [f"/vertraege?groesse={groesse}", "/ich", "/bereit"]
                    erg = asyncio.run(last(basis, kopf, pfade, pause))
                    gesamt = sum(len(v) for v in erg["werte"].values())
                    art = "2 s Denkpause" if pause else "ohne Pause"
                    print(f"  {BENUTZER} Benutzer, {art}, Liste {groesse}: {gesamt / DAUER_S:4.0f} Anfragen/s, "
                          f"Fehler {erg['fehler']}")
                    for pfad, werte in erg["werte"].items():
                        print(f"    {pfad.split('?')[0]:<12} Median {statistics.median(werte):6.0f} ms   "
                              f"95 % {p(werte, 95):6.0f} ms   max {max(werte):6.0f} ms")
            finally:
                api.terminate()
                api.wait(timeout=30)
        os.unlink(pem.name)
        if not bestanden:
            sys.exit(1)
    finally:
        with steuer.cursor() as cur:
            cur.execute("DELETE FROM mandant WHERE kennung = 'lasttest';")
        steuer.close()
        with admin("postgres").cursor() as cur:
            cur.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s;", (name,))
            cur.execute(f'DROP DATABASE IF EXISTS "{name}";')


if __name__ == "__main__":
    main()
