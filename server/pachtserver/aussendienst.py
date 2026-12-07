"""
Außendienst (Phase 5).

- **Verträge in der Nähe** (#397): aktive Verträge im Umkreis eines Punkts – des eigenen Standorts auf dem Tablet oder
  der Kartenmitte. Nur lesen.
- **Außendienst-Aufträge und Pakete** (#398): Ein Auftrag (Titel, Termin, zuständige Person) wählt ein Gebiet, Verträge
  oder eine Aufgabenliste. Der Server packt daraus als Hintergrundaufgabe ein Paket – Sachdaten (ohne Bankverbindung),
  Pachtflächen und Flurstücke als GeoJSON, Kacheln der Grundkarte basemap.de und die aktuellen Lagepläne und
  Vertragsscans –, das ein Tablet einmal herunterlädt und verschlüsselt speichert. Bis dahin liegt das Paket in Blöcken
  in `pacht.aussendienst_paket_block`, verschlüsselt mit AES-256-GCM (Schlüssel aus PACHT_MANDANTEN_SCHLUESSEL, nicht in
  der Datenbank, #89); nach dem Herunterladen, beim Widerruf und beim Ablauf werden sie gelöscht.

Paketformat (streambar, damit das Tablet nichts ganz im Speicher halten muss): `PACHTPAKET1\\n`, dann Datensätze aus
4 Byte Kopflänge (big endian), Kopf als JSON `{"n": Name, "t": Medientyp, "l": Länge}` und Inhalt; zuletzt `{"n": "ende"}`.
Namen: `kopf.json` (zuerst), `daten.json`, `pachtflaechen.geojson`, `flurstuecke.geojson`, `gebiet.geojson`,
`k/{stufe}/{spalte}/{zeile}` (Kacheln), `d/{dokument_id}` (Dokumente), `index.json` (zuletzt, mit Kennzahlen).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import struct
import time
import urllib.error
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any, Callable

from fastapi import HTTPException

from pachtkern.dokumente import StammdatenService

from . import auftraege, karte, kartendienste, schreiben
from .config import wert
from .rechte import hat_recht

# --------------------------------------------------------------------------------------------------------------
# Verträge in der Nähe (#397)
# --------------------------------------------------------------------------------------------------------------
#: zulässiger Umkreis in Metern und Höchstzahl der Verträge
RADIEN = (50, 100, 250, 500, 1000, 2000)
MAX_VERTRAEGE = 50
#: grob Deutschland in EPSG:25832 – Punkte außerhalb sind fast immer falsch umgerechnet
_GRENZEN = (-200_000.0, 5_200_000.0, 1_200_000.0, 6_150_000.0)


def naehe(db, x: float, y: float, radius: int) -> dict[str, Any]:
    """Aktive Verträge mit aktiven Pachtflächen im Umkreis um (x, y) in EPSG:25832, nach Entfernung; je Vertrag die
    Lose im Umkreis. Entfernung 0 heißt: der Punkt liegt auf dem Los."""
    if radius not in RADIEN:
        raise HTTPException(422, f"Umkreis bitte aus {', '.join(map(str, RADIEN))} m wählen.")
    x0, y0, x1, y1 = _GRENZEN
    if not (x0 <= x <= x1 and y0 <= y <= y1):
        raise HTTPException(422, "Der Punkt liegt nicht in Deutschland (EPSG:25832).")
    with db.get_cursor() as cur:
        cur.execute(
            """
            WITH p AS (SELECT ST_SetSRID(ST_MakePoint(%s, %s), 25832) AS g)
            SELECT v.id AS vertrag_id, v.vertragsnummer, v.status,
                   pa.nachname_oder_firma || COALESCE(', ' || pa.vorname, '') AS paechter_name,
                   pf.id AS los_id, pf.los_bezeichnung, nk.bezeichnung AS nutzungsart,
                   ROUND(ST_Distance(pf.geom, p.g)::numeric, 0) AS entfernung_m
            FROM p, pacht.pacht_flaeche pf
            JOIN pacht.vertrag v ON v.id = pf.vertrag_id
            LEFT JOIN pacht.partei pa ON pa.id = v.paechter_id
            LEFT JOIN pacht.nutzungsart_katalog nk ON nk.code = pf.nutzungsart_code
            WHERE pf.aktiv AND v.status = 'AKTIV' AND ST_DWithin(pf.geom, p.g, %s)
            ORDER BY entfernung_m, v.vertragsnummer, pf.los_bezeichnung;
            """,
            (x, y, radius),
        )
        zeilen = [dict(r) for r in cur.fetchall()]
    vertraege: dict[int, dict[str, Any]] = {}
    for z in zeilen:
        v = vertraege.setdefault(z["vertrag_id"], {
            "vertrag_id": z["vertrag_id"], "vertragsnummer": z["vertragsnummer"], "status": z["status"],
            "paechter_name": z["paechter_name"], "entfernung_m": float(z["entfernung_m"]), "lose": []})
        v["lose"].append({"id": z["los_id"], "los_bezeichnung": z["los_bezeichnung"], "nutzungsart": z["nutzungsart"],
                          "entfernung_m": float(z["entfernung_m"])})
    liste = list(vertraege.values())
    return {"punkt": [x, y], "radius": radius, "vertraege": liste[:MAX_VERTRAEGE],
            "begrenzt": len(liste) > MAX_VERTRAEGE}


# --------------------------------------------------------------------------------------------------------------
# Einstellungen je Kommune (#398)
# --------------------------------------------------------------------------------------------------------------
#: Schlüssel → (Standard, kleinster, größter Wert); „sicherheit“: pin (ohne Geräteverwaltung) oder mdm
GRENZEN = {
    "gueltig_tage": (14, 1, 90),
    "max_mb": (500, 10, 2000),
    "max_km2": (25.0, 0.5, 500.0),
    "max_vertraege": (500, 1, 5000),
    "max_pakete_geraet": (3, 1, 10),
    # Erfassen (#399)
    "fotos_je_auftrag": (50, 0, 500),
    "fotos_je_feststellung": (10, 0, 50),
    "foto_kante_px": (2048, 800, 4096),
    # PIN ohne Geräteverwaltung (#16): jede Ziffer mehr verzehnfacht den Aufwand, eine kopierte Datenbank des Geräts
    # offline durchzuprobieren – 6 Ziffern schützen nur gegen Gelegenheitszugriff, ab 12 Ziffern auch gegen Kopien
    # (Standard 12, Entscheidung 04.12.2026)
    "pin_min": (12, 6, 20),
}
#: Kategorien der Feststellungen (Standard; je Kommune als Liste einstellbar)
KATEGORIEN = ["Bewirtschaftung", "Grenze/Fläche", "Schaden", "Auflagen", "Sonstiges"]
SICHERHEIT = ("pin", "mdm")
#: Rand um Pachtflächen bzw. Gebiet, der in der Karte des Pakets mitkommt (m)
PUFFER_M = 200
#: Stufen des AdV-Kachelgitters im Paket: von der Übersicht (≈ 76 m/px) bis etwa 1:2.500 (≈ 0,6 m/px)
STUFEN = range(6, 14)
#: grobe Größe einer Kachel der Grundkarte für die Schätzung (Byte; gemessen: farbig im Mittel etwa 44 KB)
KACHEL_SCHAETZUNG = 40_000
#: so viele Kacheln gleichzeitig abrufen (zurückhaltend gegenüber dem Dienst) und je Runde
PARALLEL, RUNDE = 6, 60
#: Größe der Blöcke in der Datenbank (Byte)
BLOCK = 8 * 1024 * 1024
#: nur diese Hintergründe kommen ins Paket (Entscheidung 29.11.2026: offline nur basemap.de)
HINTERGRUENDE = tuple(d["id"] for d in karte.HINTERGRUND_STANDARD)
ART_PACKEN = "aussendienst_paket"
MAGIE = b"PACHTPAKET1\n"
#: Kennung verschlüsselter Blöcke in der Datenbank (#89): Kennung, 12 Byte Nonce, AES-256-GCM-Chiffrat mit Prüfwert
VERSCHLUESSELT = b"\x00PVAG1\x00\x01"

log = logging.getLogger("pachtserver.aussendienst")


def _blockschluessel(db, paket_id: int) -> bytes | None:
    """Schlüssel für die Blöcke eines Pakets, abgeleitet aus PACHT_MANDANTEN_SCHLUESSEL (liegt nicht in der Datenbank)
    und an Datenbank und Paket gebunden. Ohne Schlüssel bleiben die Blöcke unverschlüsselt (mit Warnung)."""
    geheim = wert("PACHT_MANDANTEN_SCHLUESSEL")
    if not geheim:
        return None
    with db.get_cursor() as cur:
        cur.execute("SELECT current_database() AS d;")
        datenbank = cur.fetchone()["d"]
    return hmac.new(geheim.encode(), f"pacht-aussendienst:{datenbank}:{int(paket_id)}".encode(), hashlib.sha256).digest()


def _verschluesseln(schluessel: bytes | None, paket_id: int, nr: int, daten: bytes) -> bytes:
    if schluessel is None:
        return daten
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    nonce = os.urandom(12)
    return VERSCHLUESSELT + nonce + AESGCM(schluessel).encrypt(nonce, daten, f"{paket_id}:{nr}".encode())


def _entschluesseln(db, paket_id: int, nr: int, daten: bytes) -> bytes:
    if not daten.startswith(VERSCHLUESSELT):
        return daten  # vor #89 gepackt bzw. ohne Schlüssel
    schluessel = _blockschluessel(db, paket_id)
    if schluessel is None:
        raise HTTPException(503, "Das Paket ist verschlüsselt, der Schlüssel (PACHT_MANDANTEN_SCHLUESSEL) fehlt.")
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    rest = daten[len(VERSCHLUESSELT):]
    try:
        return AESGCM(schluessel).decrypt(rest[:12], rest[12:], f"{paket_id}:{nr}".encode())
    except InvalidTag as exc:
        raise HTTPException(409, "Das Paket lässt sich nicht entschlüsseln (Schlüssel geändert?) – bitte neu packen.") from exc


def einstellungen(db) -> dict[str, Any]:
    st = StammdatenService(db)
    erg: dict[str, Any] = {}
    for k, (standard, lo, hi) in GRENZEN.items():
        try:
            wert = type(standard)(st.get_einstellung(f"aussendienst.{k}", str(standard)) or standard)
        except ValueError:
            wert = standard
        erg[k] = min(max(wert, lo), hi)
    s = st.get_einstellung("aussendienst.sicherheit", "pin")
    erg["sicherheit"] = s if s in SICHERHEIT else "pin"
    try:
        k = json.loads(st.get_einstellung("aussendienst.kategorien", "") or "null")
    except ValueError:
        k = None
    erg["kategorien"] = [str(x) for x in k if str(x).strip()] if isinstance(k, list) and k else list(KATEGORIEN)
    return erg


def einstellungen_speichern(db, daten: dict) -> dict[str, Any]:
    st = StammdatenService(db)
    if "sicherheit" in daten:
        if daten["sicherheit"] not in SICHERHEIT:
            raise schreiben.Unzulaessig("Sicherheit bitte „pin“ (ohne Geräteverwaltung) oder „mdm“ wählen.")
        st.set_einstellung("aussendienst.sicherheit", daten["sicherheit"])
    if "kategorien" in daten:
        k = daten["kategorien"]
        if not isinstance(k, list) or not all(isinstance(x, str) for x in k):
            raise schreiben.Unzulaessig("Die Kategorien müssen eine Liste von Texten sein.")
        k = list(dict.fromkeys(x.strip()[:60] for x in k if x.strip()))
        if not 1 <= len(k) <= 30:
            raise schreiben.Unzulaessig("Bitte 1 bis 30 Kategorien angeben.")
        st.set_einstellung("aussendienst.kategorien", json.dumps(k, ensure_ascii=False))
    for k, (standard, lo, hi) in GRENZEN.items():
        if k not in daten:
            continue
        try:
            wert = type(standard)(daten[k])
        except (TypeError, ValueError) as exc:
            raise schreiben.Unzulaessig(f"„{k}“ muss eine Zahl sein.") from exc
        if not lo <= wert <= hi:
            raise schreiben.Unzulaessig(f"„{k}“ muss zwischen {lo} und {hi} liegen.")
        st.set_einstellung(f"aussendienst.{k}", str(wert))
    return einstellungen(db)


# --------------------------------------------------------------------------------------------------------------
# Aufträge
# --------------------------------------------------------------------------------------------------------------
_AUFTRAG = """a.id, a.titel, a.termin, a.zustaendig_kennung, a.zustaendig_name, a.art, a.auswahl, a.hintergrund,
              a.weitere_dokumente, a.status, a.angelegt_kennung, a.akteur, a.angelegt_am"""


def _pakete_aufraeumen(db) -> None:
    """Abgelaufene Pakete: Blöcke löschen (das Tablet löscht sein Paket beim Ablauf selbst)."""
    with db.get_cursor() as cur:
        cur.execute("""DELETE FROM pacht.aussendienst_paket_block b USING pacht.aussendienst_paket p
                       WHERE b.paket_id = p.id AND p.gueltig_bis < now();""")


def auftraege_liste(db, nur_meine: bool) -> list[dict[str, Any]]:
    _pakete_aufraeumen(db)
    with db.get_cursor() as cur:
        cur.execute(f"""SELECT {_AUFTRAG},
                               (SELECT to_jsonb(p) - 'inhalt' FROM pacht.aussendienst_paket p WHERE p.auftrag_id = a.id
                                ORDER BY p.id DESC LIMIT 1) AS paket
                        FROM pacht.aussendienst_auftrag a
                        WHERE a.status = 'offen' AND (NOT %s OR a.zustaendig_kennung = %s OR a.angelegt_kennung = %s)
                        ORDER BY a.termin NULLS LAST, a.id DESC;""",
                    (nur_meine, db.benutzer.kennung, db.benutzer.kennung))
        return [_auftrag_json(dict(r)) for r in cur.fetchall()]


def _auftrag_json(a: dict) -> dict[str, Any]:
    for k in ("termin", "angelegt_am"):
        if a.get(k) is not None and hasattr(a[k], "isoformat"):
            a[k] = a[k].isoformat()
    return a


def auftrag(db, auftrag_id: int) -> dict[str, Any]:
    with db.get_cursor() as cur:
        cur.execute(f"SELECT {_AUFTRAG} FROM pacht.aussendienst_auftrag a WHERE a.id = %s;", (auftrag_id,))
        r = cur.fetchone()
    if not r:
        raise HTTPException(404, "Außendienst-Auftrag nicht gefunden.")
    return _auftrag_json(dict(r))


def _auswahl_pruefen(art: str, auswahl: Any) -> dict[str, Any]:
    if not isinstance(auswahl, dict):
        raise schreiben.Unzulaessig("Die Auswahl fehlt.")
    if art == "gebiet":
        if auswahl.get("gebiet_id"):
            return {"gebiet_id": int(auswahl["gebiet_id"])}
        b = auswahl.get("bbox")
        if isinstance(b, list) and len(b) == 4 and all(isinstance(x, (int, float)) for x in b) and b[0] < b[2] and b[1] < b[3]:
            return {"bbox": [float(x) for x in b]}
        raise schreiben.Unzulaessig("Bitte ein Gebiet wählen: Kartenausschnitt oder gespeichertes Gebiet.")
    if art == "vertraege":
        nummern = [str(n).strip() for n in auswahl.get("nummern") or [] if str(n).strip()]
        if not nummern:
            raise schreiben.Unzulaessig("Bitte mindestens einen Vertrag angeben.")
        return {"nummern": list(dict.fromkeys(nummern))}
    if art == "aufgabe":
        if not auswahl.get("aufgabe_id"):
            raise schreiben.Unzulaessig("Bitte eine Aufgabe wählen.")
        return {"aufgabe_id": int(auswahl["aufgabe_id"])}
    raise schreiben.Unzulaessig("Unbekannte Art der Auswahl.")


def auftrag_anlegen(db, daten: dict) -> dict[str, Any]:
    titel = str(daten.get("titel") or "").strip()
    if not titel:
        raise schreiben.Unzulaessig("Bitte einen Titel angeben.")
    art = str(daten.get("art") or "")
    auswahl = _auswahl_pruefen(art, daten.get("auswahl"))
    hintergrund = str(daten.get("hintergrund") or "")
    if hintergrund and hintergrund not in HINTERGRUENDE:
        raise schreiben.Unzulaessig("Ohne Netz gibt es nur die Grundkarte von basemap.de als Hintergrund.")
    termin = daten.get("termin") or None
    zk = str(daten.get("zustaendig_kennung") or db.benutzer.kennung)
    zn = str(daten.get("zustaendig_name") or (db.benutzer.name if zk == db.benutzer.kennung else zk))
    with db.get_cursor() as cur:
        cur.execute("""INSERT INTO pacht.aussendienst_auftrag (titel, termin, zustaendig_kennung, zustaendig_name, art,
                           auswahl, hintergrund, weitere_dokumente, angelegt_kennung, akteur)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id;""",
                    (titel[:200], termin, zk, zn, art, json.dumps(auswahl), hintergrund,
                     bool(daten.get("weitere_dokumente")), db.benutzer.kennung, db.benutzer.akteur))
        neu = cur.fetchone()["id"]
    a = auftrag(db, neu)
    a["umfang"] = umfang(db, a)
    return a


def _beteiligt(db, zustaendig: str, angelegt: str) -> bool:
    """Zuständige Person oder wer den Auftrag angelegt hat (Sicherheit #16)."""
    return db.benutzer.kennung in (zustaendig, angelegt)


def _steuern_pruefen(db, zustaendig: str, angelegt: str) -> None:
    """Packen, Widerrufen, Erledigen: Beteiligte und der Innendienst (Recht „bearbeiten“), nicht jede Außendienstkraft."""
    if not (_beteiligt(db, zustaendig, angelegt) or hat_recht(db.benutzer.rollen, "bearbeiten")):
        raise HTTPException(403, "Das geht nur für eigene Außendienst-Aufträge.")


def auftrag_erledigen(db, auftrag_id: int) -> None:
    """Auftrag schließen; seine Pakete werden widerrufen (Geräte löschen sie beim nächsten Kontakt)."""
    a = auftrag(db, auftrag_id)
    _steuern_pruefen(db, a["zustaendig_kennung"], a["angelegt_kennung"])
    with db.get_cursor() as cur:
        cur.execute("UPDATE pacht.aussendienst_auftrag SET status = 'erledigt', geaendert_am = now() WHERE id = %s;",
                    (auftrag_id,))
        cur.execute("""UPDATE pacht.aussendienst_paket SET status = 'widerrufen', widerrufen_am = now(),
                           widerrufen_von = %s WHERE auftrag_id = %s AND status <> 'widerrufen';""",
                    (db.benutzer.akteur, auftrag_id))
        cur.execute("""DELETE FROM pacht.aussendienst_paket_block WHERE paket_id IN
                       (SELECT id FROM pacht.aussendienst_paket WHERE auftrag_id = %s);""", (auftrag_id,))


# --------------------------------------------------------------------------------------------------------------
# Umfang: Verträge, Kartengebiet, Kacheln, Schätzung
# --------------------------------------------------------------------------------------------------------------
def _vertrag_ids(db, a: dict) -> list[int]:
    art, w = a["art"], a["auswahl"]
    with db.get_cursor() as cur:
        if art == "vertraege":
            cur.execute("SELECT id, vertragsnummer FROM pacht.vertrag WHERE vertragsnummer = ANY(%s);", (w["nummern"],))
            gefunden = {r["vertragsnummer"]: r["id"] for r in cur.fetchall()}
            fehlt = [n for n in w["nummern"] if n not in gefunden]
            if fehlt:
                raise schreiben.Unzulaessig(f"Vertrag nicht gefunden: {', '.join(fehlt)}.")
            return [gefunden[n] for n in w["nummern"]]
        if art == "aufgabe":
            cur.execute(
                """
                SELECT DISTINCT v.id FROM pacht.vertrag v WHERE v.id IN (
                    SELECT vertrag_id FROM pacht.aufgabe WHERE id = %(a)s AND vertrag_id IS NOT NULL
                    UNION SELECT vertrag_id FROM pacht.aufgabe_objekt WHERE aufgabe_id = %(a)s AND vertrag_id IS NOT NULL
                    UNION SELECT pf.vertrag_id FROM pacht.aufgabe_objekt o JOIN pacht.pacht_flaeche pf ON pf.id = o.pacht_flaeche_id
                          WHERE o.aufgabe_id = %(a)s
                    UNION SELECT v2.id FROM pacht.aufgabe_objekt o JOIN pacht.vertrag v2 ON v2.paechter_id = o.partei_id
                          WHERE o.aufgabe_id = %(a)s AND v2.status = 'AKTIV')
                ORDER BY v.id;
                """, {"a": w["aufgabe_id"]})
            ids = [r["id"] for r in cur.fetchall()]
            if not ids:
                cur.execute("SELECT 1 FROM pacht.aufgabe WHERE id = %s;", (w["aufgabe_id"],))
                if not cur.fetchone():
                    raise schreiben.Unzulaessig("Die Aufgabe gibt es nicht (mehr).")
            return ids
        cur.execute(f"""SELECT DISTINCT v.id FROM pacht.vertrag v JOIN pacht.pacht_flaeche pf ON pf.vertrag_id = v.id
                        WHERE v.status = 'AKTIV' AND pf.aktiv AND ST_Intersects(pf.geom, ({_gebiet_sql(w)}))
                        ORDER BY v.id;""", _gebiet_werte(w))
        return [r["id"] for r in cur.fetchall()]


def _gebiet_sql(w: dict) -> str:
    if w.get("gebiet_id"):
        return "SELECT ST_Union(geom) FROM pacht.gebiet_teil WHERE gebiet_id = %s"
    return "SELECT ST_MakeEnvelope(%s, %s, %s, %s, 25832)"


def _gebiet_werte(w: dict) -> tuple:
    return (w["gebiet_id"],) if w.get("gebiet_id") else tuple(w["bbox"])


def _abdeckung(db, a: dict, ids: list[int]) -> tuple[str | None, float]:
    """Kartengebiet des Pakets: Pachtflächen der Verträge (und das gewählte Gebiet) mit Rand; WKT und km²."""
    teile = ["SELECT geom FROM pacht.pacht_flaeche WHERE aktiv AND vertrag_id = ANY(%s)"]
    werte: list[Any] = [ids]
    if a["art"] == "gebiet":
        teile.append(_gebiet_sql(a["auswahl"]))
        werte.extend(_gebiet_werte(a["auswahl"]))
    with db.get_cursor() as cur:
        cur.execute(f"""WITH g AS ({' UNION ALL '.join(teile)})
                        SELECT ST_AsText(b) AS wkt, ST_Area(b) / 1e6 AS km2
                        FROM (SELECT ST_Buffer(ST_Union(ST_MakeValid(geom)), %s, 4) AS b FROM g) x
                        WHERE b IS NOT NULL;""", (*werte, PUFFER_M))
        r = cur.fetchone()
    return (r["wkt"], float(r["km2"])) if r else (None, 0.0)


def _kacheln(db, wkt: str) -> list[tuple[int, int, int]]:
    """(Stufe, Spalte, Zeile) aller Kacheln des AdV-Gitters, die das Kartengebiet berühren."""
    erg: list[tuple[int, int, int]] = []
    x0, y0 = karte.URSPRUNG
    with db.get_cursor() as cur:
        for z in STUFEN:
            b = karte.KACHEL_PX * karte.AUFLOESUNGEN[z]
            cur.execute(
                """
                WITH c AS (SELECT ST_GeomFromText(%(w)s, 25832) AS g),
                     r AS (SELECT floor((ST_XMin(g) - %(x0)s) / %(b)s)::int AS s0, floor((ST_XMax(g) - %(x0)s) / %(b)s)::int AS s1,
                                  floor((%(y0)s - ST_YMax(g)) / %(b)s)::int AS z0, floor((%(y0)s - ST_YMin(g)) / %(b)s)::int AS z1
                           FROM c)
                SELECT sp, ze FROM c, r, generate_series(r.s0, r.s1) sp, generate_series(r.z0, r.z1) ze
                WHERE ST_Intersects(c.g, ST_MakeEnvelope(%(x0)s + sp * %(b)s, %(y0)s - (ze + 1) * %(b)s,
                                                        %(x0)s + (sp + 1) * %(b)s, %(y0)s - ze * %(b)s, 25832))
                ORDER BY ze, sp;
                """, {"w": wkt, "x0": x0, "y0": y0, "b": b})
            erg.extend((z, r["sp"], r["ze"]) for r in cur.fetchall())
    return erg


def _dokumente(db, ids: list[int], weitere: bool) -> list[dict[str, Any]]:
    """Aktuelle Dokumente der Verträge; Lageplan und Vertragsscan immer, weitere nur auf Wunsch."""
    with db.get_cursor() as cur:
        cur.execute("""SELECT d.id, d.vertrag_id, d.dokument_art_code AS art, d.titel, d.dateiname, d.mime_type,
                              d.groesse_bytes, d.blatt_nr, d.dokument_datum
                       FROM pacht.dokument d WHERE d.vertrag_id = ANY(%s) AND d.ist_aktiv
                         AND (%s OR d.dokument_art_code IN ('LAGEPLAN', 'VERTRAG_SCAN'))
                       ORDER BY d.vertrag_id, d.dokument_art_code, d.blatt_nr NULLS FIRST, d.id;""", (ids, weitere))
        return [dict(r) for r in cur.fetchall()]


def umfang(db, a: dict) -> dict[str, Any]:
    """Was ins Paket käme, mit Schätzung der Größe und Prüfung der Obergrenzen der Kommune."""
    e = einstellungen(db)
    ids = _vertrag_ids(db, a)
    wkt, km2 = _abdeckung(db, a, ids) if ids or a["art"] == "gebiet" else (None, 0.0)
    kacheln = len(_kacheln(db, wkt)) if wkt and a["hintergrund"] else 0
    doks = _dokumente(db, ids, a["weitere_dokumente"]) if ids else []
    with db.get_cursor() as cur:
        cur.execute("SELECT count(*) AS n FROM public.ax_flurstueck WHERE endet IS NULL "
                    "AND ST_Intersects(wkb_geometry, ST_GeomFromText(%s, 25832));", (wkt or "POINT EMPTY",))
        flurstuecke = cur.fetchone()["n"] if wkt else 0
    byte = kacheln * KACHEL_SCHAETZUNG + sum(int(d["groesse_bytes"] or 0) for d in doks) + 4000 * len(ids) \
        + 1500 * flurstuecke
    probleme = []
    if not ids:
        probleme.append("Die Auswahl enthält keinen Vertrag.")
    if len(ids) > e["max_vertraege"]:
        probleme.append(f"{len(ids)} Verträge – höchstens {e['max_vertraege']} je Paket.")
    if km2 > e["max_km2"]:
        probleme.append(f"Die Karte umfasst {km2:.1f} km² – höchstens {e['max_km2']:g} km² je Paket.".replace(".", ","))
    if byte > e["max_mb"] * 1024 * 1024:
        probleme.append(f"Das Paket würde etwa {byte / 1024 / 1024:.0f} MB groß – höchstens {e['max_mb']} MB.")
    return {"vertraege": len(ids), "km2": round(km2, 2), "kacheln": kacheln, "dokumente": len(doks),
            "flurstuecke": flurstuecke, "groesse_geschaetzt": byte, "probleme": probleme}


def umfang_von(db, auftrag_id: int) -> dict[str, Any]:
    return umfang(db, auftrag(db, auftrag_id))


# --------------------------------------------------------------------------------------------------------------
# Packen
# --------------------------------------------------------------------------------------------------------------
class _Schreiber:
    """Schreibt das Paket als Folge von Datensätzen in Blöcken in die Datenbank."""

    def __init__(self, db, paket_id: int, max_byte: int):
        self.db, self.paket_id, self.max_byte = db, paket_id, max_byte
        self.schluessel = _blockschluessel(db, paket_id)  # verschlüsselt ablegen (#89)
        if self.schluessel is None:
            log.warning("Außendienst-Paket unverschlüsselt in der Datenbank: PACHT_MANDANTEN_SCHLUESSEL fehlt")
        self.puffer = bytearray(MAGIE)
        self.nr = 0
        self.groesse = len(MAGIE)

    def satz(self, name: str, typ: str, inhalt: bytes) -> None:
        kopf = json.dumps({"n": name, "t": typ, "l": len(inhalt)}, separators=(",", ":")).encode()
        self.puffer += struct.pack(">I", len(kopf)) + kopf + inhalt
        self.groesse += 4 + len(kopf) + len(inhalt)
        if self.groesse > self.max_byte:
            raise schreiben.Unzulaessig(f"Das Paket wird größer als {self.max_byte // 1024 // 1024} MB – bitte die "
                                        "Auswahl verkleinern oder weniger Dokumente mitnehmen.")
        while len(self.puffer) >= BLOCK:
            self._block(bytes(self.puffer[:BLOCK]))
            del self.puffer[:BLOCK]

    def json(self, name: str, wert: Any) -> None:
        self.satz(name, "application/json", json.dumps(wert, ensure_ascii=False, default=str,
                                                       separators=(",", ":")).encode())

    def _block(self, daten: bytes) -> None:
        with self.db.get_cursor() as cur:
            cur.execute("INSERT INTO pacht.aussendienst_paket_block (paket_id, nr, inhalt) VALUES (%s, %s, %s);",
                        (self.paket_id, self.nr, _verschluesseln(self.schluessel, self.paket_id, self.nr, daten)))
        self.nr += 1

    def schliessen(self) -> int:
        kopf = json.dumps({"n": "ende"}).encode()
        self.puffer += struct.pack(">I", len(kopf)) + kopf
        self.groesse += 4 + len(kopf)
        if self.puffer:
            self._block(bytes(self.puffer))
            self.puffer.clear()
        return self.groesse


def _daten(db, ids: list[int], doks: list[dict]) -> dict[str, Any]:
    """Sachdaten der Verträge für die Ansicht ohne Netz – ohne Bankverbindung und Kassenzeichen."""
    with db.get_cursor() as cur:
        cur.execute("""SELECT v.id, v.vertragsnummer, v.status, v.vertragsart, v.pachtbeginn, v.pachtende,
                              v.kuendigungsfrist_monate, v.zahlungsweise, v.pachtzins_pauschal_eur, v.aktenzeichen,
                              v.besondere_vereinbarungen, v.paechter_id
                       FROM pacht.vertrag v WHERE v.id = ANY(%s) ORDER BY v.vertragsnummer;""", (ids,))
        vertraege = [dict(r) for r in cur.fetchall()]
        cur.execute("""SELECT p.id, p.anrede, p.nachname_oder_firma, p.vorname, p.strasse_hausnr, p.plz, p.ort,
                              p.telefon, p.email, p.betriebsnummer_lw
                       FROM pacht.partei p WHERE p.id IN (SELECT paechter_id FROM pacht.vertrag WHERE id = ANY(%s));""",
                    (ids,))
        paechter = {r["id"]: dict(r) for r in cur.fetchall()}
        cur.execute("""SELECT pf.id, pf.vertrag_id, pf.los_bezeichnung, nk.bezeichnung AS nutzungsart, pf.aktiv,
                              round(pf.flaeche_gis_m2::numeric, 0) AS flaeche_m2, pf.pachtzins_berechnet_eur, pf.auflagen,
                              COALESCE((SELECT json_agg(json_build_object(
                                  'nr', r.zaehler::text || COALESCE('/' || r.nenner::text, ''), 'flur', r.flurnummer,
                                  'anteil_prozent', round(r.anteil_prozent::numeric, 1)) ORDER BY r.zaehler, r.nenner)
                                FROM pacht.pacht_flurstueck_ref r
                                WHERE r.pacht_flaeche_id = pf.id AND r.status_zuordnung = 'AKTIV'), '[]') AS flurstuecke
                       FROM pacht.pacht_flaeche pf LEFT JOIN pacht.nutzungsart_katalog nk ON nk.code = pf.nutzungsart_code
                       WHERE pf.vertrag_id = ANY(%s) AND pf.aktiv ORDER BY pf.los_bezeichnung;""", (ids,))
        lose = [dict(r) for r in cur.fetchall()]
        cur.execute("""SELECT a.id, a.titel, a.beschreibung, a.status, a.faellig_am, a.prioritaet, a.vertrag_id,
                              COALESCE((SELECT json_agg(json_build_object('id', o.id, 'bezeichnung', o.bezeichnung,
                                  'erledigt', o.erledigt, 'vertrag_id', COALESCE(o.vertrag_id, pf.vertrag_id),
                                  'pacht_flaeche_id', o.pacht_flaeche_id) ORDER BY o.position, o.id)
                                FROM pacht.aufgabe_objekt o LEFT JOIN pacht.pacht_flaeche pf ON pf.id = o.pacht_flaeche_id
                                WHERE o.aufgabe_id = a.id), '[]') AS objekte
                       FROM pacht.aufgabe a
                       WHERE a.status NOT IN ('ERLEDIGT', 'VERWORFEN') AND (a.vertrag_id = ANY(%(ids)s) OR EXISTS (
                           SELECT 1 FROM pacht.aufgabe_objekt o LEFT JOIN pacht.pacht_flaeche pf ON pf.id = o.pacht_flaeche_id
                           WHERE o.aufgabe_id = a.id AND COALESCE(o.vertrag_id, pf.vertrag_id) = ANY(%(ids)s)))
                       ORDER BY a.faellig_am NULLS LAST, a.id;""", {"ids": ids})
        aufgaben = [dict(r) for r in cur.fetchall()]
    for v in vertraege:
        v["paechter"] = paechter.get(v.pop("paechter_id"))
        v["lose"] = [lo for lo in lose if lo["vertrag_id"] == v["id"]]
        v["dokumente"] = [{k: d[k] for k in ("id", "art", "titel", "dateiname", "mime_type", "groesse_bytes",
                                              "blatt_nr", "dokument_datum")} for d in doks if d["vertrag_id"] == v["id"]]
    return {"vertraege": vertraege, "aufgaben": aufgaben}


def _aufgabe_ids(db, ids: list[int]) -> list[int]:
    """Offene Aufgaben, die mit den Verträgen ins Paket kommen (wie in _daten)."""
    with db.get_cursor() as cur:
        cur.execute("""SELECT a.id FROM pacht.aufgabe a
                       WHERE a.status NOT IN ('ERLEDIGT', 'VERWORFEN') AND (a.vertrag_id = ANY(%(ids)s) OR EXISTS (
                           SELECT 1 FROM pacht.aufgabe_objekt o LEFT JOIN pacht.pacht_flaeche pf ON pf.id = o.pacht_flaeche_id
                           WHERE o.aufgabe_id = a.id AND COALESCE(o.vertrag_id, pf.vertrag_id) = ANY(%(ids)s)));""",
                    {"ids": ids})
        return [r["id"] for r in cur.fetchall()]


def _geojson(db, sql: str, werte: tuple) -> dict[str, Any]:
    with db.get_cursor() as cur:
        cur.execute(f"""SELECT json_build_object('type', 'FeatureCollection', 'features',
                               COALESCE(json_agg(json_build_object('type', 'Feature', 'geometry',
                                   ST_AsGeoJSON(ST_SimplifyPreserveTopology(x.geom, 0.05), 2)::json,
                                   'properties', to_jsonb(x) - 'geom')), '[]')) AS fc
                        FROM ({sql}) x;""", werte)
        return cur.fetchone()["fc"]


def paket_beauftragen(db, auftrag_id: int) -> dict[str, Any]:
    """Paket für den Auftrag anlegen und das Packen als Hintergrundaufgabe beauftragen."""
    a = auftrag(db, auftrag_id)
    _steuern_pruefen(db, a["zustaendig_kennung"], a["angelegt_kennung"])
    if a["status"] != "offen":
        raise schreiben.Unzulaessig("Der Auftrag ist erledigt.")
    u = umfang(db, a)
    if u["probleme"]:
        raise schreiben.Unzulaessig(" ".join(u["probleme"]))
    e = einstellungen(db)
    with db.get_cursor() as cur:
        cur.execute("""INSERT INTO pacht.aussendienst_paket (auftrag_id, gueltig_bis, angelegt_kennung)
                       VALUES (%s, now() + make_interval(days => %s), %s) RETURNING id;""",
                    (auftrag_id, int(e["gueltig_tage"]), db.benutzer.kennung))
        paket_id = cur.fetchone()["id"]
    job = auftraege.anlegen(db, ART_PACKEN, {"paket_id": paket_id})
    with db.get_cursor() as cur:
        cur.execute("UPDATE pacht.aussendienst_paket SET job_id = %s WHERE id = %s;", (job["id"], paket_id))
    return {"paket_id": paket_id, "auftrag": auftraege.oeffentlich(job)}


@auftraege.aufgabe(ART_PACKEN, "Außendienst-Paket packen", "aussendienst", direkt=False)  # nur über den Auftrag
def packen(db, parameter: dict, fortschritt: Callable[[int, int, str], bool]) -> dict[str, Any]:
    paket_id = int(parameter["paket_id"])
    with db.get_cursor() as cur:
        cur.execute("SELECT auftrag_id, gueltig_bis FROM pacht.aussendienst_paket WHERE id = %s;", (paket_id,))
        p = cur.fetchone()
    if not p:
        raise ValueError("Das Paket gibt es nicht mehr.")
    a = auftrag(db, p["auftrag_id"])
    e = einstellungen(db)
    try:
        return _packen(db, paket_id, a, e, p["gueltig_bis"], fortschritt)
    except Exception:
        with db.get_cursor() as cur:
            cur.execute("DELETE FROM pacht.aussendienst_paket_block WHERE paket_id = %s;", (paket_id,))
        raise


def _packen(db, paket_id: int, a: dict, e: dict, gueltig_bis, fortschritt) -> dict[str, Any]:
    fortschritt(0, 100, "Auswahl wird ermittelt …")
    ids = _vertrag_ids(db, a)
    wkt, km2 = _abdeckung(db, a, ids)
    if not ids or not wkt:
        raise schreiben.Unzulaessig("Die Auswahl enthält keinen Vertrag.")
    doks = _dokumente(db, ids, a["weitere_dokumente"])
    kacheln = _kacheln(db, wkt) if a["hintergrund"] else []
    stand = datetime.now(timezone.utc)
    w = _Schreiber(db, paket_id, int(e["max_mb"]) * 1024 * 1024)
    hg = next((d for d in kartendienste.dienste(getattr(db, "mandant_einstellungen", None))
               if d["id"] == a["hintergrund"]), None) if a["hintergrund"] else None
    w.json("kopf.json", {
        "format": 1, "paket_id": paket_id, "auftrag": {k: a[k] for k in ("id", "titel", "termin", "zustaendig_name", "art")},
        "stand": stand.isoformat(), "gueltig_bis": gueltig_bis.isoformat(), "sicherheit": e["sicherheit"],
        "erfassen": {k: e[k] for k in ("kategorien", "fotos_je_auftrag", "fotos_je_feststellung", "foto_kante_px")},
        "hintergrund": {"titel": hg.get("titel"), "quelle": hg.get("quelle") or ""} if hg else None,
        "kachelgitter": {"ursprung": list(karte.URSPRUNG), "groesse": karte.KACHEL_PX,
                         "aufloesungen": [karte.AUFLOESUNGEN[z] for z in STUFEN], "stufen": list(STUFEN)}})
    fortschritt(5, 100, "Verträge, Pächter und Pachtflächen …")
    w.json("daten.json", _daten(db, ids, doks))
    w.json("pachtflaechen.geojson", _geojson(db, """
        SELECT pf.id, pf.vertrag_id, v.vertragsnummer, pf.los_bezeichnung, pf.geom
        FROM pacht.pacht_flaeche pf JOIN pacht.vertrag v ON v.id = pf.vertrag_id
        WHERE pf.aktiv AND pf.vertrag_id = ANY(%s)""", (ids,)))
    w.json("flurstuecke.geojson", _geojson(db, """
        SELECT f.gml_id::text AS gml_id, f.zaehler::text || COALESCE('/' || f.nenner::text, '') AS nr, f.flurnummer AS flur,
               f.wkb_geometry AS geom
        FROM public.ax_flurstueck f WHERE f.endet IS NULL AND ST_Intersects(f.wkb_geometry, ST_GeomFromText(%s, 25832))""",
                                             (wkt,)))
    w.json("gebiet.geojson", _geojson(db, "SELECT ST_GeomFromText(%s, 25832) AS geom", (wkt,)))

    fehlend = 0
    if kacheln and hg:
        def frist() -> float:  # kartendienste erwartet eine monotone Endzeit, keine Dauer
            return time.monotonic() + kartendienste.zeitlimit(hg)
        try:
            g = kartendienste._gitter(hg, frist())
        except (urllib.error.URLError, OSError, kartendienste.DienstFehler) as exc:
            raise schreiben.Unzulaessig("Die Grundkarte ist nicht erreichbar – bitte später noch einmal oder ohne "
                                        "Hintergrund packen.") from exc
        stufen = {}
        for z in STUFEN:
            s = min(g.stufen, key=lambda s: abs(s.aufloesung / karte.AUFLOESUNGEN[z] - 1))
            if abs(s.aufloesung / karte.AUFLOESUNGEN[z] - 1) > 0.01:
                raise schreiben.Unzulaessig("Das Kachelgitter der Grundkarte passt nicht – bitte ohne Hintergrund packen.")
            stufen[z] = s
        def holen(k: tuple[int, int, int]) -> bytes | None:
            z, sp, ze = k
            try:
                return kartendienste.abrufen(kartendienste._kachel_url(g, hg, stufen[z], ze, sp), frist(),
                                             streng=kartendienste._streng(hg))
            except urllib.error.HTTPError as exc:
                if exc.code in (400, 404):  # Rand des Dienstgebiets
                    return None
                raise schreiben.Unzulaessig(f"Die Grundkarte ist nicht erreichbar ({exc.code}) – bitte später noch "
                                            "einmal oder ohne Hintergrund packen.") from exc
            except (urllib.error.URLError, OSError, kartendienste.DienstFehler) as exc:
                raise schreiben.Unzulaessig("Die Grundkarte ist nicht erreichbar – bitte später noch einmal oder "
                                            "ohne Hintergrund packen.") from exc

        # gleichzeitig abrufen, der Reihe nach schreiben (das Paket bleibt in fester Reihenfolge)
        with ThreadPoolExecutor(max_workers=PARALLEL) as pool:
            for start in range(0, len(kacheln), RUNDE):
                if fortschritt(10 + int(70 * start / len(kacheln)), 100,
                               f"Kartenkacheln {start} von {len(kacheln)} …") is False:
                    raise auftraege.Abgebrochen()
                runde = kacheln[start:start + RUNDE]
                for (z, sp, ze), daten in zip(runde, pool.map(holen, runde)):
                    if daten is None:
                        fehlend += 1
                    else:
                        w.satz(f"k/{z}/{sp}/{ze}", g.format or "image/png", daten)

    from .dokumente import _inhalt_lesen
    zuordnung = os.environ.get("PACHT_ABLAGE_ZUORDNUNG", "")
    dok_fehlt = 0
    for i, d in enumerate(doks):
        if fortschritt(80 + int(18 * i / max(1, len(doks))), 100, f"Dokumente {i} von {len(doks)} …") is False:
            raise auftraege.Abgebrochen()
        try:
            w.satz(f"d/{d['id']}", d["mime_type"] or "application/octet-stream", _inhalt_lesen(db, d["id"], zuordnung))
        except (OSError, ValueError):
            dok_fehlt += 1  # Datei in der Ablage nicht erreichbar – das Paket kommt ohne sie
    inhalt = {"vertraege": len(ids), "km2": round(km2, 2), "kacheln": len(kacheln) - fehlend,
              "dokumente": len(doks) - dok_fehlt, "dokumente_fehlen": dok_fehlt}
    w.json("index.json", {"inhalt": inhalt, "stand": stand.isoformat()})
    groesse = w.schliessen()
    with db.get_cursor() as cur:
        cur.execute("""UPDATE pacht.aussendienst_paket SET status = 'fertig', stand = %s, groesse = %s, inhalt = %s
                       WHERE id = %s;""", (stand, groesse, json.dumps({**inhalt, "vertrag_ids": ids,
                                                                        "aufgabe_ids": _aufgabe_ids(db, ids)}), paket_id))
    fortschritt(100, 100, "Paket fertig.")
    return {"paket_id": paket_id, "groesse": groesse, **inhalt}


# --------------------------------------------------------------------------------------------------------------
# Herunterladen, Status, Widerruf
# --------------------------------------------------------------------------------------------------------------
def _paket(db, paket_id: int) -> dict[str, Any]:
    with db.get_cursor() as cur:
        cur.execute("""SELECT p.*, a.zustaendig_kennung, a.angelegt_kennung AS auftrag_angelegt_kennung, a.titel
                       FROM pacht.aussendienst_paket p
                       JOIN pacht.aussendienst_auftrag a ON a.id = p.auftrag_id WHERE p.id = %s;""", (paket_id,))
        r = cur.fetchone()
    if not r:
        raise HTTPException(404, "Paket nicht gefunden.")
    return dict(r)


def paket_bereit(db, paket_id: int) -> dict[str, Any]:
    """Prüft vor dem Herunterladen: fertig, nicht widerrufen, nicht abgelaufen; liefert Größe und Blockzahl."""
    p = _paket(db, paket_id)
    _laden_pruefen(db, p)
    if p["status"] == "widerrufen":
        raise HTTPException(410, "Das Paket wurde widerrufen.")
    if p["gueltig_bis"] < datetime.now(timezone.utc):
        raise HTTPException(410, "Das Paket ist abgelaufen – bitte neu packen.")
    if p["status"] == "auf_geraet":
        raise HTTPException(409, "Das Paket wurde schon auf ein Gerät geladen – bitte neu packen.")
    if p["status"] != "fertig":
        raise HTTPException(409, "Das Paket ist noch nicht fertig gepackt.")
    with db.get_cursor() as cur:
        cur.execute("SELECT count(*) AS n FROM pacht.aussendienst_paket_block WHERE paket_id = %s;", (paket_id,))
        p["bloecke"] = cur.fetchone()["n"]
    return p


def _laden_pruefen(db, p: dict) -> None:
    """Ein Paket auf ein Gerät laden dürfen nur die Beteiligten des Auftrags (Sicherheit #16)."""
    if not _beteiligt(db, p["zustaendig_kennung"], p["auftrag_angelegt_kennung"]):
        raise HTTPException(403, "Nur Pakete eigener Außendienst-Aufträge lassen sich laden.")


def block(db, paket_id: int, nr: int) -> bytes:
    with db.get_cursor() as cur:
        cur.execute("SELECT inhalt FROM pacht.aussendienst_paket_block WHERE paket_id = %s AND nr = %s;", (paket_id, nr))
        r = cur.fetchone()
    return _entschluesseln(db, paket_id, nr, bytes(r["inhalt"])) if r else b""


def erhalten(db, paket_id: int, geraet: str) -> dict[str, Any]:
    """Das Gerät hat das Paket vollständig gespeichert: Blöcke auf dem Server löschen."""
    p = _paket(db, paket_id)
    _laden_pruefen(db, p)
    if p["status"] not in ("fertig", "auf_geraet"):
        raise HTTPException(409, "Das Paket ist nicht (mehr) verfügbar.")
    with db.get_cursor() as cur:
        cur.execute("""UPDATE pacht.aussendienst_paket SET status = 'auf_geraet', heruntergeladen_am = now(), geraet = %s
                       WHERE id = %s;""", (str(geraet or "")[:200], paket_id))
        cur.execute("DELETE FROM pacht.aussendienst_paket_block WHERE paket_id = %s;", (paket_id,))
    return {"paket_id": paket_id, "status": "auf_geraet"}


def status(db, ids: list[int]) -> dict[str, Any]:
    """Stand der Pakete für die Geräte: gültig, widerrufen oder abgelaufen (unbekannte gelten als widerrufen)."""
    jetzt = datetime.now(timezone.utc)
    with db.get_cursor() as cur:
        cur.execute("SELECT id, status, gueltig_bis FROM pacht.aussendienst_paket WHERE id = ANY(%s);",
                    ([int(i) for i in ids][:50],))
        bekannt = {r["id"]: r for r in cur.fetchall()}
    erg = {}
    for i in ids[:50]:
        r = bekannt.get(int(i))
        erg[str(i)] = ("widerrufen" if not r or r["status"] == "widerrufen"
                       else "abgelaufen" if r["gueltig_bis"] < jetzt else "gueltig")
    return erg


def widerrufen(db, paket_id: int) -> dict[str, Any]:
    p = _paket(db, paket_id)
    _steuern_pruefen(db, p["zustaendig_kennung"], p["auftrag_angelegt_kennung"])
    with db.get_cursor() as cur:
        cur.execute("""UPDATE pacht.aussendienst_paket SET status = 'widerrufen', widerrufen_am = now(),
                           widerrufen_von = %s WHERE id = %s;""", (db.benutzer.akteur, paket_id))
        cur.execute("DELETE FROM pacht.aussendienst_paket_block WHERE paket_id = %s;", (paket_id,))
    return {"paket_id": paket_id, "status": "widerrufen"}


# --------------------------------------------------------------------------------------------------------------
# Abgleich (#400): Erfassungen und Fotos vom Gerät
# --------------------------------------------------------------------------------------------------------------
QUELLE_OFFLINE = "Web-Außendienst (offline)"
ARTEN = ("feststellung", "flaeche", "aufgabe_objekt", "aufgabe", "notiz")
MAX_FOTO_BYTE = 15 * 1024 * 1024


def bildart(inhalt: bytes) -> str | None:
    """Endung des Fotos nach seinem Inhalt: JPEG, sonst PNG (Geräte, die kein JPEG erzeugen können, #401)."""
    if inhalt.startswith(b"\xff\xd8"):
        return "jpg"
    if inhalt.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    return None


def _vermerk(db, vertrag_id: int | None, aktion: str, text: str, details: dict, grund: str | None = None,
             quelle: str | None = None) -> None:
    """Eintrag in der Vorgangsakte des Vertrags (Serverzeit; Erfassungszeit, Gerät und Person in den Details)."""
    if not vertrag_id:
        return
    with db.get_cursor() as cur:
        cur.execute("SELECT vertragsnummer FROM pacht.vertrag WHERE id = %s;", (vertrag_id,))
        r = cur.fetchone()
        if not r:
            return
        cur.execute("SELECT pacht.fn_vorgang_aktion('VERTRAG', %s, %s, %s, 'FACHLICH', %s, %s::jsonb, %s, NULL, NULL, %s);",
                    (str(vertrag_id), r["vertragsnummer"], aktion, text, json.dumps(details, default=str), grund, quelle))


def _geom(g: Any) -> str | None:
    if not g:
        return None
    if not isinstance(g, dict) or g.get("type") not in ("Point", "Polygon", "MultiPolygon"):
        raise schreiben.Unzulaessig("Ungültige Geometrie.")
    return json.dumps(g)


def _eigener_auftrag(db, paket_id: int) -> dict[str, Any]:
    with db.get_cursor() as cur:
        cur.execute("""SELECT p.id, p.status, p.auftrag_id, p.inhalt, a.zustaendig_kennung, a.angelegt_kennung,
                              a.art, a.auswahl
                       FROM pacht.aussendienst_paket p JOIN pacht.aussendienst_auftrag a ON a.id = p.auftrag_id
                       WHERE p.id = %s;""", (paket_id,))
        p = cur.fetchone()
    if not p:
        raise HTTPException(404, "Paket nicht gefunden.")
    if db.benutzer.kennung not in (p["zustaendig_kennung"], p["angelegt_kennung"]):
        raise HTTPException(403, "Nur Erfassungen aus eigenen Aufträgen lassen sich übertragen.")
    if p["status"] == "widerrufen":
        raise HTTPException(410, "Das Paket wurde widerrufen.")
    return dict(p)


def _ganzzahl(wert: Any) -> int | None:
    if wert is None or isinstance(wert, bool):
        return None
    try:
        return int(wert)
    except (TypeError, ValueError):
        return None


def _im_umfang(db, p: dict, e: dict) -> list[str]:
    """Verweise der Erfassung auf Vertrag, Pachtfläche und Aufgabe auf den Umfang des Pakets beschränken (#16).
    Was nicht dazugehört, wird aus der Erfassung entfernt; zurück kommen Hinweise für den Eingang."""
    umf = p.get("inhalt") or {}
    if "vertrag_ids" in umf:
        vertraege, aufgaben = set(umf["vertrag_ids"]), set(umf.get("aufgabe_ids") or [])
    else:  # Pakete von vor dieser Prüfung: Umfang aus dem Auftrag
        try:
            ids = _vertrag_ids(db, {"art": p["art"], "auswahl": p["auswahl"]})
        except schreiben.Unzulaessig:  # Vertrag oder Aufgabe inzwischen gelöscht
            ids = []
        vertraege, aufgaben = set(ids), set(_aufgabe_ids(db, ids))
    hinweise = []
    for feld in ("vertrag_id", "los_id", "aufgabe_id", "objekt_id"):
        if e.get(feld) is not None and _ganzzahl(e.get(feld)) is None:
            e[feld] = None
            hinweise.append(f"Ungültiger Verweis ({feld}) entfernt.")
        elif e.get(feld) is not None:
            e[feld] = _ganzzahl(e[feld])
    if e.get("vertrag_id") is not None and e["vertrag_id"] not in vertraege:
        e["vertrag_id"] = None
        hinweise.append("Der Vertrag gehört nicht zum Paket – Verweis entfernt.")
    if e.get("los_id") is not None:
        with db.get_cursor() as cur:
            cur.execute("SELECT vertrag_id FROM pacht.pacht_flaeche WHERE id = %s;", (e["los_id"],))
            r = cur.fetchone()
        if not r or r["vertrag_id"] not in vertraege:
            e["los_id"] = None
            hinweise.append("Die Pachtfläche gehört nicht zum Paket – Verweis entfernt.")
    if e.get("aufgabe_id") is not None and e["aufgabe_id"] not in aufgaben:
        e["aufgabe_id"], e["objekt_id"] = None, None
        hinweise.append("Die Aufgabe gehört nicht zum Paket – Verweis entfernt.")
    return hinweise


def _aufgabe_objekt_direkt(db, e: dict) -> tuple[str, str | None]:
    """Abgehakten Eintrag direkt übernehmen – außer er wurde inzwischen geändert (dann Hinweis für den Eingang)."""
    with db.get_cursor() as cur:
        cur.execute("""SELECT o.id, o.erledigt, o.erledigt_von, a.status FROM pacht.aufgabe_objekt o
                       JOIN pacht.aufgabe a ON a.id = o.aufgabe_id WHERE o.id = %s AND o.aufgabe_id = %s;""",
                    (e.get("objekt_id"), e.get("aufgabe_id")))
        o = cur.fetchone()
    if not o:
        return "neu", "Der Eintrag steht nicht mehr in der Aufgabe."
    if o["status"] in ("ERLEDIGT", "VERWORFEN"):
        return "neu", "Die Aufgabe ist inzwischen abgeschlossen."
    if o["erledigt"]:
        return "neu", f"Der Eintrag ist inzwischen schon abgehakt (von {o['erledigt_von'] or 'unbekannt'})."
    from pachtkern.aufgaben import AufgabenService
    notiz = str(e.get("text") or "").strip()
    AufgabenService(db).objekt_abhaken(int(o["id"]), True, notiz or None, db.benutzer.akteur)
    return "uebernommen", None


def erfassung_empfangen(db, paket_id: int, e: dict, geraet: str) -> dict[str, Any]:
    """Eine Erfassung vom Gerät annehmen; wiederholt (gleiche Kennung) ändert nichts."""
    p = _eigener_auftrag(db, paket_id)
    if not isinstance(e, dict) or e.get("art") not in ARTEN or not e.get("id"):
        raise schreiben.Unzulaessig("Die Erfassung ist unvollständig.")
    with db.get_cursor() as cur:
        cur.execute("SELECT id, status FROM pacht.aussendienst_erfassung WHERE kennung = %s;", (str(e["id"]),))
        vorhanden = cur.fetchone()
    if vorhanden:
        return {"kennung": e["id"], "id": vorhanden["id"], "status": vorhanden["status"], "neu": False}
    art = e["art"]
    punkt = {"type": "Point", "coordinates": e["punkt"]} if e.get("punkt") else None
    e = dict(e)
    umfang_hinweise = _im_umfang(db, p, e)
    status, hinweis, ergebnis = "neu", None, None
    if art == "aufgabe_objekt" and e.get("aufgabe_id") is not None:
        status, hinweis = _aufgabe_objekt_direkt(db, e)
        ergebnis = "beim Abgleich abgehakt" if status == "uebernommen" else None
    elif art == "aufgabe_objekt":
        hinweis = "Der Aufgabeneintrag ließ sich nicht zuordnen."
    if umfang_hinweise:
        hinweis = " ".join(umfang_hinweise + ([hinweis] if hinweis else []))
    with db.get_cursor() as cur:
        cur.execute(
            """
            INSERT INTO pacht.aussendienst_erfassung (kennung, auftrag_id, paket_id, art, kategorie, text, vertrag_id,
                pacht_flaeche_id, alkis_gml_id, aufgabe_id, aufgabe_objekt_id, erledigt, geom, geom_paket, genauigkeit_m,
                erfasst_am, erfasst_kennung, erfasst_name, geraet, status, hinweis, ergebnis, fotos_erwartet,
                erledigt_am, erledigt_von)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                    ST_SetSRID(ST_GeomFromGeoJSON(%s), 25832), ST_SetSRID(ST_GeomFromGeoJSON(%s), 25832), %s,
                    %s, %s, %s, %s, %s, %s, %s, %s, CASE WHEN %s = 'uebernommen' THEN now() END,
                    CASE WHEN %s = 'uebernommen' THEN %s END)
            RETURNING id;
            """,
            (str(e["id"]), p["auftrag_id"], paket_id, art, str(e.get("kategorie") or "")[:60],
             str(e.get("text") or "")[:5000], e.get("vertrag_id"), e.get("los_id"), e.get("gml_id"),
             e.get("aufgabe_id"), e.get("objekt_id"), e.get("erledigt"),
             _geom(e.get("geometrie") if art == "flaeche" else punkt), _geom(e.get("geometrie_paket")),
             e.get("genauigkeit"), e.get("erstellt_am") or datetime.now(timezone.utc).isoformat(),
             db.benutzer.kennung, db.benutzer.name, str(geraet or "")[:200], status, hinweis, ergebnis,
             len(e.get("fotos") or []), status, status, db.benutzer.akteur))
        neu_id = cur.fetchone()["id"]
    _vermerk(db, e.get("vertrag_id"), "AUSSENDIENST_ERFASST",
             f"Im Außendienst erfasst: {ART_TEXT[art]}" + (f" ({e['kategorie']})" if e.get("kategorie") else "")
             + (f" – {str(e.get('text'))[:200]}" if e.get("text") else "")
             + (" – beim Abgleich abgehakt" if status == "uebernommen" else ""),
             {"erfasst_am": e.get("erstellt_am"), "geraet": geraet, "person": db.benutzer.akteur, "erfassung": neu_id,
              "kennung": e["id"]}, quelle=QUELLE_OFFLINE)
    return {"kennung": e["id"], "id": neu_id, "status": status, "neu": True, "hinweis": hinweis}


ART_TEXT = {"feststellung": "Feststellung", "flaeche": "Flächenvorschlag", "aufgabe_objekt": "Aufgabeneintrag abgehakt",
            "aufgabe": "Aufgabe vor Ort erledigt", "notiz": "Notiz"}


def foto_empfangen(db, erfassung_kennung: str, foto_kennung: str, inhalt: bytes, aufgenommen_am: str | None,
                   punkt: list | None) -> dict[str, Any]:
    if not inhalt or len(inhalt) > MAX_FOTO_BYTE:
        raise schreiben.Unzulaessig("Das Foto ist leer oder zu groß.")
    endung = bildart(inhalt)
    if not endung:
        raise schreiben.Unzulaessig("Fotos werden als JPEG oder PNG übertragen.")
    with db.get_cursor() as cur:
        cur.execute("SELECT id, auftrag_id, paket_id FROM pacht.aussendienst_erfassung WHERE kennung = %s;",
                    (erfassung_kennung,))
        e = cur.fetchone()
    if not e:
        raise HTTPException(404, "Erst die Erfassung, dann ihre Fotos übertragen.")
    _eigener_auftrag(db, e["paket_id"])
    with db.get_cursor() as cur:
        cur.execute("SELECT id FROM pacht.aussendienst_foto WHERE kennung = %s;", (foto_kennung,))
        r = cur.fetchone()
        if r:
            return {"kennung": foto_kennung, "id": r["id"], "neu": False}
        cur.execute("SELECT count(*) AS n FROM pacht.aussendienst_foto WHERE auftrag_id = %s;", (e["auftrag_id"],))
        if cur.fetchone()["n"] >= einstellungen(db)["fotos_je_auftrag"]:
            raise schreiben.Unzulaessig("Für diesen Auftrag sind schon so viele Fotos da, wie die Kommune zulässt.")
        cur.execute("""INSERT INTO pacht.aussendienst_foto (kennung, erfassung_id, auftrag_id, dateiname, inhalt,
                           groesse_bytes, aufgenommen_am, geom)
                       VALUES (%s, %s, %s, %s, %s, %s, %s,
                               CASE WHEN %s::float8 IS NULL THEN NULL ELSE ST_SetSRID(ST_MakePoint(%s, %s), 25832) END)
                       RETURNING id;""",
                    (foto_kennung, e["id"], e["auftrag_id"], f"Außendienst-{e['id']}-{foto_kennung[:8]}.{endung}", inhalt,
                     len(inhalt), aufgenommen_am, *((punkt[0], punkt[0], punkt[1]) if punkt else (None, None, None))))
        return {"kennung": foto_kennung, "id": cur.fetchone()["id"], "neu": True}


# --------------------------------------------------------------------------------------------------------------
# Eingang und Übernahme im Büro (#400)
# --------------------------------------------------------------------------------------------------------------
_EINGANG = """
    SELECT e.id, e.kennung, e.art, e.kategorie, e.text, e.status, e.hinweis, e.ergebnis, e.erfasst_am, e.erfasst_name,
           e.geraet, e.eingegangen_am, e.erledigt_am, e.erledigt_von, e.vertrag_id, v.vertragsnummer, v.status AS vertragsstatus,
           e.pacht_flaeche_id AS los_id, pf.los_bezeichnung, pf.aktiv AS los_aktiv, e.alkis_gml_id,
           e.aufgabe_id, ag.titel AS aufgabe_titel, ag.status AS aufgabe_status, e.aufgabe_objekt_id,
           ao.bezeichnung AS objekt_bezeichnung, e.genauigkeit_m, e.fotos_erwartet,
           a.id AS auftrag_id, a.titel AS auftrag_titel,
           ST_AsGeoJSON(e.geom, 2)::json AS geometrie, ST_AsGeoJSON(e.geom_paket, 2)::json AS geometrie_paket,
           round(ST_Area(e.geom)::numeric, 0) AS flaeche_m2,
           COALESCE((SELECT json_agg(json_build_object('id', f.id, 'aufgenommen_am', f.aufgenommen_am,
                     'groesse', f.groesse_bytes) ORDER BY f.id) FROM pacht.aussendienst_foto f WHERE f.erfassung_id = e.id),
                    '[]') AS fotos
    FROM pacht.aussendienst_erfassung e
    JOIN pacht.aussendienst_auftrag a ON a.id = e.auftrag_id
    LEFT JOIN pacht.vertrag v ON v.id = e.vertrag_id
    LEFT JOIN pacht.pacht_flaeche pf ON pf.id = e.pacht_flaeche_id
    LEFT JOIN pacht.aufgabe ag ON ag.id = e.aufgabe_id
    LEFT JOIN pacht.aufgabe_objekt ao ON ao.id = e.aufgabe_objekt_id
"""


def eingang(db, status: str = "neu", auftrag_id: int | None = None) -> list[dict[str, Any]]:
    if status not in ("neu", "erledigt"):
        raise HTTPException(400, "Status bitte „neu“ oder „erledigt“.")
    with db.get_cursor() as cur:
        cur.execute(_EINGANG + """ WHERE (CASE WHEN %s = 'neu' THEN e.status = 'neu' ELSE e.status <> 'neu' END)
                                     AND (%s::int IS NULL OR e.auftrag_id = %s)
                                   ORDER BY e.eingegangen_am DESC, e.id DESC LIMIT 500;""",
                    (status, auftrag_id, auftrag_id))
        return [dict(r) for r in cur.fetchall()]


def anzahl_neu(db) -> int:
    with db.get_cursor() as cur:
        cur.execute("SELECT count(*) AS n FROM pacht.aussendienst_erfassung WHERE status = 'neu';")
        return int(cur.fetchone()["n"])


def erfassung(db, erfassung_id: int) -> dict[str, Any]:
    """Erfassung mit Konfliktprüfung: Los inzwischen geändert (gegenüber dem Paketstand), beendet oder gelöscht,
    Vertrag beendet; heutiger Umriss und berührte Flurstücke (für „neue Fläche“)."""
    with db.get_cursor() as cur:
        cur.execute(_EINGANG + " WHERE e.id = %s;", (erfassung_id,))
        r = cur.fetchone()
        if not r:
            raise HTTPException(404, "Erfassung nicht gefunden.")
        e = dict(r)
        konflikte = []
        if e["vertrag_id"] and e["vertragsnummer"] is None:
            konflikte.append("Den Vertrag gibt es nicht mehr.")
        elif e["vertrag_id"] and e["vertragsstatus"] != "AKTIV":
            konflikte.append(f"Der Vertrag ist nicht mehr aktiv (Status {e['vertragsstatus']}).")
        e["geometrie_heute"] = None
        if e["art"] == "flaeche" and e["los_id"]:
            cur.execute("""SELECT ST_AsGeoJSON(pf.geom, 2)::json AS g, pf.aktiv,
                                  e.geom_paket IS NOT NULL AND ST_Area(ST_SymDifference(pf.geom, e.geom_paket)) > 0.5 AS geaendert
                           FROM pacht.pacht_flaeche pf, pacht.aussendienst_erfassung e
                           WHERE pf.id = %s AND e.id = %s;""", (e["los_id"], erfassung_id))
            lo = cur.fetchone()
            if not lo:
                konflikte.append("Das Los gibt es nicht mehr – nur als neue Fläche übernehmen oder verwerfen.")
            else:
                e["geometrie_heute"] = lo["g"]
                if not lo["aktiv"]:
                    konflikte.append("Das Los ist inzwischen beendet.")
                if lo["geaendert"]:
                    konflikte.append("Der Umriss des Loses wurde seit dem Stand des Pakets geändert – bitte die drei "
                                     "Umrisse vergleichen.")
        e["flurstuecke"] = []
        if e["art"] == "flaeche":
            cur.execute("""SELECT f.gml_id::text AS gml_id, f.zaehler::text || COALESCE('/' || f.nenner::text, '') AS nr
                           FROM public.ax_flurstueck f, pacht.aussendienst_erfassung e
                           WHERE e.id = %s AND f.endet IS NULL AND ST_Intersects(f.wkb_geometry, e.geom)
                             AND ST_Area(ST_Intersection(f.wkb_geometry, e.geom)) >= 1 ORDER BY 2;""", (erfassung_id,))
            e["flurstuecke"] = [dict(x) for x in cur.fetchall()]
        if e["hinweis"]:
            konflikte.insert(0, e["hinweis"])
        e["konflikte"] = konflikte
    return e


def foto(db, foto_id: int) -> bytes:
    with db.get_cursor() as cur:
        cur.execute("SELECT inhalt FROM pacht.aussendienst_foto WHERE id = %s;", (foto_id,))
        r = cur.fetchone()
    if not r:
        raise HTTPException(404, "Foto nicht gefunden.")
    return bytes(r["inhalt"])


def _abschluss(db, e: dict, status: str, ergebnis: str, grund: str | None) -> None:
    with db.get_cursor() as cur:
        cur.execute("""UPDATE pacht.aussendienst_erfassung SET status = %s, ergebnis = %s, erledigt_am = now(),
                           erledigt_von = %s WHERE id = %s AND status = 'neu' RETURNING id;""",
                    (status, ergebnis[:1000], db.benutzer.akteur, e["id"]))
        if not cur.fetchone():
            raise HTTPException(409, "Die Erfassung ist schon erledigt.")
    _vermerk(db, e["vertrag_id"], "AUSSENDIENST_UEBERNOMMEN" if status == "uebernommen" else "AUSSENDIENST_VERWORFEN",
             f"{ART_TEXT[e['art']]} aus dem Außendienst {'übernommen' if status == 'uebernommen' else 'verworfen'}: {ergebnis}",
             {"erfassung": e["id"], "erfasst_am": e["erfasst_am"], "erfasst_von": e["erfasst_name"], "geraet": e["geraet"]},
             grund=grund)


def uebernehmen(db, erfassung_id: int, aktion: str, daten: dict, zuordnung: str) -> dict[str, Any]:
    """Erfassung übernehmen. Feststellung: „vorgang“ (Vermerk in der Vorgangsakte), „aufgabe“ (neue Aufgabe),
    „kenntnis“; dazu wahlweise Fotos als Dokumente an den Vertrag. Notiz: „vorgang“. Aufgabe: „erledigen“.
    Abgehakter Eintrag mit Hinweis: „abhaken“. Flächenvorschlag: „flaeche“ – die Änderung selbst geschieht vorher in
    der normalen Bearbeitung (mit Prüfung und Grund); hier wird nur das Ergebnis vermerkt."""
    e = erfassung(db, erfassung_id)
    if e["status"] != "neu":
        raise HTTPException(409, "Die Erfassung ist schon erledigt.")
    erlaubt = {"feststellung": ("vorgang", "aufgabe", "kenntnis"), "notiz": ("vorgang", "kenntnis"),
               "aufgabe": ("erledigen", "kenntnis"), "aufgabe_objekt": ("abhaken", "kenntnis"), "flaeche": ("flaeche",)}
    if aktion not in erlaubt[e["art"]]:
        raise schreiben.Unzulaessig("Diese Übernahme passt nicht zur Art der Erfassung.")
    grund = str(daten.get("grund") or "").strip() or None
    wer = f"{e['erfasst_name']}, {e['erfasst_am']:%d.%m.%Y %H:%M}" if hasattr(e["erfasst_am"], "strftime") else e["erfasst_name"]
    ergebnis = ""
    if aktion == "vorgang":
        if not e["vertrag_id"]:
            raise schreiben.Unzulaessig("Ohne Vertrag gibt es keine Vorgangsakte – bitte als Aufgabe oder zur Kenntnis übernehmen.")
        _vermerk(db, e["vertrag_id"], "AUSSENDIENST_VERMERK",
                 (f"{e['kategorie']}: " if e["kategorie"] else "") + e["text"] + f" (Außendienst, {wer})",
                 {"erfassung": e["id"], "fotos": [f["id"] for f in e["fotos"]]}, grund=grund)
        ergebnis = "Vermerk in der Vorgangsakte"
    elif aktion == "aufgabe":
        from . import aufgaben as aufgabendienst
        titel = str(daten.get("titel") or "").strip() or (f"{e['kategorie']}: " if e["kategorie"] else "") + e["text"][:80]
        neu = aufgabendienst.anlegen(db, {"titel": titel[:200], "beschreibung": f"{e['text']}\n\nAus dem Außendienst ({wer}).",
                                          "vertrag_id": e["vertrag_id"], "bezug": "OHNE"})
        ergebnis = f"neue Aufgabe {neu}"
    elif aktion == "erledigen":
        from pachtkern.aufgaben import AufgabenService
        if e["aufgabe_status"] in ("ERLEDIGT", "VERWORFEN"):
            raise schreiben.Unzulaessig("Die Aufgabe ist schon abgeschlossen – bitte zur Kenntnis nehmen.")
        AufgabenService(db).erledigen(int(e["aufgabe_id"]), f"vor Ort erledigt ({wer})", db.benutzer.akteur)
        ergebnis = "Aufgabe erledigt"
    elif aktion == "abhaken":
        from pachtkern.aufgaben import AufgabenService
        try:
            AufgabenService(db).objekt_abhaken(int(e["aufgabe_objekt_id"]), True, e["text"] or None, db.benutzer.akteur)
        except ValueError as exc:
            raise schreiben.Unzulaessig(str(exc)) from exc
        ergebnis = "Eintrag abgehakt"
    elif aktion == "flaeche":
        ergebnis = str(daten.get("ergebnis") or "Fläche übernommen")[:500]
    else:
        ergebnis = "zur Kenntnis genommen"
    fotos = [int(x) for x in daten.get("fotos_zum_vertrag") or []]
    if fotos:
        if not e["vertrag_id"]:
            raise schreiben.Unzulaessig("Ohne Vertrag lassen sich Fotos nicht an einen Vertrag hängen.")
        from . import dokumente
        for f in e["fotos"]:
            if f["id"] in fotos:
                inhalt = foto(db, f["id"])
                dokumente.hochladen(db, e["vertrag_id"], "SONSTIGES", inhalt,
                                    f"Foto-Aussendienst-{f['id']}.{bildart(inhalt) or 'jpg'}",
                                    f"Foto Außendienst ({e['kategorie'] or ART_TEXT[e['art']]})", None,
                                    f"Aus dem Außendienst: {e['text'][:200]}", True, zuordnung)
        ergebnis += f", {len(fotos)} Foto(s) am Vertrag"
    _abschluss(db, e, "uebernommen", ergebnis, grund)
    return erfassung(db, erfassung_id)


def verwerfen(db, erfassung_id: int, grund: str) -> dict[str, Any]:
    if not (grund or "").strip():
        raise schreiben.Unzulaessig("Bitte einen Grund für das Verwerfen angeben.")
    e = erfassung(db, erfassung_id)
    _abschluss(db, e, "verworfen", grund.strip(), grund.strip())
    return erfassung(db, erfassung_id)
