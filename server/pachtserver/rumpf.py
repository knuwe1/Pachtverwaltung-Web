"""
Anfrage-Rumpf (hochgeladene Datei) mit harter Obergrenze lesen (Web #11).

Als Abhängigkeit **vor** der Datenbank-Transaktion deklariert: Ein langsamer oder übergroßer Upload belegt keine
Verbindung aus dem Pool des Mandanten, und Chunked-Encoding umgeht die Grenze nicht (gezählt wird, was ankommt).
Die genaue Grenze der Kommune (z. B. „dokument.sonstige.max_mb“) prüft danach der Fachdienst.
"""
from __future__ import annotations

import os

from fastapi import HTTPException, Request

MB = 1024 * 1024
#: Obergrenze für Dokumente und Vertragsscans, unabhängig von der Einstellung der Kommune
DOKUMENT_OBERGRENZE_MB = float(os.environ.get("PACHT_DOKUMENT_MAX_MB", "100"))
#: ZIP eines Dokumentenordners
ZIP_OBERGRENZE_MB = float(os.environ.get("PACHT_ORDNER_ZIP_MAX_MB", "1000"))


def zu_gross(grenze_mb: float, was: str = "Die Datei") -> HTTPException:
    return HTTPException(413, f"{was} ist größer als {grenze_mb:g} MB.")


def bis(grenze_mb: float, was: str = "Die Datei"):
    """Abhängigkeit: Rumpf als Bytes, höchstens `grenze_mb` – sonst 413, ohne den Rest zu lesen."""
    grenze = int(grenze_mb * MB)

    async def lesen(request: Request) -> bytes:
        try:
            angabe = int(request.headers.get("content-length") or 0)
        except ValueError as exc:
            raise HTTPException(400, "Ungültige Längenangabe der Anfrage.") from exc
        if angabe > grenze:
            raise zu_gross(grenze_mb, was)
        puffer = bytearray()
        async for teil in request.stream():
            puffer += teil
            if len(puffer) > grenze:
                raise zu_gross(grenze_mb, was)
        return bytes(puffer)

    return lesen
