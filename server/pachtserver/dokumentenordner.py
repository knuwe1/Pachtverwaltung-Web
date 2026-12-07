"""
Dokumentenordner im Web (Phase 2.8, #309) über den Fachdienst des Plugins (core/ordner_import.py):

Quellen
- **hochgeladen**: Ordner oder ZIP aus dem Browser → „Stapel“ in der Zwischenablage `pacht_job.datei` (Migration 0009),
- **Eingangsordner am Server** je Kommune: `mandant.einstellungen.eingangsordner` der Steuerdatenbank, im Worker
  eingehängt. Den Pfad bestimmt immer der Server, nie ein Parameter aus dem Browser.

Ablauf in zwei Hintergrundaufgaben wie im Plugin:
1. `dokumentenordner_pruefen` – lesen (Textebene bzw. Texterkennung), klassifizieren, nichts ändern. Der Plan samt
   erkanntem Text liegt als eigene Zeile in der Zwischenablage (nur für die Person, die geprüft hat); das Ergebnis
   des Auftrags ist die Übersicht für die Oberfläche.
2. `dokumentenordner_ausfuehren` – genau diesen Plan umsetzen: Verträge anlegen, Dokumente ablegen, Volltext
   speichern. Der Worker arbeitet auf Kopien in einem Arbeitsordner. Hochgeladene Dateien werden nach dem Ablegen
   aus dem Stapel gelöscht; im Eingangsordner verschiebt er sie erst **nach dem Speichern** nach
   „Pachtverwaltung - bearbeitete Dokumente/<Vertrag>/“ und legt dort das Protokoll ab. Ein Abbruch verwirft alles.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import tempfile
import uuid
import zipfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path, PurePosixPath
from typing import Any

from psycopg2.extras import Json

from pachtkern import ordner_import as oi
from pachtkern.dokumente import DokumentService, StammdatenService, freier_pfad
from pachtkern.pdf_lesen import ocr_status
from pachtkern.vertragsscan import VertragsscanService

from . import auftraege, dateipruefung, listen, schreiben
from .dokumente import WebStammdaten, _arbeitsplatzpfad

ART_PRUEFEN, ART_AUSFUEHREN = "dokumentenordner_pruefen", "dokumentenordner_ausfuehren"
MAX_DATEIEN = 2000
PLAN_GUELTIG = timedelta(hours=24)
PLAN_NAME = "Plan Dokumentenordner"
#: Felder eines Dokuments, die der Plan zwischen Prüfen und Ausführen braucht
_PLANFELDER = ("relativ", "art", "flurstuecke", "flurstueck_text", "paechter_text", "paechter_id", "paechter_neu",
               "gml_ids", "lesbar", "aktion", "vertrag_id", "vertragsnummer", "daten", "metadaten", "gruende",
               "hinweise")


# --- Quellen ------------------------------------------------------------------------------------------------------
def eingangsordner(mandant_einstellungen: dict | None) -> Path | None:
    pfad = (mandant_einstellungen or {}).get("eingangsordner")
    return Path(pfad) if pfad else None


def vorgaben(db, mandant_einstellungen: dict | None) -> dict[str, Any]:
    e = eingangsordner(mandant_einstellungen)
    takt = (mandant_einstellungen or {}).get("eingangsordner_takt_minuten") if e else None
    return {"eingangsordner": bool(e), "eingangsordner_name": e.name if e else None,
            "automatisch": {"takt_minuten": takt, "letzter": letzter_automatischer(db)} if takt else None,
            "max_mb": StammdatenService(db).sonstige_einstellungen()["max_mb"], "max_dateien": MAX_DATEIEN,
            "ocr": ocr_status()["kann_ocr"], "zielordner": oi.ZIELORDNER}


def _relativ(name: str) -> str:
    """Pfad im hochgeladenen Ordner bereinigen: nur relative Teile, keine „..“, Zeichen wie in Dateinamen erlaubt."""
    teile = [re.sub(r'[<>:"|?*\x00-\x1f]+', "_", t).strip(" .") for t in PurePosixPath(name.replace("\\", "/")).parts]
    teile = [t for t in teile if t and t not in ("..", "/") and t != oi.ZIELORDNER]
    if not teile:
        raise schreiben.Unzulaessig("Ungültiger Dateiname.")
    return "/".join(teile)[:1000]


def stapel_anlegen() -> str:
    return uuid.uuid4().hex


def _stapel_pruefen(db, stapel: str, neu: int = 0) -> None:
    if not re.fullmatch(r"[0-9a-f]{32}", stapel or ""):
        raise listen.HTTPException(404, "Unbekannter Stapel.")
    with db.get_cursor() as cur:
        cur.execute("SELECT count(*) AS n, bool_or(angelegt_kennung <> %s) AS fremd FROM pacht_job.datei "
                    "WHERE stapel = %s AND relativ IS NOT NULL;", (db.benutzer.kennung, stapel))
        r = cur.fetchone()
    if r["fremd"]:
        raise listen.HTTPException(404, "Unbekannter Stapel.")
    if r["n"] + neu > MAX_DATEIEN:
        raise schreiben.Unzulaessig(f"Höchstens {MAX_DATEIEN} Dateien je Durchgang.")


def _ablegen(db, stapel: str, relativ: str, inhalt: bytes, geaendert: datetime | None) -> int:
    with db.get_cursor() as cur:
        cur.execute("INSERT INTO pacht_job.datei (dateiname, inhalt, groesse, angelegt_kennung, stapel, relativ, "
                    "geaendert_am) VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id;",
                    (PurePosixPath(relativ).name[:255], inhalt, len(inhalt), db.benutzer.kennung, stapel, relativ,
                     geaendert))
        return cur.fetchone()["id"]


def datei_hinzufuegen(db, stapel: str, relativ: str, inhalt: bytes, geaendert_ms: int | None, max_mb: float) -> dict:
    _stapel_pruefen(db, stapel, 1)
    relativ = _relativ(relativ)
    if not relativ.lower().endswith(".pdf") or not inhalt.startswith(b"%PDF"):
        raise schreiben.Unzulaessig(f"{relativ}: kein PDF.")
    if len(inhalt) > max_mb * 1024 * 1024:
        raise schreiben.Unzulaessig(f"{relativ}: größer als {max_mb:g} MB.")
    geaendert = datetime.fromtimestamp(geaendert_ms / 1000, timezone.utc) if geaendert_ms else None
    return {"datei_id": _ablegen(db, stapel, relativ, inhalt, geaendert)}


def zip_hinzufuegen(db, stapel: str, inhalt: bytes, max_mb: float) -> dict:
    """PDFs aus einer ZIP-Datei in den Stapel; andere Dateien werden nur genannt. Schutz vor ZIP-Bomben: Größe je
    Datei wie beim Hochladen, insgesamt höchstens das 20-Fache der ZIP-Datei bzw. 2 GB. Jedes PDF durchläuft die
    Dateiprüfung wie ein einzeln hochgeladenes (#89): abgelehnte Dateien stehen unter „übersprungen“."""
    try:
        z = zipfile.ZipFile(io.BytesIO(inhalt))
    except zipfile.BadZipFile as exc:
        raise schreiben.Unzulaessig("Die Datei ist kein gültiges ZIP-Archiv.") from exc
    eintraege = [i for i in z.infolist() if not i.is_dir() and not PurePosixPath(i.filename).name.startswith(".")
                 and "__MACOSX" not in i.filename]
    pdf = [i for i in eintraege if i.filename.lower().endswith(".pdf")]
    _stapel_pruefen(db, stapel, len(pdf))
    grenze = max_mb * 1024 * 1024
    if sum(i.file_size for i in pdf) > min(2 * 1024 ** 3, 20 * max(len(inhalt), 1024 ** 2)):
        raise schreiben.Unzulaessig("Das ZIP-Archiv ist entpackt zu groß.")
    uebersprungen, abgelegt, hinweise = [i.filename for i in eintraege if i not in pdf], 0, []
    for i in pdf:
        name = _relativ(i.filename)
        if i.file_size > grenze:
            uebersprungen.append(f"{name} (größer als {max_mb:g} MB)")
            continue
        daten = z.read(i)
        if not daten.startswith(b"%PDF"):
            uebersprungen.append(f"{name} (kein PDF)")
            continue
        try:
            hinweise += dateipruefung.pruefen(daten, name, "pdf", _protokoll_t(db))
        except schreiben.Unzulaessig as exc:
            uebersprungen.append(f"{name} ({exc})")
            continue
        geaendert = datetime(*i.date_time, tzinfo=timezone.utc) if i.date_time[0] >= 1980 else None
        _ablegen(db, stapel, name, daten, geaendert)
        abgelegt += 1
    return {"pdf": abgelegt, "uebersprungen": uebersprungen, "hinweise": hinweise}


def _protokoll_t(db):
    """Verbindung für das Zugriffsprotokoll eines Virenfunds (Anfrage bzw. Auftrag mit Benutzer und Zugangsdaten)."""
    return db if hasattr(db, "config") and hasattr(db, "benutzer") else None


def _eingang_pruefen(db, plan: oi.Plan) -> None:
    """Dateien aus dem Eingangsordner wie hochgeladene prüfen (#89): Art, aktive PDF-Inhalte, Virenscanner. Abgelehnte
    Dateien bleiben im Eingangsordner liegen und werden nicht verarbeitet."""
    for d in plan.dokumente:
        try:
            d.hinweise += dateipruefung.pruefen(d.pfad.read_bytes(), d.relativ, "pdf", _protokoll_t(db))
        except schreiben.Unzulaessig as exc:
            d.aktion = oi.BLEIBT
            d.gruende.append(f"Dateiprüfung: {exc}")
        except OSError as exc:
            d.aktion = oi.BLEIBT
            d.gruende.append(f"Die Datei ist nicht lesbar: {exc}")


def stapel_verwerfen(db, stapel: str) -> int:
    with db.get_cursor() as cur:
        cur.execute("DELETE FROM pacht_job.datei WHERE stapel = %s AND angelegt_kennung = %s;",
                    (stapel, db.benutzer.kennung))
        return cur.rowcount


def _stapel_auspacken(db, stapel: str, ziel: Path, nur: set[str] | None = None) -> dict[str, int]:
    """Dateien des Stapels unter ihrem Pfad in `ziel` schreiben (mit Änderungsdatum); liefert relativ → datei_id."""
    ids = {}
    with db.get_cursor() as cur:
        cur.execute("SELECT id, relativ, inhalt, geaendert_am FROM pacht_job.datei WHERE stapel = %s "
                    "AND relativ IS NOT NULL AND angelegt_kennung = %s ORDER BY relativ;", (stapel, db.benutzer.kennung))
        for r in cur:
            if nur is not None and r["relativ"] not in nur:
                continue
            pfad = ziel / r["relativ"]
            pfad.parent.mkdir(parents=True, exist_ok=True)
            pfad.write_bytes(bytes(r["inhalt"]))
            if r["geaendert_am"]:
                t = r["geaendert_am"].timestamp()
                os.utime(pfad, (t, t))
            ids[r["relativ"]] = r["id"]
    return ids


# --- Fachdienst -----------------------------------------------------------------------------------------------------
class _Ordnerdienst(oi.OrdnerImportService):
    """Wie im Plugin; merkt sich zusätzlich den gelesenen Text (Volltextsuche nach dem Ablegen)."""

    def erkenne(self, d, ocr=True, seite=None):
        a = super().erkenne(d, ocr, seite)
        d.text = "\n".join(s.text or "" for s in a.seiten).strip()
        d.ocr = bool(a.ocr_seiten)
        return a


def _dienst(db, zuordnung: str = "") -> _Ordnerdienst:
    dokumente = DokumentService(db, WebStammdaten(db, zuordnung))
    return _Ordnerdienst(db, dokumente, VertragsscanService(db, dokumente))


def _dokument_json(d: oi.Dokument) -> dict[str, Any]:
    j = {k: getattr(d, k) for k in _PLANFELDER}
    j["schluessel"] = [list(d.schluessel[0]), sorted(d.schluessel[1])] if d.schluessel else None
    j["dokument_datum"] = d.dokument_datum.isoformat() if d.dokument_datum else None
    j["text"], j["ocr"] = getattr(d, "text", ""), getattr(d, "ocr", False)
    j["md5"] = hashlib.md5(d.pfad.read_bytes()).hexdigest() if d.pfad.is_file() else None
    return j


def _dokument_aus_json(j: dict[str, Any], ordner: Path) -> oi.Dokument:
    d = oi.Dokument(ordner / j["relativ"], j["relativ"], **{k: j[k] for k in _PLANFELDER if k != "relativ"})
    if j.get("schluessel"):
        d.schluessel = (tuple(j["schluessel"][0]), frozenset(j["schluessel"][1]))
    d.dokument_datum = date.fromisoformat(j["dokument_datum"]) if j.get("dokument_datum") else None
    d.text, d.ocr, d.md5 = j.get("text") or "", j.get("ocr"), j.get("md5")
    return d


def _oeffentlich(d: dict[str, Any]) -> dict[str, Any]:
    """Was die Oberfläche je Dokument zeigt (ohne Text und Vertragsdaten)."""
    aktion_text = oi.Dokument(Path(d["relativ"]), d["relativ"], aktion=d["aktion"], vertragsnummer=d["vertragsnummer"],
                              paechter_neu=d["paechter_neu"]).aktion_text
    return {"relativ": d["relativ"], "art": oi.ART_TEXT.get(d["art"]), "flurstueck": d["flurstueck_text"],
            "paechter": d["paechter_text"], "aktion": d["aktion"], "aktion_text": aktion_text,
            "vertragsnummer": d["vertragsnummer"] or None, "gruende": d["gruende"], "hinweise": d["hinweise"],
            "datei_id": d.get("datei_id"), "ocr": d.get("ocr")}


def _quelle(db, parameter: dict) -> tuple[str, Path | None]:
    if parameter.get("eingang"):
        e = eingangsordner(getattr(db, "mandant_einstellungen", None))
        if not e:
            raise ValueError("Für diese Kommune ist kein Eingangsordner eingerichtet.")
        if not e.is_dir():
            raise ValueError("Der Eingangsordner ist auf dem Server nicht erreichbar.")
        return "eingang", e
    stapel = str(parameter.get("stapel") or "")
    _stapel_pruefen(db, stapel)
    return stapel, None


# --- 1. Prüfen ------------------------------------------------------------------------------------------------------
@auftraege.aufgabe(ART_PRUEFEN, "Dokumentenordner prüfen", "importieren", direkt=False)
def pruefen(db, parameter: dict, fortschritt: auftraege.Fortschritt) -> dict:
    stapel, eingang = _quelle(db, parameter)
    with tempfile.TemporaryDirectory(prefix="pacht_ordner_") as tmp:
        if eingang:
            ordner, ids = eingang, {}
        else:
            ordner = Path(tmp)
            ids = _stapel_auspacken(db, stapel, ordner)
            if not ids:
                raise ValueError("Der Stapel enthält keine PDF-Dateien.")
        plan = _dienst(db).pruefen(ordner, fortschritt, ocr=True)
        if plan.abgebrochen:
            raise auftraege.Abgebrochen
        if eingang:
            _eingang_pruefen(db, plan)
        dokumente = []
        for d in plan.dokumente:
            j = _dokument_json(d)
            j["datei_id"] = ids.get(d.relativ)
            dokumente.append(j)
    uebersprungen = [str(x)[:300] for x in (parameter.get("uebersprungen") or [])][:MAX_DATEIEN] + plan.uebersprungen
    plan.uebersprungen = uebersprungen
    voll = {"quelle": stapel, "dokumente": dokumente, "uebersprungen": uebersprungen, "protokoll": plan.protokoll,
            "ocr_verfuegbar": plan.ocr_verfuegbar}
    with db.get_cursor() as cur:
        cur.execute("INSERT INTO pacht_job.datei (dateiname, inhalt, groesse, angelegt_kennung, stapel, ergebnis) "
                    "VALUES (%s, '', 0, %s, %s, %s) RETURNING id;",
                    (PLAN_NAME, db.benutzer.kennung, stapel if stapel != "eingang" else None,
                     Json(voll, dumps=lambda o: json.dumps(o, default=str, ensure_ascii=False))))
        plan_id = cur.fetchone()["id"]
    return {"plan_id": plan_id, "quelle": "eingang" if eingang else "hochgeladen", "stapel": None if eingang else stapel,
            "zahlen": plan.zahlen(),
            "dokumente": [_oeffentlich(d) for d in dokumente], "uebersprungen": uebersprungen,
            "ocr_verfuegbar": plan.ocr_verfuegbar, "zusammenfassung": plan.zusammenfassung().splitlines()[1:]}


# --- 2. Ausführen ---------------------------------------------------------------------------------------------------
def _plan_laden(db, plan_id: int) -> dict:
    with db.get_cursor() as cur:
        cur.execute("SELECT ergebnis, angelegt_am FROM pacht_job.datei WHERE id = %s AND dateiname = %s "
                    "AND angelegt_kennung = %s FOR UPDATE;", (plan_id, PLAN_NAME, db.benutzer.kennung))
        r = cur.fetchone()
    if not r:
        raise ValueError("Die Prüfung liegt nicht (mehr) vor oder wurde schon ausgeführt – bitte erneut prüfen.")
    if datetime.now(timezone.utc) - r["angelegt_am"] > PLAN_GUELTIG:
        raise ValueError("Die Prüfung ist älter als 24 Stunden – bitte erneut prüfen.")
    return r["ergebnis"]


def _neue_dokumente(db, vorher: int, erledigt: list[oi.Dokument], st: WebStammdaten) -> None:
    """Je abgelegtem Dokument: Pfad des Arbeitsplatzes (Dateiablage) und Volltext aus der Prüfung."""
    with db.get_cursor() as cur:
        cur.execute("SELECT id, vertrag_id FROM pacht.dokument WHERE id > %s ORDER BY id;", (vorher,))
        neu = [dict(r) for r in cur.fetchall()]
    for d in erledigt:
        treffer = next((n for n in neu if n["vertrag_id"] == d.vertrag_id), None)
        if not treffer:
            continue
        neu.remove(treffer)
        _arbeitsplatzpfad(db, treffer["id"], st)
        if len(d.text or "") >= 20:
            with db.get_cursor() as cur:
                cur.execute("""INSERT INTO pacht.dokument_text (dokument_id, text, quelle) VALUES (%s, %s, %s)
                               ON CONFLICT (dokument_id) DO NOTHING;""",
                            (treffer["id"], d.text, "TEXTERKENNUNG" if d.ocr else "TEXTEBENE"))


@auftraege.aufgabe(ART_AUSFUEHREN, "Dokumentenordner ausführen", "importieren", direkt=False)
def ausfuehren(db, parameter: dict, fortschritt: auftraege.Fortschritt) -> dict:
    voll = _plan_laden(db, int(parameter["plan_id"]))
    stapel = voll["quelle"]
    eingang = _quelle(db, {"eingang": True})[1] if stapel == "eingang" else None
    abgebrochen = [False]

    def schritt(i, n, text):
        if fortschritt(i, n, text) is False:
            abgebrochen[0] = True
            return False
        return True

    zuordnung = os.environ.get("PACHT_ABLAGE_ZUORDNUNG", "")
    with tempfile.TemporaryDirectory(prefix="pacht_ordner_") as tmp:
        ordner = Path(tmp)
        dokumente = [_dokument_aus_json(j, ordner) for j in voll["dokumente"]]
        noetig = {d.relativ for d in dokumente if d.klassifiziert}
        if eingang:
            for r in noetig:
                quelle = eingang / r
                if quelle.is_file():
                    (ordner / r).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(quelle, ordner / r)
        else:
            _stapel_auspacken(db, stapel, ordner, noetig)
        for d in dokumente:  # seit der Prüfung geändert oder entfernt → liegen lassen
            if d.klassifiziert and (not d.pfad.is_file() or hashlib.md5(d.pfad.read_bytes()).hexdigest() != d.md5):
                d.aktion = oi.BLEIBT
                d.gruende.append("Die Datei wurde seit der Prüfung geändert oder entfernt – bitte erneut prüfen")
        plan = oi.Plan(ordner, dokumente=dokumente, uebersprungen=voll["uebersprungen"],
                       protokoll=list(voll["protokoll"]), ocr_verfuegbar=voll["ocr_verfuegbar"])
        dienst = _dienst(db, zuordnung)
        with db.get_cursor() as cur:
            cur.execute("SELECT coalesce(max(id), 0) AS m FROM pacht.dokument;")
            vorher = cur.fetchone()["m"]
        dienst.ausfuehren(plan, db.benutzer.akteur, schritt)
        if abgebrochen[0]:
            raise auftraege.Abgebrochen
        erledigt = [d for d in dokumente if d.erledigt]
        _neue_dokumente(db, vorher, erledigt, dienst.dokumente.stammdaten)
        protokoll = plan.protokoll_datei.read_text(encoding="utf-8")
    with db.get_cursor() as cur:
        cur.execute("DELETE FROM pacht_job.datei WHERE id = %s;", (int(parameter["plan_id"]),))
        if not eingang:
            ids = [j["datei_id"] for j, d in zip(voll["dokumente"], dokumente) if d.erledigt and j.get("datei_id")]
            cur.execute("DELETE FROM pacht_job.datei WHERE id = ANY(%s);", (ids,))
    if eingang:
        db.nach_commit(lambda: _eingang_aufraeumen(eingang, erledigt, protokoll))
    oeffentlich = []
    for j, d in zip(voll["dokumente"], dokumente):
        o = _oeffentlich({**j, "aktion": d.aktion, "gruende": d.gruende})
        o.update(erledigt=d.erledigt, fehler=d.fehler or None,
                 datei_id=None if d.erledigt or eingang else j.get("datei_id"))
        oeffentlich.append(o)
    return {"quelle": "eingang" if eingang else "hochgeladen", "stapel": None if eingang else stapel,
            "zahlen": plan.zahlen(), "dokumente": oeffentlich,
            "protokoll": protokoll}


def _eingang_aufraeumen(eingang: Path, erledigt: list[oi.Dokument], protokoll: str) -> None:
    """Nach dem Speichern: abgelegte Dateien im Eingangsordner in den Zielordner verschieben, Protokoll ablegen."""
    ziel = eingang / oi.ZIELORDNER
    ziel.mkdir(exist_ok=True)
    for d in erledigt:
        quelle = eingang / d.relativ
        if quelle.is_file():
            neu = freier_pfad(ziel / oi.vertragsordner(d.vertragsnummer) / quelle.name)
            neu.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(quelle), str(neu))
    freier_pfad(ziel / f"Protokoll_{datetime.now():%Y-%m-%d_%H%M%S}.txt").write_text(protokoll, encoding="utf-8")


def liegengebliebene_pruefen(db, datei_id: int) -> dict:
    """Eine liegengebliebene Datei des Stapels einzeln im Vertragsscan prüfen (Analyse als Hintergrundaufgabe)."""
    from . import vertragsscan

    with db.get_cursor() as cur:
        cur.execute("SELECT id FROM pacht_job.datei WHERE id = %s AND stapel IS NOT NULL AND relativ IS NOT NULL "
                    "AND angelegt_kennung = %s;", (datei_id, db.benutzer.kennung))
        if not cur.fetchone():
            raise listen.HTTPException(404, "Die Datei liegt nicht (mehr) vor.")
        cur.execute("UPDATE pacht_job.datei SET stapel = NULL, ergebnis = NULL, zweck = %s WHERE id = %s;",
                    (vertragsscan.ZWECK, datei_id))
    return auftraege.anlegen(db, vertragsscan.ART, {"datei_id": datei_id})



# --- 3. Eingangsordner regelmäßig verarbeiten -----------------------------------------------------------------------
ART_AUTOMATISCH = "eingangsordner_verarbeiten"
AUTO_KENNUNG = "eingangsordner"
AUTO_AKTEUR = f"Eingangsordner automatisch ({AUTO_KENNUNG})"
#: Rolle, in der die automatische Verarbeitung läuft (Recht „importieren“)
AUTO_ROLLEN = ["fachadministration"]


def eingang_stand(ordner: Path, ohne: set[str] | None = None) -> str:
    """Fingerabdruck der PDFs im Eingangsordner (Pfad, Größe, Änderungszeit) – ohne den Zielordner. Ändert er sich
    nicht, gibt es nichts Neues zu verarbeiten (liegengebliebene Scans werden nicht stündlich neu gelesen)."""
    h = hashlib.sha256()
    for wurzel, unterordner, namen in os.walk(ordner):
        unterordner[:] = sorted(u for u in unterordner if u != oi.ZIELORDNER)
        for name in sorted(namen):
            p = Path(wurzel) / name
            if name.lower().endswith(".pdf") and str(p.relative_to(ordner)) not in (ohne or ()):
                try:
                    st = p.stat()
                except OSError:
                    continue
                h.update(f"{p.relative_to(ordner)}|{st.st_size}|{st.st_mtime_ns}\n".encode())
    return h.hexdigest()


def automatisch_planen(conn, mandant_einstellungen: dict | None) -> bool:
    """Vom Worker je Durchlauf aufgerufen (eigene Verbindung, autocommit): Ist ein Takt eingestellt
    (`eingangsordner_takt_minuten`), seit dem letzten Lauf vergangen und hat sich der Ordner geändert, wird ein Auftrag
    „eingangsordner_verarbeiten“ angelegt. Liefert True, wenn ein Auftrag angelegt wurde."""
    e = mandant_einstellungen or {}
    ordner, takt = eingangsordner(e), e.get("eingangsordner_takt_minuten")
    if not ordner or not takt:
        return False
    with conn.cursor() as cur:
        cur.execute("""SELECT status, angelegt_am > now() - make_interval(mins => %s) AS frisch, parameter ->> 'stand',
                              ergebnis ->> 'stand_danach'
                       FROM pacht_job.auftrag WHERE art = %s ORDER BY id DESC LIMIT 1;""", (int(takt), ART_AUTOMATISCH))
        letzter = cur.fetchone()
        if letzter and (letzter[0] in ("wartend", "laeuft") or letzter[1]):
            return False
        if not ordner.is_dir():
            return False
        stand = eingang_stand(ordner)
        if letzter and stand in (letzter[2], letzter[3]):
            return False
        cur.execute("INSERT INTO pacht_job.auftrag (art, parameter, angelegt_kennung, angelegt_akteur, angelegt_rollen) "
                    "VALUES (%s, %s, %s, %s, %s);",
                    (ART_AUTOMATISCH, Json({"stand": stand}), AUTO_KENNUNG, AUTO_AKTEUR, AUTO_ROLLEN))
    return True


@auftraege.aufgabe(ART_AUTOMATISCH, "Eingangsordner verarbeiten (automatisch)", "importieren", direkt=False)
def automatisch(db, parameter: dict, fortschritt: auftraege.Fortschritt) -> dict:
    """Prüfen und gleich ausführen – wie im Plugin werden nur eindeutig klassifizierte Dokumente abgelegt; alles
    andere bleibt im Eingangsordner. Protokoll im Zielordner."""
    plan = pruefen(db, {"eingang": True}, fortschritt)
    if not plan["zahlen"]["klassifiziert"]:
        with db.get_cursor() as cur:
            cur.execute("DELETE FROM pacht_job.datei WHERE id = %s;", (plan["plan_id"],))
        return {"zahlen": plan["zahlen"], "stand": parameter.get("stand")}
    erg = ausfuehren(db, {"plan_id": plan["plan_id"]}, fortschritt)
    weg = {d["relativ"] for d in erg["dokumente"] if d.get("erledigt")}
    return {"zahlen": erg["zahlen"], "stand": parameter.get("stand"),
            "stand_danach": eingang_stand(eingangsordner(db.mandant_einstellungen), weg)}


def letzter_automatischer(db) -> dict | None:
    with db.get_cursor() as cur:
        cur.execute("SELECT status, ergebnis -> 'zahlen' AS zahlen, fehler, angelegt_am, beendet_am "
                    "FROM pacht_job.auftrag WHERE art = %s ORDER BY id DESC LIMIT 1;", (ART_AUTOMATISCH,))
        r = cur.fetchone()
    return {k: (v.isoformat() if isinstance(v, datetime) else v) for k, v in dict(r).items()} if r else None
