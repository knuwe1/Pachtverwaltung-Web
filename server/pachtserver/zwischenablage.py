"""
Große Dateien in der Zwischenablage (pacht_job.datei): Inhalt in Teilen von 16 MB (pacht_job.datei_teil).

Ein einzelner bytea-Wert geht über psycopg2 nur bis knapp 256 MB: Der Treiber schickt ihn als Hex-Text (doppelte
Länge), und PostgreSQL verarbeitet keinen Wert über 512 MB bzw. 1 GB („invalid memory alloc request size
1073741824“). Sicherungen mit allen Dokumenten, NAS-Dateien und ZIPs mit Lageplänen werden größer.

Ältere Einträge (Inhalt noch in pacht_job.datei.inhalt) liest `lesen` weiterhin.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

#: Größe eines Teils; als Hex-Text 32 MB je Anweisung
TEIL = 16 * 1024 * 1024


def ablegen(db, dateiname: str, daten: bytes | Path, kennung: str) -> int:
    """Datei (Bytes oder Pfad) ablegen; liefert die Id in pacht_job.datei."""
    pfad = daten if isinstance(daten, Path) else None
    groesse = pfad.stat().st_size if pfad else len(daten)
    with db.get_cursor() as cur:
        cur.execute("INSERT INTO pacht_job.datei (dateiname, inhalt, groesse, angelegt_kennung) "
                    "VALUES (%s, NULL, %s, %s) RETURNING id;", (dateiname, groesse, kennung))
        datei_id = cur.fetchone()["id"]
        if pfad:
            with pfad.open("rb") as f:
                nr = 0
                while teil := f.read(TEIL):
                    _teil(cur, datei_id, nr, teil)
                    nr += 1
        else:
            for nr, start in enumerate(range(0, len(daten), TEIL)):
                _teil(cur, datei_id, nr, daten[start:start + TEIL])
    return datei_id


def _teil(cur, datei_id: int, nr: int, inhalt: bytes) -> None:
    cur.execute("INSERT INTO pacht_job.datei_teil (datei_id, nr, inhalt) VALUES (%s, %s, %s);",
                (datei_id, nr, inhalt))


def lesen(db, datei_id: int, kennung: str) -> dict[str, Any] | None:
    """Eigene Datei der Zwischenablage: {"dateiname", "inhalt" (bytes)} oder None."""
    with db.get_cursor() as cur:
        cur.execute("SELECT dateiname, inhalt, (SELECT count(*) FROM pacht_job.datei_teil t WHERE t.datei_id = d.id) "
                    "AS teile FROM pacht_job.datei d WHERE id = %s AND angelegt_kennung = %s;",
                    (int(datei_id or 0), kennung))
        r = cur.fetchone()
        if not r:
            return None
        if r["inhalt"] is not None and not r["teile"]:
            return {"dateiname": r["dateiname"], "inhalt": bytes(r["inhalt"])}
        teile = []
        for nr in range(r["teile"]):  # Teil für Teil, damit nie mehr als ein Teil als Hex-Text unterwegs ist
            cur.execute("SELECT inhalt FROM pacht_job.datei_teil WHERE datei_id = %s AND nr = %s;", (datei_id, nr))
            teile.append(bytes(cur.fetchone()["inhalt"]))
    return {"dateiname": r["dateiname"], "inhalt": b"".join(teile)}


def loeschen(db, datei_id: int) -> None:
    """Datei samt Teilen sofort entfernen (z. B. Passwortliste nach dem ersten Herunterladen, #89)."""
    with db.get_cursor() as cur:
        cur.execute("DELETE FROM pacht_job.datei_teil WHERE datei_id = %s;", (int(datei_id),))
        cur.execute("DELETE FROM pacht_job.datei WHERE id = %s;", (int(datei_id),))
