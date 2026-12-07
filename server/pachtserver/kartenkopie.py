"""
Kartenkopie im Web (Phase 3.9, #341) – mit den Bausteinen des Lageplans, ohne QGIS.

Planung (Papier, Ausrichtung, Maßstab, Lage über bzw. neben dem Textblock), Einstellungen des Textblocks
(„kartenkopie.textblock“), Platzhalter und Texte sind die des Plugins (`core/kartenkopie.py`); hier entstehen nur die
Auswahl der Objekte und das Blatt:

- **Auswahl** aus einer Ansicht (Kartenfilter-Vorlage, wie in der Karte), optional nur im Kartenausschnitt, oder aus
  Verträgen (z. B. der gefilterten Vertragsliste); dargestellt werden Pachtflächen und/oder Flurstücke.
- **Blatt** als SVG in Papier-mm wie der Lageplan (`lageplan.kartenbild`): Kartenebenen aus den Stammdaten (Luftbild …),
  ALKIS-Flurstücke (beschriftet bis 1:5.000, in kleineren Maßstäben vereinfacht), rote Umrisse – jedes Objekt einzeln
  oder aneinanderliegende zusammengefasst (Shapely statt QGIS) –, Los-Bezeichnungen bis 1:10.000.
- **Textblock** unten rechts aus den Elementen der Stammdaten; Umbruch mit der echten Schriftbreite.
- **Ausgabe** als PDF, PNG (Auflösung aus den Stammdaten) und SVG wie im Plugin, Vorschau als PNG.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from html import escape
from typing import Any

from fastapi import HTTPException
from shapely import wkt
from shapely.ops import unary_union

from pachtkern import kartenkopie as kk
from pachtkern.dokumente import StammdatenService

from . import karte, schreiben
from . import lageplan as lp

#: so viele Objekte höchstens (Schutz vor „alle Flurstücke der Kommune“ als Versehen)
MAX_OBJEKTE = 20000
AUSRICHTUNGEN = ("auto", kk.HOCH, kk.QUER)
FORMATE = {"pdf": "application/pdf", "png": "image/png", "svg": "image/svg+xml"}


# --------------------------------------------------------------------------------------------------------------
# Einstellungen (Stammdaten → Kartenkopie, gemeinsam mit dem Plugin)
# --------------------------------------------------------------------------------------------------------------
def einstellungen(db) -> dict[str, Any]:
    return kk.lese_einstellungen(StammdatenService(db))


def stammdaten(db) -> dict[str, Any]:
    """Einstellungen mit allem, was die Pflegeseite braucht (Elementarten, Platzhalter, Vorgaben)."""
    return {**einstellungen(db),
            "elementarten": [{"typ": t, "text": x} for t, x in kk.ELEMENT_TEXT.items()],
            "mit_text": list(kk.MIT_TEXT), "platzhalter": [{"name": k, "text": v} for k, v in kk.PLATZHALTER.items()],
            "papiere": list(kk.PAPIER_MM), "umrisse": [{"code": c, "text": t} for c, t in kk.UMRISS_TEXT.items()],
            "standard": kk.bereinigt(None)}


def stammdaten_speichern(db, daten: dict) -> dict[str, Any]:
    if not isinstance(daten, dict) or not isinstance(daten.get("elemente"), list):
        raise schreiben.Unzulaessig("Die Elemente des Textblocks fehlen.")
    try:
        kk.speichere_einstellungen(StammdatenService(db), daten)
    except (TypeError, ValueError) as exc:
        raise schreiben.Unzulaessig(f"Die Einstellungen sind unvollständig: {exc}") from exc
    return stammdaten(db)


# --------------------------------------------------------------------------------------------------------------
# Auswahl
# --------------------------------------------------------------------------------------------------------------
@dataclass
class Anfrage:
    """Was die Oberfläche schickt."""
    ansicht: int | None = None
    bbox: list[float] | None = None
    vertraege: list[str] | None = None
    #: Filter der Vertragsliste {suche, status, filter} – der Server löst ihn in alle Treffer auf (nicht nur eine Seite)
    liste: dict | None = None
    pachtflaechen: bool = True
    flurstuecke: bool = False
    papier: str | None = None
    ausrichtung: str = "auto"
    umriss: str | None = None
    titel: str | None = None
    ersteller_id: int | None = None
    beschriften: bool = True
    #: True – Vorgabe aus den Stammdaten, False – keine, Liste – genau diese Dienste (#423)
    ebenen: bool | list[str] = True

    @classmethod
    def aus(cls, d: dict) -> "Anfrage":
        if not isinstance(d, dict):
            raise schreiben.Unzulaessig("Die Angaben zur Kartenkopie fehlen.")
        try:
            a = cls(ansicht=int(d["ansicht"]) if d.get("ansicht") else None,
                    bbox=[float(x) for x in d["bbox"]] if d.get("bbox") else None,
                    vertraege=[str(x) for x in d["vertraege"]][:5000] if d.get("vertraege") is not None else None,
                    liste={k: str(d["liste"].get(k) or "") for k in ("suche", "status", "filter", "ansicht", "raum")}
                    if isinstance(d.get("liste"), dict) else None,
                    pachtflaechen=bool(d.get("pachtflaechen", True)), flurstuecke=bool(d.get("flurstuecke", False)),
                    papier=d.get("papier") or None, ausrichtung=d.get("ausrichtung") or "auto",
                    umriss=d.get("umriss") or None, titel=d.get("titel"),
                    ersteller_id=int(d["ersteller_id"]) if d.get("ersteller_id") else None,
                    beschriften=bool(d.get("beschriften", True)),
                    ebenen=[str(x) for x in d["ebenen"]][:20] if isinstance(d.get("ebenen"), list)
                    else bool(d.get("ebenen", True)))
        except (TypeError, ValueError, KeyError) as exc:
            raise schreiben.Unzulaessig("Die Angaben zur Kartenkopie sind unvollständig.") from exc
        if a.bbox is not None and (len(a.bbox) != 4 or a.bbox[0] >= a.bbox[2] or a.bbox[1] >= a.bbox[3]):
            raise schreiben.Unzulaessig("Der Kartenausschnitt ist ungültig.")
        if a.papier is not None and a.papier not in kk.PAPIER_MM:
            raise schreiben.Unzulaessig("Unbekanntes Papierformat.")
        if a.ausrichtung not in AUSRICHTUNGEN:
            raise schreiben.Unzulaessig("Unbekannte Ausrichtung.")
        if a.umriss is not None and a.umriss not in kk.UMRISS_TEXT:
            raise schreiben.Unzulaessig("Unbekannte Art des Umrisses.")
        if not (a.pachtflaechen or a.flurstuecke):
            raise schreiben.Unzulaessig("Bitte Pachtflächen und/oder Flurstücke wählen.")
        return a


def _ansicht_name(db, ansicht_id: int) -> str:
    with db.get_cursor() as cur:
        cur.execute("SELECT name FROM pacht.alkis_filter_preset WHERE id = %s;", (ansicht_id,))
        r = cur.fetchone()
    return r["name"] if r else "Ansicht"


def liste_aufloesen(db, liste: dict) -> tuple[list[str], str]:
    """Alle Vertragsnummern der gefilterten Vertragsliste und eine Beschreibung des Filters."""
    from . import vertraege as vd

    from . import ansichten, raeumliche_abfrage

    filter_ = liste.get("filter") or "alle"
    ansicht = int(liste["ansicht"]) if str(liste.get("ansicht") or "").isdigit() else None
    nur = ansichten.vertrag_ids(db, ansicht)  # Ansicht der Liste (#372)
    raum = raeumliche_abfrage.aus_text(liste["raum"]) if liste.get("raum") else None  # räumliche Abfrage (#373)
    if raum is not None:
        im_raum = raeumliche_abfrage.vertrag_ids(db, liste["raum"]) or set()
        nur = im_raum if nur is None else nur & im_raum
    nummern, seite = [], 1
    while True:
        erg = vd.vertragsliste(db, liste.get("suche") or "", liste.get("status") or "", filter_, "standard", seite, 500,
                               nur=nur)
        nummern += [v["vertragsnummer"] for v in erg["eintraege"]]
        if seite >= erg["seiten"]:
            break
        seite += 1
    teile = [f"Suche „{liste['suche']}“"] if liste.get("suche") else []
    teile += [f"Status {liste['status']}"] if liste.get("status") else []
    teile += [vd.FILTER[filter_][0]] if filter_ != "alle" else []
    if ansicht:
        with db.get_cursor() as cur:
            cur.execute("SELECT name FROM pacht.alkis_filter_preset WHERE id = %s;", (ansicht,))
            r = cur.fetchone()
        teile += [f"Ansicht „{r['name']}“"] if r else []
    if raum is not None:
        teile += [f"Lage: {raeumliche_abfrage.beschreibung(db, raum)}"]
    return nummern, "Vertragsliste" + (f" ({', '.join(teile)})" if teile else "")


def bedingungen(db, a: Anfrage) -> tuple[str, str, str]:
    """(Bedingung Flurstücke auf v_alkis_flurstuecke_aktuell, Bedingung Pachtflächen auf pacht.pacht_flaeche,
    Beschreibung der Auswahl für {filter})."""
    listentext = None
    if a.liste is not None:
        a.vertraege, listentext = liste_aufloesen(db, a.liste)
    flst, pacht = karte.ansicht_sql(db, a.ansicht)  # 404/422 bei unbekannter bzw. nur-SQL-Ansicht
    f_teile, p_teile = [flst] if flst else [], ["aktiv = true"] + ([pacht] if pacht else [])
    text = [_ansicht_name(db, a.ansicht) if a.ansicht else "alle"]
    with db.get_cursor() as cur:
        if a.bbox:
            env = cur.mogrify("ST_MakeEnvelope(%s, %s, %s, %s, 25832)", a.bbox).decode()
            f_teile.append(f"wkb_geometry && {env}")
            p_teile.append(f"geom && {env}")
            text.append("im Kartenausschnitt")
        if a.vertraege is not None:
            nummern = cur.mogrify("%s", (list(dict.fromkeys(a.vertraege)) or [""],)).decode()
            p_teile.append(f"vertrag_id IN (SELECT id FROM pacht.vertrag WHERE vertragsnummer = ANY({nummern}))")
            f_teile.append("gml_id IN (SELECT r.alkis_gml_id FROM pacht.pacht_flurstueck_ref r "
                           "JOIN pacht.pacht_flaeche pf ON pf.id = r.pacht_flaeche_id "
                           "JOIN pacht.vertrag v ON v.id = pf.vertrag_id "
                           f"WHERE r.status_zuordnung = 'AKTIV' AND pf.aktiv AND v.vertragsnummer = ANY({nummern}))")
            nummern_liste = sorted(set(a.vertraege))
            n = len(nummern_liste)
            vertraege = listentext or f"{n} Vertr{'ag' if n == 1 else 'äge'}" + (
                f" ({', '.join(nummern_liste[:3])}{' …' if n > 3 else ''})" if n else "")
            text = [vertraege] + text[1:] if not a.ansicht else text + [vertraege]
    return " AND ".join(f"({t})" for t in f_teile), " AND ".join(f"({t})" for t in p_teile), " · ".join(text)


def auswahl(db, a: Anfrage) -> tuple[kk.Auswahl, str]:
    flst, pacht, text = bedingungen(db, a)
    # Zählen vor dem Laden: nicht versehentlich alle Flurstücke der Kommune holen
    with db.get_cursor() as cur:
        anzahl = 0
        if a.flurstuecke:
            cur.execute("SELECT count(*) AS n FROM public.v_alkis_flurstuecke_aktuell"
                        + (f" WHERE {flst}" if flst else "") + ";")
            anzahl += cur.fetchone()["n"]
        if a.pachtflaechen:
            cur.execute(f"SELECT count(*) AS n FROM pacht.pacht_flaeche WHERE {pacht} AND geom IS NOT NULL;")
            anzahl += cur.fetchone()["n"]
    if anzahl > MAX_OBJEKTE:
        raise schreiben.Unzulaessig(f"Die Auswahl umfasst {anzahl:,} Objekte – höchstens {MAX_OBJEKTE:,} gehen auf eine "
                                    "Kartenkopie. Bitte eine Ansicht oder einen Kartenausschnitt wählen."
                                    .replace(",", "."))
    return kk.lade_auswahl(db, flst if a.flurstuecke else None, pacht if a.pachtflaechen else None), text


def gruppen(objekte: list[dict]) -> list:
    """Zusammenhängende Gruppen (Abstand höchstens TOLERANZ_M) als Shapely-Flächen – wie kk.gruppen im Plugin."""
    geos = []
    for o in objekte:
        try:
            g = wkt.loads(o.get("wkt") or "")
        except Exception:  # noqa: BLE001
            continue
        if not g.is_empty:
            geos.append(g.buffer(kk.TOLERANZ_M / 2.0, quad_segs=2))
    if not geos:
        return []
    return [t.buffer(-kk.TOLERANZ_M / 2.0, quad_segs=2) for t in lp.polygone(unary_union(geos))]


def umrisse(objekte: list[dict], modus: str) -> list[dict]:
    """Zu umrandende Flächen (Geometrie, Beschriftung)."""
    if modus == kk.EINZELN:
        return [{"geom": wkt.loads(o["wkt"]), "los": o.get("los") or ""} for o in objekte if o.get("wkt")]
    return [{"geom": g, "los": ""} for g in gruppen(objekte)]


# --------------------------------------------------------------------------------------------------------------
# Planung
# --------------------------------------------------------------------------------------------------------------
@dataclass
class Kopie:
    auswahl: kk.Auswahl
    blatt: kk.Blatt
    bausteine: list[kk.Baustein]
    umrisse: list[dict]
    beschriften: bool
    filter_text: str
    ersteller: str
    logo: dict | None
    ebenen: list[dict] = field(default_factory=list)
    hinweise: list[str] = field(default_factory=list)
    gruppen: int = 0
    png_dpi: int = 300

    def hinweis(self, text: str) -> None:
        if text not in self.hinweise:
            self.hinweise.append(text)


def bausteine(elemente: list[dict], werte: dict, a: kk.Auswahl, breite_mm: float, mit_logo: bool) -> list[kk.Baustein]:
    """Wie kk.textblock, aber umbrochen mit der echten Schriftbreite (DejaVu Sans) statt geschätzt."""
    innen = breite_mm - 2 * kk.PAD_MM
    erg = []

    def zeilen_von(text: str, pt: float, fett: bool) -> list[str]:
        return lp.umbrechen(text, pt, innen, fett, max_zeilen=200)[0]

    for e in elemente:
        if not e.get("an"):
            continue
        typ = e["typ"]
        if typ == kk.LOGO:
            if mit_logo:
                erg.append(kk.Baustein(kk.LOGO, kk.LOGO_H_MM))
        elif typ == kk.KARTE:
            erg.append(kk.Baustein(kk.KARTE, kk.KARTE_H_MM))
        elif typ in kk.MIT_TEXT:
            t = kk.text_ersetzen(e.get("text") or "", werte).strip()
            if t:
                pt = kk.SCHRIFT[typ]
                z = zeilen_von(t, pt, typ == kk.TITEL)
                erg.append(kk.Baustein(typ, len(z) * pt * lp.PT * lp.ZEILE + 0.8, z, pt))
        elif typ == kk.OBJEKTE:
            pt = kk.SCHRIFT[kk.OBJEKTE]
            z = []
            for zeile in kk.objekt_zeilen(a, int(e.get("zeilen") or 6)):
                z += zeilen_von(zeile, pt, False)
            if z:
                erg.append(kk.Baustein(kk.OBJEKTE, len(z) * pt * lp.PT * lp.ZEILE + 0.8, z, pt))
    return erg


def plane(db, anfrage: Anfrage, dienste: list[dict] | None = None, stichtag: date | None = None) -> Kopie:
    e = einstellungen(db)
    a, filter_text = auswahl(db, anfrage)
    if not a.anzahl or a.bbox is None:
        raise schreiben.Unzulaessig("Die Auswahl enthält keine Pachtflächen bzw. Flurstücke.")
    stichtag = stichtag or date.today()
    papier = anfrage.papier or e["papier"]
    modus = anfrage.umriss or e["umriss"]
    ersteller = lp.ersteller_text(db, anfrage.ersteller_id)
    logo = lp.logo_lesen(db)
    elemente = [dict(x) for x in e["elemente"]]
    if anfrage.titel is not None:
        for x in elemente:
            if x["typ"] == kk.TITEL:
                x["text"] = anfrage.titel
                break
    breite = kk.TEXTBLOCK_B_MM[papier]

    def tb(_ausrichtung: str, blatt: kk.Blatt | None = None) -> tuple[float, float]:
        return breite, kk.textblock_hoehe(bausteine(elemente, kk.werte(a, blatt, filter_text, ersteller, stichtag), a,
                                                    breite, bool(logo)))

    if anfrage.ausrichtung == "auto":
        blatt = kk.plane(a.bbox, papier, tb)
    else:
        tbm = tb(anfrage.ausrichtung)
        exakt = kk.massstab_exakt(a.bbox.breite, a.bbox.hoehe, papier, anfrage.ausrichtung, tbm)
        blatt = kk.Blatt(papier, anfrage.ausrichtung, kk.runde_massstab(exakt), a.bbox, tbm)
    teile = bausteine(elemente, kk.werte(a, blatt, filter_text, ersteller, stichtag), a, breite, bool(logo))
    blatt.textblock_mm = (breite, kk.textblock_hoehe(teile))
    n_gruppen = len(gruppen(a.alle)) if a.anzahl <= kk.VIELE_OBJEKTE else a.anzahl
    kopie = Kopie(a, blatt, teile, umrisse(a.alle, modus if n_gruppen < a.anzahl else kk.EINZELN),
                  anfrage.beschriften, filter_text, ersteller, logo, gruppen=n_gruppen, png_dpi=e["png_dpi"])
    if anfrage.ebenen is not False:
        kopie.ebenen = lp.druck_ebenen(db, dienste, None if anfrage.ebenen is True else anfrage.ebenen, kopie.hinweis)
    return kopie


# --------------------------------------------------------------------------------------------------------------
# Blatt
# --------------------------------------------------------------------------------------------------------------
def svg(db, k: Kopie) -> str:
    b = k.blatt
    page_b, page_h = kk.seite_mm(b.papier, b.ausrichtung)
    rb, rh = kk.kartenrahmen_mm(b.papier, b.ausrichtung)
    cx, cy = kk.kartenmitte(b)
    r = lp.Kartenrahmen(cx, cy, rb, rh, b.massstab, rand=kk.RAND_MM)
    sb, sh = b.textblock_mm
    sx, sy = page_b - kk.RAND_MM - sb, page_h - kk.RAND_MM - sh
    los_beschriften = k.beschriften and b.massstab <= kk.MAX_LOS_BESCHRIFTUNG
    flst_beschriften = b.massstab <= kk.MAX_FLST_BESCHRIFTUNG
    # in kleinen Maßstäben die Flurstücke vereinfachen (0,1 mm auf dem Papier) – sonst wird das Blatt riesig
    alkis = lp._alkis(db, r.welt, b.massstab * 0.0001 if b.massstab > kk.MAX_FLST_BESCHRIFTUNG else 0.0)

    teile = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{page_b}mm" height="{page_h}mm" '
             f'viewBox="0 0 {page_b} {page_h}">', f"<title>Kartenkopie – {escape(k.filter_text)}</title>",
             r.clip_svg(), f'<rect width="{page_b}" height="{page_h}" fill="white"/>', '<g clip-path="url(#karte)">']
    flaechen = [f'<g fill="none" stroke="{lp.ROT}" stroke-width="{lp.ld.RAHMEN_BREITE_MM}" stroke-linejoin="round">'
                + "".join(f'<path d="{lp.pfad(r.mm(u["geom"]))}"/>' for u in k.umrisse) + "</g>"]
    kandidaten = ([(u["geom"], u["los"], 8.0, 6.0, "rgb(170,15,15)", True, True) for u in k.umrisse if u["los"]]
                  if los_beschriften else [])
    belegt = [(sx, sy, page_b, page_h)] if k.bausteine else []
    teile += lp.kartenbild(db, r, k.ebenen, k.hinweis, flaechen, kandidaten, belegt,
                           sx if k.bausteine else page_b - kk.RAND_MM, flst_beschriften, "Die Kartenkopie", alkis,
                           quelle_ueber_y=sy if k.bausteine else None)
    teile.append("</g>")
    teile.append(r.rand_svg())
    if k.bausteine:
        teile.append(_textblock(k, sx, sy))
    teile.append("</svg>")
    return "\n".join(t for t in teile if t)


def _textblock(k: Kopie, sx: float, sy: float) -> str:
    b = k.blatt
    sb, sh = b.textblock_mm
    teile = [f'<rect x="{sx:.2f}" y="{sy:.2f}" width="{sb}" height="{sh:.2f}" fill="white" stroke="black" '
             'stroke-width="0.4"/>']
    y = sy + kk.PAD_MM
    innen = sb - 2 * kk.PAD_MM
    x = sx + kk.PAD_MM
    for t in k.bausteine:
        if t.typ == kk.LOGO and k.logo:
            teile.append(lp._logo_svg(k.logo, x, y, innen, t.hoehe_mm - 2.0))
        elif t.typ == kk.KARTE:
            teile.append(lp.nordpfeil_svg(x, y))
            tx = x + 14.0
            zeile, pt = lp.umbrechen(f"Maßstab {kk.fmt_massstab(b.massstab)}  ·  {b.format_text}", 8.0,
                                     sb - (tx - sx) - kk.PAD_MM, True, min_pt=6.5, max_zeilen=1)
            teile.append(lp.zeilen_svg(tx, y, zeile, pt, fett=True))
            teile.append(lp.massstabsleiste_svg(tx, y + 10.0, b.massstab))
        else:
            teile.append(lp.zeilen_svg(x, y + 0.4, t.zeilen, t.pt, fett=t.typ == kk.TITEL))
        y += t.hoehe_mm
    return "".join(teile)


# --------------------------------------------------------------------------------------------------------------
# Schnittstelle
# --------------------------------------------------------------------------------------------------------------
def vorgaben(db, dienste: list[dict] | None = None) -> dict[str, Any]:
    """Was der Dialog braucht: Ansichten, Ersteller, Vorgaben aus den Stammdaten, Kartenebenen."""
    e = einstellungen(db)
    titel = next((x.get("text") or "" for x in e["elemente"] if x["typ"] == kk.TITEL), "")
    liste = lp.ersteller_liste(db)
    eigen = next((x for x in liste if x["anmeldename"] and x["anmeldename"].lower() == db.benutzer.kennung.lower()), None)
    standard = eigen or next((x for x in liste if x["ist_standard"]), None)
    return {"ansichten": karte.ansichten(db), "papier": e["papier"], "umriss": e["umriss"], "png_dpi": e["png_dpi"],
            "titel": titel, "papiere": list(kk.PAPIER_MM),
            "umrisse": [{"code": c, "text": t} for c, t in kk.UMRISS_TEXT.items()],
            "ersteller": [{"id": x["id"], "text": ", ".join(y for y in (x["name"], x["dienststelle"]) if y)}
                          for x in liste],
            "ersteller_id": standard["id"] if standard else None,
            "ersteller_ersatz": db.benutzer.name or db.benutzer.kennung,
            "max_los_beschriftung": kk.fmt_massstab(kk.MAX_LOS_BESCHRIFTUNG), **lp.ebenen_angebot(db, dienste)}


def info(db, anfrage: Anfrage, dienste: list[dict] | None) -> dict[str, Any]:
    """Planung ohne Bild: Anzahl, Gruppen, Format und Maßstab (für die Angaben neben der Vorschau)."""
    k = plane(db, anfrage, dienste)
    return {"inhalt": kk.inhalt_text(k.auswahl), "anzahl": k.auswahl.anzahl, "gruppen": k.gruppen,
            "format": k.blatt.format_text, "massstab": k.blatt.massstab,
            "massstab_text": kk.fmt_massstab(k.blatt.massstab), "filter": k.filter_text,
            "ebenen": [d.get("titel") or d["id"] for d in k.ebenen],
            "los_beschriftet": k.beschriften and k.blatt.massstab <= kk.MAX_LOS_BESCHRIFTUNG}


def datei(db, anfrage: Anfrage, format_: str, dienste: list[dict] | None,
          vorschau: bool = False) -> tuple[bytes, str, str, list[str]]:
    """Kartenkopie → (Daten, MIME, Dateiname, Hinweise). `vorschau`: PNG mit geringer Auflösung."""
    if format_ not in FORMATE:
        raise HTTPException(404, "Unbekanntes Format.")
    k = plane(db, anfrage, dienste)
    s = svg(db, k)
    if format_ == "pdf":
        daten = lp.pdf([s])
    elif format_ == "svg":
        daten = s.encode("utf-8")
    else:
        dpi = (80 if k.blatt.papier == kk.A4 else 60) if vorschau else k.png_dpi
        daten = lp.png(s, dpi)
    return daten, FORMATE[format_], f"Kartenkopie_{date.today():%Y-%m-%d}.{format_}", k.hinweise

