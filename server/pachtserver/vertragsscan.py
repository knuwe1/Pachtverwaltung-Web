"""
Vertragsscan im Web (Phase 2.8, #309) über den Fachdienst des Plugins (core/vertragsscan.py, #22):

1. Hochladen: Die PDF-Datei kommt in die Zwischenablage (pacht_job.datei), die Analyse läuft als Hintergrundaufgabe
   „vertragsscan_analysieren“ – Textebene bzw. Texterkennung (Tesseract im Worker), Vertragsdaten und Unterschriften
   erkennen, Flurstücke mit ALKIS abgleichen, Pächter und Verträge vorschlagen.
2. Prüfen in der Oberfläche – nichts wird ungeprüft übernommen.
3. Übernehmen: neuer Vertrag (Status Entwurf, ggf. neuer Pächter, Pachtflächen aus ALKIS, Scan als aktive Version)
   oder neue Version an einem bestehenden Vertrag, auf Wunsch mit einzelnen erkannten Werten. Der erkannte Text
   wandert in die Volltextsuche; die Zwischenablage wird geleert.
"""
from __future__ import annotations

import tempfile
from dataclasses import asdict
from datetime import date
from pathlib import Path
from typing import Any

from psycopg2.extras import Json

from pachtkern import vertragsscan as vs
from pachtkern.dokumente import DokumentService
from pachtkern.pdf_lesen import QUELLE_OCR, ocr_status
from pachtkern.repository import PachtRepository
from pachtkern.vertragsscan_extraktion import felder_als_json

from . import auftraege, listen, schreiben
from .dokumente import WebStammdaten, _arbeitsplatzpfad, _dateiname
from .paechter import BegruendungFehlt

ART = "vertragsscan_analysieren"
ZWECK = "vertragsscan"  # pacht_job.datei.zweck: nur solche Dateien gehören dem Vertragsscan (Web #9)
AUFBEWAHRUNG_TAGE = 7


def ablegen(db, inhalt: bytes, dateiname: str, max_mb: float) -> int:
    dateiname = _dateiname(dateiname)
    if Path(dateiname).suffix.lower() != ".pdf":
        raise schreiben.Unzulaessig("Bitte den Vertragsscan als PDF hochladen.")
    if not inhalt.startswith(b"%PDF"):
        raise schreiben.Unzulaessig("Die Datei ist kein PDF.")
    if len(inhalt) > max_mb * 1024 * 1024:
        raise schreiben.Unzulaessig(f"Die Datei ist größer als {max_mb:g} MB.")
    with db.get_cursor() as cur:
        cur.execute("INSERT INTO pacht_job.datei (dateiname, inhalt, groesse, angelegt_kennung, zweck) "
                    "VALUES (%s, %s, %s, %s, %s) RETURNING id;",
                    (dateiname, inhalt, len(inhalt), db.benutzer.kennung, ZWECK))
        return cur.fetchone()["id"]


def _datei(db, datei_id: int, mit_inhalt: bool = True) -> dict[str, Any]:
    """Nur der eigene Scan (auch im Worker: dort ist `db.benutzer` die Person, die den Auftrag angelegt hat)."""
    with db.get_cursor() as cur:
        cur.execute(f"SELECT id, dateiname, {'inhalt, ' if mit_inhalt else ''}text, ergebnis AS analyse FROM pacht_job.datei "
                    "WHERE id = %s AND angelegt_kennung = %s AND zweck = %s;", (datei_id, db.benutzer.kennung, ZWECK))
        r = cur.fetchone()
    if not r:
        raise listen.HTTPException(404, "Der Scan liegt nicht (mehr) vor – bitte erneut hochladen.")
    return dict(r)


def _dienst(db, zuordnung: str = "") -> vs.VertragsscanService:
    st = WebStammdaten(db, zuordnung)
    return vs.VertragsscanService(db, DokumentService(db, st))


def _wert(v):
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, dict):
        return {k: _wert(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_wert(x) for x in v]
    return v


@auftraege.aufgabe(ART, "Vertragsscan lesen und erkennen", "bearbeiten", direkt=False)
def analysieren(db, parameter: dict, fortschritt: auftraege.Fortschritt) -> dict:
    d = _datei(db, int(parameter["datei_id"]))

    def seite(i: int, n: int, text: str):
        if fortschritt(i, n + 1, text) is False:
            raise auftraege.Abgebrochen

    with tempfile.TemporaryDirectory() as ordner:
        pfad = Path(ordner) / d["dateiname"]
        pfad.write_bytes(bytes(d["inhalt"]))
        a = _dienst(db).analysiere(pfad, ocr=True, fortschritt=seite)
    fortschritt(len(a.seiten), len(a.seiten) + 1, "Abgleich mit dem Bestand …")
    erg = {
        "datei_id": d["id"], "dateiname": d["dateiname"], "seiten": len(a.seiten), "ocr_seiten": a.ocr_seiten,
        "ocr_verfuegbar": a.ocr_verfuegbar, "felder": felder_als_json(a.felder),
        "unterschriften": felder_als_json(a.unterschriften),
        "flurstuecke": [{"angabe": _wert(asdict(t.angabe)), "bezeichnung": t.angabe.bezeichnung, "status": t.status,
                         "gml_id": t.gml_id, "hinweis": t.hinweis,
                         "kandidaten": [{"gml_id": k["gml_id"], "text": k.get("flurstueckskennzeichen") or k["gml_id"],
                                         "gemarkung": k.get("gemarkung_name"), "flur": k.get("flurnummer"),
                                         "nummer": k.get("flurstuecksnummer_kurz"),
                                         "flaeche_m2": k.get("amtlicheflaeche"),
                                         "verpachtet_in": k.get("verpachtet_in")} for k in t.kandidaten]}
                        for t in a.flurstuecke],
        "paechter_vorschlaege": [{"aehnlichkeit": s, "id": p["id"], "partei_nr": p["partei_nr"],
                                  "name": p["nachname_oder_firma"] + (f", {p['vorname']}" if p.get("vorname") else ""),
                                  "ort": p.get("ort")} for s, p in a.paechter_vorschlaege],
        "vertrag_vorschlaege": [{"gruende": g, "vertragsnummer": v["vertragsnummer"], "status": v["status"],
                                 "paechter_name": v["paechter_name"]} for g, v in a.vertrag_vorschlaege],
        "metadaten": a.metadaten(),
    }
    text = "\n".join(s.text for s in a.seiten).strip()
    quelle = "TEXTERKENNUNG" if a.ocr_seiten else "TEXTEBENE"
    with db.get_cursor() as cur:
        cur.execute("UPDATE pacht_job.datei SET text = %s, ergebnis = %s WHERE id = %s;",
                    (text, Json({**erg, "textquelle": quelle}), d["id"]))
    fortschritt(len(a.seiten) + 1, len(a.seiten) + 1, "fertig")
    return erg


def vorgaben(db) -> dict[str, Any]:
    from pachtkern.vertragsarten import VertragsartService

    svc = _dienst(db)
    jahr = date.today().year
    return {"vertragsnummer": svc.naechste_nummer("vertrag", "vertragsnummer", f"PV-{jahr}-"),
            "partei_nr": svc.naechste_nummer("partei", "partei_nr", f"P-{jahr}-"),
            "nutzungsarten": [{"code": n["code"], "titel": n["bezeichnung"]} for n in PachtRepository(db).list_nutzungsarten()],
            "vertragsarten": [{"code": a["code"], "titel": a["bezeichnung"]} for a in VertragsartService(db).liste()
                              if a.get("aktiv", True)],
            "uebernehmbar": [{"feld": k, "titel": t} for k, t in vs.UEBERNEHMBARE_FELDER.items()],
            "ocr": ocr_status()["kann_ocr"]}


def _metadaten(d: dict, bestaetigt: dict) -> dict:
    m = dict((d.get("analyse") or {}).get("metadaten") or {"quelle_datei": d["dateiname"]})
    m["bestaetigt"] = vs._json_werte(bestaetigt)
    return m


def _abschliessen(db, d: dict, dokument_id: int | None, st: WebStammdaten) -> None:
    """Dateiablage: Pfad des Arbeitsplatzes; Volltext aus der Erkennung; Zwischenablage leeren."""
    if dokument_id:
        _arbeitsplatzpfad(db, dokument_id, st)
        if (d.get("text") or "").strip():
            quelle = (d.get("analyse") or {}).get("textquelle") or "TEXTERKENNUNG"
            with db.get_cursor() as cur:
                cur.execute("""INSERT INTO pacht.dokument_text (dokument_id, text, quelle, seiten) VALUES (%s, %s, %s, %s)
                               ON CONFLICT (dokument_id) DO UPDATE SET text = EXCLUDED.text, quelle = EXCLUDED.quelle;""",
                            (dokument_id, d["text"], quelle, (d.get("analyse") or {}).get("seiten")))
    with db.get_cursor() as cur:
        cur.execute("DELETE FROM pacht_job.datei WHERE id = %s;", (d["id"],))


def _neuestes_dokument(db, vertrag_id: int) -> int | None:
    with db.get_cursor() as cur:
        cur.execute("SELECT max(id) AS id FROM pacht.dokument WHERE vertrag_id = %s AND dokument_art_code = %s;",
                    (vertrag_id, vs.DOKUMENT_ART))
        return cur.fetchone()["id"]


def _fehler(exc: Exception):
    text = str(exc)
    if "Begründung" in text or "Grund" in text:
        return BegruendungFehlt(text)
    return schreiben.Unzulaessig(text)


def anlegen(db, datei_id: int, daten: dict, zuordnung: str) -> dict[str, Any]:
    """Neuer Vertrag aus dem Scan. `daten`: Vertragsfelder, `paechter_id` oder `neuer_paechter`, `flurstuecke`
    [{gml_id, los_bezeichnung, nutzungsart_code}], `pachtzins` {betrag, bezug: JAHR|HA|AR|QM}."""
    d = _datei(db, datei_id)
    nummer = str(daten.get("vertragsnummer") or "").strip()
    if not nummer:
        raise schreiben.Unzulaessig("Bitte eine Vertragsnummer angeben.")
    with db.get_cursor() as cur:
        cur.execute("SELECT 1 FROM pacht.vertrag WHERE lower(vertragsnummer) = lower(%s);", (nummer,))
        if cur.fetchone():
            raise schreiben.Unzulaessig(f"Die Vertragsnummer {nummer} ist bereits vergeben.")
    if not daten.get("pachtbeginn"):
        raise schreiben.Unzulaessig("Bitte den Pachtbeginn angeben.")
    if not daten.get("paechter_id"):
        neu = daten.get("neuer_paechter") or {}
        if not str(neu.get("nachname_oder_firma") or "").strip() or not str(neu.get("partei_nr") or "").strip():
            raise schreiben.Unzulaessig("Für den neuen Pächter sind Pächternummer und Name bzw. Firma Pflicht.")
    zins = daten.get("pachtzins") or {}
    betrag, bezug = float(zins.get("betrag") or 0), zins.get("bezug") or "JAHR"
    werte = {**daten, "vertragsnummer": nummer,
             "pachtzins_pauschal_eur": betrag if bezug == "JAHR" and betrag else daten.get("pachtzins_pauschal_eur"),
             "preis_pro_einheit_eur": {"HA": betrag, "AR": betrag * 100, "QM": betrag}.get(bezug, 0),
             "berechnungsmodus": "QM_PREIS" if bezug == "QM" else "HEKTARPREIS"}
    svc = _dienst(db, zuordnung)
    with tempfile.TemporaryDirectory() as ordner:
        pfad = Path(ordner) / d["dateiname"]
        pfad.write_bytes(bytes(d["inhalt"]))
        try:
            vid = svc.lege_vertrag_an(werte, pfad, _metadaten(d, werte), db.benutzer.akteur)
        except (ValueError, KeyError) as exc:
            raise _fehler(exc) from exc
    _abschliessen(db, d, _neuestes_dokument(db, vid), svc.dokumente.stammdaten)
    return {"vertragsnummer": nummer}


def vergleich(db, nummer: str, werte: dict) -> list[dict[str, Any]]:
    from .vertraege import vertrag

    svc = _dienst(db)
    gespeichert = svc.lade_vertrag(vertrag(db, nummer)["id"])
    return [{"feld": f, "titel": t, "gespeichert": _wert(alt), "erkannt": _wert(neu)}
            for f, t, alt, neu in svc.vergleiche(gespeichert, werte)]


def zuordnen(db, datei_id: int, nummer: str, aktiv: bool, uebernehmen: dict, zuordnung: str) -> dict[str, Any]:
    from .vertraege import vertrag

    d = _datei(db, datei_id)
    vid = vertrag(db, nummer)["id"]
    svc = _dienst(db, zuordnung)
    with tempfile.TemporaryDirectory() as ordner:
        pfad = Path(ordner) / d["dateiname"]
        pfad.write_bytes(bytes(d["inhalt"]))
        try:
            neu = svc.ordne_zu(vid, pfad, _metadaten(d, uebernehmen), aktiv=aktiv, ersteller=db.benutzer.akteur)
            unbekannt = sorted(set(uebernehmen) - set(vs.UEBERNEHMBARE_FELDER))
            if unbekannt:
                raise schreiben.Unzulaessig(f"Nicht übernehmbar: {', '.join(unbekannt)}.")
            if uebernehmen:
                svc.uebernehme_werte(vid, uebernehmen)
        except (ValueError, KeyError) as exc:
            raise _fehler(exc) from exc
    _abschliessen(db, d, neu, svc.dokumente.stammdaten)
    return {"vertragsnummer": nummer}


def verwerfen(db, datei_id: int) -> None:
    with db.get_cursor() as cur:
        cur.execute("DELETE FROM pacht_job.datei WHERE id = %s AND angelegt_kennung = %s AND zweck = %s;",
                    (datei_id, db.benutzer.kennung, ZWECK))


def aufraeumen(conn) -> int:
    """Zwischenablage: Dateien älter als 7 Tage löschen (vom Worker aufgerufen)."""
    with conn.cursor() as cur:
        cur.execute("DELETE FROM pacht_job.datei WHERE angelegt_am < now() - make_interval(days => %s);",
                    (AUFBEWAHRUNG_TAGE,))
        return cur.rowcount
