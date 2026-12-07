"""
Statistikbericht als PDF (Phase 4.8, #374) – Gegenstück zu `ui/statistik_bericht.py` des Plugins, aber ohne Qt:
HTML mit WeasyPrint (wie der Vertragstext), Diagramme als SVG.

Inhalt wie im Plugin: Kopf mit Logo (aus den Lageplan-Stammdaten) und Name der Kommune, auf Wunsch der Überblick
(Kennzahlen mit Änderung seit dem letzten Stichtag), dann je Auswertung Diagramm, Tabelle (höchstens 60 Zeilen, der
Rest steht im Export) und Summenzeile; Fußzeile mit „Seite x von y“. Läuft als Hintergrundaufgabe
`statistik_bericht` (Recht `drucken`); das PDF liegt in der Zwischenablage (pacht_job.datei).
"""
from __future__ import annotations

import base64
import dataclasses
import html
import math
from datetime import datetime
from typing import Any

from fastapi import HTTPException

from pachtkern import statistik as st
from pachtkern import statistik_eigene as se

from . import auftraege, schreiben
from . import statistik as sd
from .pdf_satz import html_zu_pdf

ART = "statistik_bericht"
MAX_ZEILEN = 60
MAX_AUSWERTUNGEN = 40
NUMERISCH = (st.ZAHL, st.HA, st.EURO, st.EURO_HA, st.PROZENT)
#: Farben der Reihen bzw. Kreisstücke in fester Reihenfolge (wie die Palette der Kartenthemen)
FARBEN = ["#2e7d32", "#f39c12", "#2980b9", "#8e44ad", "#c0392b", "#16a085", "#7f8c8d", "#d35400", "#27ae60",
          "#34495e", "#e67e22", "#1abc9c"]
STANDARD = ["flaeche_nutzungsart", "pacht_nutzungsart", "vertraege_ende_jahr", "paechter_flaeche", "verlauf_vertraege"]


def _esc(text) -> str:
    return html.escape(str(text if text is not None else ""))


# --------------------------------------------------------------------------------------------------------------
# Diagramme als SVG
# --------------------------------------------------------------------------------------------------------------
def _kurz(wert: float, typ: str) -> str:
    return st.wert_text(wert, typ)


def _balken_quer(labels: list[str], werte: list[float], typ: str, breite: int = 640) -> str:
    zeile, links, rechts = 20, 190, 110
    hoehe = zeile * len(labels) + 10
    groesst = max([abs(w) for w in werte] + [0]) or 1
    spur = breite - links - rechts
    teile = []
    for i, (l, w) in enumerate(zip(labels, werte)):
        y = 5 + i * zeile
        lang = max(0.0, abs(w) / groesst * spur)
        teile.append(f'<text x="{links - 8}" y="{y + 13}" text-anchor="end" class="b">{_esc(l[:34])}</text>'
                     f'<rect x="{links}" y="{y + 3}" width="{lang:.1f}" height="{zeile - 7}" rx="2" fill="{FARBEN[0]}"/>'
                     f'<text x="{links + lang + 6:.1f}" y="{y + 13}" class="w">{_esc(_kurz(w, typ))}</text>')
    return _svg(breite, hoehe, "".join(teile))


def _balken(labels: list[str], reihen: list[tuple[str, list[float]]], typ: str, breite: int = 640) -> str:
    hoehe, unten, oben, links = 260, 70, 16, 70
    feld_h = hoehe - unten - oben
    werte = [w for _t, r in reihen for w in r]
    groesst = max([w for w in werte] + [0]) or 1
    n, m = len(labels), len(reihen)
    gruppe = (breite - links - 10) / max(n, 1)
    b = max(2.0, min(56.0, gruppe * 0.75 / m))
    teile = [f'<line x1="{links}" y1="{oben + feld_h}" x2="{breite - 5}" y2="{oben + feld_h}" class="achse"/>']
    for k in range(5):
        wert = groesst * k / 4
        y = oben + feld_h - feld_h * k / 4
        teile.append(f'<line x1="{links}" y1="{y:.1f}" x2="{breite - 5}" y2="{y:.1f}" class="gitter"/>'
                     f'<text x="{links - 6}" y="{y + 4:.1f}" text-anchor="end" class="w">{_esc(_kurz(wert, typ))}</text>')
    for i, l in enumerate(labels):
        x0 = links + i * gruppe + (gruppe - b * m) / 2
        for j, (_t, r) in enumerate(reihen):
            h = max(0.0, r[i] / groesst * feld_h)
            teile.append(f'<rect x="{x0 + j * b:.1f}" y="{oben + feld_h - h:.1f}" width="{b - 1:.1f}" height="{h:.1f}" '
                         f'rx="2" fill="{FARBEN[j % len(FARBEN)]}"/>')
        mitte = links + i * gruppe + gruppe / 2
        teile.append(f'<text transform="translate({mitte:.1f},{oben + feld_h + 12}) rotate(35)" class="b">'
                     f'{_esc(l[:22])}</text>')
    return _svg(breite, hoehe, "".join(teile) + _legende(reihen, breite, hoehe) if m > 1 else "".join(teile))


def _linie(labels: list[str], reihen: list[tuple[str, list[float]]], typ: str, breite: int = 640) -> str:
    hoehe, unten, oben, links = 240, 50, 16, 70
    feld_h, feld_b = hoehe - unten - oben, breite - links - 20
    werte = [w for _t, r in reihen for w in r]
    groesst, kleinst = max(werte + [0]) or 1, min(werte + [0])
    spanne = (groesst - kleinst) or 1
    n = len(labels)
    x = [links + (feld_b * i / (n - 1) if n > 1 else feld_b / 2) for i in range(n)]
    teile = []
    for k in range(5):
        wert = kleinst + spanne * k / 4
        y = oben + feld_h - feld_h * k / 4
        teile.append(f'<line x1="{links}" y1="{y:.1f}" x2="{breite - 10}" y2="{y:.1f}" class="gitter"/>'
                     f'<text x="{links - 6}" y="{y + 4:.1f}" text-anchor="end" class="w">{_esc(_kurz(wert, typ))}</text>')
    schritt = max(1, math.ceil(n / 12))
    for i in range(0, n, schritt):
        teile.append(f'<text x="{x[i]:.1f}" y="{oben + feld_h + 16}" text-anchor="middle" class="b">'
                     f'{_esc(labels[i][:12])}</text>')
    for j, (_t, r) in enumerate(reihen):
        punkte = " ".join(f"{x[i]:.1f},{oben + feld_h - (w - kleinst) / spanne * feld_h:.1f}" for i, w in enumerate(r))
        farbe = FARBEN[j % len(FARBEN)]
        teile.append(f'<polyline points="{punkte}" fill="none" stroke="{farbe}" stroke-width="2"/>')
        if n <= 40:
            teile += [f'<circle cx="{x[i]:.1f}" cy="{oben + feld_h - (w - kleinst) / spanne * feld_h:.1f}" r="3" '
                      f'fill="{farbe}" stroke="#fff" stroke-width="1"/>' for i, w in enumerate(r)]
    inhalt = "".join(teile)
    return _svg(breite, hoehe, inhalt + _legende(reihen, breite, hoehe) if len(reihen) > 1 else inhalt)


def _kreis(labels: list[str], werte: list[float], typ: str, breite: int = 640) -> str:
    hoehe = max(220, 18 * len(labels) + 20)
    r, cx, cy = 95, 120, hoehe / 2
    summe = sum(max(0.0, w) for w in werte) or 1
    teile, winkel = [], -math.pi / 2
    for i, w in enumerate(werte):
        anteil = max(0.0, w) / summe
        farbe = FARBEN[i % len(FARBEN)]
        if anteil >= 0.9999:
            teile.append(f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="{farbe}"/>')
        elif anteil > 0:
            ende = winkel + anteil * 2 * math.pi
            x1, y1 = cx + r * math.cos(winkel), cy + r * math.sin(winkel)
            x2, y2 = cx + r * math.cos(ende), cy + r * math.sin(ende)
            teile.append(f'<path d="M{cx},{cy} L{x1:.2f},{y1:.2f} A{r},{r} 0 {1 if anteil > 0.5 else 0} 1 '
                         f'{x2:.2f},{y2:.2f} Z" fill="{farbe}" stroke="#fff" stroke-width="1.5"/>')
            winkel = ende
        y = 20 + i * 18
        teile.append(f'<rect x="250" y="{y - 10}" width="12" height="12" rx="2" fill="{farbe}"/>'
                     f'<text x="268" y="{y}" class="b">{_esc(labels[i][:40])}: {_esc(_kurz(w, typ))} '
                     f'({st.zahl_text(anteil * 100, 1)} %)</text>')
    return _svg(breite, hoehe, "".join(teile))


def _legende(reihen: list[tuple[str, list[float]]], breite: int, hoehe: int) -> str:
    teile, x = [], 70
    for j, (t, _r) in enumerate(reihen):
        teile.append(f'<rect x="{x}" y="{hoehe - 14}" width="10" height="10" rx="2" fill="{FARBEN[j % len(FARBEN)]}"/>'
                     f'<text x="{x + 14}" y="{hoehe - 5}" class="b">{_esc(t)}</text>')
        x += 24 + 6.5 * len(t)
    return "".join(teile)


def _svg(breite: int, hoehe: float, inhalt: str) -> str:
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{breite}" height="{hoehe:.0f}" '
            f'viewBox="0 0 {breite} {hoehe:.0f}" role="img"><style>'
            "text{font-family:'DejaVu Sans',sans-serif;fill:#333}.b{font-size:10px}.w{font-size:9px;fill:#555}"
            ".achse{stroke:#888;stroke-width:1}.gitter{stroke:#e3e3e3;stroke-width:1}</style>"
            f"{inhalt}</svg>")


def diagramm_svg(erg: st.Ergebnis) -> str | None:
    """Diagramm der Auswertung (Vorgabe der Auswertung) als SVG; None ohne Diagramm oder ohne Werte."""
    a = erg.auswertung
    labels, reihen = erg.diagramm_daten()
    if not labels or not reihen or not any(any(w for w in r) for _t, r in reihen):
        return None
    typ = a.spalte(a.y[0]).typ
    if a.diagramm == st.KREIS:
        return _kreis(labels, reihen[0][1], typ)
    if a.diagramm == st.LINIE:
        return _linie(labels, reihen, typ)
    if a.diagramm == st.BALKEN_QUER or len(labels) > 14:
        return _balken_quer(labels, reihen[0][1], typ)
    return _balken(labels, reihen, typ)


# --------------------------------------------------------------------------------------------------------------
# HTML und PDF
# --------------------------------------------------------------------------------------------------------------
def _tabelle(erg: st.Ergebnis) -> str:
    a = erg.auswertung

    def zelle(tag: str, s: st.Spalte, text: str) -> str:
        return f'<{tag} class="{"r" if s.typ in NUMERISCH else ""}">{_esc(text)}</{tag}>'

    kopf = "".join(zelle("th", s, s.titel) for s in a.spalten)
    zeilen = ["<tr>" + "".join(zelle("td", s, st.wert_text(z.get(s.name), s.typ)) for s in a.spalten) + "</tr>"
              for z in erg.zeilen[:MAX_ZEILEN]]
    summen = erg.summen()
    if summen:
        zeilen.append('<tr class="summe">' + "".join(
            zelle("td", s, st.wert_text(summen[s.name], s.typ) if s.name in summen else ("Summe" if i == 0 else ""))
            for i, s in enumerate(a.spalten)) + "</tr>")
    rest = len(erg.zeilen) - MAX_ZEILEN
    hinweis = (f'<p class="leise">… {rest} weitere Zeile(n) – vollständig im Excel- bzw. CSV-Export. Die Summe umfasst '
               "alle Zeilen.</p>") if rest > 0 else ""
    return f"<table><thead><tr>{kopf}</tr></thead><tbody>{''.join(zeilen)}</tbody></table>{hinweis}"


def _kennzahlen(kennzahlen: list[dict], vergleich) -> str:
    tag, alt = vergleich or (None, {})
    kacheln = []
    for k in kennzahlen:
        aenderung = st.aenderung_text(k, alt.get(k["code"])) if tag else ""
        zusatz = f'<span class="aend">{_esc(aenderung)} seit {tag:%d.%m.%Y}</span>' if tag and aenderung else ""
        kacheln.append(f'<div class="kachel{" warn" if k.get("warnung") else ""}"><span class="kt">{_esc(k["titel"])}'
                       f'</span><span class="kw">{_esc(k["text"])}</span>{zusatz}</div>')
    hinweise = "".join(f'<p class="klein"><b>{_esc(k["titel"])}:</b> {_esc(k["hinweis"])}</p>'
                       for k in kennzahlen if k.get("warnung") and k.get("hinweis"))
    return f'<h2>Überblick</h2><div class="kacheln">{"".join(kacheln)}</div>{hinweise}'


CSS = """
@page { size: A4; margin: 15mm 15mm 18mm 20mm;
  @bottom-left { content: "Statistik der Pachtverwaltung"; font-family: 'DejaVu Sans', sans-serif; font-size: 7.5pt;
    color: #666; }
  @bottom-right { content: "Seite " counter(page) " von " counter(pages); font-family: 'DejaVu Sans', sans-serif;
    font-size: 7.5pt; color: #666; } }
body { font-family: 'DejaVu Sans', sans-serif; font-size: 9pt; color: #222; }
.kopf { display: flex; align-items: center; gap: 5mm; border-bottom: 0.6pt solid #999; padding-bottom: 3mm; }
.kopf img { height: 16mm; }
h1 { font-size: 16pt; margin: 0; } .unter { color: #444; font-size: 10pt; }
h2 { font-size: 12.5pt; margin: 7mm 0 2mm; } .neu { break-before: page; }
.leise { color: #666; font-size: 8pt; } .klein { font-size: 8pt; color: #444; }
table { width: 100%; border-collapse: collapse; font-size: 8pt; }
th { background: #e8eef0; text-align: left; } th, td { padding: 1.2mm 1.5mm; }
tbody tr:nth-child(even) td { background: #f6f8f9; } tr.summe td { background: #e8eef0; font-weight: bold; }
.r { text-align: right; } thead { display: table-header-group; } tr { break-inside: avoid; }
.kacheln { display: flex; flex-wrap: wrap; gap: 2mm; }
.kachel { width: 38mm; background: #f6f8f9; padding: 2mm; break-inside: avoid; }
.kt { display: block; color: #546e7a; font-size: 7.5pt; } .kw { display: block; font-size: 12pt; font-weight: bold;
  color: #1b5e20; } .warn .kw { color: #b03a2e; } .aend { display: block; color: #666; font-size: 7pt; }
.diagramm { margin: 2mm 0 3mm; } .diagramm img { width: 170mm; }
"""


def bericht_html(ergebnisse: list[st.Ergebnis], kennzahlen: list[dict] | None, gemeinde: str = "",
                 logo: dict | None = None, stand: datetime | None = None, vergleich=None, tabellen: bool = True,
                 diagramme: bool = True) -> str:
    stand = stand or datetime.now()
    bild = (f'<img src="data:{logo["mime"]};base64,{base64.b64encode(logo["daten"]).decode()}" alt="">'
            if logo else "")
    teile = [f'<div class="kopf">{bild}<div><h1>Statistik der Pachtverwaltung</h1><div class="unter">'
             f'{_esc(gemeinde)}{" · " if gemeinde else ""}Stand {stand:%d.%m.%Y %H:%M}</div></div></div>']
    if kennzahlen is not None:
        teile.append(_kennzahlen(kennzahlen, vergleich))
    for i, e in enumerate(ergebnisse):
        a = e.auswertung
        neu = ' class="neu"' if i or kennzahlen is not None else ""
        teile.append(f"<h2{neu}>{_esc(a.gruppe)}: {_esc(a.titel)}</h2>")
        if a.beschreibung:
            teile.append(f'<p class="klein">{_esc(a.beschreibung)}</p>')
        if not e.zeilen:
            teile.append('<p class="leise">Keine Daten für diese Auswertung.</p>')
            continue
        svg = diagramm_svg(e) if diagramme else None
        if svg:
            teile.append(f'<div class="diagramm"><img alt="Diagramm: {_esc(a.titel)}" '
                         f'src="data:image/svg+xml;base64,{base64.b64encode(svg.encode()).decode()}"></div>')
        if tabellen or not svg:
            teile.append(_tabelle(e))
    return (f'<!DOCTYPE html><html lang="de"><head><meta charset="utf-8"><title>Statistik der Pachtverwaltung</title>'
            f"<style>{CSS}</style></head><body>{''.join(teile)}</body></html>")


def bericht_pdf(dokument: str) -> bytes:
    return html_zu_pdf(dokument)


# --------------------------------------------------------------------------------------------------------------
# Auftrag
# --------------------------------------------------------------------------------------------------------------
def vorgaben(db) -> dict[str, Any]:
    return {"standard": STANDARD, "katalog": sd.katalog(db)}


def beauftragen(db, codes, ueberblick: bool, tabellen: bool, diagramme: bool, gemeinde: str) -> dict[str, Any]:
    if not isinstance(codes, list) or not all(isinstance(c, str) for c in codes):
        raise schreiben.Unzulaessig("Ungültige Auswahl.")
    codes = list(dict.fromkeys(codes))
    if not codes and not ueberblick:
        raise schreiben.Unzulaessig("Bitte den Überblick oder mindestens eine Auswertung wählen.")
    if len(codes) > MAX_AUSWERTUNGEN:
        raise schreiben.Unzulaessig(f"Höchstens {MAX_AUSWERTUNGEN} Auswertungen in einem Bericht.")
    bekannt = {a["code"] for g in sd.katalog(db) for a in g["auswertungen"]}
    unbekannt = [c for c in codes if c not in bekannt]
    if unbekannt:
        raise schreiben.Unzulaessig(f"Unbekannte Auswertung(en): {', '.join(unbekannt)}.")
    parameter = {"codes": codes, "ueberblick": bool(ueberblick), "tabellen": bool(tabellen),
                 "diagramme": bool(diagramme), "gemeinde": str(gemeinde or "")[:120]}
    return auftraege.oeffentlich(auftraege.anlegen(db, ART, parameter))


def _verbinden(db):
    """Auswertungsbenutzer für eigene SQL-Auswertungen (wie in der API); None, wenn nicht eingerichtet."""
    import psycopg2

    from .config import Einstellungen

    e = Einstellungen.aus_umgebung()
    if not e.auswertung_db_user:
        return None
    c = dataclasses.replace(db.config, user=e.auswertung_db_user, password=e.auswertung_db_passwort)
    return lambda: psycopg2.connect(**c.verbindungsparameter(connect_timeout=5, application_name="pachtserver-auswertung"))


@auftraege.aufgabe(ART, "Statistikbericht (PDF)", "drucken", direkt=False)
def erzeugen(db, parameter: dict, fortschritt) -> dict[str, Any]:
    from . import lageplan

    codes = parameter.get("codes") or []
    schritte = len(codes) + 2
    svc = sd.WebStatistik(db, _verbinden(db))
    kennzahlen = vergleich = None
    if parameter.get("ueberblick"):
        fortschritt(0, schritte, "Kennzahlen …")
        kennzahlen, vergleich = svc.kennzahlen(), svc.vergleich()
    ergebnisse, fehler = [], []
    eigene = {a.code: a for a in svc.eigene()}
    for i, code in enumerate(codes, start=1):
        a = eigene.get(code) if code.startswith(se.CODE_PRAEFIX) else next(
            (x for x in st.AUSWERTUNGEN if x.code == code), None)
        if fortschritt(i, schritte, a.titel if a else code) is False:
            raise auftraege.Abgebrochen
        if a is None:
            fehler.append(f"{code}: nicht (mehr) vorhanden")
            continue
        try:
            ergebnisse.append(sd._rechnen(svc, a))
        except HTTPException as exc:
            fehler.append(str(exc.detail))
    fortschritt(schritte - 1, schritte, "PDF wird gesetzt …")
    pdf = bericht_pdf(bericht_html(ergebnisse, kennzahlen, parameter.get("gemeinde") or "", lageplan.logo_lesen(db),
                                   vergleich=vergleich, tabellen=parameter.get("tabellen", True),
                                   diagramme=parameter.get("diagramme", True)))
    name = f"Statistikbericht_{datetime.now():%Y-%m-%d_%H%M}.pdf"
    with db.get_cursor() as cur:
        cur.execute("INSERT INTO pacht_job.datei (dateiname, inhalt, groesse, angelegt_kennung) "
                    "VALUES (%s, %s, %s, %s) RETURNING id;", (name, pdf, len(pdf), db.benutzer.kennung))
        datei_id = cur.fetchone()["id"]
    fortschritt(schritte, schritte, "fertig")
    return {"datei_id": datei_id, "dateiname": name, "groesse": len(pdf), "auswertungen": len(ergebnisse),
            "fehler": fehler}


def datei(db, auftrag_id: int) -> tuple[bytes, str]:
    a = auftraege.lesen(db, auftrag_id, db.benutzer.kennung)
    if not a or a["art"] != ART:
        raise HTTPException(404, "Auftrag nicht gefunden.")
    datei_id = (a.get("ergebnis") or {}).get("datei_id")
    if a["status"] != "fertig" or not datei_id:
        raise HTTPException(404, "Für diesen Auftrag gibt es keine Datei.")
    with db.get_cursor() as cur:
        cur.execute("SELECT dateiname, inhalt FROM pacht_job.datei WHERE id = %s AND angelegt_kennung = %s;",
                    (datei_id, db.benutzer.kennung))
        r = cur.fetchone()
    if not r:
        raise HTTPException(404, "Die Datei ist nicht mehr vorhanden (nach 7 Tagen entfernt).")
    return bytes(r["inhalt"]), r["dateiname"]
