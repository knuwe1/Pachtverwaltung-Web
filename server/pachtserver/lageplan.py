"""
Lageplan ohne QGIS (Phase 3.7, #339): eigener Renderer auf Basis des PoC (`poc/qgisfrei/api/renderer.py`).

Blattplanung (`core/lageplan_blatt.py`), Daten, Einstellungen und Texte des Schriftfelds (`core/lageplan_daten.py`)
sind die des Plugins; hier entsteht nur das Blatt – als SVG in Millimetern, daraus PDF (WeasyPrint) und PNG (pdfium).
Inhalt wie im Plugin (`core/lageplan.py`), Ebenen von unten nach oben:

- Kartenebenen aus den Stammdaten (#340): Luftbild bzw. Hintergrundkarten der Kommune als WMS-/WMTS-Ausschnitt in
  Druckauflösung (kartendienste.py), in der eingestellten Reihenfolge und Deckkraft – Ersatz für die Zusatzlayer des
  QGIS-Projekts. Antwortet ein Dienst nicht, entsteht der Plan ohne diese Ebene mit Hinweis (Plan.hinweise).
- ALKIS-Flurstücke, immer und ungefiltert, beschriftet mit Nummer und amtlicher Fläche
- bei der Einstellung „Flurstücke“: Gliederung geteilter Vertragsflurstücke, die Teilflächen des Vertrags rot hinterlegt
- Pachtflächen (Lose, beschriftet) bzw. Flurstücke des Vertrags mit dickem rotem Rand
- Übersichtsfenster unten links, Schriftfeld unten rechts mit Logo, Nordpfeil, Maßstab und Maßstabsleiste

Anders als im Plugin werden lange Beschriftungen umgebrochen und notfalls verkleinert, statt über die Fläche hinaus
oder aus dem Schriftfeld zu laufen (Risiko Kap. 18 des Konzepts). Gemessen wird mit der Hausschrift des Containers
(DejaVu Sans), mit der WeasyPrint das Blatt auch setzt.

Abgelegt wird wie im Plugin: je Blatt ein SVG der Dokumentart LAGEPLAN am Vertrag, vorhandene Lagepläne werden ersetzt.
"""
from __future__ import annotations

import base64
import io
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from functools import lru_cache
from html import escape
from typing import Any

from fastapi import HTTPException
from shapely import wkb, wkt
from shapely.affinity import affine_transform
from shapely.geometry import LineString, MultiPolygon, Point, Polygon, box
from shapely.ops import polylabel

from pachtkern import lageplan_blatt as lb
from pachtkern import lageplan_daten as ld
from pachtkern.dokumente import DokumentService, StammdatenService, safe_filename
from pachtkern.gliederung import GliederungService

from . import kartendienste, schreiben
from .pdf_satz import html_zu_pdf

SCHRIFT = "DejaVu Sans"
SCHRIFT_DATEI = {False: "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                 True: "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"}
PT = 25.4 / 72  # 1 pt in mm
ZEILE = 1.2  # Zeilenabstand (Vielfaches der Schriftgröße)
ROT = "rgb(220,20,20)"
#: Freistellung der Kartenbeschriftung (weiße Kontur je Seite, mm) – im Plugin 1 mm
FREISTELLUNG_MM = 0.6
#: Schriftgröße des Quellenvermerks der Kartendienste (pt)
QUELLE_PT = 5.5
#: Formate der Vorschau
FORMATE = {"svg": "image/svg+xml", "png": "image/png", "pdf": "application/pdf"}


# --------------------------------------------------------------------------------------------------------------
# Schrift: Breite messen, umbrechen, verkleinern
# --------------------------------------------------------------------------------------------------------------
@lru_cache(maxsize=2)
def _schrift(fett: bool):
    try:
        from PIL import ImageFont

        return ImageFont.truetype(SCHRIFT_DATEI[fett], 100)
    except Exception:  # noqa: BLE001 – ohne Schriftdatei mit einer Näherung
        return None


def breite_mm(text: str, pt: float, fett: bool = False) -> float:
    """Breite des Texts in mm in der Hausschrift."""
    f = _schrift(fett)
    em = f.getlength(text) / 100 if f else len(text) * (0.62 if fett else 0.56)
    return em * pt * PT


def _woerter(absatz: str, pt: float, max_mm: float, fett: bool) -> list[str]:
    """Teile für den Umbruch: an Leerzeichen (geschützte bleiben beisammen); nur ein zu breites Wort zusätzlich nach
    „-“ oder „/“."""
    teile = []
    for w in re.split(r"(?<= )", absatz):
        if w and breite_mm(w.rstrip(), pt, fett) > max_mm:
            teile += [x for x in re.split(r"(?<=[-/])(?=\S)", w) if x]
        elif w:
            teile.append(w)
    return teile


def _umbruch(absatz: str, pt: float, max_mm: float, fett: bool) -> list[str] | None:
    """Zeilenweise füllen (siehe _woerter). None, wenn ein einzelnes Wort zu breit ist."""
    zeilen, aktuell = [], ""
    for w in _woerter(absatz, pt, max_mm, fett):
        probe = aktuell + w
        if not aktuell or breite_mm(probe.rstrip(), pt, fett) <= max_mm:
            aktuell = probe
        else:
            zeilen.append(aktuell.rstrip())
            aktuell = w
        if breite_mm(aktuell.rstrip(), pt, fett) > max_mm:
            return None
    zeilen.append(aktuell.rstrip())
    return zeilen


def _kuerzen(zeile: str, pt: float, max_mm: float, fett: bool) -> str:
    if breite_mm(zeile, pt, fett) <= max_mm:
        return zeile
    while zeile and breite_mm(zeile + "…", pt, fett) > max_mm:
        zeile = zeile[:-1]
    return zeile.rstrip() + "…"


def umbrechen(text: str, pt: float, max_mm: float, fett: bool = False, min_pt: float | None = None,
              max_zeilen: int = 3, einzeilig_bis: float | None = None) -> tuple[list[str], float]:
    """Text in höchstens `max_zeilen` Zeilen der Breite `max_mm` – erst umbrechen, dann in halben Punkten bis
    `min_pt` verkleinern; passt es auch dann nicht, wird die letzte Zeile mit „…“ gekürzt. Mit `einzeilig_bis` wird
    vor dem Umbruch versucht, ob der Text bis zu dieser Größe verkleinert in eine Zeile passt. -> (Zeilen, Größe)"""
    min_pt = min(min_pt or pt, pt)
    groesse = pt
    while einzeilig_bis and "\n" not in text and groesse >= einzeilig_bis - 1e-9:
        if breite_mm(text, groesse, fett) <= max_mm:
            return [text], groesse
        groesse -= 0.5
    groesse = pt
    while True:
        zeilen = []
        for absatz in text.split("\n"):
            z = _umbruch(absatz, groesse, max_mm, fett)
            if z is None:
                zeilen = None
                break
            zeilen += z
        if zeilen is not None and len(zeilen) <= max_zeilen:
            return zeilen, groesse
        if groesse - 0.5 < min_pt - 1e-9:
            break
        groesse -= 0.5
    # zu lang auch in der kleinsten Größe: Zeichen für Zeichen füllen und kürzen
    zeilen, aktuell = [], ""
    for zeichen in text.replace("\n", " "):
        if breite_mm(aktuell + zeichen, min_pt, fett) > max_mm:
            zeilen.append(aktuell)
            aktuell = zeichen.lstrip()
        else:
            aktuell += zeichen
    zeilen.append(aktuell)
    if len(zeilen) > max_zeilen:
        zeilen = zeilen[:max_zeilen]
        zeilen[-1] = _kuerzen(zeilen[-1] + "………", min_pt, max_mm, fett)
    return [z.strip() for z in zeilen], min_pt


def beschriftung_zeilen(text: str, pt: float, max_mm: float, fett: bool, min_pt: float) -> tuple[list[str], float, bool]:
    """Beschriftung einer Fläche: nur an Wortgrenzen umbrechen (höchstens 3 Zeilen) und bis `min_pt` verkleinern.
    Passt sie auch so nicht in die Breite, bleibt sie wie im Plugin unverändert – volle Größe, Zeilen wie angegeben,
    über die Fläche hinaus – statt in Bruchstücke zerlegt oder gekürzt zu werden (Abnahme Phase 3, #343).
    -> (Zeilen, Größe, passt in die Fläche)"""
    groesse = pt
    while groesse >= min(min_pt, pt) - 1e-9:
        zeilen = []
        for absatz in text.split("\n"):
            z = _umbruch(absatz, groesse, max_mm, fett)
            if z is None:
                break
            zeilen += z
        else:
            if len(zeilen) <= 3:
                return zeilen, groesse, True
        groesse -= 0.5
    return text.split("\n"), pt, False


def textblock(absaetze: list[str], pt: float, max_mm: float, hoehe_mm: float, min_pt: float) -> tuple[list[str], float]:
    """Absätze umbrechen und so weit verkleinern, dass sie in die Höhe passen; sonst unten kürzen („…“)."""
    groesse = pt
    while True:
        zeilen = []
        for a in absaetze:
            for absatz in a.split("\n"):
                z = _umbruch(absatz, groesse, max_mm, False)
                zeilen += z if z is not None else [_kuerzen(absatz, groesse, max_mm, False)]
        passt = len(zeilen) * groesse * PT * ZEILE <= hoehe_mm + 1e-6
        if passt or groesse - 0.25 < min_pt - 1e-9:
            break
        groesse -= 0.25
    if not passt:
        n = max(1, int(hoehe_mm // (groesse * PT * ZEILE)))
        zeilen = zeilen[: n - 1] + ["…"]
    return zeilen, groesse


# --------------------------------------------------------------------------------------------------------------
# SVG-Bausteine
# --------------------------------------------------------------------------------------------------------------
def polygone(geom) -> list[Polygon]:
    if geom is None or geom.is_empty:
        return []
    if isinstance(geom, Polygon):
        return [geom]
    if isinstance(geom, MultiPolygon):
        return list(geom.geoms)
    return [g for t in getattr(geom, "geoms", []) for g in polygone(t)]


def pfad(geom) -> str:
    teile = []
    for poly in polygone(geom):
        for ring in [poly.exterior, *poly.interiors]:
            pts = list(ring.coords)
            if len(pts) >= 4:
                teile.append("M" + " L".join(f"{x:.2f} {y:.2f}" for x, y in pts[:-1]) + " Z")
    return " ".join(teile)


def fmt_zahl(x: float, nachkomma: int = 0) -> str:
    s = f"{x:,.{nachkomma}f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def text(x: float, y: float, inhalt: str, pt: float, fett: bool = False, anker: str = "start",
         farbe: str = "black") -> str:
    return (f'<text x="{x:.2f}" y="{y:.2f}" font-family="{SCHRIFT}" font-size="{pt * PT:.3f}" '
            f'text-anchor="{anker}" fill="{farbe}"' + (' font-weight="bold"' if fett else "")
            + f">{escape(inhalt)}</text>")


def zeilen_svg(x: float, y_oben: float, zeilen: list[str], pt: float, fett: bool = False) -> str:
    """Linksbündige Zeilen ab der Oberkante `y_oben` (wie ein Textfeld im QGIS-Layout)."""
    h = pt * PT
    return "".join(text(x, y_oben + h * 0.93 + i * h * ZEILE, z, pt, fett) for i, z in enumerate(zeilen))


@dataclass
class Beschriftung:
    zeilen: list[str]
    x: float
    y: float
    pt: float
    farbe: str
    fett: bool = False

    def kasten(self) -> tuple[float, float, float, float]:
        h = self.pt * PT
        b = max(breite_mm(z, self.pt, self.fett) for z in self.zeilen)
        hoehe = len(self.zeilen) * h * ZEILE
        return self.x - b / 2, self.y - hoehe / 2, self.x + b / 2, self.y + hoehe / 2

    def svg(self) -> str:
        """Je Zeile ein eigenes Textelement (mittig), zuerst alle Freistellungen, dann die Schrift."""
        h = self.pt * PT
        y0 = self.y - (len(self.zeilen) - 1) * h * ZEILE / 2 + h * 0.35
        attr = (f'font-family="{SCHRIFT}" font-size="{h:.3f}" text-anchor="middle"'
                + (' font-weight="bold"' if self.fett else ""))
        lage = [(f'x="{self.x:.2f}" y="{y0 + i * h * ZEILE:.2f}"', escape(z)) for i, z in enumerate(self.zeilen)]
        return ("".join(f'<text {xy} {attr} fill="white" stroke="white" stroke-width="{2 * FREISTELLUNG_MM:.2f}" '
                        f'stroke-linejoin="round">{z}</text>' for xy, z in lage)
                + "".join(f'<text {xy} {attr} fill="{self.farbe}">{z}</text>' for xy, z in lage))


def ueberlappt(a, b) -> bool:
    return not (a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1])


def segment_laenge(massstab: int) -> float:
    """Runde Segmentlänge, sodass die Leiste mit 2 Segmenten etwa 30–40 mm lang ist (wie im Plugin)."""
    ziel = massstab * 0.018
    kandidaten = sorted(s * z for s in (1, 2, 2.5, 5) for z in (1, 10, 100, 1000, 10000))
    return float(next((k for k in kandidaten if k >= ziel), kandidaten[-1]))


def _breite_an(poly_mm: Polygon, p: Point) -> float:
    """Breite der Fläche auf Höhe des Beschriftungspunkts (Abschnitt der Waagerechten, der den Punkt enthält)."""
    x0, _y0, x1, _y1 = poly_mm.bounds
    schnitt = LineString([(x0 - 1, p.y), (x1 + 1, p.y)]).intersection(poly_mm)
    teile = [g for g in getattr(schnitt, "geoms", [schnitt]) if not g.is_empty and g.length > 0]
    for t in teile:
        if t.distance(p) < 1e-6:
            return t.length
    return max((t.length for t in teile), default=0.0)


# --------------------------------------------------------------------------------------------------------------
# Daten
# --------------------------------------------------------------------------------------------------------------
def vertrag(db, nummer: str) -> dict[str, Any]:
    with db.get_cursor() as cur:
        cur.execute("""SELECT v.id, v.vertragsnummer,
                              p.nachname_oder_firma || COALESCE(', ' || p.vorname, '') AS paechter_name
                       FROM pacht.vertrag v LEFT JOIN pacht.partei p ON p.id = v.paechter_id
                       WHERE v.vertragsnummer = %s;""", (nummer,))
        v = cur.fetchone()
    if not v:
        raise HTTPException(404, f"Vertrag {nummer} nicht gefunden.")
    return dict(v)


def ersteller_liste(db) -> list[dict[str, Any]]:
    with db.get_cursor() as cur:
        cur.execute("SELECT * FROM pacht.ersteller WHERE aktiv ORDER BY ist_standard DESC, name;")
        return [{"id": r["id"], "name": r["name"], "dienststelle": r.get("dienststelle"),
                 "anmeldename": r.get("anmeldename"), "ist_standard": r["ist_standard"]} for r in cur.fetchall()]


def ersteller_text(db, ersteller_id: int | None) -> str:
    """Ersteller im Schriftfeld: der gewählte, sonst der der angemeldeten Person (Anmeldename), sonst der Standard,
    sonst ihr Name aus der Anmeldung."""
    liste = ersteller_liste(db)
    e = next((x for x in liste if x["id"] == ersteller_id), None) if ersteller_id else None
    if ersteller_id and not e:
        raise schreiben.Unzulaessig("Unbekannter Ersteller.")
    e = e or next((x for x in liste if x["anmeldename"] and x["anmeldename"].lower() == db.benutzer.kennung.lower()), None) \
        or next((x for x in liste if x["ist_standard"]), None)
    if not e:
        return db.benutzer.name or db.benutzer.kennung
    return ", ".join(x for x in (e["name"], e["dienststelle"]) if x)


def _einstellung(db, schluessel: str) -> str:
    try:
        return StammdatenService(db).get_einstellung(schluessel, "") or ""
    except Exception:  # noqa: BLE001
        return ""


def logo_lesen(db) -> dict[str, Any] | None:
    """Logo aus den Stammdaten (Einstellung „lageplan.logo“) mit Seitenverhältnis – None ohne oder unlesbar."""
    import json

    try:
        roh = json.loads(_einstellung(db, ld.KEY_LOGO) or "null")
        if not roh:
            return None
        daten, endung = base64.b64decode(roh["daten"]), roh["endung"]
    except (ValueError, KeyError, TypeError):
        return None
    groesse = logo_groesse(daten, endung)
    if not groesse:
        return None
    mime = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "svg": "image/svg+xml"}.get(endung)
    return {"daten": daten, "mime": mime, "breite": groesse[0], "hoehe": groesse[1]} if mime else None


def logo_groesse(daten: bytes, endung: str) -> tuple[float, float] | None:
    if endung == "svg":
        t = daten[:4000].decode("utf-8", "replace")
        m = re.search(r'viewBox\s*=\s*"\s*[-\d.]+[\s,]+[-\d.]+[\s,]+([\d.]+)[\s,]+([\d.]+)', t)
        if not m:
            mb, mh = (re.search(rf'\b{a}\s*=\s*"([\d.]+)', t) for a in ("width", "height"))
            m = (mb.group(1), mh.group(1)) if mb and mh else None
            b, h = (float(m[0]), float(m[1])) if m else (0, 0)
        else:
            b, h = float(m.group(1)), float(m.group(2))
    else:
        try:
            from PIL import Image

            b, h = Image.open(io.BytesIO(daten)).size
        except Exception:  # noqa: BLE001
            return None
    return (float(b), float(h)) if b > 0 and h > 0 else None


# --------------------------------------------------------------------------------------------------------------
# Kartenebenen (#340) – nur Web: das Plugin druckt die Zusatzlayer seines QGIS-Projekts („lageplan.zusatzlayer“)
# --------------------------------------------------------------------------------------------------------------
KEY_EBENEN = "lageplan.web_ebenen"


def lese_ebenen(db) -> list[dict[str, Any]]:
    """Gewählte Kartenebenen von unten nach oben: [{"id": …, "deckkraft": 0.1–1}]."""
    import json

    try:
        roh = json.loads(_einstellung(db, KEY_EBENEN) or "[]")
    except ValueError:
        return []
    return [{"id": str(e["id"]), "deckkraft": min(1.0, max(0.1, float(e.get("deckkraft", 1.0))))}
            for e in roh if isinstance(e, dict) and e.get("id")] if isinstance(roh, list) else []


#: Deckkraft je Druck gewählter Ebenen, die nicht in den Stammdaten stehen (#423)
STANDARD_DECKKRAFT = {"hintergrund": 1.0, "ueberlagerung": 0.7}


def druck_ebenen(db, dienste: list[dict] | None, auswahl: list[str] | None, hinweis) -> list[dict]:
    """Kartenebenen für einen Druck, von unten nach oben. `auswahl` None: die Vorgabe aus den Stammdaten;
    sonst genau diese Dienste der Kommune (#423) – Hintergründe unter Überlagerungen, Deckkraft aus den Stammdaten
    bzw. Standard. `hinweis(text)` meldet Ebenen, die es nicht (mehr) gibt."""
    if dienste is None:
        return []
    nach_id = {d["id"]: d for d in dienste}
    vorgabe = lese_ebenen(db)
    if auswahl is None:
        ebenen = []
        for e in vorgabe:
            if e["id"] in nach_id:
                ebenen.append(dict(nach_id[e["id"]], deckkraft=e["deckkraft"]))
            else:
                hinweis(f"Die Kartenebene „{e['id']}“ aus den Stammdaten steht nicht mehr zur Verfügung.")
        return ebenen
    deckkraft = {e["id"]: e["deckkraft"] for e in vorgabe}
    rang = {e["id"]: i for i, e in enumerate(vorgabe)}
    ebenen, gesehen = [], set()
    for i in auswahl:
        if i in gesehen:
            continue
        gesehen.add(i)
        d = nach_id.get(i)
        if d is None:
            hinweis(f"Die Kartenebene „{i}“ steht nicht zur Verfügung.")
            continue
        art = d.get("art") or "hintergrund"
        ebenen.append(dict(d, deckkraft=deckkraft.get(i, STANDARD_DECKKRAFT.get(art, 1.0))))
    # Reihenfolge: Hintergründe unter Überlagerungen, deckende unter durchscheinenden, sonst wie in den Stammdaten
    ebenen.sort(key=lambda d: (d.get("art") == "ueberlagerung", d["deckkraft"] < 1, rang.get(d["id"], len(rang))))
    return ebenen


def ebenen_angebot(db, dienste: list[dict] | None) -> dict[str, Any]:
    """Für die Druckdialoge: Vorgabe aus den Stammdaten und alle Dienste der Kommune zur Wahl (#423)."""
    nach_id = {d["id"]: d for d in dienste or []}
    return {"ebenen_vorgabe": [e["id"] for e in lese_ebenen(db) if e["id"] in nach_id],
            "ebenen_verfuegbar": [{"id": d["id"], "titel": d.get("titel") or d["id"],
                                   "art": d.get("art") or "hintergrund"} for d in dienste or []]}


def speichere_ebenen(db, ebenen: list[dict], dienste: list[dict]) -> None:
    import json

    bekannt = {d["id"] for d in dienste}
    sauber, ids = [], set()
    for e in ebenen:
        if not isinstance(e, dict) or str(e.get("id") or "") not in bekannt:
            raise schreiben.Unzulaessig(f"Unbekannter Kartendienst „{(e or {}).get('id') if isinstance(e, dict) else e}“.")
        if e["id"] in ids:
            continue
        ids.add(e["id"])
        try:
            deckkraft = float(e.get("deckkraft", 1.0))
        except (TypeError, ValueError) as exc:
            raise schreiben.Unzulaessig("Die Deckkraft muss eine Zahl zwischen 0,1 und 1 sein.") from exc
        if not 0.1 <= deckkraft <= 1.0:
            raise schreiben.Unzulaessig("Die Deckkraft muss zwischen 10 und 100 % liegen.")
        sauber.append({"id": e["id"], "deckkraft": round(deckkraft, 2)})
    StammdatenService(db).set_einstellung(KEY_EBENEN, json.dumps(sauber, ensure_ascii=False))


@dataclass
class Plan:
    vertrag: dict
    inhalt: str
    eintraege: list[dict]
    blaetter: list[lb.Blatt]
    logo: dict | None
    gemarkung_bbox: lb.Bbox | None = None
    uebersicht_mm: tuple[float, float] | None = None
    gemarkungen: list[str] = field(default_factory=list)
    #: Kartenebenen (Dienst mit Deckkraft) von unten nach oben
    ebenen: list[dict] = field(default_factory=list)
    #: Hinweise für die Oberfläche (z. B. Kartendienst antwortet nicht) – ohne Wiederholungen
    hinweise: list[str] = field(default_factory=list)

    def hinweis(self, text: str) -> None:
        if text not in self.hinweise:
            self.hinweise.append(text)

    @property
    def schriftfeld_mm(self) -> tuple[float, float]:
        return ld.SCHRIFTFELD_B_MM, ld.SCHRIFTFELD_H_MM + (ld.LOGO_ZEILE_MM if self.logo else 0.0)


def plane(db, nummer: str, inhalt: str | None = None, uebersicht: bool | None = None,
          dienste: list[dict] | None = None, mit_ebenen: bool | list[str] = True) -> Plan:
    """`dienste`: die Kartendienste der Kommune (kartendienste.dienste); ohne Angabe keine Kartenebenen.
    `mit_ebenen`: True – Vorgabe aus den Stammdaten, False – keine, Liste – genau diese Dienste (#423)."""
    v = vertrag(db, nummer)
    inhalt = inhalt or ld.lese_inhalt(db)
    eintraege = (ld.lade_pachtflaechen if inhalt == ld.PACHTFLAECHEN else ld.lade_flurstuecke)(db, v["id"])
    eintraege = [e for e in eintraege if e.get("wkt") and e.get("xmin") is not None]
    for e in eintraege:
        e["geom"] = wkt.loads(e["wkt"])
    if not eintraege:
        raise schreiben.Unzulaessig(
            f"Der Vertrag {v['vertragsnummer']} hat keine aktiven Pachtflächen." if inhalt == ld.PACHTFLAECHEN
            else f"Dem Vertrag {v['vertragsnummer']} sind keine aktuellen ALKIS-Flurstücke zugeordnet.")
    plan = Plan(v, inhalt, eintraege, [], logo_lesen(db))
    if mit_ebenen is not False:
        plan.ebenen = druck_ebenen(db, dienste, None if mit_ebenen is True else list(mit_ebenen), plan.hinweis)
    if ld.lese_uebersicht(db) if uebersicht is None else uebersicht:
        plan.gemarkungen = ld.gemarkungsnummern(eintraege)
        try:
            plan.gemarkung_bbox = ld.lade_gemarkung_ausdehnung(db, plan.gemarkungen)
        except Exception:  # noqa: BLE001 – ohne ALKIS-Flurstücke kein Übersichtsfenster
            plan.gemarkung_bbox = None
        plan.uebersicht_mm = ld.uebersicht_groesse(plan.gemarkung_bbox) if plan.gemarkung_bbox else None
    plan.blaetter = lb.plane_blaetter([lb.Bbox(e["xmin"], e["ymin"], e["xmax"], e["ymax"]) for e in eintraege],
                                      schriftfeld_mm=plan.schriftfeld_mm, uebersicht_mm=plan.uebersicht_mm)
    return plan


def _alkis(db, welt: tuple, toleranz_m: float = 0.0) -> list[dict]:
    """Aktuelle Flurstücke im Ausschnitt; `toleranz_m` > 0 vereinfacht die Umrisse (kleine Maßstäbe)."""
    geom = (f"ST_SimplifyPreserveTopology(wkb_geometry, {float(toleranz_m)})" if toleranz_m > 0 else "wkb_geometry")
    with db.get_cursor() as cur:
        cur.execute(f"""SELECT flurstuecksnummer_kurz AS nr, amtlicheflaeche, ST_AsBinary({geom}) AS wkb
                       FROM public.v_alkis_flurstuecke_aktuell
                       WHERE wkb_geometry && ST_MakeEnvelope(%s, %s, %s, %s, 25832);""", welt)
        return [{"nr": r["nr"], "ha": float(r["amtlicheflaeche"] or 0) / 10000.0, "geom": wkb.loads(bytes(r["wkb"]))}
                for r in cur.fetchall()]


def _teilflaechen(db, vertrag_id: int) -> list[dict]:
    try:
        teile = GliederungService(db).lageplan_teilflaechen(vertrag_id)
    except Exception:  # noqa: BLE001 – ohne Gliederung weiter wie im Plugin
        return []
    return [dict(t, geom=wkt.loads(t["wkt"])) for t in teile if t.get("wkt")]


# --------------------------------------------------------------------------------------------------------------
# Blatt
# --------------------------------------------------------------------------------------------------------------
@dataclass
class Kartenrahmen:
    """Kartenausschnitt auf dem Papier: Rahmen rb × rh mm ab (RAND_MM, RAND_MM) im Maßstab 1:massstab um (cx, cy)."""
    cx: float
    cy: float
    rb: float
    rh: float
    massstab: int
    rand: float = lb.RAND_MM

    @property
    def s(self) -> float:  # mm je m
        return 1000.0 / self.massstab

    @property
    def welt(self) -> tuple[float, float, float, float]:
        x0, y1 = self.cx - self.rb / 2 / self.s, self.cy + self.rh / 2 / self.s
        return x0, y1 - self.rh / self.s, x0 + self.rb / self.s, y1

    @property
    def trafo(self) -> list[float]:
        x0, _, _, y1 = self.welt
        return [self.s, 0, 0, -self.s, self.rand - x0 * self.s, self.rand + y1 * self.s]

    @property
    def sichtbar(self):
        return box(*self.welt)

    def mm(self, geom):
        """Weltkoordinaten (EPSG:25832) → Papier-mm, auf den Kartenrahmen (plus 5 mm) beschnitten."""
        return affine_transform(geom.intersection(self.sichtbar.buffer(5 / self.s, join_style=2)), self.trafo)

    @property
    def kasten(self) -> tuple[float, float, float, float]:
        return self.rand, self.rand, self.rand + self.rb, self.rand + self.rh

    def clip_svg(self) -> str:
        return (f'<defs><clipPath id="karte"><rect x="{self.rand}" y="{self.rand}" width="{self.rb}" '
                f'height="{self.rh}"/></clipPath></defs>')

    def rand_svg(self) -> str:
        return (f'<rect x="{self.rand}" y="{self.rand}" width="{self.rb}" height="{self.rh}" fill="none" '
                'stroke="black" stroke-width="0.5"/>')


def kartenbild(db, r: Kartenrahmen, ebenen: list[dict], hinweis, flaechen: list[str], kandidaten: list[tuple],
               belegt: list[tuple], quelle_bis_x: float, flst_beschriften: bool = True, was: str = "Der Lageplan",
               alkis: list[dict] | None = None, quelle_ab_x: float | None = None,
               quelle_ueber_y: float | None = None) -> list[str]:
    """Inhalt des Kartenrahmens von unten nach oben: Kartenebenen (Luftbild …), ALKIS-Flurstücke, `flaechen` (fertiges
    SVG, z. B. rote Umrisse), Beschriftungen – erst die `kandidaten` (Geometrie, Text, pt, min_pt, Farbe, fett, immer),
    dann die Flurstücke ohne Überdeckung –, zuletzt der Quellenvermerk unten zwischen `quelle_ab_x` und `quelle_bis_x`
    (links neben dem Schriftfeld); ist er dafür zu lang, steht er rechtsbündig über dem Schriftfeld (`quelle_ueber_y`),
    notfalls kleiner. `belegt`: freizuhaltende Kästen (Schriftfeld, Übersicht …), wird ergänzt. Gemeinsam für Lageplan
    und Kartenkopie."""
    teile = []
    gezeichnet = []
    for d in ebenen:
        try:
            mime, daten = kartendienste.ausschnitt(d, r.welt, r.rb, r.rh)
        except kartendienste.DienstFehler as exc:
            hinweis(f"{exc} {was} zeigt diese Ebene nicht.")
            continue
        teile.append(f'<image x="{r.rand}" y="{r.rand}" width="{r.rb}" height="{r.rh}" '
                     f'preserveAspectRatio="none" opacity="{d["deckkraft"]:g}" '
                     f'href="data:{mime};base64,{base64.b64encode(daten).decode("ascii")}"/>')
        gezeichnet.append(d)
    if alkis is None:
        alkis = _alkis(db, r.welt)
    teile.append('<g fill="rgb(245,245,242)" fill-opacity="0.27" stroke="rgb(60,60,60)" stroke-width="0.45" '
                 'stroke-linejoin="round">' + "".join(f'<path d="{pfad(r.mm(f["geom"]))}"/>' for f in alkis) + "</g>")
    teile += flaechen

    quellen = " · ".join(dict.fromkeys(d["quelle"] for d in gezeichnet if d.get("quelle")))
    qpt = QUELLE_PT
    if quellen:
        qx1, qy1 = quelle_bis_x - 0.8, r.rand + r.rh - 0.2
        if breite_mm(quellen, qpt) + 1.2 > qx1 - (r.rand if quelle_ab_x is None else quelle_ab_x) - 0.8 \
                and quelle_ueber_y is not None:  # zu lang neben dem Schriftfeld: darüber, rechtsbündig
            qx1, qy1 = r.rand + r.rb - 0.8, quelle_ueber_y - 0.8
        while qpt > 4.0 and breite_mm(quellen, qpt) + 1.2 > qx1 - r.rand - 0.8:
            qpt -= 0.5
        qkasten = (qx1 - breite_mm(quellen, qpt) - 1.2, qy1 - qpt * PT - 0.9, qx1, qy1)
        belegt.append(qkasten)
    rahmen = r.kasten
    sichtbar = r.sichtbar
    alle = list(kandidaten)
    if flst_beschriften:
        alle += [(f["geom"], f"Flst. {f['nr']}\n{fmt_zahl(f['ha'], 2)} ha", 8.5, 7.0, "rgb(40,40,40)", False, False)
                 for f in alkis]
    for geom, inhalt, pt, min_pt, farbe, fett, immer in alle:
        # nur der sichtbare Teil zählt – sonst landet die Beschriftung großer Flurstücke außerhalb des Rahmens
        poly = max(polygone(geom.intersection(sichtbar)), key=lambda p: p.area, default=None)
        if poly is None or not inhalt.strip():
            continue
        flaeche_mm = affine_transform(poly, r.trafo)
        p = polylabel(flaeche_mm, tolerance=0.3)
        verfuegbar = max(_breite_an(flaeche_mm, p) - 1.5, 8.0)
        zeilen, groesse, passt = beschriftung_zeilen(inhalt, pt, verfuegbar, fett, min_pt)
        hoehe = len(zeilen) * groesse * PT * ZEILE
        gesetzt = None
        for dy in (0, -1.6, 1.6, -3.2, 3.2) if passt else (0,):
            b = Beschriftung(zeilen, p.x, p.y + dy * hoehe, groesse, farbe, fett)
            k = b.kasten()
            innen = k[0] >= rahmen[0] and k[1] >= rahmen[1] and k[2] <= rahmen[2] and k[3] <= rahmen[3]
            if innen and (not passt or flaeche_mm.contains(box(*k).centroid)) \
                    and not any(ueberlappt(k, o) for o in belegt):
                gesetzt = b
                break
        if gesetzt is None and immer:
            gesetzt = Beschriftung(zeilen, p.x, p.y, groesse, farbe, fett)
        if gesetzt is not None:
            belegt.append(gesetzt.kasten())
            teile.append(gesetzt.svg())
    if quellen:  # Quellenvermerk der Kartendienste, unten rechts im Kartenrahmen
        teile.append(f'<rect x="{qkasten[0]:.2f}" y="{qkasten[1]:.2f}" width="{qkasten[2] - qkasten[0]:.2f}" '
                     f'height="{qkasten[3] - qkasten[1]:.2f}" fill="white" fill-opacity="0.8"/>')
        teile.append(text(qkasten[2] - 0.6, qkasten[3] - 0.6, quellen, qpt, anker="end", farbe="rgb(40,40,40)"))
    return teile


def nordpfeil_svg(x: float, y: float) -> str:
    """Nordpfeil 11 × 16 mm, linke obere Ecke (x, y) – wie im Plugin."""
    nx, ny = x + 5.5, y
    return (f'<path d="M{nx:.2f} {ny:.2f} L{nx + 5.5:.2f} {ny + 16:.2f} L{nx:.2f} {ny + 12:.2f} Z" fill="black"/>'
            f'<path d="M{nx:.2f} {ny:.2f} L{nx - 5.5:.2f} {ny + 16:.2f} L{nx:.2f} {ny + 12:.2f} Z" fill="white" '
            'stroke="black" stroke-width="0.3" stroke-linejoin="round"/>')


def massstabsleiste_svg(x: float, y: float, massstab: int) -> str:
    """Zwei Segmente, Beschriftung darüber; `y` ist die Oberkante der Leiste."""
    seg_m = segment_laenge(massstab)
    seg_mm = seg_m * 1000.0 / massstab
    teile = [f'<rect x="{x + i * seg_mm:.2f}" y="{y:.2f}" width="{seg_mm:.2f}" height="1.5" '
             f'fill="{"black" if i == 0 else "white"}" stroke="black" stroke-width="0.2"/>' for i in range(2)]
    teile += [text(x + i * seg_mm, y - 0.9, fmt_zahl(seg_m * i), 6.5, anker="middle") for i in range(3)]
    teile.append(text(x + 2 * seg_mm + 1.8, y + 1.5, "m", 6.5))
    return "".join(teile)


def blatt_svg(db, plan: Plan, nr: int, ersteller: str, stichtag: date | None = None,
              flst_beschriften: bool = True) -> str:
    """`flst_beschriften=False` nur für den Bildvergleich ohne Flurstücksbeschriftung (#343)."""
    if not 1 <= nr <= len(plan.blaetter):
        raise HTTPException(404, f"Blatt {nr} gibt es nicht.")
    blatt = plan.blaetter[nr - 1]
    eintraege = [plan.eintraege[i] for i in blatt.indizes]
    lose = plan.inhalt == ld.PACHTFLAECHEN
    hoch = blatt.format == lb.HOCH
    page_b, page_h = (lb.A4_KURZ_MM, lb.A4_LANG_MM) if hoch else (lb.A4_LANG_MM, lb.A4_KURZ_MM)
    rb, rh = lb.kartenrahmen_mm(blatt.format)
    sf_b, sf_h = plan.schriftfeld_mm
    cx, cy = lb.kartenmitte(blatt, (sf_b, sf_h), uebersicht_mm=plan.uebersicht_mm)
    r = Kartenrahmen(cx, cy, rb, rh, blatt.massstab)
    teile = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{page_b}mm" height="{page_h}mm" '
             f'viewBox="0 0 {page_b} {page_h}">',
             f'<title>Lageplan zum Pachtvertrag {escape(plan.vertrag["vertragsnummer"])}</title>', r.clip_svg(),
             f'<rect width="{page_b}" height="{page_h}" fill="white"/>', '<g clip-path="url(#karte)">']

    # über den Flurstücken: Gliederung (nur „Flurstücke“), Umriss des Vertrags
    flaechen = []
    gliederung = _teilflaechen(db, plan.vertrag["id"]) if not lose else []
    for t in gliederung:
        stil = (f'fill="{ROT}" fill-opacity="0.18" stroke="{ROT}" stroke-width="0.35"' if t["eigen"]
                else 'fill="none" stroke="rgb(90,90,90)" stroke-width="0.25" stroke-dasharray="1.2 0.8"')
        flaechen.append(f'<path d="{pfad(r.mm(t["geom"]))}" {stil} fill-rule="evenodd"/>')
    flaechen.append(f'<g fill="none" stroke="{ROT}" stroke-width="{ld.RAHMEN_BREITE_MM}" stroke-linejoin="round">'
                    + "".join(f'<path d="{pfad(r.mm(e["geom"]))}"/>' for e in eintraege) + "</g>")

    # Beschriftung: Lose immer (wie „alle zeigen“ im Plugin), dann Gliederung, dann Flurstücke ohne Überdeckung
    sf_x, sf_y = page_b - lb.RAND_MM - sf_b, page_h - lb.RAND_MM - sf_h
    belegt = [(sf_x, sf_y, page_b, page_h)]
    if plan.uebersicht_mm and plan.gemarkung_bbox:
        belegt.append((0, page_h - lb.RAND_MM - plan.uebersicht_mm[1], lb.RAND_MM + plan.uebersicht_mm[0], page_h))
    kandidaten = []
    if lose:
        kandidaten += [(e["geom"], e["los"], 8.0, 6.0, "rgb(170,15,15)", True, True) for e in eintraege]
    kandidaten += [(t["geom"], t["bezeichnung"] or "", 7.0, 6.0, "rgb(60,60,60)", False, False) for t in gliederung]
    teile += kartenbild(db, r, plan.ebenen, plan.hinweis, flaechen, kandidaten, belegt, sf_x, flst_beschriften,
                        quelle_ab_x=lb.RAND_MM + plan.uebersicht_mm[0] if plan.uebersicht_mm and plan.gemarkung_bbox
                        else None, quelle_ueber_y=sf_y)
    teile.append("</g>")

    # Blattrand
    teile.append(r.rand_svg())
    teile.append(_uebersicht(db, plan, eintraege, page_h))
    teile.append(_schriftfeld(plan, blatt, nr, eintraege, ersteller, stichtag or date.today(), sf_x, sf_y, r.s))
    teile.append("</svg>")
    return "\n".join(t for t in teile if t)


def _uebersicht(db, plan: Plan, eintraege: list[dict], page_h: float) -> str:
    """Übersichtsfenster unten links (Issue #261): Gemarkungsumriss und rote Marker, ohne Text."""
    if not plan.uebersicht_mm or not plan.gemarkung_bbox:
        return ""
    try:
        umrisse = [wkt.loads(w) for w in ld.lade_gemarkung_umrisse(db, plan.gemarkungen)]
    except Exception:  # noqa: BLE001
        umrisse = []
    if not umrisse:
        return ""
    ub, uh = plan.uebersicht_mm
    ux, uy = lb.RAND_MM, page_h - lb.RAND_MM - uh
    pad = ld.UEBERSICHT_PAD_MM
    iw, ih = ub - 2 * pad, uh - 2 * pad
    g = plan.gemarkung_bbox
    f = min(iw / g.breite, ih / g.hoehe)
    ox = ux + pad + (iw - g.breite * f) / 2 - g.xmin * f
    oy = uy + pad + (ih - g.hoehe * f) / 2 + g.ymax * f
    teile = [f'<rect x="{ux}" y="{uy:.2f}" width="{ub:.2f}" height="{uh:.2f}" fill="white" stroke="black" '
             'stroke-width="0.4"/>']
    for u in umrisse:
        teile.append(f'<path d="{pfad(affine_transform(u, [f, 0, 0, -f, ox, oy]))}" fill="rgb(245,245,245)" '
                     'stroke="rgb(60,60,60)" stroke-width="0.3" stroke-linejoin="round"/>')
    for e in eintraege:
        p = e["geom"].representative_point()
        teile.append(f'<circle cx="{ox + p.x * f:.2f}" cy="{oy - p.y * f:.2f}" r="1.2" fill="{ROT}" '
                     'stroke="white" stroke-width="0.3"/>')
    return "".join(teile)


def _logo_svg(logo: dict, x: float, y: float, b: float, h: float) -> str:
    """Logo so groß wie möglich in den Rahmen, Seitenverhältnis bleibt, mittig."""
    f = min(b / logo["breite"], h / logo["hoehe"])
    lb_, lh = logo["breite"] * f, logo["hoehe"] * f
    daten = base64.b64encode(logo["daten"]).decode("ascii")
    return (f'<image x="{x + (b - lb_) / 2:.2f}" y="{y + (h - lh) / 2:.2f}" width="{lb_:.2f}" height="{lh:.2f}" '
            f'preserveAspectRatio="xMidYMid meet" href="data:{logo["mime"]};base64,{daten}"/>')


def _schriftfeld(plan: Plan, blatt: lb.Blatt, nr: int, eintraege: list[dict], ersteller: str, stichtag: date,
                 sx: float, sy_oben: float, s: float) -> str:
    sb, feld_h = plan.schriftfeld_mm
    logo_h = ld.LOGO_ZEILE_MM if plan.logo else 0.0
    sy = sy_oben + logo_h  # Oberkante des eigentlichen Schriftfelds
    pad = 3.0
    rand = 'fill="white" stroke="black" stroke-width="0.4"'
    teile = [f'<rect x="{sx:.2f}" y="{sy_oben:.2f}" width="{sb}" height="{feld_h}" {rand}/>']
    if plan.logo:
        teile.append(f'<rect x="{sx:.2f}" y="{sy_oben:.2f}" width="{sb}" height="{logo_h}" {rand}/>')
        teile.append(_logo_svg(plan.logo, sx + pad, sy_oben + ld.LOGO_LUFT_MM, sb - 2 * pad,
                               logo_h - 2 * ld.LOGO_LUFT_MM))
    # Nordpfeil links oben (11 × 16 mm wie im Plugin)
    teile.append(nordpfeil_svg(sx + pad, sy + pad))
    # Titel und Maßstab rechts daneben – ein langer Titel wird umgebrochen bzw. verkleinert
    tx = sx + pad + 14.0
    tb = sb - (tx - sx) - pad
    titel, tpt = umbrechen(f"Lageplan zum Pachtvertrag {plan.vertrag['vertragsnummer']}", 9.0, tb, True,
                           min_pt=7.0, max_zeilen=2, einzeilig_bis=8.0)
    teile.append(zeilen_svg(tx, sy + pad, titel, tpt, fett=True))
    teile.append(zeilen_svg(tx, sy + pad + 9.0, [f"Maßstab {ld.fmt_massstab(blatt.massstab)}"], 8.0))
    # Maßstabsleiste: zwei Segmente, Beschriftung darüber
    teile.append(massstabsleiste_svg(tx, sy + pad + 14.0 + 3.2, blatt.massstab))
    # Angaben
    v = plan.vertrag
    absaetze = [f"Gemarkung: {ld.gemarkungen_text(eintraege)}", ld.eintraege_text(eintraege),
                f"Pachtvertrag: {v['vertragsnummer']}" + (f" ({v['paechter_name']})" if v.get("paechter_name") else ""),
                f"Ersteller: {ersteller or '–'}",
                f"Datum: {stichtag.strftime('%d.%m.%Y')}"
                + (f"    Blatt {nr} von {len(plan.blaetter)}" if len(plan.blaetter) > 1 else "")]
    info_y = sy + pad + 22.0
    zeilen, pt = textblock([a for a in absaetze if a], 7.0, sb - 2 * pad, ld.SCHRIFTFELD_H_MM - 22.0 - 2 * pad, 5.5)
    teile.append(zeilen_svg(sx + pad, info_y, zeilen, pt))
    return "".join(teile)


# --------------------------------------------------------------------------------------------------------------
# Ausgabe
# --------------------------------------------------------------------------------------------------------------
def pdf(svgs: list[str]) -> bytes:
    """SVG-Blätter als PDF, je Blatt eine Seite in dessen Größe (Vektor, Schrift aus dem Container) – A4 wie A3."""
    seiten, groessen = [], {}
    for svg in svgs:
        m = re.search(r'width="([\d.]+)mm" height="([\d.]+)mm"', svg)
        b, h = float(m.group(1)), float(m.group(2))
        name = groessen.setdefault((b, h), f"s{len(groessen)}")
        daten = base64.b64encode(svg.encode("utf-8")).decode("ascii")
        seiten.append(f'<div class="{name}"><img style="width:{b}mm;height:{h}mm" '
                      f'src="data:image/svg+xml;base64,{daten}"></div>')
    regeln = "".join(f"@page {n} {{ size: {b}mm {h}mm; margin: 0 }} .{n} {{ page: {n} }} "
                     for (b, h), n in groessen.items())
    html = ("<html><head><style>" + regeln + "div { break-after: page } img { display: block } body { margin: 0 }"
            "</style></head><body>" + "".join(seiten) + "</body></html>")
    return html_zu_pdf(html)


def png(svg: str, dpi: int = 150) -> bytes:
    import pypdfium2 as pdfium

    puffer = io.BytesIO()
    pdfium.PdfDocument(pdf([svg]))[0].render(scale=dpi / 72).to_pil().save(puffer, format="PNG")
    return puffer.getvalue()


# --------------------------------------------------------------------------------------------------------------
# Schnittstelle
# --------------------------------------------------------------------------------------------------------------
def uebersicht(db, nummer: str, dienste: list[dict] | None = None) -> dict[str, Any]:
    """Was der Lageplan zeigen wird: Inhalt, Kartenebenen, Blätter, Ersteller und die abgelegten Lagepläne."""
    plan = plane(db, nummer, dienste=dienste)
    with db.get_cursor() as cur:
        cur.execute("""SELECT id, titel, dateiname, blatt_nr, blatt_anzahl, erstellt_am, ersteller
                       FROM pacht.dokument WHERE vertrag_id = %s AND dokument_art_code = 'LAGEPLAN' AND ist_aktiv
                       ORDER BY blatt_nr NULLS FIRST, id;""", (plan.vertrag["id"],))
        vorhanden = [dict(r) for r in cur.fetchall()]
    liste = ersteller_liste(db)
    eigen = next((x for x in liste if x["anmeldename"] and x["anmeldename"].lower() == db.benutzer.kennung.lower()), None)
    standard = eigen or next((x for x in liste if x["ist_standard"]), None)
    schluessel = "los" if plan.inhalt == ld.PACHTFLAECHEN else "flurstueck"
    return {
        "inhalt": plan.inhalt, "inhalt_text": ld.INHALT_TEXT[plan.inhalt], "logo": bool(plan.logo),
        "uebersicht": bool(plan.uebersicht_mm),
        "ebenen": [d.get("titel") or d["id"] for d in plan.ebenen], "hinweise": plan.hinweise,
        **ebenen_angebot(db, dienste),
        "blaetter": [{"nr": i, "format": b.format, "massstab": b.massstab, "massstab_text": ld.fmt_massstab(b.massstab),
                      "eintraege": [plan.eintraege[j]["los"] if schluessel == "los"
                                    else "Flst. " + ld.flurstueck_nr(plan.eintraege[j]) for j in b.indizes]}
                     for i, b in enumerate(plan.blaetter, start=1)],
        "ersteller": [{"id": x["id"], "text": ", ".join(y for y in (x["name"], x["dienststelle"]) if y)}
                      for x in liste],
        "ersteller_id": standard["id"] if standard else None,
        "ersteller_ersatz": db.benutzer.name or db.benutzer.kennung,
        "vorhanden": vorhanden,
    }


def blatt(db, nummer: str, nr: int, format_: str, ersteller_id: int | None, dienste: list[dict] | None = None,
          mit_ebenen: bool | list[str] = True) -> tuple[bytes, str, str, list[str]]:
    """Ein Blatt → (Daten, MIME, Dateiname, Hinweise)."""
    if format_ not in FORMATE:
        raise HTTPException(404, "Unbekanntes Format.")
    plan = plane(db, nummer, dienste=dienste, mit_ebenen=mit_ebenen)
    svg = blatt_svg(db, plan, nr, ersteller_text(db, ersteller_id))
    daten = svg.encode("utf-8") if format_ == "svg" else png(svg) if format_ == "png" else pdf([svg])
    name = f"Lageplan {plan.vertrag['vertragsnummer']}" + (f" Blatt {nr}" if len(plan.blaetter) > 1 else "")
    return daten, FORMATE[format_], f"{name}.{format_}", plan.hinweise


def alle_pdf(db, nummer: str, ersteller_id: int | None, dienste: list[dict] | None = None,
             mit_ebenen: bool | list[str] = True) -> tuple[bytes, str, list[str]]:
    plan = plane(db, nummer, dienste=dienste, mit_ebenen=mit_ebenen)
    e = ersteller_text(db, ersteller_id)
    return (pdf([blatt_svg(db, plan, i, e) for i in range(1, len(plan.blaetter) + 1)]),
            f"Lageplan {plan.vertrag['vertragsnummer']}.pdf", plan.hinweise)


def ablegen(db, nummer: str, ersteller_id: int | None, zuordnung: str, dienste: list[dict] | None = None,
            mit_ebenen: bool | list[str] = True, plan: Plan | None = None, svgs: list[str] | None = None) -> dict[str, Any]:
    """Alle Blätter als SVG der Dokumentart LAGEPLAN am Vertrag ablegen – ersetzt vorhandene Lagepläne (wie im
    Plugin, das sie so auch anzeigt und in den Vertragstext übernimmt). `plan` und `svgs`: schon gezeichnete
    Blätter (Serien-Lagepläne zeichnen jedes Blatt nur einmal)."""
    from .dokumente import WebStammdaten, _arbeitsplatzpfad

    plan = plan or plane(db, nummer, dienste=dienste, mit_ebenen=mit_ebenen)
    e = ersteller_text(db, ersteller_id)
    v, n = plan.vertrag, len(plan.blaetter)
    zeit = datetime.now().strftime("%Y%m%d-%H%M%S")
    docs = []
    for nr, b in enumerate(plan.blaetter, start=1):
        eintraege = [plan.eintraege[i] for i in b.indizes]
        docs.append({
            "titel": f"Lageplan {v['vertragsnummer']}" + (f" – Blatt {nr} von {n}" if n > 1 else ""),
            "dateiname": f"Lageplan_{safe_filename(v['vertragsnummer'])}{f'_Blatt{nr}' if n > 1 else ''}_{zeit}.svg",
            "mime_type": "image/svg+xml", "inhalt": (svgs[nr - 1] if svgs else blatt_svg(db, plan, nr, e)).encode("utf-8"),
            "blatt_nr": nr, "blatt_anzahl": n, "ersteller": e,
            "metadaten": {"format": b.format, "massstab": b.massstab, "inhalt": plan.inhalt, "renderer": "web",
                          "ebenen": [d["id"] for d in plan.ebenen],
                          **({"pachtflaechen": [x["id"] for x in eintraege]} if plan.inhalt == ld.PACHTFLAECHEN
                             else {"flurstuecke": [x["flurstueckskennzeichen"] for x in eintraege]})},
        })
    st = WebStammdaten(db, zuordnung)
    try:
        ids = DokumentService(db, st).replace_dokumente(v["id"], ld.DOKUMENT_ART, docs)
    except (ValueError, KeyError) as exc:
        raise schreiben.Unzulaessig(str(exc)) from exc
    for i in ids:
        _arbeitsplatzpfad(db, i, st)
    return {"dokumente": [{"id": i, "titel": d["titel"]} for i, d in zip(ids, docs)], "blaetter": n,
            "hinweise": plan.hinweise}
