"""
Vorgänge lesen (Phase 1.6, #288): Akte je Vertrag, Pächter oder Flurstück und das Journal über alle Vorgänge
(VorgangService des Plugins). Das Journal und sein CSV-Export brauchen das Recht „vorgaenge_pruefen“, ebenso die
Sichten mit technischen Einträgen (ganze Datenbankzeilen). Ohne Recht „bankverbindung_sehen“ sind IBAN, Kassenzeichen
und SEPA-Mandat in Texten und Details ausgeblendet (Web #8).
"""
from __future__ import annotations

import io
from datetime import date
from typing import Any

from pachtkern import csv_sicher
from pachtkern.vorgang import EBENE_TEXT, OBJEKT_TEXT, SICHTEN, VorgangService

from . import listen
from .bankdaten import aktionen_schwaerzen
from .pdf_satz import css_text, html_zu_pdf

JOURNAL_MAX = 5000
#: Sichten mit technischen Einträgen: nur mit Recht „vorgaenge_pruefen“
SICHTEN_PRUEFUNG = frozenset({"komplett", "technisch"})


def _ebenen(sicht: str) -> tuple[str, ...]:
    if sicht not in SICHTEN:
        raise listen.HTTPException(400, f"Unbekannte Sicht „{sicht}“.")
    return SICHTEN[sicht]


def akte(db, objekt_art: str, schluessel: str, sicht: str = "fachlich", bank: bool = False) -> dict[str, Any]:
    if objekt_art not in OBJEKT_TEXT:
        raise listen.HTTPException(404, "Unbekannte Objektart.")
    svc = VorgangService(db)
    vg = svc.vorgang(objekt_art, schluessel)
    if vg is None:
        return {"vorgang": None, "aktionen": [], "verknuepfte": [], "anzahl": {}}
    return {"vorgang": dict(vg.__dict__, titel=vg.titel),
            "aktionen": aktionen_schwaerzen(svc.aktionen(vg.id, ebenen=_ebenen(sicht)), bank),
            "verknuepfte": svc.verknuepfte(vg), "anzahl": svc.anzahl_je_ebene(vg.id)}


def _datum(text: str | None) -> date | None:
    if not text:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise listen.HTTPException(400, f"Ungültiges Datum „{text}“ (JJJJ-MM-TT).") from exc


def journal_zeilen(db, von: str = "", bis: str = "", objekt_art: str = "", sicht: str = "fachlich", aktion: str = "",
                   akteur: str = "", quelle: str = "", suche: str = "", bank: bool = False) -> list[dict[str, Any]]:
    zeilen = VorgangService(db).journal(von=_datum(von), bis=_datum(bis), objekt_art=objekt_art or None,
                                        ebenen=_ebenen(sicht), aktion=aktion or None, akteur=akteur or None,
                                        quelle=quelle or None, suche=suche, limit=JOURNAL_MAX + 1)
    for z in zeilen:
        z.pop("details", None)
        z.pop("kette", None)
    return aktionen_schwaerzen(zeilen, bank)


def journal(db, seite: int = 1, groesse: int = listen.GROESSE_STANDARD, **filter_) -> dict[str, Any]:
    zeilen = journal_zeilen(db, **filter_)
    begrenzt = len(zeilen) > JOURNAL_MAX
    erg = listen.seite(zeilen[:JOURNAL_MAX], seite, groesse, "-zeitpunkt")
    erg["begrenzt"] = begrenzt
    return erg


def filterwerte(db) -> dict[str, Any]:
    w = VorgangService(db).filterwerte()
    return {"akteure": [{"code": a, "titel": t} for a, t in w["akteure"]], "quellen": w["quellen"],
            "aktionen": [{"code": a, "titel": t} for a, t in w["aktionen"]],
            "objektarten": [{"code": k, "titel": v} for k, v in OBJEKT_TEXT.items()],
            "sichten": list(SICHTEN)}


def journal_csv(db, **filter_) -> str:
    """CSV für Tabellenkalkulation (Semikolon, deutsche Datumsangaben, mit BOM für Excel)."""
    zeilen = journal_zeilen(db, **filter_)[:JOURNAL_MAX]
    puffer = io.StringIO()
    puffer.write("﻿")
    w = csv_sicher.writer(puffer, delimiter=";", lineterminator="\r\n")
    w.writerow(["Zeitpunkt", "Vorgang", "Objekt", "Bezeichnung", "Aktion", "Ebene", "Text", "Begründung",
                "Akteur", "Quelle", "Geschäftsvorfall"])
    for z in zeilen:
        w.writerow([z["zeitpunkt"].strftime("%d.%m.%Y %H:%M:%S") if z.get("zeitpunkt") else "", z["vorgangsnummer"],
                    OBJEKT_TEXT.get(z["objekt_art"], z["objekt_art"]), z.get("bezeichnung") or "",
                    z.get("aktion_text") or z["aktion"], EBENE_TEXT.get(z["ebene"], z["ebene"]), z.get("text") or "",
                    z.get("grund") or "", z.get("akteur_name") or z.get("akteur") or "", z.get("quelle") or "",
                    z.get("geschaeftsvorfall") or ""])
    return puffer.getvalue()


# --- Vorgangsauszug (Phase 2.11, #312) ---------------------------------------------------------------------------
def _auszug_daten(db, objekt_art: str, schluessel: str, sicht: str, von: str, bis: str, bank: bool):
    from pachtkern import vorgang_auszug as va

    if objekt_art not in OBJEKT_TEXT:
        raise listen.HTTPException(404, "Unbekannte Objektart.")
    svc = VorgangService(db)
    v = svc.vorgang(objekt_art, schluessel)
    if v is None:
        raise listen.HTTPException(404, "Zu diesem Objekt gibt es noch keinen Vorgang.")
    d_von, d_bis = _datum(von), _datum(bis)
    if d_von and d_bis and d_von > d_bis:
        raise listen.HTTPException(400, "Der Zeitraum beginnt nach seinem Ende.")
    eintraege = va.im_zeitraum(aktionen_schwaerzen(svc.aktionen(v.id, ebenen=_ebenen(sicht)), bank), d_von, d_bis)
    return svc, v, eintraege, va.zeitraum_text(d_von, d_bis)


def auszug_csv(db, objekt_art: str, schluessel: str, sicht: str = "fachlich", von: str = "", bis: str = "",
               bank: bool = False) -> tuple[str, str]:
    from pachtkern import vorgang_auszug as va

    _svc, v, eintraege, _z = _auszug_daten(db, objekt_art, schluessel, sicht, von, bis, bank)
    return va.auszug_csv(v, eintraege), f"{v.vorgangsnummer}.csv"


_CSS = """
@page { size: A4; margin: 18mm 15mm 18mm 20mm;
  @bottom-center { content: "%s – Seite " counter(page) " von " counter(pages); font-size: 8pt; color: #555; } }
body { font-family: "Liberation Sans", "DejaVu Sans", sans-serif; font-size: 9.5pt; line-height: 1.25; }
h2 { margin: 14px 0 6px; } hr { border: 0; border-top: 1px solid #999; }
table { border-collapse: collapse; } th, td { vertical-align: top; } tr { page-break-inside: avoid; }
"""


def auszug_pdf(db, objekt_art: str, schluessel: str, sicht: str = "fachlich", von: str = "", bis: str = "",
               zuordnung: str = "", bank: bool = False) -> tuple[bytes, str, Any]:
    """PDF wie im Plugin (Kopf mit Logo und Gemeinde, Einträge, verknüpfte Vorgänge, Stand der Prüfsummen-Kette)."""
    from pachtkern import vertragstext as vt
    from pachtkern import vorgang_auszug as va

    from .vertragstext import _logo

    svc, v, eintraege, zeitraum = _auszug_daten(db, objekt_art, schluessel, sicht, von, bis, bank)
    gemeinde = vt.VertragstextService(db, sperre_beachten=False).verpaechter().get("name") or ""
    try:
        integritaet = svc.integritaet(versiegeln=False)  # nur prüfen – ein Auszug ändert nichts
    except Exception:  # noqa: BLE001
        integritaet = None
    rumpf = va.auszug_html(v, eintraege, sicht, svc.verknuepfte(v), gemeinde, None, integritaet,
                           logo_html=_logo(db, zuordnung), zeitraum=zeitraum)
    fuss = css_text(f"Vorgangsauszug {v.vorgangsnummer}" + (f" – {gemeinde}" if gemeinde else ""))
    dokument = (f"<!doctype html><html lang='de'><head><meta charset='utf-8'><style>{_CSS % fuss}</style></head>"
                f"<body>{rumpf}</body></html>")
    return html_zu_pdf(dokument, presentational_hints=True), f"Vorgangsauszug_{v.vorgangsnummer}.pdf", v


def auszug_ablegen(db, vid: int, sicht: str, von: str, bis: str, zuordnung: str, bank: bool = False) -> dict[str, Any]:
    """Auszug eines Vertragsvorgangs als sonstiges Dokument am Vertrag ablegen (wie im Plugin)."""
    import tempfile
    from pathlib import Path

    from pachtkern.dokumente import DokumentService
    from pachtkern.vorgang import SICHT_TEXT, VERTRAG

    from .dokumente import WebStammdaten, _arbeitsplatzpfad, text_speichern

    daten, name, v = auszug_pdf(db, VERTRAG, str(vid), sicht, von, bis, zuordnung, bank)
    if v.abgeschlossen_am:
        raise listen.HTTPException(409, "Der Vorgang ist abgeschlossen – der Auszug lässt sich nur herunterladen.")
    st = WebStammdaten(db, zuordnung)
    with tempfile.TemporaryDirectory() as ordner:
        pfad = Path(ordner) / name
        pfad.write_bytes(daten)
        neu = DokumentService(db, st).add_sonstiges(vid, pfad, f"Vorgangsauszug {v.vorgangsnummer}", date.today(),
                                                    f"Sicht: {SICHT_TEXT.get(sicht, sicht)}", db.benutzer.akteur)
    _arbeitsplatzpfad(db, neu, st)
    text_speichern(db, neu, daten, name)
    return {"dokument_id": neu, "titel": f"Vorgangsauszug {v.vorgangsnummer}"}


def letzte_pruefung(db) -> dict[str, Any]:
    """Jüngste Integritätsprüfung der Kommune (gleich wer sie gestartet hat) und der Stand der Versiegelung – für den
    Arbeitskorb der Prüfung (#312)."""
    with db.get_cursor() as cur:
        cur.execute("""SELECT id, status, ergebnis, fehler, angelegt_akteur, angelegt_am, beendet_am, fortschritt_text
                       FROM pacht_job.auftrag WHERE art = 'integritaet_pruefen' ORDER BY id DESC LIMIT 1;""")
        r = cur.fetchone()
        cur.execute("SELECT count(*) FILTER (WHERE pruefsumme IS NULL) AS offen, count(*) AS gesamt "
                    "FROM pacht.vorgang_aktion;")
        k = cur.fetchone()
    return {"letzte": dict(r) if r else None, "unversiegelt": k["offen"], "eintraege": k["gesamt"]}
