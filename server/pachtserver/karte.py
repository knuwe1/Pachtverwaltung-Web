"""
Karte (Phase 1.3, #285): Vektorkacheln aus PostGIS (ST_AsMVT) im Kachelgitter EPSG:25832 und Ansichten.

- Kachelgitter wie basemap.de (AdV, „DE_EPSG_25832_ADV“), um zwei feinere Stufen verlängert: eigene Kacheln und
  Hintergrundkarte liegen genau übereinander. Gemessen (#274): ganze Gemarkung 52 ms, 1 × 1 km 2 ms.
- Ebenen: Flurstücke (aktuell, ungefiltert wie im Lageplan) und aktive Pachtflächen mit Vertragsnummer; je Ebene
  zusätzlich ein Beschriftungspunkt je Fläche (ST_PointOnSurface), der nur in einer Kachel liegt – sonst beschriftet
  jede Kachel ihr Stück der Fläche und Beschriftungen erscheinen doppelt.
- Ansichten = Kartenfilter-Vorlagen des Plugins (pacht.alkis_filter_preset). Angewendet werden nur die gespeicherten
  **Regeln**, übersetzt mit denselben Bausteinen wie im Plugin (core/kartenfilter_regeln.py, Werte maskiert, Felder
  aus Katalogen). Frei bearbeitetes SQL einer Vorlage wird im Web nicht ausgeführt.
"""
from __future__ import annotations

import json
from typing import Any

from fastapi import HTTPException

from pachtkern.kartenfilter_regeln import build_combined_sql, build_pacht_combined_sql

#: AdV-Kachelgitter (basemap.de): Ursprung oben links, Auflösung der Stufe 0 in m/Pixel, Kachelgröße 256 px
URSPRUNG = (-46133.17, 6301219.54)
AUFLOESUNG_0 = 17471320.750897426 * 0.00028
STUFEN = 16
KACHEL_PX = 256
AUFLOESUNGEN = [AUFLOESUNG_0 / 2 ** z for z in range(STUFEN)]
MVT_EXTENT = 4096

HINTERGRUND_STANDARD = [
    {"id": "basemap_grau", "titel": "Grundkarte (grau)", "typ": "wmts",
     "url": "https://sgx.geodatenzentrum.de/wmts_basemapde/1.0.0/WMTSCapabilities.xml",
     "layer": "de_basemapde_web_raster_grau", "matrixset": "DE_EPSG_25832_ADV",
     "quelle": "© basemap.de / BKG"},
    {"id": "basemap_farbe", "titel": "Grundkarte (farbig)", "typ": "wmts",
     "url": "https://sgx.geodatenzentrum.de/wmts_basemapde/1.0.0/WMTSCapabilities.xml",
     "layer": "de_basemapde_web_raster_farbe", "matrixset": "DE_EPSG_25832_ADV",
     "quelle": "© basemap.de / BKG"},
]

#: Hinweis bei den freien Diensten (#423) – Lizenz und Quellenvermerk ändern sich gelegentlich
FREI_HINWEIS = ("Freier Dienst einer Behörde, offene Lizenz. Bitte vor dem Einschalten Lizenz und verlangten "
                "Quellenvermerk beim Anbieter prüfen. In der Karte ruft der Browser die Bilder direkt beim Anbieter ab.")

#: Dienste, die jede Kommune in den Stammdaten einzeln einschaltet (Standard: aus) – z. B. wegen Nutzungsbedingungen
#: oder weil der Browser die Bilder direkt beim Anbieter abruft.
OPTIONALE_DIENSTE = [
    # Luftbild weltweit (ArcGIS-REST-MapServer, #341): Bilder über „export“ direkt in EPSG:25832 – die Kacheln des
    # Dienstes gibt es nur in Web Mercator. Quellenvermerk wie vom Dienst verlangt.
    {"id": "esri_luftbild", "titel": "Luftbild (Esri World Imagery)", "typ": "arcgis",
     "url": "https://services.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer", "format": "jpg",
     # feiner liefert „export“ in vielen Gegenden einen Serverfehler statt eines Bildes (siehe kartendienste._arcgis)
     "zeitlimit": 30, "min_m_px": 0.3,
     "quelle": "Source: Esri, Vantor, Earthstar Geographics, and the GIS User Community",
     "hinweis": "Bitte vorher klären: Die Nutzungsbedingungen von Esri müssen die Verwendung erlauben (auch in Drucken, "
                "die weitergegeben werden). In der Karte ruft der Browser die Bilder direkt bei Esri in den USA ab; Esri "
                "sieht dabei die IP-Adresse und den Kartenausschnitt."},
] + [  # freie Kartendienste für Deutschland (#423): Bund und Länder, offene Lizenzen, EPSG:25832
    dict(d, hinweis=d.get("hinweis") or FREI_HINWEIS) for d in [
        {"id": "bkg_topplus", "titel": "TopPlusOpen (farbig)", "gruppe": "Bund", "typ": "wmts",
         "url": "https://sgx.geodatenzentrum.de/wmts_topplus_open/1.0.0/WMTSCapabilities.xml", "layer": "web",
         "matrixset": "EU_EPSG_25832_TOPPLUS", "quelle": "© BKG (dl-de/by-2-0), Datenquellen: sgx.geodatenzentrum.de"},
        {"id": "bkg_topplus_grau", "titel": "TopPlusOpen (grau)", "gruppe": "Bund", "typ": "wmts",
         "url": "https://sgx.geodatenzentrum.de/wmts_topplus_open/1.0.0/WMTSCapabilities.xml", "layer": "web_grau",
         "matrixset": "EU_EPSG_25832_TOPPLUS", "quelle": "© BKG (dl-de/by-2-0), Datenquellen: sgx.geodatenzentrum.de"},
        {"id": "bfn_schutzgebiete", "titel": "Schutzgebiete (Natur- und Landschaftsschutz, FFH, Vogelschutz)",
         "gruppe": "Bund", "typ": "wms", "art": "ueberlagerung",
         "url": "https://geodienste.bfn.de/ogc/wms/schutzgebiet",
         "layer": "Naturschutzgebiete,Landschaftsschutzgebiete,Fauna_Flora_Habitat_Gebiete,Vogelschutzgebiete",
         "quelle": "© BfN (dl-de/by-2-0), Daten der Länder"},
        {"id": "dop_bw", "titel": "Luftbild Baden-Württemberg (DOP 20 cm)", "gruppe": "Baden-Württemberg", "typ": "wms",
         "url": "https://owsproxy.lgl-bw.de/owsproxy/ows/WMS_LGL-BW_ATKIS_DOP_20_C", "layer": "IMAGES_DOP_20_RGB",
         "format": "image/jpeg", "quelle": "© LGL-BW (dl-de/by-2-0), www.lgl-bw.de"},
        {"id": "dop_by", "titel": "Luftbild Bayern (DOP 20 cm)", "gruppe": "Bayern", "typ": "wms",
         "url": "https://geoservices.bayern.de/od/wms/dop/v1/dop20", "layer": "by_dop20c", "format": "image/jpeg",
         "quelle": "© Bayerische Vermessungsverwaltung (CC BY 4.0), www.geodaten.bayern.de"},
        {"id": "dop_bb", "titel": "Luftbild Brandenburg und Berlin (DOP 20 cm)", "gruppe": "Brandenburg und Berlin",
         "typ": "wms", "url": "https://isk.geobasis-bb.de/mapproxy/dop20c/service/wms", "layer": "bebb_dop20c",
         "format": "image/jpeg", "quelle": "© GeoBasis-DE/LGB (dl-de/by-2-0)"},
        {"id": "dop_he", "titel": "Luftbild Hessen (DOP 20 cm)", "gruppe": "Hessen", "typ": "wms",
         "url": "https://www.gds-srv.hessen.de/cgi-bin/lika-services/ogc-free-images.ows", "layer": "he_dop20_rgb",
         "format": "image/jpeg", "quelle": "© HVBG (dl-de/zero-2-0)"},
        {"id": "dop_mv", "titel": "Luftbild Mecklenburg-Vorpommern", "gruppe": "Mecklenburg-Vorpommern", "typ": "wms",
         "url": "https://www.geodaten-mv.de/dienste/adv_dop", "layer": "mv_dop", "format": "image/jpeg",
         "quelle": "© GeoBasis-DE/M-V (CC BY 4.0)"},
        {"id": "dop_nw", "titel": "Luftbild Nordrhein-Westfalen (DOP)", "gruppe": "Nordrhein-Westfalen", "typ": "wms",
         "url": "https://www.wms.nrw.de/geobasis/wms_nw_dop", "layer": "nw_dop_rgb", "format": "image/jpeg",
         "quelle": "© Geobasis NRW (dl-de/zero-2-0)"},
        {"id": "dop_rp", "titel": "Luftbild Rheinland-Pfalz (DOP 20 cm)", "gruppe": "Rheinland-Pfalz", "typ": "wms",
         "url": "https://geo4.service24.rlp.de/wms/rp_dop20.fcgi", "layer": "rp_dop20", "format": "image/jpeg",
         "quelle": "© GeoBasis-DE/LVermGeoRP (dl-de/by-2-0)"},
        {"id": "dop_sl", "titel": "Luftbild Saarland (DOP 20 cm)", "gruppe": "Saarland", "typ": "wms",
         "url": "https://geoportal.saarland.de/freewms/dop2023", "layer": "sl_dop20_rgb", "format": "image/jpeg",
         "quelle": "© GeoBasis DE/LVGL-SL (dl-de/by-2-0)"},
        {"id": "dop_sn", "titel": "Luftbild Sachsen (DOP 20 cm)", "gruppe": "Sachsen", "typ": "wms",
         "url": "https://geodienste.sachsen.de/wms_geosn_dop-rgb/guest", "layer": "sn_dop_020", "format": "image/jpeg",
         "quelle": "© GeoSN (dl-de/by-2-0)"},
        {"id": "dop_st", "titel": "Luftbild Sachsen-Anhalt (DOP 20 cm)", "gruppe": "Sachsen-Anhalt", "typ": "wms",
         "url": "https://www.geodatenportal.sachsen-anhalt.de/wss/service/ST_LVermGeo_DOP_WMS_OpenData/guest",
         "layer": "lsa_lvermgeo_dop20_2", "format": "image/jpeg", "quelle": "© GeoBasis-DE/LVermGeo ST (dl-de/by-2-0)"},
        {"id": "dop_sh", "titel": "Luftbild Schleswig-Holstein (DOP 20 cm)", "gruppe": "Schleswig-Holstein", "typ": "wms",
         "url": "https://dienste.gdi-sh.de/WMS_SH_DOP20col_OpenGBD", "layer": "sh_dop20_rgb", "format": "image/jpeg",
         "quelle": "© GeoBasis-DE/LVermGeo SH (CC BY 4.0)"},
        {"id": "dop_th", "titel": "Luftbild Thüringen (DOP 20 cm)", "gruppe": "Thüringen", "typ": "wms",
         "url": "https://www.geoproxy.geoportal-th.de/geoproxy/services/DOP", "layer": "th_dop", "format": "image/jpeg",
         "quelle": "© GDI-Th (dl-de/by-2-0)"},
    ]]


def kachel_ausdehnung(z: int, x: int, y: int) -> tuple[float, float, float, float]:
    if not (0 <= z < STUFEN) or x < 0 or y < 0:
        raise HTTPException(404, "Kachel außerhalb des Gitters.")
    breite = KACHEL_PX * AUFLOESUNGEN[z]
    x0, y1 = URSPRUNG[0] + x * breite, URSPRUNG[1] - y * breite
    return x0, y1 - breite, x0 + breite, y1


def ansicht_sql(db, ansicht_id: int | None) -> tuple[str, str]:
    """(Bedingung für Flurstücke, Bedingung für Pachtflächen) einer Ansicht; leer = keine Einschränkung."""
    if not ansicht_id:
        return "", ""
    with db.get_cursor() as cur:
        cur.execute("SELECT name, rules_json, combine_mode FROM pacht.alkis_filter_preset WHERE id = %s;", (ansicht_id,))
        r = cur.fetchone()
    if not r:
        raise HTTPException(404, "Ansicht nicht gefunden.")
    regeln = r["rules_json"]
    if isinstance(regeln, str):
        regeln = json.loads(regeln or "null")
    if not regeln:
        raise HTTPException(422, f"Die Ansicht „{r['name']}“ besteht aus frei bearbeitetem SQL und kann im Web nicht "
                                 "angewendet werden. Bitte im Plugin als Regeln speichern.")
    # Gespeicherte Regeln (auch aus Plugin oder eingespielter Sicherung) vor jeder Übersetzung so prüfen wie beim
    # Speichern: Feld, Vergleich und Verknüpfung stehen sonst ungeprüft im SQL (Web #12, Core #5).
    regeln, modus = gueltige_regeln(r["name"], regeln, r["combine_mode"] or "AND")
    return build_combined_sql(regeln, modus), build_pacht_combined_sql(regeln, modus)


def gueltige_regeln(name: str, regeln, modus: str) -> tuple[list[dict], str]:
    from . import schreiben
    from .ansichten import pruefen

    try:
        return pruefen(regeln, modus)
    except schreiben.Unzulaessig as exc:
        raise HTTPException(422, f"Die Ansicht „{name}“ enthält ungültige Regeln und wird nicht angewendet ({exc}). "
                                 "Bitte in der Verwaltung der Ansichten korrigieren.") from exc


def ansichten(db) -> list[dict[str, Any]]:
    with db.get_cursor() as cur:
        cur.execute("SELECT id, name, rules_json, combine_mode, ist_aktiv FROM pacht.alkis_filter_preset ORDER BY name;")
        zeilen = cur.fetchall()
    erg = []
    for z in zeilen:
        regeln = z["rules_json"]
        if isinstance(regeln, str):
            regeln = json.loads(regeln or "null")
        try:
            anwendbar = bool(regeln) and bool(gueltige_regeln(z["name"], regeln, z["combine_mode"] or "AND"))
        except HTTPException:
            anwendbar = False
        erg.append({"id": z["id"], "name": z["name"], "anwendbar": anwendbar, "im_plugin_aktiv": bool(z["ist_aktiv"])})
    return erg


def flurstuecke_kachel(db, z: int, x: int, y: int, ansicht_id: int | None = None) -> bytes:
    env = kachel_ausdehnung(z, x, y)
    filter_flst, _ = ansicht_sql(db, ansicht_id)
    # die Bedingung steht im SQL neben den %s-Parametern: % verdoppeln (ILIKE '%…%')
    zusatz = (f" AND f.gml_id IN (SELECT gml_id FROM public.v_alkis_flurstuecke_aktuell WHERE {filter_flst})"
              if filter_flst else "").replace("%", "%%")
    with db.get_cursor() as cur:
        cur.execute(f"""
            WITH env AS (SELECT ST_MakeEnvelope(%s, %s, %s, %s, 25832) AS g),
            f AS (SELECT f.gml_id, f.flurstueckskennzeichen AS kennzeichen, f.flurnummer AS flur,
                         f.zaehler::text || COALESCE('/' || f.nenner::text, '') AS nr, f.wkb_geometry AS geom
                  FROM public.ax_flurstueck f, env
                  WHERE f.endet IS NULL AND f.wkb_geometry && env.g{zusatz})
            SELECT COALESCE((SELECT ST_AsMVT(t, 'flurstuecke', {MVT_EXTENT}, 'geom') FROM (
                        SELECT gml_id, kennzeichen, flur, nr, ST_AsMVTGeom(f.geom, env.g, {MVT_EXTENT}, 64, true) AS geom
                        FROM f, env) t), ''::bytea)
                || COALESCE((SELECT ST_AsMVT(t, 'flurstuecke_beschriftung', {MVT_EXTENT}, 'geom') FROM (
                        SELECT gml_id, nr, ST_AsMVTGeom(ST_PointOnSurface(f.geom), env.g, {MVT_EXTENT}, 0, true) AS geom
                        FROM f, env WHERE ST_Intersects(ST_PointOnSurface(f.geom), env.g)) t), ''::bytea) AS mvt;""", env)
        return bytes(cur.fetchone()["mvt"] or b"")


def pachtflaechen_kachel(db, z: int, x: int, y: int, ansicht_id: int | None = None) -> bytes:
    env = kachel_ausdehnung(z, x, y)
    _, filter_pf = ansicht_sql(db, ansicht_id)
    zusatz = (f" AND pf.id IN (SELECT id FROM pacht.pacht_flaeche WHERE {filter_pf})" if filter_pf else "").replace("%", "%%")
    with db.get_cursor() as cur:
        cur.execute(f"""
            WITH env AS (SELECT ST_MakeEnvelope(%s, %s, %s, %s, 25832) AS g),
            p AS (SELECT pf.id, pf.vertrag_id, v.vertragsnummer, v.status, pf.los_bezeichnung AS los,
                         pf.ist_teilflaeche AS teil, pf.nutzungsart_code AS nutzungsart, pf.geom
                  FROM pacht.pacht_flaeche pf JOIN pacht.vertrag v ON v.id = pf.vertrag_id, env
                  WHERE pf.aktiv AND pf.geom && env.g{zusatz})
            SELECT COALESCE((SELECT ST_AsMVT(t, 'pachtflaechen', {MVT_EXTENT}, 'geom') FROM (
                        SELECT id, vertrag_id, vertragsnummer, status, los, teil, nutzungsart,
                               ST_AsMVTGeom(p.geom, env.g, {MVT_EXTENT}, 64, true) AS geom FROM p, env) t), ''::bytea)
                || COALESCE((SELECT ST_AsMVT(t, 'pachtflaechen_beschriftung', {MVT_EXTENT}, 'geom') FROM (
                        SELECT id, vertragsnummer, los,
                               ST_AsMVTGeom(ST_PointOnSurface(p.geom), env.g, {MVT_EXTENT}, 0, true) AS geom
                        FROM p, env WHERE ST_Intersects(ST_PointOnSurface(p.geom), env.g)) t), ''::bytea) AS mvt;""", env)
        return bytes(cur.fetchone()["mvt"] or b"")


def ausdehnung(db) -> list[float] | None:
    """Ausdehnung aller aktuellen Flurstücke (Startansicht der Karte)."""
    with db.get_cursor() as cur:
        cur.execute("SELECT ST_XMin(e) AS x0, ST_YMin(e) AS y0, ST_XMax(e) AS x1, ST_YMax(e) AS y1 FROM "
                    "(SELECT ST_Extent(wkb_geometry) AS e FROM public.ax_flurstueck WHERE endet IS NULL) s;")
        r = cur.fetchone()
    return None if r["x0"] is None else [r["x0"], r["y0"], r["x1"], r["y1"]]


def vertrag_ausdehnung(db, vertrag_id: int) -> list[float] | None:
    with db.get_cursor() as cur:
        cur.execute("SELECT ST_XMin(e) AS x0, ST_YMin(e) AS y0, ST_XMax(e) AS x1, ST_YMax(e) AS y1 FROM "
                    "(SELECT ST_Extent(geom) AS e FROM pacht.pacht_flaeche WHERE vertrag_id = %s AND aktiv) s;",
                    (vertrag_id,))
        r = cur.fetchone()
    return None if r["x0"] is None else [r["x0"], r["y0"], r["x1"], r["y1"]]


def einstellungen(db, mandant_einstellungen: dict | None) -> dict[str, Any]:
    """Was die Oberfläche für die Karte braucht: Kachelgitter, Startausdehnung, Hintergründe (je Mandant ergänzbar,
    z. B. Luftbild: {"hintergrund": [{"id": "dop", "titel": "Luftbild", "typ": "wms", "url": …, "layer": …}]})."""
    from . import kartendienste

    return {"kachelgitter": {"ursprung": URSPRUNG, "aufloesungen": AUFLOESUNGEN, "kachelgroesse": KACHEL_PX,
                             "crs": "EPSG:25832"},
            "ausdehnung": ausdehnung(db),
            "hintergrund": [{k: v for k, v in d.items() if k not in ("hinweis", "zeitlimit")}
                            for d in kartendienste.dienste(mandant_einstellungen, db)]}
