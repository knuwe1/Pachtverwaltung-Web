"""
Excel/ODS/CSV-Import mit Prüflauf und Nacharbeitsliste (Phase 4.2, #368) – über den Fachdienst des Plugins
(`core/excel_importer.py`, ohne QGIS/GDAL).

Ablauf:
1. Datei hochladen (Zwischenablage pacht_job.datei) → Blätter, Vorschlag für Kopfzeile, Zeilenbereich und Spalten.
2. **Prüflauf** (Hintergrundaufgabe, Recht `importieren`): jede Zeile gegen den ALKIS-Bestand – grün (direkt
   übernehmbar), gelb (übernehmen, Nacharbeit), rot (nicht übernehmbar), mit Begründung.
3. **Import** desselben Prüflaufs (Hintergrundaufgabe):
   - „ergänzen“ (Recht `importieren`): fehlende Pächter und Verträge anlegen, vorhandene Verträge aktualisieren;
   - „ersetzen“ (Recht `bestand_verwalten`, nur Mandantenadministration, Entscheidung 28.11.2026): Bestand leeren und
     neu aufbauen – vorher automatisch eine Sicherung, Begründung Pflicht; der Worker arbeitet dafür mit der Rolle
     pacht_bestand (#367).
4. **Nacharbeitsliste** (gelbe und rote Zeilen) in der Anwendung und als CSV.

Die Vorgaben (ALKIS-Präfix, Vertrags- und Pächternummern, Ort neuer Pächter) gelten je Kommune und stehen in
pacht.einstellung – im Plugin waren sie fest auf die Pilotkommune eingestellt.
"""
from __future__ import annotations

import io
import tempfile
from dataclasses import asdict, fields
from datetime import date
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from pachtkern import csv_sicher
from pachtkern import excel_importer as ei

from . import auftraege, schreiben, sicherung
from .rechte import hat_recht

ART_PRUEFEN = "excel_pruefen"
ART_ERGAENZEN = "excel_import"
ART_ERSETZEN = "excel_import_ersetzen"
ENDUNGEN = (".xlsx", ".ods", ".csv")
MAX_MB = 50
VORGABEN = {"alkis_praefix": "import.alkis_praefix", "vertrags_praefix": "import.vertrags_praefix",
            "paechter_praefix": "import.paechter_praefix", "ort": "import.ort"}
FELDER = [f.name for f in fields(ei.ColumnMapping)]  # col_name, col_buchungszeichen, …
STATUS = {"GREEN": "gruen", "YELLOW": "gelb", "RED": "rot"}


# --- Vorgaben je Kommune ------------------------------------------------------------------------------------------

def _einstellungen(db) -> dict[str, str]:
    with db.get_cursor() as cur:
        cur.execute("SELECT schluessel, wert FROM pacht.einstellung WHERE schluessel = ANY(%s);",
                    (list(VORGABEN.values()),))
        return {r["schluessel"]: r["wert"] for r in cur.fetchall()}


def _alkis_praefix_vorschlag(db) -> str:
    """Häufigstes Präfix „LLGGGG-FFF-“ (Land, Gemarkung, Flur) des aktuellen ALKIS-Bestands."""
    with db.get_cursor() as cur:
        cur.execute("""SELECT left(flurstueckskennzeichen, 9) AS p, count(*) FROM public.v_alkis_flurstuecke_aktuell
                       WHERE flurstueckskennzeichen ~ '^[0-9]{9}' GROUP BY 1 ORDER BY 2 DESC LIMIT 1;""")
        r = cur.fetchone()
    return f"{r['p'][:6]}-{r['p'][6:9]}-" if r else ""


def vorgaben(db) -> dict[str, Any]:
    e = _einstellungen(db)
    return {
        "alkis_praefix": e.get(VORGABEN["alkis_praefix"]) or _alkis_praefix_vorschlag(db),
        "vertrags_praefix": e.get(VORGABEN["vertrags_praefix"]) or f"IMP-{date.today().year}",
        "paechter_praefix": e.get(VORGABEN["paechter_praefix"]) or "P-",
        "ort": e.get(VORGABEN["ort"]) or "",
        "darf_ersetzen": hat_recht(db.benutzer.rollen, "bestand_verwalten"),
        "felder": FELDER,
    }


def _vorgaben_merken(db, werte: dict[str, str]) -> None:
    with db.get_cursor() as cur:
        for name, schluessel in VORGABEN.items():
            if name in werte:
                cur.execute("INSERT INTO pacht.einstellung (schluessel, wert) VALUES (%s, %s) "
                            "ON CONFLICT (schluessel) DO UPDATE SET wert = EXCLUDED.wert;",
                            (schluessel, str(werte[name] or "").strip()[:60]))


# --- Datei und Blatt ----------------------------------------------------------------------------------------------

def _datei(db, datei_id: int) -> tuple[str, bytes]:
    with db.get_cursor() as cur:
        cur.execute("SELECT dateiname, inhalt FROM pacht_job.datei WHERE id = %s AND angelegt_kennung = %s;",
                    (int(datei_id or 0), db.benutzer.kennung))
        r = cur.fetchone()
    if not r:
        raise HTTPException(404, "Die hochgeladene Datei gibt es nicht mehr – bitte erneut hochladen.")
    return r["dateiname"], bytes(r["inhalt"])


class _Arbeitsdatei:
    """Inhalt der Zwischenablage als Datei mit passender Endung (der Fachdienst liest Pfade)."""

    def __init__(self, name: str, daten: bytes):
        self._ordner = tempfile.TemporaryDirectory(prefix="pacht-excel-")
        self.pfad = Path(self._ordner.name) / f"tabelle{Path(name).suffix.lower()}"
        self.pfad.write_bytes(daten)

    def __enter__(self) -> Path:
        return self.pfad

    def __exit__(self, *_):
        self._ordner.cleanup()


def hochladen(db, daten: bytes, dateiname: str) -> dict[str, Any]:
    name = Path(dateiname or "").name[:200]
    if Path(name).suffix.lower() not in ENDUNGEN:
        raise schreiben.Unzulaessig("Bitte eine Tabelle als .xlsx, .ods oder .csv hochladen.")
    if not daten:
        raise schreiben.Unzulaessig("Die Datei ist leer.")
    if len(daten) > MAX_MB * 1024 * 1024:
        raise schreiben.Unzulaessig(f"Die Datei ist größer als {MAX_MB} MB.")
    with db.get_cursor() as cur:
        cur.execute("INSERT INTO pacht_job.datei (dateiname, inhalt, groesse, angelegt_kennung) "
                    "VALUES (%s, %s, %s, %s) RETURNING id;", (name, daten, len(daten), db.benutzer.kennung))
        datei_id = cur.fetchone()["id"]
    return blatt(db, datei_id, None)


def blatt(db, datei_id: int, blatt_name: str | None) -> dict[str, Any]:
    """Blätter der Datei, Vorschlag für Kopfzeile, Zeilenbereich und Spalten, Vorschau der ersten Datenzeilen."""
    name, daten = _datei(db, datei_id)
    with _Arbeitsdatei(name, daten) as pfad:
        try:
            blaetter = ei.list_spreadsheet_sheets(pfad)
            gewaehlt = blatt_name if blatt_name in blaetter else (blaetter[0] if blaetter else None)
            zeilen = ei.read_spreadsheet_sheet(pfad, gewaehlt)
        except Exception as exc:  # noqa: BLE001 – kaputte oder fremde Datei
            raise schreiben.technischer_fehler("Die Tabelle lässt sich nicht lesen (keine gültige Excel- oder "
                                               "CSV-Datei?)", exc) from exc
    if not zeilen:
        raise schreiben.Unzulaessig("Das Blatt ist leer.")
    start, ende, zuordnung = ei.auto_detect_header_and_mapping(zeilen)
    kopf_index = max(0, start - 2)
    spalten = max(len(z) for z in zeilen[:200])
    return {"datei_id": datei_id, "dateiname": name, "blaetter": blaetter, "blatt": gewaehlt,
            "start": start, "ende": ende, "zeilen_gesamt": len(zeilen), "zuordnung": asdict(zuordnung),
            "kopf": (zeilen[kopf_index] + [""] * spalten)[:spalten] if zeilen else [], "spalten": spalten,
            "vorschau": [(z + [""] * spalten)[:spalten] for z in zeilen[start - 1:start + 4]]}


def _zuordnung(werte: dict | None) -> ei.ColumnMapping:
    werte = werte or {}
    try:
        return ei.ColumnMapping(**{k: int(werte.get(k, getattr(ei.ColumnMapping(), k))) for k in FELDER})
    except (TypeError, ValueError) as exc:
        raise schreiben.Unzulaessig("Die Spaltenzuordnung ist ungültig.") from exc


def _parameter(p: dict) -> dict[str, Any]:
    """Prüfbare Angaben eines Prüflaufs (dieselben nutzt der Import)."""
    try:
        start, ende = int(p.get("start") or 0), int(p.get("ende") or 0)
    except (TypeError, ValueError) as exc:
        raise schreiben.Unzulaessig("Bitte die erste und letzte Datenzeile als Zahl angeben.") from exc
    if start < 1 or ende < start:
        raise schreiben.Unzulaessig("Die letzte Datenzeile muss hinter der ersten liegen.")
    praefix = str(p.get("alkis_praefix") or "").strip()
    vertrag = str(p.get("vertrags_praefix") or "").strip()
    if not praefix or not vertrag:
        raise schreiben.Unzulaessig("Bitte ALKIS-Präfix und Präfix der Vertragsnummern angeben.")
    return {"datei_id": int(p.get("datei_id") or 0), "blatt": p.get("blatt") or None, "start": start, "ende": ende,
            "zuordnung": asdict(_zuordnung(p.get("zuordnung"))), "alkis_praefix": praefix, "vertrags_praefix": vertrag}


def _pruefen(db, p: dict, fortschritt=None) -> ei.DryRunSummary:
    name, daten = _datei(db, p["datei_id"])
    with _Arbeitsdatei(name, daten) as pfad:
        try:
            return ei.PachtExcelImporter(db).run_dry_run(
                pfad, p["blatt"], p["start"], p["ende"], p["alkis_praefix"], _zuordnung(p["zuordnung"]),
                p["vertrags_praefix"], fortschritt=fortschritt)
        except RuntimeError as exc:
            if "abgebrochen" in str(exc):
                raise auftraege.Abgebrochen from exc
            raise


def _zeile(r: ei.DryRunRowResult) -> dict[str, Any]:
    return {"zeile": r.excel_row, "status": STATUS.get(r.status, r.status), "vertragsnummer": r.vertragsnummer,
            "name": r.raw_name, "buchungszeichen": r.buchungszeichen, "bezeichnung": r.bezeichnung,
            "flurstuecke": r.flurstuecke_normiert, "flurstueck_roh": r.flurstueck_raw,
            "flaeche_m2": float(r.total_vertrag_m2), "pachtzins_eur": float(r.total_pachtzins_eur),
            "nutzungsart": r.nutzungsart_code, "hinweise": list(r.messages)}


def _zusammenfassung(s: ei.DryRunSummary) -> dict[str, Any]:
    return {"gruen": len(s.green_rows), "gelb": len(s.yellow_rows), "rot": len(s.red_rows), "zeilen": s.total_rows,
            "flaechen": s.total_importable_flaechen, "pachtzins_eur": float(s.total_importable_pachtzins_eur)}


# --- Aufgaben -----------------------------------------------------------------------------------------------------

def pruefen_beauftragen(db, angaben: dict) -> dict:
    p = _parameter(angaben)
    _datei(db, p["datei_id"])  # gibt es die Datei (noch)?
    return auftraege.anlegen(db, ART_PRUEFEN, p)


@auftraege.aufgabe(ART_PRUEFEN, "Excel-Import: Prüflauf", "importieren", direkt=False)
def pruefen(db, parameter: dict, fortschritt) -> dict[str, Any]:
    s = _pruefen(db, parameter, fortschritt)
    fortschritt(1, 1, "fertig")
    return {"zaehler": _zusammenfassung(s), "zeilen": [_zeile(r) for r in s.rows]}


def import_beauftragen(db, pruef_auftrag_id: int, modus: str, paechter_praefix: str, ort: str) -> dict:
    if modus not in ("ergaenzen", "ersetzen"):
        raise schreiben.Unzulaessig("Bitte „ergänzen“ oder „ersetzen“ wählen.")
    if modus == "ersetzen":
        if not hat_recht(db.benutzer.rollen, "bestand_verwalten"):
            raise HTTPException(403, "Den Bestand ersetzen darf nur die Mandantenadministration.")
        if not (db.grund or "").strip():
            from .paechter import BegruendungFehlt
            raise BegruendungFehlt("Für das Ersetzen des ganzen Bestands ist eine Begründung vorgeschrieben.")
        sicherung._ablage_pruefen(db)  # vorher wird gesichert – das geht nur bei Ablage in der Datenbank
    a = auftraege.lesen(db, pruef_auftrag_id, db.benutzer.kennung)
    if not a or a["art"] != ART_PRUEFEN or a["status"] != "fertig":
        raise schreiben.Unzulaessig("Bitte zuerst den Prüflauf abschließen.")
    if not str(paechter_praefix or "").strip():
        raise schreiben.Unzulaessig("Bitte ein Präfix für neue Pächternummern angeben.")
    name, _ = _datei(db, a["parameter"]["datei_id"])
    parameter = {**a["parameter"], "pruef_auftrag_id": a["id"], "paechter_praefix": paechter_praefix.strip(),
                 "ort": (ort or "").strip(), "grund": db.grund or f"Excel-Import „{name}“"}
    return auftraege.anlegen(db, ART_ERSETZEN if modus == "ersetzen" else ART_ERGAENZEN, parameter)


def _importieren(db, parameter: dict, fortschritt, ersetzen: bool) -> dict[str, Any]:
    erg: dict[str, Any] = {"modus": "ersetzen" if ersetzen else "ergaenzen"}
    if ersetzen:  # vorher den Bestand sichern (wie beim Einspielen einer Sicherung)
        sicherung._ablage_pruefen(db)
        if fortschritt(0, 3, "Bisheriger Bestand wird gesichert …") is False:
            raise auftraege.Abgebrochen
        name = sicherung._dateiname("vor_Excel-Import")
        with tempfile.TemporaryDirectory(prefix="pacht-vorher-") as ordner:
            pfad = Path(ordner) / name
            sicherung._sichern_nach(db, pfad)
            erg["vorher"] = {"datei_id": sicherung._ablegen(db, pfad, name), "dateiname": name}
    s = _pruefen(db, parameter, lambda i, n, t: fortschritt(i, max(n, 1) * 2, t))
    try:
        erg["zaehler"] = ei.PachtExcelImporter(db).execute_import(
            s, replace_existing=ersetzen, partei_praefix=parameter["paechter_praefix"], ort=parameter.get("ort") or None,
            fortschritt=lambda i, n, t: fortschritt(n + i, max(n, 1) * 2, t))
    except RuntimeError as exc:
        if "abgebrochen" in str(exc):
            raise auftraege.Abgebrochen from exc
        raise
    _vorgaben_merken(db, parameter)
    erg["pruefung"] = _zusammenfassung(s)
    erg["nacharbeit"] = [_zeile(r) for r in s.rows if r.status != "GREEN"]
    with db.get_cursor() as cur:
        cur.execute("SELECT count(*) AS n FROM pacht.fn_vorgang_pruefen();")
        erg["pruefkette_befunde"] = cur.fetchone()["n"]
        cur.execute("DELETE FROM pacht_job.datei WHERE id = %s;", (parameter["datei_id"],))
    fortschritt(1, 1, "fertig")
    return erg


@auftraege.aufgabe(ART_ERGAENZEN, "Excel-Import: Bestand ergänzen", "importieren", direkt=False)
def ergaenzen(db, parameter: dict, fortschritt) -> dict[str, Any]:
    return _importieren(db, parameter, fortschritt, ersetzen=False)


@auftraege.aufgabe(ART_ERSETZEN, "Excel-Import: Bestand ersetzen", "bestand_verwalten", direkt=False)
def ersetzen(db, parameter: dict, fortschritt) -> dict[str, Any]:
    return _importieren(db, parameter, fortschritt, ersetzen=True)


# --- Nacharbeitsliste ---------------------------------------------------------------------------------------------

def nacharbeit_csv(db, auftrag_id: int) -> tuple[bytes, str]:
    """Gelbe und rote Zeilen eines Prüflaufs bzw. Imports als CSV (Semikolon, UTF-8 mit BOM – öffnet in Excel)."""
    a = auftraege.lesen(db, auftrag_id, db.benutzer.kennung)
    if not a or a["art"] not in (ART_PRUEFEN, ART_ERGAENZEN, ART_ERSETZEN) or a["status"] != "fertig":
        raise HTTPException(404, "Kein abgeschlossener Prüflauf bzw. Import.")
    erg = a["ergebnis"] or {}
    zeilen = erg.get("nacharbeit") if "nacharbeit" in erg else [z for z in erg.get("zeilen", []) if z["status"] != "gruen"]
    puffer = io.StringIO()
    w = csv_sicher.writer(puffer, delimiter=";")
    w.writerow(["Zeile", "Ampel", "Vertragsnummer", "Name", "Buchungszeichen", "Flurstück (Liste)",
                "Flurstücke (ALKIS)", "Fläche m²", "Pachtzins €", "Nacharbeit"])
    for z in zeilen:
        w.writerow([z["zeile"], z["status"], "-" if z["status"] == "rot" else z["vertragsnummer"], z["name"],
                    z["buchungszeichen"], z["flurstueck_roh"], ", ".join(z["flurstuecke"]),
                    f"{z['flaeche_m2']:.2f}".replace(".", ","), f"{z['pachtzins_eur']:.2f}".replace(".", ","),
                    " | ".join(z["hinweise"])])
    return ("﻿" + puffer.getvalue()).encode("utf-8"), f"Nacharbeitsliste_Excel-Import_{a['id']}.csv"
