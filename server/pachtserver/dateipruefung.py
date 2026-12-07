"""
Hochgeladene Dateien prüfen (Sicherheitsprüfung 12/2026, #45).

1. **Art aus dem Inhalt** (Signatur der ersten Bytes, nicht Endung oder Angabe des Browsers). Programme (Windows, Linux,
   macOS, Skripte mit „#!“) und HTML werden immer abgelehnt; SVG nur ohne Skripte, Ereignis-Attribute, Entitäten
   (auch keine interne DTD) und Verweise nach außen – ein DOCTYPE mit öffentlicher Kennung (Illustrator) ist in Ordnung.
2. **Passt zur Endung und zum Zweck**: eine „.pdf“ muss ein PDF sein, ein Foto ein JPEG oder PNG usw. (`ZWECKE`).
3. **Aktive PDF-Inhalte** (JavaScript, eingebettete Dateien, Programmstart, Formulare mit XFA, eingebettete Medien)
   werden gemeldet, nicht abgelehnt – Dienstsiegel und Formulare der Behörden enthalten sie gelegentlich.
4. **Virenscanner** (optional): ClamAV über TCP (`PACHT_VIRENSCANNER=clamav:3310`, Protokoll INSTREAM). Ein Fund lehnt
   die Datei ab und steht im Zugriffsprotokoll. Ist der Scanner nicht erreichbar, entscheidet
   `PACHT_VIRENSCANNER_NICHT_ERREICHBAR`: `ablehnen` (Standard) oder `annehmen` (mit Hinweis und Warnung im Protokoll).
   `PACHT_VIRENSCANNER_ZEITLIMIT` (Sekunden, Standard 60). clamd prüft höchstens `StreamMaxLength` (Standard 25 MB) –
   für große Sicherungen und ZIP-Ordner dort höher einstellen.
"""
from __future__ import annotations

import logging
import os
import re
import socket
import struct
import threading
from pathlib import PurePath

from . import schreiben

log = logging.getLogger("pachtserver.dateipruefung")

#: Zweck → zulässige Arten (None: jede Art außer Programmen und HTML, sofern sie zur Endung passt)
ZWECKE: dict[str, frozenset[str] | None] = {
    "dokument": None,
    "scan": frozenset({"pdf", "png", "jpeg", "tiff"}),
    "pdf": frozenset({"pdf"}),
    "foto": frozenset({"jpeg", "png"}),
    "logo": frozenset({"png", "jpeg", "svg"}),
    "sicherung": frozenset({"sqlite"}),
    "zip": frozenset({"zip"}),
    "tabelle": frozenset({"zip", "text"}),  # xlsx/ods sind ZIP-Container, csv ist Text
    "nas": frozenset({"xml"}),
    "gebiet": frozenset({"json", "sqlite", "zip"}),
}
#: was je Zweck in der Meldung steht
ZWECK_TEXT = {"scan": "PDF, PNG, JPG oder TIFF", "pdf": "PDF", "foto": "JPEG oder PNG", "logo": "PNG, JPG oder SVG",
              "sicherung": "GeoPackage (.gpkg)", "zip": "ZIP-Archive", "tabelle": "Tabellen als .xlsx, .ods oder .csv",
              "nas": "NAS-Dateien (.xml, .nas)", "gebiet": "GeoJSON, GeoPackage (.gpkg) oder Shape als .zip"}
#: Endung → Arten, die der Inhalt dann haben muss (unbekannte Endungen: nur die allgemeinen Sperren)
ENDUNG_ART: dict[str, frozenset[str]] = {
    **{e: frozenset({"pdf"}) for e in ("pdf",)},
    **{e: frozenset({"jpeg"}) for e in ("jpg", "jpeg", "jpe", "jfif")},
    **{e: frozenset({"png"}) for e in ("png",)},
    **{e: frozenset({"tiff"}) for e in ("tif", "tiff")},
    **{e: frozenset({"gif"}) for e in ("gif",)},
    **{e: frozenset({"webp"}) for e in ("webp",)},
    **{e: frozenset({"bmp"}) for e in ("bmp",)},
    **{e: frozenset({"zip"}) for e in ("zip", "docx", "xlsx", "pptx", "odt", "ods", "odp", "odg", "kmz")},
    **{e: frozenset({"ole"}) for e in ("doc", "xls", "ppt", "msg")},
    **{e: frozenset({"sqlite"}) for e in ("gpkg", "sqlite", "db")},
    **{e: frozenset({"xml"}) for e in ("xml", "nas", "gml", "kml")},
    **{e: frozenset({"json"}) for e in ("json", "geojson")},
    **{e: frozenset({"text"}) for e in ("csv", "txt")},
    "svg": frozenset({"svg"}),
}
TITEL = {"pdf": "PDF", "png": "PNG-Bild", "jpeg": "JPEG-Bild", "tiff": "TIFF-Bild", "gif": "GIF-Bild",
         "webp": "WebP-Bild", "bmp": "BMP-Bild", "zip": "ZIP-Container", "ole": "Office-Datei (alt)",
         "sqlite": "SQLite/GeoPackage", "xml": "XML", "json": "JSON", "text": "Text", "svg": "SVG",
         "html": "HTML", "programm": "Programm", "unbekannt": "unbekannte Art"}

_SIGNATUREN: tuple[tuple[bytes, str], ...] = (
    (b"%PDF-", "pdf"), (b"\x89PNG\r\n\x1a\n", "png"), (b"\xff\xd8\xff", "jpeg"), (b"II*\x00", "tiff"),
    (b"MM\x00*", "tiff"), (b"GIF87a", "gif"), (b"GIF89a", "gif"), (b"PK\x03\x04", "zip"), (b"PK\x05\x06", "zip"),
    (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", "ole"), (b"SQLite format 3\x00", "sqlite"),
    # Programme: Linux (ELF), macOS (Mach-O, auch Universal) und Java-Klassen, Skripte mit Interpreter; Windows (MZ)
    # prüft _windows_programm() – „MZ“ allein kann auch der Anfang einer Textzeile sein
    (b"\x7fELF", "programm"), (b"\xfe\xed\xfa\xce", "programm"), (b"\xfe\xed\xfa\xcf", "programm"),
    (b"\xce\xfa\xed\xfe", "programm"), (b"\xcf\xfa\xed\xfe", "programm"), (b"\xca\xfe\xba\xbe", "programm"),
    (b"#!", "programm"),
)
_HTML_SEITE = re.compile(rb"<\s*(!doctype\s+html|html|head|body)\b", re.I)
_HTML = re.compile(rb"<\s*(!doctype\s+html|html|head|body|script|iframe|object|embed)\b", re.I)
_SVG_GEFAHR = re.compile(rb"<\s*script|<!ENTITY|<!DOCTYPE[^>]*\[|\bon[a-z]+\s*=|javascript:|<\s*foreignObject"
                         rb"|(?:xlink:)?href\s*=\s*[\"']\s*(?!#|data:image/)", re.I)
#: aktive PDF-Inhalte (Namen im unkomprimierten Teil; komprimierte Objektströme prüft zusätzlich pdfium)
_PDF_AKTIV = (
    (re.compile(rb"/JavaScript\b|/JS\b"), "JavaScript"),
    (re.compile(rb"/EmbeddedFiles?\b"), "eingebettete Dateien"),
    (re.compile(rb"/Launch\b"), "Start eines Programms (Launch)"),
    (re.compile(rb"/RichMedia\b"), "eingebettete Medien (RichMedia)"),
    (re.compile(rb"/XFA\b"), "XFA-Formular"),
)
_PDFIUM_SPERRE = threading.Lock()


def _windows_programm(inhalt: bytes) -> bool:
    """MZ-Kopf mit PE-Signatur an der Stelle aus e_lfanew (oder Programm für DOS)."""
    if not inhalt.startswith(b"MZ") or len(inhalt) < 64:
        return False
    pe = struct.unpack_from("<I", inhalt, 0x3C)[0]
    return inhalt[pe:pe + 4] == b"PE\x00\x00" or b"This program cannot be run in DOS mode" in inhalt[:1024]


def erkennen(inhalt: bytes) -> str:
    """Art des Inhalts: pdf, png, jpeg, tiff, gif, webp, bmp, zip, ole, sqlite, xml, svg, html, json, text, programm
    oder unbekannt."""
    for signatur, art in _SIGNATUREN:
        if inhalt.startswith(signatur):
            return art
    if _windows_programm(inhalt):
        return "programm"
    if inhalt[:4] == b"RIFF" and inhalt[8:12] == b"WEBP":
        return "webp"
    if inhalt[:2] == b"BM" and len(inhalt) > 18 and struct.unpack_from("<I", inhalt, 14)[0] in (12, 40, 52, 56, 64,
                                                                                                 108, 124):
        return "bmp"
    kopf = inhalt[:8192]
    if b"\x00" in kopf:
        return "unbekannt"
    text = kopf.lstrip(b"\xef\xbb\xbf").lstrip()
    # SVG zuerst (auch mit Skript – das lehnt die SVG-Regel ab); HTML-Seiten mit eingebettetem SVG bleiben HTML
    if text.startswith(b"<") and re.search(rb"<\s*svg\b", kopf, re.I) and not _HTML_SEITE.search(kopf):
        return "svg"
    if _HTML.search(kopf):
        return "html"
    if text.startswith(b"<"):
        return "svg" if re.search(rb"<\s*svg\b", kopf, re.I) else "xml"
    if text[:1] in (b"{", b"["):
        return "json"
    try:
        kopf.decode("utf-8")
    except UnicodeDecodeError as exc:
        if exc.start < len(kopf) - 4:  # nur ein abgeschnittenes Zeichen am Ende ist in Ordnung
            try:
                kopf.decode("cp1252")
            except UnicodeDecodeError:
                return "unbekannt"
    return "text"


def pdf_aktive_inhalte(inhalt: bytes) -> list[str]:
    """Aktive Inhalte eines PDF (leer: keine gefunden)."""
    funde = [name for muster, name in _PDF_AKTIV if muster.search(inhalt)]
    try:
        import pypdfium2 as pdfium
        import pypdfium2.raw as roh

        with _PDFIUM_SPERRE:
            pdf = pdfium.PdfDocument(inhalt)
            try:
                if roh.FPDFDoc_GetJavaScriptActionCount(pdf.raw) > 0 and "JavaScript" not in funde:
                    funde.append("JavaScript")
                if roh.FPDFDoc_GetAttachmentCount(pdf.raw) > 0 and "eingebettete Dateien" not in funde:
                    funde.append("eingebettete Dateien")
            finally:
                pdf.close()
    except Exception:  # noqa: BLE001 – verschlüsselt oder beschädigt: es bleibt die Suche in den Bytes
        pass
    return funde


class Virenfund(schreiben.Unzulaessig):
    """Der Virenscanner hat etwas gefunden."""

    def __init__(self, name: str, signatur: str):
        super().__init__(f"„{name}“ wurde abgelehnt: Der Virenscanner meldet {signatur}.")
        self.signatur = signatur


class ScannerNichtErreichbar(RuntimeError):
    pass


def _scanner_adresse() -> tuple[str, int] | None:
    wert = os.environ.get("PACHT_VIRENSCANNER", "").strip()
    if not wert:
        return None
    wert = wert.removeprefix("tcp://")
    host, _, port = wert.rpartition(":")
    if not host or not port.isdigit():
        raise ValueError("PACHT_VIRENSCANNER: Rechner:Port, z. B. clamav:3310")
    return host.strip("[]"), int(port)


def virenscan(inhalt: bytes, adresse: tuple[str, int], zeitlimit: float | None = None) -> str | None:
    """ClamAV (clamd) über INSTREAM: None ohne Fund, sonst der Name der Signatur. ScannerNichtErreichbar bei
    Verbindungs- oder Protokollfehlern (auch „size limit exceeded“)."""
    zeitlimit = zeitlimit or float(os.environ.get("PACHT_VIRENSCANNER_ZEITLIMIT", "60"))
    try:
        with socket.create_connection(adresse, timeout=zeitlimit) as s:
            s.sendall(b"zINSTREAM\x00")
            for i in range(0, len(inhalt), 65536):
                teil = inhalt[i:i + 65536]
                s.sendall(struct.pack("!I", len(teil)) + teil)
            s.sendall(struct.pack("!I", 0))
            antwort = b""
            while not antwort.endswith(b"\x00"):
                daten = s.recv(4096)
                if not daten:
                    break
                antwort += daten
    except OSError as exc:
        raise ScannerNichtErreichbar(f"{type(exc).__name__}") from exc
    text = antwort.rstrip(b"\x00").decode("utf-8", "replace").strip()
    if text.endswith("OK"):
        return None
    if text.endswith("FOUND"):
        return text.removeprefix("stream:").removesuffix("FOUND").strip() or "Schadsoftware"
    raise ScannerNichtErreichbar(text[:200] or "keine Antwort")


def pruefen(inhalt: bytes, dateiname: str, zweck: str, t=None) -> list[str]:
    """Datei prüfen; schreiben.Unzulaessig bei unzulässiger Art, Virenfund oder (je nach Einstellung) fehlendem
    Scanner. Liefert Hinweise (aktive PDF-Inhalte, Scanner nicht erreichbar). Mit `t` (Transaktion der Anfrage)
    steht ein Virenfund im Zugriffsprotokoll – in eigener Verbindung, denn die Anfrage selbst scheitert."""
    name = PurePath(dateiname or "Datei").name[:200] or "Datei"
    art = erkennen(inhalt)
    if art == "programm":
        raise schreiben.Unzulaessig(f"„{name}“ ist ein Programm oder Skript und wird nicht angenommen.")
    if art == "html":
        raise schreiben.Unzulaessig(f"„{name}“ enthält HTML und wird nicht angenommen.")
    endung = PurePath(name).suffix.lower().lstrip(".")
    erwartet = ENDUNG_ART.get(endung)
    if erwartet is not None and art not in erwartet:
        raise schreiben.Unzulaessig(f"„{name}“: Der Inhalt ({TITEL.get(art, art)}) passt nicht zur Endung „.{endung}“.")
    zulaessig = ZWECKE[zweck]
    if zulaessig is not None and art not in zulaessig:
        raise schreiben.Unzulaessig(f"„{name}“ ist {TITEL.get(art, art)} – hier gehen nur {ZWECK_TEXT[zweck]}.")
    if art == "svg" and _SVG_GEFAHR.search(inhalt):
        raise schreiben.Unzulaessig(f"„{name}“: SVG mit Skript, Entitäten oder Verweisen nach außen wird nicht "
                                    "angenommen.")
    hinweise = []
    if art == "pdf":
        aktiv = pdf_aktive_inhalte(inhalt)
        if aktiv:
            hinweise.append(f"„{name}“ enthält aktive Inhalte: {', '.join(aktiv)}. Nur öffnen, wenn die Herkunft "
                            "bekannt ist.")
            log.warning("PDF mit aktiven Inhalten angenommen", extra={"art": zweck, "fehler": ", ".join(aktiv)})
    hinweise += _scannen(inhalt, name, zweck, t)
    return hinweise


def _scannen(inhalt: bytes, name: str, zweck: str, t) -> list[str]:
    adresse = _scanner_adresse()
    if adresse is None:
        return []
    try:
        fund = virenscan(inhalt, adresse)
    except ScannerNichtErreichbar as exc:
        log.warning("Virenscanner nicht erreichbar", extra={"art": zweck, "fehler": str(exc)})
        if os.environ.get("PACHT_VIRENSCANNER_NICHT_ERREICHBAR", "ablehnen").strip().lower() == "annehmen":
            return [f"„{name}“ wurde ohne Virenprüfung angenommen (Virenscanner nicht erreichbar)."]
        raise schreiben.Unzulaessig(f"„{name}“ lässt sich gerade nicht auf Viren prüfen – bitte später noch einmal "
                                    "versuchen.") from exc
    if fund is None:
        return []
    log.warning("Virenfund – Datei abgelehnt", extra={"art": zweck, "fehler": fund})
    if t is not None:
        _fund_protokollieren(t, name, zweck, fund)
    raise Virenfund(name, fund)


def _fund_protokollieren(t, name: str, zweck: str, fund: str) -> None:
    import psycopg2

    from .protokoll import ANFRAGE, fehlertext

    b = t.benutzer
    try:
        conn = psycopg2.connect(**t.config.verbindungsparameter(connect_timeout=5))
        try:
            conn.autocommit = True
            with conn.cursor() as cur:
                cur.execute("""INSERT INTO pacht_protokoll.zugriff (kennung, rollen, aktion, beschreibung, anfrage)
                               VALUES (%s, %s, 'virenfund', %s, %s);""",
                            (b.kennung, ",".join(sorted(b.rollen)), f"{zweck}: {name} – {fund}"[:500], ANFRAGE.get()))
        finally:
            conn.close()
    except psycopg2.Error as exc:  # der Fund ist im Betriebsprotokoll; die Ablehnung gilt trotzdem
        log.warning("Virenfund nicht im Zugriffsprotokoll", extra={"fehler": fehlertext(exc)})
