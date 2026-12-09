"""
Serien-Lagepläne (Phase 3.10, #342): die Lagepläne vieler Verträge als Hintergrundaufgabe „serien_lageplaene“.

- **Auswahl** wie bei der Kartenkopie (`kartenkopie.bedingungen`): Verträge mit aktiven Pachtflächen in einer Ansicht,
  optional im Kartenausschnitt, bestimmte Verträge oder die gefilterte Vertragsliste; höchstens MAX_VERTRAEGE.
- **Ergebnis** als ZIP (ein PDF je Vertrag, in der Zwischenablage pacht_job.datei, nach 7 Tagen weg) und/oder am
  jeweiligen Vertrag abgelegt (ersetzt den vorhandenen Lageplan wie im Plugin; dafür zusätzlich das Recht
  „bearbeiten“). Jedes Blatt wird nur einmal gezeichnet.
- **Fortschritt und Abbrechen** wie bei den anderen Hintergrundaufgaben; abgebrochen wird nichts abgelegt (eine
  Transaktion). Verträge, für die kein Lageplan entsteht (z. B. ohne Pachtflächen oder nach einem technischen Fehler
  beim Zeichnen oder Ablegen), stehen mit Grund im Ergebnis und halten die übrigen nicht auf: Jeder Vertrag läuft in
  einem eigenen Sicherungspunkt, ein Fehler nimmt nur seine Änderungen zurück. Nur Abbrechen, Zeitlimit und eine
  verlorene Datenbankverbindung beenden den ganzen Auftrag.
- **Prüflauf** (`pruefen`): derselbe Lauf ohne Kartenebenen, ohne ZIP und ohne Ablage – jeder Vertrag wird geplant,
  gezeichnet und als PDF gesetzt, dann verworfen. Das Ergebnis nennt die Verträge, die gelingen würden
  (`vertraege_ok`), und die übrigen mit Grund; aus `vertraege_ok` stellt die Oberfläche den eigentlichen Lauf zusammen.
  Ob die Ablage am Vertrag gelänge, prüft er nicht (sie schreibt bei Ablage im Dateisystem Dateien).
"""
from __future__ import annotations

import io
import logging
import os
import zipfile
from datetime import date
from typing import Any

import psycopg2
from fastapi import HTTPException

from pachtkern.dokumente import safe_filename

from . import auftraege, kartendienste, schreiben, zwischenablage
from . import kartenkopie as kkd
from . import lageplan as lp
from .rechte import hat_recht

ART = "serien_lageplaene"
MAX_VERTRAEGE = 500

log = logging.getLogger("pachtserver.serien_lageplaene")


def _anfrage(parameter: dict) -> kkd.Anfrage:
    return kkd.Anfrage.aus({k: parameter.get(k) for k in ("ansicht", "bbox", "vertraege", "liste")})


def vertraege(db, parameter: dict) -> dict[str, Any]:
    """Die Verträge der Auswahl (Nummern, sortiert) und eine Beschreibung."""
    a = _anfrage(parameter)
    _, pacht, text = kkd.bedingungen(db, a)
    with db.get_cursor() as cur:
        cur.execute(f"""SELECT v.vertragsnummer FROM pacht.vertrag v
                        WHERE v.id IN (SELECT vertrag_id FROM pacht.pacht_flaeche WHERE {pacht})
                        ORDER BY v.vertragsnummer;""")
        nummern = list(dict.fromkeys(r["vertragsnummer"] for r in cur.fetchall()))
    ohne = sorted(set(a.vertraege or []) - set(nummern)) if a.vertraege is not None and a.liste is None else []
    return {"vertraege": nummern, "anzahl": len(nummern), "beschreibung": text, "ohne_pachtflaechen": ohne,
            "max": MAX_VERTRAEGE}


def pruefen(db, parameter: dict) -> dict[str, Any]:
    """Vorab für die Oberfläche: wie viele Verträge, und ob das geht."""
    v = vertraege(db, parameter)
    if v["anzahl"] > MAX_VERTRAEGE:
        raise schreiben.Unzulaessig(f"Die Auswahl umfasst {v['anzahl']} Verträge – höchstens {MAX_VERTRAEGE} gehen in "
                                    "einem Durchgang. Bitte enger auswählen.")
    return {**v, "vertraege": v["vertraege"][:50]}


def starten(db, parameter: dict) -> dict:
    """Parameter prüfen und den Auftrag anlegen (Rechte prüft der Worker noch einmal)."""
    p = {k: parameter.get(k) for k in ("ansicht", "bbox", "vertraege", "liste", "ersteller_id")}
    p["ebenen"] = bool(parameter.get("ebenen", True))
    p["zip"] = bool(parameter.get("zip", True))
    p["ablegen"] = bool(parameter.get("ablegen", False))
    p["pruefen"] = bool(parameter.get("pruefen", False))
    if p["pruefen"]:  # Prüflauf: nichts ablegen, kein ZIP, ohne Kartenebenen
        p.update(zip=False, ablegen=False, ebenen=False)
    elif not (p["zip"] or p["ablegen"]):
        raise schreiben.Unzulaessig("Bitte wählen, ob die Lagepläne als ZIP kommen und/oder am Vertrag abgelegt werden.")
    if p["ablegen"] and not hat_recht(db.benutzer.rollen, "bearbeiten"):
        raise schreiben.Unzulaessig("Am Vertrag ablegen darf nur, wer Verträge bearbeiten darf.")
    if not pruefen(db, p)["anzahl"]:
        raise schreiben.Unzulaessig("Die Auswahl enthält keine Verträge mit aktiven Pachtflächen.")
    if p["ersteller_id"]:
        lp.ersteller_text(db, int(p["ersteller_id"]))  # unbekannte Ersteller gleich melden
    return auftraege.anlegen(db, ART, p)


@auftraege.aufgabe(ART, "Serien-Lagepläne", "drucken", direkt=False)
def ausfuehren(db, parameter: dict, fortschritt: auftraege.Fortschritt) -> dict:
    if parameter.get("ablegen") and not hat_recht(db.benutzer.rollen, "bearbeiten"):
        raise PermissionError("Am Vertrag ablegen darf nur, wer Verträge bearbeiten darf.")
    pruefen = bool(parameter.get("pruefen"))
    if pruefen:
        parameter = {**parameter, "zip": False, "ablegen": False, "ebenen": False}
    auswahl = vertraege(db, parameter)
    nummern = auswahl["vertraege"]
    if len(nummern) > MAX_VERTRAEGE:
        raise ValueError(f"Die Auswahl umfasst {len(nummern)} Verträge – höchstens {MAX_VERTRAEGE}.")
    dienste = kartendienste.dienste(getattr(db, "mandant_einstellungen", None), db)
    ersteller = lp.ersteller_text(db, int(parameter["ersteller_id"]) if parameter.get("ersteller_id") else None)
    zuordnung = os.environ.get("PACHT_ABLAGE_ZUORDNUNG", "")
    puffer = io.BytesIO()
    erstellt, blaetter, fehler, hinweise = [], 0, [], []
    with zipfile.ZipFile(puffer, "w", zipfile.ZIP_DEFLATED) as z:
        for i, nr in enumerate(nummern):
            if fortschritt(i, len(nummern), f"{'Prüfe' if pruefen else 'Lageplan'} {i + 1} von {len(nummern)}: {nr}") is False:
                raise auftraege.Abgebrochen
            try:
                with db.get_cursor():  # Sicherungspunkt je Vertrag: ein Fehler nimmt nur diesen Vertrag zurück
                    plan = lp.plane(db, nr, dienste=dienste, mit_ebenen=bool(parameter.get("ebenen", True)))
                    svgs = [lp.blatt_svg(db, plan, b, ersteller) for b in range(1, len(plan.blaetter) + 1)]
                    pdf = lp.pdf(svgs) if parameter.get("zip", True) or pruefen else None
                    if parameter.get("ablegen"):
                        lp.ablegen(db, nr, int(parameter["ersteller_id"]) if parameter.get("ersteller_id") else None,
                                   zuordnung, plan=plan, svgs=svgs)
            except (ValueError, HTTPException) as exc:  # z. B. keine aktiven Pachtflächen (mehr)
                fehler.append({"vertrag": nr, "text": str(getattr(exc, "detail", None) or exc)})
                continue
            except (auftraege.Abgebrochen, psycopg2.OperationalError, MemoryError):
                raise  # Abbrechen, Zeitlimit (statement_timeout), Verbindung weg: der ganze Auftrag endet
            except Exception as exc:  # noqa: BLE001 – technischer Fehler bei einem Vertrag hält die übrigen nicht auf
                # Protokoll ohne Meldungstext und Vertragsnummer (#40); die Meldung steht im Ergebnis des Auftrags
                log.warning("Serien-Lageplan: technischer Fehler bei einem Vertrag", exc_info=exc,
                            extra={"art": ART, "auftrag": getattr(db, "auftrag_id", None),
                                   "fehler": type(exc).__name__})
                text = str(exc).strip().splitlines()[0] if str(exc).strip() else type(exc).__name__
                fehler.append({"vertrag": nr, "text": f"Technischer Fehler: {text}"})
                continue
            if pdf is not None and not pruefen:
                z.writestr(f"Lageplan_{safe_filename(nr)}.pdf", pdf)
            erstellt.append(nr)
            blaetter += len(svgs)
            hinweise += [h for h in plan.hinweise if h not in hinweise]
        fortschritt(len(nummern), len(nummern), "ZIP wird gespeichert …" if parameter.get("zip", True) else "fertig")
    ergebnis = {"anzahl": len(nummern), "erstellt": len(erstellt), "blaetter": blaetter, "fehler": fehler,
                "pruefung": pruefen, "vertraege_ok": erstellt,
                "hinweise": hinweise[:20], "beschreibung": auswahl["beschreibung"],
                "abgelegt": bool(parameter.get("ablegen")) and bool(erstellt)}
    if parameter.get("zip", True) and erstellt:
        name = f"Lageplaene_{date.today():%Y-%m-%d}.zip"
        daten = puffer.getvalue()
        ergebnis.update(datei_id=zwischenablage.ablegen(db, name, daten, db.benutzer.kennung), dateiname=name,
                        groesse=len(daten))
    fortschritt(len(nummern), len(nummern), "fertig")
    return ergebnis


def zip_datei(db, auftrag_id: int) -> tuple[bytes, str]:
    """Das ZIP eines eigenen, fertigen Auftrags (solange es in der Zwischenablage liegt)."""
    a = auftraege.lesen(db, auftrag_id, db.benutzer.kennung)
    if not a or a["art"] != ART:
        raise HTTPException(404, "Diesen Auftrag gibt es nicht.")
    datei_id = (a.get("ergebnis") or {}).get("datei_id")
    if a["status"] != "fertig" or not datei_id:
        raise HTTPException(404, "Zu diesem Auftrag gibt es kein ZIP.")
    r = zwischenablage.lesen(db, datei_id, db.benutzer.kennung)
    if not r:
        raise HTTPException(410, "Das ZIP ist nicht mehr vorhanden (es wird nach 7 Tagen gelöscht). Bitte neu erzeugen.")
    return r["inhalt"], r["dateiname"]
