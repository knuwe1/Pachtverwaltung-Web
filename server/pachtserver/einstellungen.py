"""Persönliche Einstellungen je Person und Schlüssel (Konzept Kap. 5, Tabelle pacht.benutzer_einstellung, #284)."""
from __future__ import annotations

import re
from typing import Any

from psycopg2.extras import Json

from .transaktion import TransaktionsDB

SCHLUESSEL = re.compile(r"^[a-z][a-z0-9_.-]{1,80}$")
MAX_BYTES = 20_000


def lesen(db: TransaktionsDB, schluessel: str) -> Any:
    with db.get_cursor() as cur:
        cur.execute("SELECT wert FROM pacht.benutzer_einstellung WHERE benutzer = %s AND schluessel = %s;",
                    (db.benutzer.kennung, schluessel))
        r = cur.fetchone()
        return r["wert"] if r else None


def speichern(db: TransaktionsDB, schluessel: str, wert: Any) -> None:
    with db.get_cursor() as cur:
        cur.execute("""INSERT INTO pacht.benutzer_einstellung (benutzer, schluessel, wert) VALUES (%s, %s, %s)
                       ON CONFLICT (benutzer, schluessel) DO UPDATE SET wert = EXCLUDED.wert, geaendert_am = now();""",
                    (db.benutzer.kennung, schluessel, Json(wert)))


def loeschen(db: TransaktionsDB, schluessel: str) -> None:
    with db.get_cursor() as cur:
        cur.execute("DELETE FROM pacht.benutzer_einstellung WHERE benutzer = %s AND schluessel = %s;",
                    (db.benutzer.kennung, schluessel))
