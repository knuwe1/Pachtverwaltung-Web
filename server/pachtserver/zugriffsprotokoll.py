"""
Zugriffsprotokoll (Sicherheitsprüfung 12/2026, #44): wer hat welche Personendaten angesehen oder exportiert.

Getrennt von der Vorgangsakte (fachliche Änderungen) in `pacht_protokoll.zugriff`, nur anfügbar (Migration 0021).

- **Immer**: Exporte mit Personendaten (`export`), Pächter-Paket als Auskunft nach Art. 15 DSGVO (`auskunft`) und das
  Ansehen von Bankverbindungen (`bankverbindung`).
- **Je Kommune zuschaltbar**: Lesezugriffe auf Pächter und Verträge (`lesen`), Einstellung
  `zugriffsprotokoll_lesen: true` in `mandant.einstellungen`.
- **Aufbewahrung**: `zugriffsprotokoll_tage` (Standard 365, mindestens 30); ältere Einträge löscht der Worker täglich.
- **Auswertung**: Recht `vorgaenge_pruefen` (Bereich Auswertungen, Reiter „Zugriffsprotokoll“).

Der Eintrag entsteht in der Transaktion der Anfrage: scheitert die Anfrage, gab es keinen Zugriff und keinen Eintrag.
"""
from __future__ import annotations

import math
from datetime import date

from .protokoll import ANFRAGE

AKTIONEN = {"export": "Export mit Personendaten", "auskunft": "Auskunft (Pächter-Paket)",
            "bankverbindung": "Bankverbindung angesehen", "lesen": "Angesehen",
            "virenfund": "Virenfund (Datei abgelehnt)"}
OBJEKTE = {"PAECHTER": "Pächter", "VERTRAG": "Vertrag", "FLURSTUECK": "Flurstück", "": "–"}
TAGE_STANDARD = 365
TAGE_MINDESTENS = 30
#: höchstens so viele Einträge je Seite
GROESSE_MAX = 200


def aufbewahrung_tage(einstellungen: dict | None) -> int:
    try:
        tage = int((einstellungen or {}).get("zugriffsprotokoll_tage") or TAGE_STANDARD)
    except (TypeError, ValueError):
        tage = TAGE_STANDARD
    return max(tage, TAGE_MINDESTENS)


def lesen_protokollieren(einstellungen: dict | None) -> bool:
    return (einstellungen or {}).get("zugriffsprotokoll_lesen") is True


def eintragen(t, aktion: str, objekt_art: str = "", schluessel: str | int | list = "", beschreibung: str = "") -> None:
    """Zugriff der angemeldeten Person eintragen; `schluessel` als Liste: ein Eintrag je Objekt."""
    if aktion not in AKTIONEN:
        raise ValueError(f"unbekannte Aktion: {aktion}")
    b = t.benutzer
    schluessel_liste = schluessel if isinstance(schluessel, list) else [schluessel]
    with t.get_cursor() as cur:
        for s in schluessel_liste:
            cur.execute("""INSERT INTO pacht_protokoll.zugriff
                               (kennung, rollen, aktion, objekt_art, objekt_schluessel, beschreibung, quelle, anfrage)
                           VALUES (%s, %s, %s, %s, %s, %s, %s, %s);""",
                        (b.kennung, ",".join(sorted(b.rollen)), aktion, objekt_art, str(s), beschreibung[:500],
                         "Web", ANFRAGE.get()))


def lesezugriff(t, einstellungen: dict | None, objekt_art: str, schluessel: str | int) -> None:
    """Lesezugriff eintragen, wenn die Kommune das eingeschaltet hat."""
    if lesen_protokollieren(einstellungen):
        eintragen(t, "lesen", objekt_art, schluessel)


def liste(t, seite: int = 1, groesse: int = 50, von: str = "", bis: str = "", aktion: str = "", kennung: str = "",
          objekt_art: str = "", schluessel: str = "") -> dict:
    """Einträge, neueste zuerst, mit Filtern; `von`/`bis` als Datum (bis einschließlich)."""
    for d in (von, bis):
        if d:
            date.fromisoformat(d)  # ValueError: kein Datum (JJJJ-MM-TT)
    bedingungen, werte = [], []
    if von:
        bedingungen.append("zeit >= %s::date")
        werte.append(von)
    if bis:
        bedingungen.append("zeit < %s::date + 1")
        werte.append(bis)
    for spalte, wert in (("aktion", aktion), ("kennung", kennung), ("objekt_art", objekt_art),
                         ("objekt_schluessel", schluessel)):
        if wert:
            bedingungen.append(f"{spalte} = %s")
            werte.append(wert)
    wo = ("WHERE " + " AND ".join(bedingungen)) if bedingungen else ""
    groesse = max(1, min(int(groesse), GROESSE_MAX))
    seite = max(1, int(seite))
    with t.get_cursor() as cur:
        cur.execute(f"SELECT count(*) AS n FROM pacht_protokoll.zugriff {wo};", werte)
        gesamt = cur.fetchone()["n"]
        cur.execute(f"""SELECT id, zeit, kennung, rollen, aktion, objekt_art, objekt_schluessel, beschreibung, quelle,
                               anfrage
                        FROM pacht_protokoll.zugriff {wo} ORDER BY zeit DESC, id DESC LIMIT %s OFFSET %s;""",
                    [*werte, groesse, (seite - 1) * groesse])
        zeilen = [{**z, "aktion_text": AKTIONEN.get(z["aktion"], z["aktion"]),
                   "objekt_text": OBJEKTE.get(z["objekt_art"], z["objekt_art"])} for z in cur.fetchall()]
        cur.execute("SELECT DISTINCT kennung FROM pacht_protokoll.zugriff ORDER BY 1;")
        personen = [r["kennung"] for r in cur.fetchall()]
    return {"eintraege": zeilen, "gesamt": gesamt, "seite": seite, "seiten": max(1, math.ceil(gesamt / groesse)),
            "aktionen": [{"code": k, "titel": v} for k, v in AKTIONEN.items()], "personen": personen}


def bereinigen(conn, einstellungen: dict | None) -> int:
    """Einträge älter als die Aufbewahrungsfrist löschen (Worker); liefert ihre Zahl."""
    with conn.cursor() as cur:
        cur.execute("SELECT pacht_protokoll.zugriff_bereinigen(%s);", (aufbewahrung_tage(einstellungen),))
        return int(cur.fetchone()[0])
