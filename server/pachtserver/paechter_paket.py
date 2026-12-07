"""
Pächter-Paket (Phase 4.5, #371) mit dem Fachdienst des Plugins (core/paechter_paket.py): je Pächter eine
verschlüsselte HTML-Datei, die in jedem Browser läuft – Inhalt wie im Plugin.

- **Erzeugen** als Hintergrundaufgabe (Recht `personendaten_exportieren`): mehrere Pächter, Passwort je Pächter
  zufällig oder ein gemeinsames. Ergebnis in der Zwischenablage (pacht_job.datei, nach 7 Tagen weg; die Passwortliste
  schon nach dem ersten Herunterladen, #89):
  **ZIP der Pakete** und **getrennt** die **Passwortliste** – beide nur für die Person, die den Auftrag erteilt hat.
  Passwörter stehen nie im Ergebnis des Auftrags; ein gemeinsames Passwort entfernt der Worker sofort aus den
  Parametern.
- **E-Mail-Versand** (optional): das Paket als Anhang an die hinterlegte Adresse des Pächters, **ohne Passwort**
  (Hinweis: es kommt auf anderem Weg). SMTP je Kommune in der Steuerdatenbank (`mandant.einstellungen.smtp`:
  host, port, absender, starttls/ssl, benutzer, passwort_variable – das Kennwort nur als Umgebungsvariable).
  Ohne Eintrag gibt es keinen Versand. Versandprotokoll im Ergebnis und im Vorgang des Pächters
  (`PAECHTER_AUSKUNFT`).
- **Freigabe** sonstiger Dokumente für das Paket (`pacht.dokument.fuer_paechter`, Recht `bearbeiten`).
"""
from __future__ import annotations

import io
import json
import os
import smtplib
import ssl
import zipfile
from datetime import datetime
from email.message import EmailMessage
from email.utils import formataddr, make_msgid
from typing import Any

from fastapi import HTTPException

from pachtkern import csv_sicher
from pachtkern import paechter_paket as pp

from . import auftraege, schreiben, zwischenablage
from .config import wert
from .dokumente import _dienst

ART = "paechter_paket"
MAX_PAECHTER = 200
#: größere Pakete werden nicht per E-Mail versendet (Hinweis im Protokoll; Download geht immer)
MAX_ANHANG_MB = int(os.environ.get("PACHT_MAIL_MAX_MB", "20"))


# --- SMTP je Kommune -------------------------------------------------------------------------------------------

def smtp_einstellungen(mandant_einstellungen: dict | None) -> dict | None:
    s = (mandant_einstellungen or {}).get("smtp") or {}
    return s if s.get("host") and s.get("absender") else None


def _senden(s: dict, nachricht: EmailMessage) -> None:
    host, port = s["host"], int(s.get("port") or (465 if s.get("ssl") else 587 if s.get("starttls") else 25))
    kontext = ssl.create_default_context()
    if s.get("ssl"):
        verbindung = smtplib.SMTP_SSL(host, port, timeout=30, context=kontext)
    else:
        verbindung = smtplib.SMTP(host, port, timeout=30)
    with verbindung as v:
        if s.get("starttls") and not s.get("ssl"):
            v.starttls(context=kontext)
        if s.get("benutzer"):
            v.login(s["benutzer"], wert(s["passwort_variable"]) if s.get("passwort_variable") else "")
        v.send_message(nachricht)


def _nachricht(s: dict, gemeinde: str, kopf: dict, adresse: str, dateiname: str, html: str) -> EmailMessage:
    m = EmailMessage()
    m["From"] = formataddr((s.get("absender_name") or gemeinde or "Pachtverwaltung", s["absender"]))
    m["To"] = adresse
    m["Subject"] = f"Ihre Pachtdaten – Stand {kopf['stand'][:10]}"
    m["Message-ID"] = make_msgid(domain=s["absender"].split("@")[-1])
    anrede = kopf["paechter"].get("anrede") or ""
    m.set_content(
        f"Guten Tag{(' ' + anrede) if anrede else ''} {kopf['paechter']['name']},\n\n"
        f"anbei erhalten Sie Ihre Pachtdaten{(' der ' + gemeinde) if gemeinde else ''} (Verträge, Flächen, Karte und "
        "Dokumente) als Datei. Öffnen Sie die Datei in einem Browser – es ist nichts zu installieren.\n\n"
        "Die Datei ist verschlüsselt. Das Passwort erhalten Sie aus Sicherheitsgründen auf einem anderen Weg, "
        "nicht mit dieser E-Mail.\n\n"
        "Mit freundlichen Grüßen\n"
        f"{gemeinde or 'Ihre Gemeinde'}\n")
    m.add_attachment(html.encode("utf-8"), maintype="text", subtype="html", filename=dateiname)
    return m


def _maskiert(adresse: str) -> str:
    name, _, domain = adresse.partition("@")
    return f"{name[:1]}…@{domain}" if domain else "…"


# --- Vorgaben, Auftrag ----------------------------------------------------------------------------------------

def vorgaben(db, mandant_einstellungen: dict | None) -> dict[str, Any]:
    liste = pp.PaechterPaketService(db).paechter_liste()
    with db.get_cursor() as cur:
        cur.execute("SELECT id FROM pacht.partei WHERE nullif(trim(email), '') IS NOT NULL;")
        mit_mail = {r["id"] for r in cur.fetchall()}
    return {"paechter": [dict(p, email=p["id"] in mit_mail) for p in liste],
            "versand_moeglich": smtp_einstellungen(mandant_einstellungen) is not None,
            "max_paechter": MAX_PAECHTER, "max_anhang_mb": MAX_ANHANG_MB}


def beauftragen(db, ids, gemeinsam: bool, passwort: str | None, versand: bool,
                mandant_einstellungen: dict | None) -> dict[str, Any]:
    try:
        werte = sorted({int(i) for i in ids or []})
    except (TypeError, ValueError) as exc:
        raise schreiben.Unzulaessig("Ungültige Auswahl.") from exc
    if not werte:
        raise schreiben.Unzulaessig("Bitte mindestens einen Pächter wählen.")
    if len(werte) > MAX_PAECHTER:
        raise schreiben.Unzulaessig(f"Höchstens {MAX_PAECHTER} Pächter auf einmal.")
    parameter: dict[str, Any] = {"ids": werte, "versand": bool(versand)}
    if gemeinsam:
        fehler = pp.passwort_pruefen(passwort or "")
        if fehler:
            raise schreiben.Unzulaessig(fehler)
        parameter["passwort"] = passwort
    if versand and smtp_einstellungen(mandant_einstellungen) is None:
        raise schreiben.Unzulaessig("Für diese Kommune ist kein E-Mail-Versand eingerichtet.")
    return auftraege.oeffentlich(auftraege.anlegen(db, ART, parameter))


def _ablegen(db, name: str, daten: bytes) -> int:
    return zwischenablage.ablegen(db, name, daten, db.benutzer.kennung)


def _vorgang(db, partei_id: int, kopf: dict, datei: str, groesse: int, versand: str | None) -> None:
    dokumente = sum(1 for d in kopf["dokumente"] if "index" in d)
    text = (f"Pächter-Paket erstellt: {len(kopf['vertraege'])} Vertrag/Verträge, {len(kopf['lose'])} Pachtfläche(n), "
            f"{dokumente} Dokument(e) – Stand {kopf['stand'].replace('T', ' ')}")
    if versand:
        text += f"; {versand}"
    with db.get_cursor() as cur:
        cur.execute(
            "SELECT pacht.fn_vorgang_aktion('PAECHTER', %s, %s, 'PAECHTER_AUSKUNFT', 'FACHLICH', %s, %s, "
            "NULL, NULL, %s, 'Web – Pächter-Paket');",
            (str(partei_id), kopf["paechter"]["name"], text,
             json.dumps({"datei": datei, "bytes": groesse, "vertraege": [v["nr"] for v in kopf["vertraege"]],
                         "versand": versand}, ensure_ascii=False), db.benutzer.akteur))


@auftraege.aufgabe(ART, "Pächter-Pakete erzeugen", "personendaten_exportieren", direkt=False)
def erzeugen(db, parameter: dict, fortschritt) -> dict[str, Any]:
    # ein gemeinsames Passwort: der Worker entfernt es nach dem Lauf aus den Parametern, die API gibt es nie aus
    gemeinsam = parameter.get("passwort")
    ids, versand = [int(i) for i in parameter["ids"]], bool(parameter.get("versand"))
    smtp = smtp_einstellungen(getattr(db, "mandant_einstellungen", None)) if versand else None
    if versand and smtp is None:
        raise ValueError("Für diese Kommune ist kein E-Mail-Versand eingerichtet.")
    dienst = pp.PaechterPaketService(db, _dienst(db, os.environ.get("PACHT_ABLAGE_ZUORDNUNG", ""))[0])
    stand = datetime.now()
    with db.get_cursor() as cur:
        cur.execute("SELECT id, nullif(trim(email), '') AS email FROM pacht.partei WHERE id = ANY(%s);", (ids,))
        adressen = {r["id"]: r["email"] for r in cur.fetchall()}

    eintraege, passwoerter = [], []
    puffer = io.BytesIO()
    with zipfile.ZipFile(puffer, "w", zipfile.ZIP_DEFLATED) as zipf:
        for i, pid in enumerate(ids):
            if fortschritt(i, len(ids), f"Paket {i + 1} von {len(ids)} …") is False:
                raise auftraege.Abgebrochen
            try:
                kopf, inhalte = dienst.daten(pid, stand)
            except ValueError as exc:
                eintraege.append({"id": pid, "ok": False, "text": str(exc)})
                continue
            passwort = gemeinsam or pp.passwort_erzeugen()
            html = dienst.html(kopf, inhalte, passwort)
            name = pp.dateiname(kopf["paechter"], stand.date(), pid)
            if name in zipf.namelist():  # doppelte Pächter-Nr.
                name = name.replace(".html", f"_P{pid}.html")
            zipf.writestr(name, html)
            groesse = len(html.encode("utf-8"))
            e = {"id": pid, "ok": True, "paechter": kopf["paechter"]["name"], "nr": kopf["paechter"]["nr"],
                 "datei": name, "bytes": groesse, "vertraege": len(kopf["vertraege"]), "lose": len(kopf["lose"]),
                 "dokumente": sum(1 for d in kopf["dokumente"] if "index" in d), "versand": None}
            protokoll = None
            if versand:
                adresse = adressen.get(pid)
                if not adresse:
                    e["versand"] = "keine E-Mail-Adresse hinterlegt"
                elif groesse > MAX_ANHANG_MB * 1024 * 1024:
                    e["versand"] = f"nicht versendet: größer als {MAX_ANHANG_MB} MB – bitte als Download übergeben"
                else:
                    try:
                        _senden(smtp, _nachricht(smtp, kopf["gemeinde"].get("name") or "", kopf, adresse, name, html))
                        e["versand"] = f"versendet an {_maskiert(adresse)}"
                        protokoll = f"per E-Mail versendet an {adresse} (Passwort auf anderem Weg)"
                    except (OSError, smtplib.SMTPException) as exc:
                        e["versand"] = f"Versand fehlgeschlagen: {exc}"
            _vorgang(db, pid, kopf, name, groesse, protokoll)
            eintraege.append(e)
            passwoerter.append((kopf["paechter"]["name"], kopf["paechter"]["nr"], name, passwort,
                                e["versand"] or ""))
    erstellt = [e for e in eintraege if e["ok"]]
    ergebnis: dict[str, Any] = {"eintraege": eintraege, "erstellt": len(erstellt),
                                "versendet": sum(1 for e in erstellt if (e["versand"] or "").startswith("versendet")),
                                "gemeinsames_passwort": gemeinsam is not None}
    if erstellt:
        fortschritt(len(ids), len(ids), "Dateien werden bereitgestellt …")
        zeit = f"{stand:%Y-%m-%d_%H%M}"
        ergebnis["paket_datei_id"] = _ablegen(db, f"Paechter-Pakete_{zeit}.zip", puffer.getvalue())
        liste = io.StringIO()
        w = csv_sicher.writer(liste, delimiter=";")
        w.writerow(["Pächter", "Nummer", "Datei", "Passwort", "E-Mail"])
        w.writerows(passwoerter)
        ergebnis["passwort_datei_id"] = _ablegen(db, f"Paechter-Pakete_{zeit}_Passwoerter.csv",
                                                 ("﻿" + liste.getvalue()).encode("utf-8"))
    fortschritt(len(ids), len(ids), "fertig")
    return ergebnis


def datei(db, auftrag_id: int, teil: str) -> tuple[bytes, str, str]:
    """ZIP der Pakete (teil="pakete") bzw. Passwortliste (teil="passwoerter") eines eigenen Auftrags."""
    a = auftraege.lesen(db, auftrag_id, db.benutzer.kennung)
    if not a or a["art"] != ART:
        raise HTTPException(404, "Auftrag nicht gefunden.")
    schluessel = {"pakete": "paket_datei_id", "passwoerter": "passwort_datei_id"}.get(teil)
    datei_id = (a.get("ergebnis") or {}).get(schluessel or "")
    if a["status"] != "fertig" or not datei_id:
        raise HTTPException(404, "Für diesen Auftrag gibt es keine Datei.")
    r = zwischenablage.lesen(db, datei_id, db.benutzer.kennung)
    if not r and teil == "passwoerter":
        raise HTTPException(404, "Die Passwortliste ist nicht mehr vorhanden: Sie lässt sich nur einmal herunterladen "
                                 "und wird spätestens nach 7 Tagen entfernt. Bei Bedarf die Pakete neu erzeugen.")
    if not r:
        raise HTTPException(404, "Die Datei ist nicht mehr vorhanden (nach 7 Tagen entfernt).")
    if teil == "passwoerter":  # Pakete und Passwörter nicht gemeinsam in Datenbank und Sicherung lassen (#89)
        zwischenablage.loeschen(db, datei_id)
    art = "application/zip" if teil == "pakete" else "text/csv; charset=utf-8"
    return bytes(r["inhalt"]), r["dateiname"], art


# --- Freigabe sonstiger Dokumente ---------------------------------------------------------------------------------

def freigeben(db, dokument_id: int, freigegeben: bool) -> dict[str, Any]:
    with db.get_cursor() as cur:
        cur.execute("SELECT dokument_art_code FROM pacht.dokument WHERE id = %s;", (dokument_id,))
        r = cur.fetchone()
        if not r:
            raise HTTPException(404, "Dokument nicht gefunden.")
        if r["dokument_art_code"] in pp.IMMER:
            raise schreiben.Unzulaessig("Vertragsscan, Lageplan und Vertragstext gehören immer zum Pächter-Paket.")
        cur.execute("UPDATE pacht.dokument SET fuer_paechter = %s WHERE id = %s;", (bool(freigegeben), dokument_id))
    return {"id": dokument_id, "fuer_paechter": bool(freigegeben)}
