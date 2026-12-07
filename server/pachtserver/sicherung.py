"""
GeoPackage-Sicherung und Wiederherstellung je Mandant (Phase 4.1, #367) – über den Fachdienst des Plugins
(`core/geopackage_transfer.py`, ohne QGIS/GDAL: sqlite3 und eigener GeoPackage-Kopf).

- **Sicherung erstellen** (Hintergrundaufgabe, Recht `personendaten_exportieren`): alle Fachdaten mit Dokumenten,
  Aufgaben, Vorgängen und Statistik als GeoPackage in der Zwischenablage (pacht_job.datei, nach 7 Tagen weg), danach
  als Download.
- **Prüfen** einer hochgeladenen Sicherung (Recht `bestand_verwalten`): Metadaten, Zähler, Vorschau.
- **Einspielen** (Hintergrundaufgabe, Recht `bestand_verwalten`, nur Mandantenadministration):
  - „ersetzen“: 1:1-Wiederherstellung mit Original-IDs. Vorher entsteht automatisch eine Sicherung des bisherigen
    Bestands; Begründung ist Pflicht.
  - „zusammenführen“: Abgleich über Pächter- und Vertragsnummer, Dokumente nach Prüfsumme.
  Der Worker arbeitet dafür mit dem Benutzer der Rolle pacht_bestand (Tabellen leeren, Vorgänge aus der Sicherung im
  Pflegemodus schreiben – ohne Schemarechte); die API kennt diesen Zugang nicht.

Grenze: nur bei Dokumentablage in der Datenbank (Voreinstellung, empfohlen). Bei Ablage im Dateisystem verweist die
Anwendung auf das Plugin – die Pfade der Arbeitsplätze und des Servers müssten dafür an fünf Stellen des Fachdienstes
übersetzt werden.
"""
from __future__ import annotations

import hashlib
import logging
import os
import sqlite3
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from pachtkern.dokumente import ABLAGE_DATEISYSTEM, StammdatenService
from pachtkern.geopackage_transfer import PachtGeoPackageTransfer

from . import auftraege, schreiben, zwischenablage

ART_SICHERN = "sicherung_erstellen"
ART_EINSPIELEN = "sicherung_einspielen"
MODI = {"ersetzen": True, "zusammenfuehren": False}
#: Höchstgröße einer hochgeladenen Sicherung (die Datei enthält alle Dokumente)
MAX_MB = int(os.environ.get("PACHT_SICHERUNG_MAX_MB", "500"))


def _ablage_pruefen(db) -> None:
    if StammdatenService(db).dokument_ablage()[0] == ABLAGE_DATEISYSTEM:
        raise schreiben.Unzulaessig("Die Dokumente liegen im Dateisystem. Sicherung und Wiederherstellung gehen dafür "
                                    "im Web noch nicht – bitte im Plugin (Daten → GeoPackage) ausführen.")


def _dateiname(art: str = "Sicherung") -> str:
    return f"Pachtverwaltung_{art}_{datetime.now():%Y-%m-%d_%H%M}.gpkg"


def _ablegen(db, pfad: Path, name: str) -> int:
    return zwischenablage.ablegen(db, name, pfad, db.benutzer.kennung)


def _sichern_nach(db, ziel: Path) -> dict[str, Any]:
    stat = PachtGeoPackageTransfer(db).export_to_gpkg(ziel)
    return {k: v for k, v in stat.items() if k != "file_path"}


# --- Sicherung erstellen ------------------------------------------------------------------------------------------

@auftraege.aufgabe(ART_SICHERN, "Sicherung erstellen (GeoPackage)", "personendaten_exportieren")
def sichern(db, parameter: dict, fortschritt) -> dict[str, Any]:
    _ablage_pruefen(db)
    if fortschritt(0, 2, "Bestand und Dokumente werden gesichert …") is False:
        raise auftraege.Abgebrochen
    name = _dateiname()
    with tempfile.TemporaryDirectory(prefix="pacht-sicherung-") as ordner:
        pfad = Path(ordner) / name
        zaehler = _sichern_nach(db, pfad)
        if fortschritt(1, 2, "Datei wird bereitgestellt …") is False:
            raise auftraege.Abgebrochen
        datei_id = _ablegen(db, pfad, name)
        groesse = pfad.stat().st_size
    fortschritt(2, 2, "fertig")
    return {"datei_id": datei_id, "dateiname": name, "groesse": groesse, "zaehler": zaehler}


# --- Prüfen und Einspielen ----------------------------------------------------------------------------------------

def pruefen(db, daten: bytes, dateiname: str) -> dict[str, Any]:
    """Hochgeladene Sicherung prüfen und in der Zwischenablage behalten (für „einspielen“)."""
    _ablage_pruefen(db)
    if not daten:
        raise schreiben.Unzulaessig("Die Datei ist leer.")
    if len(daten) > MAX_MB * 1024 * 1024:
        raise schreiben.Unzulaessig(f"Die Datei ist größer als {MAX_MB} MB.")
    if not daten.startswith(b"SQLite format 3\x00"):
        raise schreiben.Unzulaessig("Das ist keine GeoPackage-Datei (.gpkg).")
    name = Path(dateiname or "Sicherung.gpkg").name[:200]
    with tempfile.TemporaryDirectory(prefix="pacht-pruefen-") as ordner:
        pfad = Path(ordner) / "sicherung.gpkg"
        pfad.write_bytes(daten)
        try:
            info = PachtGeoPackageTransfer(db).inspect_gpkg(pfad)
        except ValueError as exc:  # eigene Prüfungen des Kerns (verständliche Meldung)
            raise schreiben.Unzulaessig(f"Die Sicherung lässt sich nicht lesen: {exc}") from exc
        except (sqlite3.DatabaseError, KeyError) as exc:
            raise schreiben.technischer_fehler("Die Sicherung lässt sich nicht lesen (keine vollständige "
                                               "Pachtverwaltungs-Sicherung?)", exc) from exc
    info.pop("file_path", None)
    datei_id = zwischenablage.ablegen(db, name, daten, db.benutzer.kennung)
    hinweise = []
    if not info.get("enthaelt_dokumente"):
        hinweise.append("Die Sicherung enthält keine Dokumente. Beim Ersetzen gehen die vorhandenen Dokumente verloren.")
    return {"datei_id": datei_id, "dateiname": name, "groesse": len(daten), "info": info, "hinweise": hinweise}


def einspielen_beauftragen(db, datei_id: int, modus: str) -> dict[str, Any]:
    if modus not in MODI:
        raise schreiben.Unzulaessig("Bitte „ersetzen“ oder „zusammenführen“ wählen.")
    if MODI[modus] and not (db.grund or "").strip():
        from .paechter import BegruendungFehlt
        raise BegruendungFehlt("Für das Ersetzen des ganzen Bestands ist eine Begründung vorgeschrieben.")
    with db.get_cursor() as cur:
        cur.execute("SELECT 1 FROM pacht_job.datei WHERE id = %s AND angelegt_kennung = %s;",
                    (datei_id, db.benutzer.kennung))
        if not cur.fetchone():
            raise HTTPException(404, "Die hochgeladene Sicherung gibt es nicht mehr – bitte erneut hochladen.")
    return auftraege.anlegen(db, ART_EINSPIELEN, {"datei_id": datei_id, "modus": modus, "grund": db.grund})


@auftraege.aufgabe(ART_EINSPIELEN, "Sicherung einspielen", "bestand_verwalten", direkt=False)
def einspielen(db, parameter: dict, fortschritt) -> dict[str, Any]:
    _ablage_pruefen(db)
    modus = parameter.get("modus")
    if modus not in MODI:
        raise ValueError("Unbekannte Art der Wiederherstellung.")
    d = zwischenablage.lesen(db, int(parameter.get("datei_id") or 0), db.benutzer.kennung)
    if not d:
        raise ValueError("Die hochgeladene Sicherung gibt es nicht mehr – bitte erneut hochladen.")
    ergebnis: dict[str, Any] = {"modus": modus, "quelle": d["dateiname"]}
    vorher = _kettenstand(db)
    schritte = 3 if MODI[modus] else 2
    with tempfile.TemporaryDirectory(prefix="pacht-einspielen-") as ordner:
        if MODI[modus]:  # vorher den bisherigen Bestand sichern
            if fortschritt(0, schritte, "Bisheriger Bestand wird gesichert …") is False:
                raise auftraege.Abgebrochen
            name = _dateiname("vor_Wiederherstellung")
            vorher_datei = Path(ordner) / name
            _sichern_nach(db, vorher_datei)
            ergebnis["vorher"] = {"datei_id": _ablegen(db, vorher_datei, name), "dateiname": name}
        if fortschritt(schritte - 2, schritte, "Sicherung wird eingespielt …") is False:
            raise auftraege.Abgebrochen
        pfad = Path(ordner) / "sicherung.gpkg"
        pfad.write_bytes(d["inhalt"])
        ergebnis["zaehler"] = PachtGeoPackageTransfer(db).import_from_gpkg(pfad, replace_existing=MODI[modus])
    if fortschritt(schritte - 1, schritte, "Prüfkette wird geprüft …") is False:
        raise auftraege.Abgebrochen
    with db.get_cursor() as cur:
        cur.execute("SELECT count(*) AS n FROM pacht.fn_vorgang_pruefen();")
        ergebnis["pruefkette_befunde"] = cur.fetchone()["n"]
    _pruefspur_festhalten(db, modus, d, vorher, ergebnis)
    with db.get_cursor() as cur:
        cur.execute("DELETE FROM pacht_job.datei WHERE id = %s;", (int(parameter["datei_id"]),))
    fortschritt(schritte, schritte, "fertig")
    return ergebnis


def _kettenstand(db) -> dict[str, Any]:
    """Anzahl der versiegelten Einträge und Prüfsumme des letzten (wie VorgangService.integritaet)."""
    with db.get_cursor() as cur:
        cur.execute("SELECT COUNT(kette)::int AS anzahl, (SELECT pruefsumme FROM pacht.vorgang_aktion "
                    "WHERE kette IS NOT NULL ORDER BY kette DESC LIMIT 1) AS letzte FROM pacht.vorgang_aktion;")
        r = cur.fetchone()
    return {"anzahl": r["anzahl"], "letzte": (r["letzte"] or "").strip() or None}


def _pruefspur_festhalten(db, modus: str, d: dict, vorher: dict, ergebnis: dict) -> None:
    """Wiederherstellung in der Steuerdatenbank festhalten (Web #18, nur anfügbar): Person, Grund, SHA-256 der Datei,
    Kettenstand vorher und nachher. Dazu der Abgleich mit dem letzten Anker einer Prüfung, den die eingespielte Kette
    enthalten müsste – eine Sicherung mit neu aufgebauter Kette fällt so auf (außer sie ist älter als jeder Anker)."""
    ablage = getattr(db, "pruefspur", None)
    nachher = _kettenstand(db)
    anker = ablage.letzter(hoechstens=nachher["anzahl"]) if ablage is not None else None
    befund = None
    if anker and anker.get("anzahl"):
        with db.get_cursor() as cur:
            cur.execute("SELECT pacht.fn_vorgang_anker_pruefen(%s, %s) AS befund;", (anker["anzahl"], anker["letzte"]))
            befund = cur.fetchone()["befund"]
    ergebnis["anker_befund"] = befund
    if ablage is None:
        return
    ergebnis["pruefspur_festgehalten"] = ablage.festhalten(
        "wiederherstellung", db.benutzer.kennung, nachher["anzahl"], nachher["letzte"],
        {"modus": modus, "grund": db.grund, "datei": d["dateiname"],
         "datei_sha256": hashlib.sha256(d["inhalt"]).hexdigest(), "vorher": vorher,
         "befunde": ergebnis.get("pruefkette_befunde"), "anker_befund": befund,
         "anker_geprueft": {"anzahl": anker["anzahl"], "zeit": anker["zeit"]} if anker else None})
    if befund:
        logging.getLogger("pachtserver.integritaet").warning(
            "Wiederherstellung: eingespielte Kette passt nicht zum Anker", extra={"anker": befund[:120]})


# --- Download -----------------------------------------------------------------------------------------------------

def datei(db, auftrag_id: int, teil: str | None = None) -> tuple[bytes, str]:
    """Ergebnisdatei eines eigenen Auftrags: die Sicherung bzw. (teil="vorher") die Sicherung vor dem Einspielen bzw.
    vor einem ersetzenden Excel-Import (#368)."""
    a = auftraege.lesen(db, auftrag_id, db.benutzer.kennung)
    if not a or a["art"] not in (ART_SICHERN, ART_EINSPIELEN, "excel_import_ersetzen"):
        raise HTTPException(404, "Auftrag nicht gefunden.")
    erg = a.get("ergebnis") or {}
    datei_id = (erg.get("vorher") or {}).get("datei_id") if teil == "vorher" else erg.get("datei_id")
    if a["status"] != "fertig" or not datei_id:
        raise HTTPException(404, "Für diesen Auftrag gibt es keine Datei.")
    r = zwischenablage.lesen(db, datei_id, db.benutzer.kennung)
    if not r:
        raise HTTPException(404, "Die Datei ist nicht mehr vorhanden (nach 7 Tagen entfernt).")
    return r["inhalt"], r["dateiname"]
