"""
ALKIS-Import aus einer NAS-Datei (Phase 4.3, #369) – über den Fachdienst des Plugins (`core/nas_importer.py`; die
GML-Flächen wandelt `core/gml_geometrie.py` ohne GDAL um, Ergebnis wie GDAL).

- **Hochladen** (Recht `bestand_verwalten`, nur Mandantenadministration): NAS-Datei in die Zwischenablage.
- **Prüflauf** (Hintergrundaufgabe): Datei lesen und mit dem aktuellen Bestand vergleichen – Objekte je Art, neue,
  entfallene und fortgeführte Flurstücke, betroffene Pachtlose (werden zu offenen Fortführungen).
- **Import** desselben Prüflaufs (Hintergrundaufgabe, Rolle pacht_bestand): **nur ALKIS aktualisieren** – Flurstücke,
  Buchungen, Eigentümer, Nutzung, Gemarkungen; Eigentümer und Nutzungsarten neu berechnet. Fachdaten bleiben
  unverändert; „Fachdaten löschen“ (Neuaufbau) gibt es im Web nicht (Entscheidung 28.11.2026), nur auf der
  Kommandozeile. Danach: Zahl der offenen Fortführungen (Arbeitsliste #370).

Keine automatische GeoPackage-Sicherung vorher: Sie enthält den ALKIS-Bestand nicht, und die Fachdaten ändert der
Import nicht. Den vorigen ALKIS-Stand stellt das erneute Einspielen der früheren NAS-Datei her.
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from pachtkern import nas_importer as ni

from . import auftraege, schreiben, zwischenablage

ART_PRUEFEN = "alkis_pruefen"
ART_IMPORT = "alkis_import"
MAX_MB = int(os.environ.get("PACHT_NAS_MAX_MB", "500"))
#: so viele Einträge je Liste im Ergebnis (der Rest nur gezählt)
LISTE = 200


def hochladen(db, daten: bytes, dateiname: str) -> dict[str, Any]:
    name = Path(dateiname or "alkis.xml").name[:200]
    if Path(name).suffix.lower() not in (".xml", ".nas"):
        raise schreiben.Unzulaessig("Bitte eine NAS-Datei (.xml oder .nas) hochladen.")
    if not daten:
        raise schreiben.Unzulaessig("Die Datei ist leer.")
    if len(daten) > MAX_MB * 1024 * 1024:
        raise schreiben.Unzulaessig(f"Die Datei ist größer als {MAX_MB} MB.")
    if b"adv-online.de/namespaces/adv/gid" not in daten[:20000]:
        raise schreiben.Unzulaessig("Das ist keine ALKIS-NAS-Datei (Namensraum der AdV fehlt).")
    datei_id = zwischenablage.ablegen(db, name, daten, db.benutzer.kennung)
    return {"datei_id": datei_id, "dateiname": name, "groesse": len(daten)}


def _lesen(db, datei_id: int, fortschritt) -> tuple[str, dict]:
    r = zwischenablage.lesen(db, int(datei_id or 0), db.benutzer.kennung)
    if not r:
        raise ValueError("Die hochgeladene NAS-Datei gibt es nicht mehr – bitte erneut hochladen.")
    name = r["dateiname"]
    with tempfile.TemporaryDirectory(prefix="pacht-nas-") as ordner:
        pfad = Path(ordner) / "alkis.xml"
        pfad.write_bytes(r["inhalt"])
        del r  # Inhalt (bis einige hundert MB) nicht länger als nötig im Speicher halten
        try:
            return name, ni.nas_lesen(pfad, fortschritt)
        except RuntimeError as exc:
            if "abgebrochen" in str(exc):
                raise auftraege.Abgebrochen from exc
            raise


def _vergleich(db, daten: dict) -> dict[str, Any]:
    """Neue, entfallene und fortgeführte Flurstücke; betroffene Pachtlose (künftige Fortführungen)."""
    # Zeilen aus nas_lesen: (gml_id, beginnt, endet, land, gemarkungsnummer, flur, zähler, nenner, kennzeichen, …)
    neu = {f[0].strip(): (f[1], f[8], f[6], f[7]) for f in daten["flurstuecke"] if not f[2]}
    with db.get_cursor() as cur:
        cur.execute("""SELECT trim(gml_id) AS gml_id, beginnt::text AS beginnt, flurstueckskennzeichen, zaehler, nenner
                       FROM public.ax_flurstueck WHERE endet IS NULL;""")
        alt = {r["gml_id"]: r for r in cur.fetchall()}
        cur.execute("""SELECT DISTINCT v.vertragsnummer, pf.los_bezeichnung, trim(r.alkis_gml_id) AS gml_id,
                              r.zaehler, r.nenner, r.alkis_beginnt::text AS beginnt
                       FROM pacht.pacht_flurstueck_ref r
                       JOIN pacht.pacht_flaeche pf ON pf.id = r.pacht_flaeche_id AND pf.aktiv
                       JOIN pacht.vertrag v ON v.id = pf.vertrag_id
                       WHERE r.status_zuordnung = 'AKTIV' AND v.status IN ('AKTIV', 'ENTWURF')
                       ORDER BY 1, 2;""")
        bezuege = cur.fetchall()

    def nummer(z, n):
        return f"{z}/{n}" if n else str(z)

    def gleich_beginnt(a: str | None, b: str | None) -> bool:
        return (a or "")[:19].replace("T", " ").rstrip("Z") == (b or "")[:19].replace("T", " ").rstrip("Z")

    entfallen = sorted(set(alt) - set(neu))
    hinzu = sorted(set(neu) - set(alt))
    fortgefuehrt = sorted(g for g in set(alt) & set(neu) if not gleich_beginnt(alt[g]["beginnt"], neu[g][0]))
    # neu betroffen: Lose auf heute aktuellen Flurstücken, die entfallen bzw. fortgeführt werden (bereits offene
    # Fortführungen zählen extra)
    betroffen = [{"vertragsnummer": b["vertragsnummer"], "los": b["los_bezeichnung"], "flurstueck": nummer(b["zaehler"], b["nenner"])}
                 for b in bezuege if b["gml_id"] in alt and gleich_beginnt(b["beginnt"], alt[b["gml_id"]]["beginnt"])
                 and (b["gml_id"] not in neu or not gleich_beginnt(b["beginnt"], neu[b["gml_id"]][0]))]
    with db.get_cursor() as cur:
        cur.execute("SELECT count(*) AS n FROM pacht.v_alkis_fortfuehrung_konflikte;")
        bereits_offen = cur.fetchone()["n"]
    return {
        "flurstuecke_bisher": len(alt), "flurstuecke_neu": len(neu),
        "hinzu": len(hinzu), "entfallen": len(entfallen), "fortgefuehrt": len(fortgefuehrt),
        "hinzu_liste": [nummer(neu[g][2], neu[g][3]) for g in hinzu[:LISTE]],
        "entfallen_liste": [nummer(alt[g]["zaehler"], alt[g]["nenner"]) for g in entfallen[:LISTE]],
        "fortgefuehrt_liste": [nummer(alt[g]["zaehler"], alt[g]["nenner"]) for g in fortgefuehrt[:LISTE]],
        "betroffen": betroffen[:LISTE], "betroffen_anzahl": len(betroffen),
        "vertraege_betroffen": len({b["vertragsnummer"] for b in betroffen}),
        "fortfuehrungen_bereits_offen": bereits_offen,
    }


def _zaehler(daten: dict) -> dict[str, int]:
    return {"gemarkungen": len(daten["gemarkungen"]), "flurstuecke": len(daten["flurstuecke"]),
            "buchungsblaetter": len(daten["buchungsblaetter"]), "buchungsstellen": len(daten["buchungsstellen"]),
            "personen": len(daten["personen"]), "namensnummern": len(daten["namensnummern"]),
            "landwirtschaft": len(daten["landwirtschaft"])}


@auftraege.aufgabe(ART_PRUEFEN, "ALKIS-Import: Prüflauf", "bestand_verwalten", direkt=False)
def pruefen(db, parameter: dict, fortschritt) -> dict[str, Any]:
    name, daten = _lesen(db, parameter.get("datei_id"), lambda i, n, t: fortschritt(i, n * 2, t))
    if not daten["flurstuecke"]:
        raise ValueError("Die Datei enthält keine Flurstücke (AX_Flurstueck) – ist es ein Bestandsdatenauszug?")
    fortschritt(1, 2, "Vergleich mit dem Bestand …")
    erg = {"dateiname": name, "zaehler": _zaehler(daten), **_vergleich(db, daten)}
    fortschritt(2, 2, "fertig")
    return erg


def import_beauftragen(db, pruef_auftrag_id: int) -> dict:
    a = auftraege.lesen(db, pruef_auftrag_id, db.benutzer.kennung)
    if not a or a["art"] != ART_PRUEFEN or a["status"] != "fertig":
        raise schreiben.Unzulaessig("Bitte zuerst den Prüflauf abschließen.")
    with db.get_cursor() as cur:
        cur.execute("SELECT 1 FROM pacht_job.datei WHERE id = %s AND angelegt_kennung = %s;",
                    (a["parameter"]["datei_id"], db.benutzer.kennung))
        if not cur.fetchone():
            raise HTTPException(404, "Die hochgeladene NAS-Datei gibt es nicht mehr – bitte erneut hochladen.")
    return auftraege.anlegen(db, ART_IMPORT, {"datei_id": a["parameter"]["datei_id"], "pruef_auftrag_id": a["id"],
                                             "grund": db.grund or f"ALKIS-Import „{a['ergebnis']['dateiname']}“"})


@auftraege.aufgabe(ART_IMPORT, "ALKIS-Import: Bestand aktualisieren", "bestand_verwalten", direkt=False)
def importieren(db, parameter: dict, fortschritt) -> dict[str, Any]:
    name, daten = _lesen(db, parameter.get("datei_id"), lambda i, n, t: fortschritt(i, n * 2, t))
    vergleich = _vergleich(db, daten)
    if fortschritt(1, 2, "ALKIS-Bestand wird ersetzt …") is False:
        raise auftraege.Abgebrochen
    with db.get_cursor() as cur:
        ni.alkis_schreiben(cur, daten, fachdaten_loeschen=False)
        cur.execute("SELECT count(*) AS n, count(DISTINCT vertrag_id) AS v FROM pacht.v_alkis_fortfuehrung_konflikte;")
        offen = cur.fetchone()
        cur.execute("SELECT count(*) AS n FROM pacht.fn_vorgang_pruefen();")
        befunde = cur.fetchone()["n"]
        cur.execute("DELETE FROM pacht_job.datei WHERE id = %s;", (int(parameter["datei_id"]),))
    fortschritt(2, 2, "fertig")
    return {"dateiname": name, "zaehler": _zaehler(daten), "hinzu": vergleich["hinzu"],
            "entfallen": vergleich["entfallen"], "fortgefuehrt": vergleich["fortgefuehrt"],
            "fortfuehrungen_offen": offen["n"], "fortfuehrungen_vertraege": offen["v"], "pruefkette_befunde": befunde}
