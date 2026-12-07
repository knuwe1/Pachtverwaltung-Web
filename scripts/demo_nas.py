#!/usr/bin/env python3
"""
Erfundene ALKIS-NAS-Dateien für Tests des ALKIS-Imports (#369) aus dem Demobestand Musterstadt (nur lesend):

    POSTGRES_HOST=localhost POSTGRES_PORT=55436 POSTGRES_DB=kommunal_pacht POSTGRES_USER=pacht_admin \\
        POSTGRES_PASSWORD=pacht_geheim python3 scripts/demo_nas.py server/tests/daten

- alkis_musterstadt.xml: der aktuelle Stand (Gemarkung, Flurstücke, Buchungen, Eigentümer, Nutzung)
- alkis_musterstadt_fortfuehrung.xml: dazu eine Fortführung – Flst. 102 in 102/1 (Süd) und 102/2 (Nord) geteilt,
  Flst. 104 mit neuer Nordgrenze als Kreisbogen (gml:Arc) und neuem Stand

Nur Demodaten; keine echten Flurstücke oder Personen.
"""
import os
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import psycopg2
import psycopg2.extras

NAS = "http://www.adv-online.de/namespaces/adv/gid/7.1"
GML = "http://www.opengis.net/gml/3.2"
XLINK = "http://www.w3.org/1999/xlink"
ET.register_namespace("", NAS)
ET.register_namespace("gml", GML)
ET.register_namespace("xlink", XLINK)
FORTGEFUEHRT = "2026-11-01T00:00:00Z"


def n(eltern, tag, text=None, **attr):
    e = ET.SubElement(eltern, f"{{{NAS}}}{tag}", {k.replace("__", ":"): v for k, v in attr.items()})
    if text is not None:
        e.text = str(text)
    return e


def objekt(wurzel, art, gml_id, beginnt):
    member = ET.SubElement(wurzel, f"{{{NAS}}}enthaelt")
    e = ET.SubElement(member, f"{{{NAS}}}{art}", {f"{{{GML}}}id": gml_id})
    lz = n(n(e, "lebenszeitintervall"), "AA_Lebenszeitintervall")
    n(lz, "beginnt", beginnt)
    return e


def verweis(e, tag, ziel):
    ET.SubElement(e, f"{{{NAS}}}{tag}", {f"{{{XLINK}}}href": f"urn:adv:oid:{ziel}"})


def flaeche(e, ringe):
    """ringe: [[segment, …], …]; segment = ("linie", [(x, y), …]) oder ("bogen", [p0, p1, p2])"""
    pos = n(e, "position")
    surface = ET.SubElement(pos, f"{{{GML}}}Surface", {"srsName": "urn:adv:crs:ETRS89_UTM32", f"{{{GML}}}id": f"{e.get(f'{{{GML}}}id')}_G"})
    patch = ET.SubElement(ET.SubElement(surface, f"{{{GML}}}patches"), f"{{{GML}}}PolygonPatch")
    for nr, ring in enumerate(ringe):
        huelle = ET.SubElement(patch, f"{{{GML}}}{'exterior' if nr == 0 else 'interior'}")
        segmente = ET.SubElement(ET.SubElement(ET.SubElement(ET.SubElement(huelle, f"{{{GML}}}Ring"),
                                                             f"{{{GML}}}curveMember"), f"{{{GML}}}Curve"), f"{{{GML}}}segments")
        for art, punkte in ring:
            seg = ET.SubElement(segmente, f"{{{GML}}}{'LineStringSegment' if art == 'linie' else 'Arc'}",
                                {"interpolation": "linear" if art == "linie" else "circularArc3Points"})
            ET.SubElement(seg, f"{{{GML}}}posList").text = " ".join(f"{x:.3f} {y:.3f}" for x, y in punkte)


def rechteck(x1, y1, x2, y2):
    return [[("linie", [(x1, y1), (x2, y1), (x2, y2), (x1, y2), (x1, y1)])]]


def ringe_aus_wkt(wkt: str):
    """MULTIPOLYGON mit einem Polygon ohne Löcher (Demobestand) → Ring aus einer Linie."""
    innen = wkt[wkt.index("(((") + 3:wkt.index(")))")]
    return [[("linie", [tuple(float(v) for v in p.split()) for p in innen.split(",")])]]


def flurstueck(wurzel, f, ringe, beginnt=None, gml_id=None, nenner=None, kennzeichen=None, flaeche_m2=None):
    e = objekt(wurzel, "AX_Flurstueck", gml_id or f["gml_id"], beginnt or f["beginnt"])
    schluessel = n(n(e, "gemarkung"), "AX_Gemarkung_Schluessel")
    n(schluessel, "land", f["land"])
    n(schluessel, "gemarkungsnummer", f["gemarkungsnummer"])
    n(e, "flurnummer", f["flurnummer"])
    nummer = n(n(e, "flurstuecksnummer"), "AX_Flurstuecksnummer")
    n(nummer, "zaehler", f["zaehler"])
    if nenner or f["nenner"]:
        n(nummer, "nenner", nenner or f["nenner"])
    n(e, "flurstueckskennzeichen", kennzeichen or f["flurstueckskennzeichen"])
    n(e, "amtlicheFlaeche", f"{flaeche_m2 or f['amtlicheflaeche']:g}", uom="m2")
    n(e, "zeitpunktDerEntstehung", (beginnt or f["beginnt"])[:10])
    verweis(e, "istGebucht", f["istgebucht"])
    flaeche(e, ringe)


def datei(cur, fortfuehrung: bool) -> ET.ElementTree:
    wurzel = ET.Element(f"{{{NAS}}}AX_Bestandsdatenauszug")
    cur.execute("SELECT * FROM public.ax_gemarkung WHERE endet IS NULL;")
    for g in cur.fetchall():
        e = objekt(wurzel, "AX_Gemarkung", g["gml_id"], g["beginnt"] or "2010-01-01T00:00:00Z")
        s = n(n(e, "schluessel"), "AX_Gemarkung_Schluessel")
        n(s, "land", g["land"])
        n(s, "gemarkungsnummer", g["gemarkungsnummer"])
        n(e, "bezeichnung", g["bezeichnung"])
    cur.execute("SELECT * FROM public.ax_buchungsblatt WHERE endet IS NULL;")
    for b in cur.fetchall():
        e = objekt(wurzel, "AX_Buchungsblatt", b["gml_id"], b["beginnt"])
        n(e, "buchungsblattkennzeichen", b["buchungsblattkennzeichen"])
        n(e, "blattart", b["blattart"])
    cur.execute("SELECT * FROM public.ax_buchungsstelle WHERE endet IS NULL;")
    for b in cur.fetchall():
        e = objekt(wurzel, "AX_Buchungsstelle", b["gml_id"], b["beginnt"])
        n(e, "buchungsart", b["buchungsart"])
        n(e, "laufendeNummer", b["laufendenummer"])
        verweis(e, "istBestandteilVon", b["istbestandteilvon"])
    cur.execute("SELECT * FROM public.ax_person WHERE endet IS NULL;")
    for p in cur.fetchall():
        e = objekt(wurzel, "AX_Person", p["gml_id"], p["beginnt"])
        n(e, "nachnameOderFirma", p["nachnameoderfirma"])
        if p["vorname"]:
            n(e, "vorname", p["vorname"])
    cur.execute("SELECT * FROM public.ax_namensnummer WHERE endet IS NULL;")
    for x in cur.fetchall():
        e = objekt(wurzel, "AX_Namensnummer", x["gml_id"], x["beginnt"])
        if x["laufendenummernachdin1421"]:
            n(e, "laufendeNummerNachDIN1421", x["laufendenummernachdin1421"])
        verweis(e, "istBestandteilVon", x["istbestandteilvon"])
        verweis(e, "benennt", x["benennt"])
    cur.execute("SELECT *, ST_AsText(wkb_geometry) AS wkt FROM public.ax_flurstueck WHERE endet IS NULL ORDER BY gml_id;")
    for f in cur.fetchall():
        if fortfuehrung and f["zaehler"] == 102:
            kz = f["flurstueckskennzeichen"]
            flurstueck(wurzel, f, rechteck(405200, 5755000, 405400, 5755120), FORTGEFUEHRT, "DEALKS0000001021", 1,
                       kz[:14] + "0001__", 24000)
            flurstueck(wurzel, f, rechteck(405200, 5755120, 405400, 5755200), FORTGEFUEHRT, "DEALKS0000001022", 2,
                       kz[:14] + "0002__", 16000)
        elif fortfuehrung and f["zaehler"] == 104:
            # Nordgrenze als flacher Kreisbogen (Stich 6 m) – neuer Stand
            ring = [("linie", [(405000, 5755300), (405000, 5755150), (405150, 5755150), (405150, 5755300)]),
                    ("bogen", [(405150, 5755300), (405075, 5755306), (405000, 5755300)])]
            flurstueck(wurzel, f, [ring], FORTGEFUEHRT, flaeche_m2=23100)
        else:
            flurstueck(wurzel, f, ringe_aus_wkt(f["wkt"]))
    cur.execute("SELECT *, ST_AsText(wkb_geometry) AS wkt FROM public.ax_landwirtschaft WHERE endet IS NULL ORDER BY gml_id;")
    for lw in cur.fetchall():
        e = objekt(wurzel, "AX_Landwirtschaft", lw["gml_id"], lw["beginnt"] or "2018-01-01T00:00:00Z")
        n(e, "vegetationsmerkmal", lw["vegetationsmerkmal"])
        if lw["name"]:
            n(e, "name", lw["name"])
        flaeche(e, ringe_aus_wkt(lw["wkt"]))
    ET.indent(wurzel)
    return ET.ElementTree(wurzel)


def main(ziel: str) -> None:
    conn = psycopg2.connect(host=os.environ.get("POSTGRES_HOST", "localhost"), port=os.environ.get("POSTGRES_PORT", "55436"),
                            dbname=os.environ.get("POSTGRES_DB", "kommunal_pacht"), user=os.environ.get("POSTGRES_USER", "pacht_admin"),
                            password=os.environ.get("POSTGRES_PASSWORD", "pacht_geheim"),
                            options="-c default_transaction_read_only=on")
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        for name, fortf in (("alkis_musterstadt.xml", False), ("alkis_musterstadt_fortfuehrung.xml", True)):
            datei(cur, fortf).write(Path(ziel) / name, encoding="utf-8", xml_declaration=True)
            print(f"{name} geschrieben")
    conn.close()


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "server/tests/daten")
