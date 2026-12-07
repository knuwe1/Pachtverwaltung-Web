"""
Dokumente lesen (Phase 1.6, #288): Inhalt eines Dokuments zur Vorschau im Browser oder zum Herunterladen.

- Ablage DB: Inhalt aus pacht.dokument.inhalt.
- Ablage DATEISYSTEM: gespeicherter Pfad des Arbeitsplatzes → Pfad im Server über PACHT_ABLAGE_ZUORDNUNG
  (ablage_pfade.py); ohne Zuordnung eine verständliche Meldung statt eines Dateisystemfehlers.
- Vorschau („inline“) nur für Formate, die der Browser sicher anzeigt (PDF, Bilder, Text); alles andere wird
  heruntergeladen. Die Antwort trägt nosniff und eine Sandbox-CSP, damit ein Dokument keine Skripte ausführt.
"""
from __future__ import annotations

from pathlib import Path
from urllib.parse import quote

from fastapi import HTTPException, Response

from .ablage_pfade import Ablagezuordnung, NichtZugeordnet

#: SVG (Lagepläne, #339): im Browser als Bild angezeigt; Skripte darin verhindert die Sandbox-CSP der Antwort
VORSCHAU = {"application/pdf", "image/png", "image/jpeg", "image/gif", "image/webp", "image/svg+xml",
            "text/plain"}
ENDUNG_MIME = {".pdf": "application/pdf", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
               ".gif": "image/gif", ".webp": "image/webp", ".txt": "text/plain", ".svg": "image/svg+xml",
               ".odt": "application/vnd.oasis.opendocument.text",
               ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}


def inhalt(db, dokument_id: int, zuordnung: str, herunterladen: bool = False) -> Response:
    with db.get_cursor() as cur:
        cur.execute("SELECT d.ablage, d.inhalt, d.dateipfad, d.dateiname, d.mime_type, d.titel "
                    "FROM pacht.dokument d WHERE d.id = %s;", (dokument_id,))
        r = cur.fetchone()
    if not r:
        raise HTTPException(404, "Dokument nicht gefunden.")
    if r["ablage"] == "DB":
        if r["inhalt"] is None:
            raise HTTPException(404, "Das Dokument hat keinen gespeicherten Inhalt.")
        daten = bytes(r["inhalt"])
    else:
        try:
            pfad = Path(str(Ablagezuordnung.aus_text(zuordnung).fuer_server(r["dateipfad"] or "")))
        except NichtZugeordnet as exc:
            raise HTTPException(409, f"{exc} Bitte die Ablage beim Betrieb einrichten lassen.") from exc
        try:
            daten = pfad.read_bytes()
        except OSError as exc:
            raise HTTPException(404, "Die Datei ist in der Dateiablage nicht (mehr) vorhanden.") from exc
    name = r["dateiname"] or f"dokument-{dokument_id}"
    mime = (r["mime_type"] or ENDUNG_MIME.get(Path(name).suffix.lower()) or "application/octet-stream").lower()
    art = "attachment" if herunterladen or mime not in VORSCHAU else "inline"
    if mime == "text/plain":
        mime = "text/plain; charset=utf-8"
    ascii_name = name.encode("ascii", "replace").decode().replace('"', "'")
    return Response(daten, media_type=mime, headers={
        "Content-Disposition": f'{art}; filename="{ascii_name}"; filename*=UTF-8\'\'{quote(name)}',
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "sandbox; default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'",
        "Cache-Control": "private, no-store",
    })


# --- Bearbeiten, Volltext (Phase 2.7, #308) ----------------------------------------------------------------------
import logging  # noqa: E402
import mimetypes  # noqa: E402
import re  # noqa: E402
import tempfile  # noqa: E402
from datetime import date  # noqa: E402
from typing import Any  # noqa: E402

from pachtkern.dokumente import ABLAGE_DATEISYSTEM, DokumentService, StammdatenService  # noqa: E402

from . import auftraege, schreiben  # noqa: E402
from .protokoll import fehlertext

log = logging.getLogger(__name__)
SONSTIGES, SCAN = "SONSTIGES", "VERTRAG_SCAN"
#: im Web hochladbar; Lageplan (Phase 3) und Vertragstext (#310) entstehen in der Anwendung
HOCHLADBAR = (SONSTIGES, SCAN)
SCAN_ENDUNGEN = ("pdf", "png", "jpg", "jpeg", "tif", "tiff")
#: Nie als Dokument zulässig, egal was in den Stammdaten steht (#6): Programme, Skripte und Dateien, die ein Server,
#: Interpreter oder Arbeitsplatz beim Ablegen in der Dateiablage ausführen oder laden könnte (z. B. „.pth“ in
#: site-packages, „.desktop“, „.lnk“).
GESPERRTE_ENDUNGEN = frozenset("""
    pth py pyc pyo pyw pyz pyd so dylib dll exe com scr cpl msi msp msc bat cmd ps1 psm1 psd1 vb vbs vbe js jse mjs
    wsf wsh hta jar class war php php3 php4 php5 phtml phar cgi pl pm rb sh bash zsh ksh csh fish run bin elf appimage
    desktop service timer lnk url reg inf sys drv ko htaccess htpasswd
""".split())


def gesperrte(endungen) -> list[str]:
    """Die Endungen aus `endungen`, die nie zulässig sind."""
    return [e for e in endungen if str(e).lstrip(".").lower() in GESPERRTE_ENDUNGEN]


class WebStammdaten(StammdatenService):
    """Stammdaten mit der Dateiablage aus Sicht des Servers: Das Plugin speichert das Basisverzeichnis so, wie der
    Arbeitsplatz es sieht (z. B. „Z:\\Pacht“); der Server schreibt über die Pfadzuordnung dorthin."""

    def __init__(self, db, zuordnung: str):
        super().__init__(db)
        self.zuordnung = Ablagezuordnung.aus_text(zuordnung)

    def dokument_ablage(self) -> tuple[str, str]:
        art, basis = super().dokument_ablage()
        if art == ABLAGE_DATEISYSTEM:
            try:
                return art, str(self.zuordnung.fuer_server(basis))
            except NichtZugeordnet as exc:
                raise schreiben.Unzulaessig(f"{exc} Bitte die Ablage beim Betrieb einrichten lassen.") from exc
        return art, basis

    def datei(self, gespeichert: str) -> Path:
        """Gespeicherter Pfad (Sicht des Arbeitsplatzes) → Datei im Server, nur unter den eingebundenen Freigaben (#6);
        NichtZugeordnet ist ein ValueError wie im Kern."""
        return Path(str(self.zuordnung.fuer_server(gespeichert or "")))

    def datei_entfernen(self, gespeichert: str) -> bool:
        """Erst nach dem Bestätigen der Transaktion löschen – bei Rollback bleibt die Datei."""
        try:
            pfad = self.datei(gespeichert)
        except ValueError as exc:
            log.warning("Datei der Dokumentablage nicht entfernt (ungültiger Pfad)")
            return False

        def aufraeumen():
            try:
                pfad.unlink(missing_ok=True)
            except OSError as exc:
                log.warning("Datei der Dokumentablage nicht entfernt", extra={"fehler": fehlertext(exc)})
        nach_commit = getattr(self.db, "nach_commit", None)
        nach_commit(aufraeumen) if nach_commit else aufraeumen()
        return True


def _dienst(db, zuordnung: str) -> tuple[DokumentService, WebStammdaten]:
    st = WebStammdaten(db, zuordnung)
    return DokumentService(db, st), st


def _arbeitsplatzpfad(db, dokument_id: int, st: WebStammdaten) -> None:
    """Pfad so speichern, dass das Plugin die Datei am Arbeitsplatz findet (Abnahme Phase 2)."""
    with db.get_cursor() as cur:
        cur.execute("SELECT dateipfad FROM pacht.dokument WHERE id = %s AND ablage = 'DATEISYSTEM';", (dokument_id,))
        r = cur.fetchone()
        if r and r["dateipfad"]:
            cur.execute("UPDATE pacht.dokument SET dateipfad = %s WHERE id = %s;",
                        (st.zuordnung.fuer_arbeitsplatz(r["dateipfad"]), dokument_id))


def vorgaben(db) -> dict[str, Any]:
    regeln = StammdatenService(db).sonstige_einstellungen()
    with db.get_cursor() as cur:
        cur.execute("SELECT code, bezeichnung, versioniert, einzeln FROM pacht.dokument_art WHERE code = ANY(%s) "
                    "ORDER BY bezeichnung;", (list(HOCHLADBAR),))
        arten = [dict(r) for r in cur.fetchall()]
    for a in arten:
        a["endungen"] = ([e for e in regeln["endungen"] if e not in GESPERRTE_ENDUNGEN] if a["code"] == SONSTIGES
                         else list(SCAN_ENDUNGEN))
    return {"arten": arten, "max_mb": regeln["max_mb"], "vorschlaege": regeln["vorschlaege"]}


def _dateiname(name: str) -> str:
    name = re.sub(r"[\\/:*?\"<>|\x00-\x1f]+", "_", (name or "").strip()).strip(" .")
    return name[:200] or "dokument"


def hochladen(db, vertrag_id: int, art: str, inhalt: bytes, dateiname: str, bezeichnung: str, datum: str | None,
              bemerkung: str, aktiv: bool, zuordnung: str) -> int:
    if art not in HOCHLADBAR:
        raise schreiben.Unzulaessig("Diese Dokumentart lässt sich nicht hochladen.")
    if not inhalt:
        raise schreiben.Unzulaessig("Die Datei ist leer.")
    dateiname = _dateiname(dateiname)
    if gesperrte([Path(dateiname).suffix]):  # auch wenn das Plugin die Endung in den Stammdaten zugelassen hat
        raise schreiben.Unzulaessig(f"Der Dateityp „{Path(dateiname).suffix}“ ist aus Sicherheitsgründen nie "
                                    "zulässig.")
    try:
        tag = date.fromisoformat(datum) if datum else date.today()
    except ValueError as exc:
        raise schreiben.Unzulaessig("Ungültiges Dokumentdatum.") from exc
    svc, st = _dienst(db, zuordnung)
    try:
        if art == SONSTIGES:
            with tempfile.TemporaryDirectory() as ordner:  # der Fachdienst liest eine Datei (Name = Dateiname)
                pfad = Path(ordner) / dateiname
                pfad.write_bytes(inhalt)
                neu = svc.add_sonstiges(vertrag_id, pfad, bezeichnung, tag, bemerkung, db.benutzer.akteur)
        else:
            endung = Path(dateiname).suffix.lstrip(".").lower()
            if endung not in SCAN_ENDUNGEN:
                raise schreiben.Unzulaessig(f"Scans bitte als {', '.join(SCAN_ENDUNGEN)}.")
            max_mb = st.sonstige_einstellungen()["max_mb"]
            if len(inhalt) > max_mb * 1024 * 1024:
                raise schreiben.Unzulaessig(f"Die Datei ist größer als {max_mb:g} MB.")
            neu = svc.add_version(vertrag_id, SCAN, {
                "titel": (bezeichnung or "").strip() or "Pachtvertrag (Scan)", "dateiname": dateiname,
                "mime_type": mimetypes.guess_type(dateiname)[0] or "application/octet-stream", "inhalt": inhalt,
                "ersteller": db.benutzer.akteur, "dokument_datum": tag, "bemerkung": (bemerkung or "").strip()},
                aktiv=aktiv)
    except ValueError as exc:
        raise schreiben.Unzulaessig(str(exc)) from exc
    _arbeitsplatzpfad(db, neu, st)
    text_speichern(db, neu, inhalt, dateiname)
    return neu


def textebene(inhalt: bytes, dateiname: str) -> tuple[str, int] | None:
    """Text aus der Textebene eines PDFs (ohne Texterkennung); None, wenn es keine gibt."""
    if Path(dateiname).suffix.lower() != ".pdf":
        return None
    from pachtkern.pdf_lesen import PdfLeser

    with tempfile.NamedTemporaryFile(suffix=".pdf") as f:
        f.write(inhalt)
        f.flush()
        with PdfLeser(f.name) as leser:
            seiten = leser.seitenzahl()
            text = "\n".join(leser.textebene(i) for i in range(1, seiten + 1))
    text = text.strip()
    return (text, seiten) if len(text) >= 20 else None


def texterkennung(inhalt: bytes, fortschritt=None) -> tuple[str, int] | None:
    """Text eines gescannten PDFs per Texterkennung (Tesseract, #309); None ohne erkennbaren Text."""
    from pachtkern.pdf_lesen import PdfLeser

    with tempfile.NamedTemporaryFile(suffix=".pdf") as f:
        f.write(inhalt)
        f.flush()
        with PdfLeser(f.name) as leser:
            seiten = leser.lese(ocr=True, fortschritt=fortschritt, woerter_letzte_seiten=0)
    text = "\n".join(s.text for s in seiten if s.text).strip()
    return (text, len(seiten)) if len(text) >= 20 else None


def text_speichern(db, dokument_id: int, inhalt: bytes, dateiname: str, ocr: bool = False) -> str | None:
    """Volltext erfassen: zuerst die Textebene, wahlweise danach die Texterkennung. Liefert die Quelle oder None."""
    quelle = "TEXTEBENE"
    try:
        erg = textebene(inhalt, dateiname)
        if not erg and ocr and Path(dateiname).suffix.lower() == ".pdf":
            erg, quelle = texterkennung(inhalt), "TEXTERKENNUNG"
    except Exception:  # noqa: BLE001 – kaputtes PDF: das Dokument bleibt, nur ohne Volltext
        log.warning("Text von Dokument %s nicht lesbar", dokument_id, exc_info=True)
        return None
    if not erg:
        return None
    with db.get_cursor() as cur:
        cur.execute("""INSERT INTO pacht.dokument_text (dokument_id, text, quelle, seiten) VALUES (%s, %s, %s, %s)
                       ON CONFLICT (dokument_id) DO UPDATE SET text = EXCLUDED.text, quelle = EXCLUDED.quelle,
                       seiten = EXCLUDED.seiten, erkannt_am = now();""", (dokument_id, erg[0], quelle, erg[1]))
    return quelle


ANGABEN = ("titel", "dokument_datum", "bemerkung")


def angaben_aendern(db, dokument_id: int, version: str, aenderungen: dict, basis: dict) -> dict[str, Any]:
    try:
        aktuell, jetzt, geaendert = schreiben.sperren_und_pruefen(db, "pacht.dokument", dokument_id, version,
                                                                  aenderungen, basis, ANGABEN)
    except KeyError as exc:
        raise HTTPException(404, "Dokument nicht gefunden.") from exc
    if not geaendert:
        return {"version": jetzt, "geaendert": []}
    neu = {**aktuell, **geaendert}
    try:
        DokumentService(db, StammdatenService(db)).update_angaben(
            dokument_id, neu["titel"] or "", date.fromisoformat(str(neu["dokument_datum"])[:10])
            if neu["dokument_datum"] else None, neu["bemerkung"] or "")
    except ValueError as exc:
        raise schreiben.Unzulaessig(str(exc)) from exc
    return {"version": schreiben.version_von(db, "pacht.dokument", dokument_id), "geaendert": sorted(geaendert)}


def aktiv_setzen(db, dokument_id: int) -> None:
    try:
        DokumentService(db, StammdatenService(db)).set_aktiv(dokument_id)
    except KeyError as exc:
        raise HTTPException(404, "Dokument nicht gefunden.") from exc
    except ValueError as exc:
        raise schreiben.Unzulaessig(str(exc)) from exc


def loeschen(db, dokument_id: int, zuordnung: str) -> None:
    with db.get_cursor() as cur:
        cur.execute("SELECT ablage, dateipfad FROM pacht.dokument WHERE id = %s;", (dokument_id,))
        r = cur.fetchone()
    if not r:
        raise HTTPException(404, "Dokument nicht gefunden.")
    # Die Datei entfernt der Kern über WebStammdaten: nur unter der Freigabe, erst nach dem Bestätigen (#6)
    DokumentService(db, WebStammdaten(db, zuordnung)).delete_dokument(dokument_id)


def suche(db, text: str, anzahl: int = 20) -> dict[str, Any]:
    """Volltextsuche (deutsche Stammformen, „Pacht vertrag“ findet auch „Pachtvertrages“; Anführungszeichen für
    Wortfolgen, „-wort“ schließt aus)."""
    if len(text.strip()) < 2:
        return {"treffer": [], "gesamt": 0}
    with db.get_cursor() as cur:
        cur.execute("""
            WITH q AS (SELECT websearch_to_tsquery('german', %s) AS q)
            SELECT d.id, d.titel, d.dateiname, d.dokument_art_code, a.bezeichnung AS art, v.vertragsnummer,
                   ts_headline('german', t.text, q.q, 'MaxFragments=2, MaxWords=12, MinWords=4, StartSel=«, StopSel=»')
                       AS auszug,
                   ts_rank(t.suchvektor, q.q) AS rang, count(*) OVER () AS gesamt
            FROM q, pacht.dokument_text t
            JOIN pacht.dokument d ON d.id = t.dokument_id
            JOIN pacht.dokument_art a ON a.code = d.dokument_art_code
            JOIN pacht.vertrag v ON v.id = d.vertrag_id
            WHERE t.suchvektor @@ q.q
            ORDER BY rang DESC, d.id DESC LIMIT %s;""", (text, anzahl))
        zeilen = [dict(r) for r in cur.fetchall()]
    return {"treffer": [{k: v for k, v in z.items() if k not in ("rang", "gesamt")} for z in zeilen],
            "gesamt": zeilen[0]["gesamt"] if zeilen else 0}


@auftraege.aufgabe("dokumente_erschliessen", "Dokumente für die Volltextsuche erschließen", "bearbeiten",
                   parameter={"ocr": bool})
def erschliessen(db, parameter: dict, fortschritt: auftraege.Fortschritt) -> dict:
    """Text aller PDFs ohne erfassten Text lesen (Dateiablage über die Pfadzuordnung): die Textebene, bei Scans ohne
    Textebene die Texterkennung (#309, abschaltbar mit parameter „ocr“: false)."""
    import os

    from pachtkern.pdf_lesen import ocr_status

    ocr = bool(parameter.get("ocr", True)) and ocr_status()["kann_ocr"]
    zuordnung = os.environ.get("PACHT_ABLAGE_ZUORDNUNG", "")
    with db.get_cursor() as cur:
        cur.execute("""SELECT d.id, d.dateiname, d.ablage FROM pacht.dokument d
                       WHERE lower(d.dateiname) LIKE '%%.pdf'
                         AND NOT EXISTS (SELECT 1 FROM pacht.dokument_text t WHERE t.dokument_id = d.id)
                       ORDER BY d.id;""")
        offen = [dict(r) for r in cur.fetchall()]
    erschlossen = erkannt = ohne_text = fehler = 0
    for i, d in enumerate(offen):
        if fortschritt(i, len(offen), f"{d['dateiname']} ({i + 1} von {len(offen)})") is False:
            raise auftraege.Abgebrochen
        try:
            inhalt = _inhalt_lesen(db, d["id"], zuordnung)
        except Exception:  # noqa: BLE001 – Datei fehlt o. Ä.
            fehler += 1
            continue
        quelle = text_speichern(db, d["id"], inhalt, d["dateiname"], ocr=ocr)
        if quelle:
            erschlossen += 1
            erkannt += quelle == "TEXTERKENNUNG"
        else:
            ohne_text += 1
    fortschritt(len(offen), len(offen), "fertig")
    return {"geprueft": len(offen), "erschlossen": erschlossen, "davon_texterkennung": erkannt,
            "ohne_text": ohne_text, "nicht_lesbar": fehler, "texterkennung": ocr}


def _inhalt_lesen(db, dokument_id: int, zuordnung: str) -> bytes:
    with db.get_cursor() as cur:
        cur.execute("SELECT ablage, inhalt, dateipfad FROM pacht.dokument WHERE id = %s;", (dokument_id,))
        r = cur.fetchone()
    if r["ablage"] == "DB":
        return bytes(r["inhalt"])
    return Path(str(Ablagezuordnung.aus_text(zuordnung).fuer_server(r["dateipfad"]))).read_bytes()


def angaben(db, dokument_id: int) -> dict[str, Any]:
    with db.get_cursor() as cur:
        cur.execute("SELECT d.id, d.titel, d.dokument_datum, d.bemerkung, a.einzeln, d.xmin::text AS version "
                    "FROM pacht.dokument d JOIN pacht.dokument_art a ON a.code = d.dokument_art_code WHERE d.id = %s;",
                    (dokument_id,))
        r = cur.fetchone()
    if not r:
        raise HTTPException(404, "Dokument nicht gefunden.")
    return dict(r)
