"""
Stammdaten im Web (Phase 2.10, #311) über die Fachdienste des Plugins, Recht `stammdaten_pflegen`:
Ersteller (mit Anmeldename für „meine Aufgaben“), Vertragsarten, Nutzungsarten, Pachtzins-Berechnung,
Pachtflächen (leer ausgehende Lose) und Aufgaben (Vorlauf, Vorschläge, Kategorien).

Diese Stammdaten protokolliert das Plugin nicht in den Vorgängen; das Web hält es ebenso. Zeilen mit eigener Pflege
(Ersteller, Vertragsart, Nutzungsart) haben Konfliktschutz über `xmin` (409, auch gegen Änderungen im Plugin).
"""
from __future__ import annotations

from typing import Any

from fastapi import HTTPException

from pachtkern.aufgaben import AufgabenService
from pachtkern.dokumente import LEERE_LOSE_BEENDEN, LEERE_LOSE_LOESCHEN, StammdatenService
from pachtkern.nutzungsarten import NutzungsartService
from pachtkern.vertragsarten import VertragsartService

from . import schreiben


def _pruefen(db, tabelle: str, spalte: str, schluessel, version: str | None, was: str) -> None:
    """Konfliktschutz: Zeile sperren und mit dem Stand beim Laden vergleichen."""
    with db.get_cursor() as cur:
        cur.execute(f"SELECT xmin::text AS v FROM pacht.{tabelle} WHERE {spalte} = %s FOR UPDATE;", (schluessel,))
        r = cur.fetchone()
    if not r:
        raise HTTPException(404, f"{was} gibt es nicht (mehr).")
    if version is not None and r["v"] != version:
        raise HTTPException(409, f"{was} wurde inzwischen geändert. Bitte neu laden.")


def _fehler(exc: ValueError) -> schreiben.Unzulaessig:
    return schreiben.Unzulaessig(str(exc))


def _mit_version(db, tabelle: str, spalte: str, zeilen: list[dict]) -> list[dict]:
    if not zeilen:
        return zeilen
    with db.get_cursor() as cur:
        cur.execute(f"SELECT {spalte} AS k, xmin::text AS v FROM pacht.{tabelle} WHERE {spalte} = ANY(%s);",
                    ([z[spalte] for z in zeilen],))
        v = {r["k"]: r["v"] for r in cur.fetchall()}
    return [dict(z, version=v.get(z[spalte])) for z in zeilen]


# --- Ersteller ---------------------------------------------------------------------------------------------------
ERSTELLER = ("name", "dienststelle", "telefon", "email", "anmeldename", "ist_standard")


def ersteller(db, inaktive: bool) -> list[dict[str, Any]]:
    zeilen = StammdatenService(db).list_ersteller(nur_aktive=not inaktive)
    return _mit_version(db, "ersteller", "id", [{k: z.get(k) for k in ("id", "aktiv", *ERSTELLER)} for z in zeilen])


def ersteller_speichern(db, ersteller_id: int | None, daten: dict, version: str | None) -> dict[str, Any]:
    if ersteller_id is not None:
        _pruefen(db, "ersteller", "id", ersteller_id, version, "Den Ersteller")
    try:
        neu = StammdatenService(db).save_ersteller({**{k: daten.get(k) for k in ERSTELLER}, "id": ersteller_id})
    except ValueError as exc:
        raise _fehler(exc) from exc
    return next(z for z in ersteller(db, True) if z["id"] == neu)


def ersteller_entfernen(db, ersteller_id: int) -> None:
    _pruefen(db, "ersteller", "id", ersteller_id, None, "Den Ersteller")
    StammdatenService(db).deactivate_ersteller(ersteller_id)


# --- Vertragsarten -----------------------------------------------------------------------------------------------
def vertragsarten(db) -> list[dict[str, Any]]:
    return _mit_version(db, "vertragsart_katalog", "code", VertragsartService(db).liste(mit_anzahl=True))


def vertragsart_anlegen(db, bezeichnung: str, code: str) -> dict[str, Any]:
    try:
        neu = VertragsartService(db).anlegen(bezeichnung, code or "")
    except ValueError as exc:
        raise _fehler(exc) from exc
    return next(z for z in vertragsarten(db) if z["code"] == neu)


def vertragsart_aendern(db, code: str, bezeichnung: str, aktiv: bool, version: str | None) -> dict[str, Any]:
    _pruefen(db, "vertragsart_katalog", "code", code, version, "Die Vertragsart")
    try:
        VertragsartService(db).aendern(code, bezeichnung, aktiv)
    except ValueError as exc:
        raise _fehler(exc) from exc
    return next(z for z in vertragsarten(db) if z["code"] == code)


def vertragsarten_reihenfolge(db, codes: list[str]) -> list[dict[str, Any]]:
    bekannt = {z["code"] for z in VertragsartService(db).liste()}
    if set(codes) != bekannt:
        raise schreiben.Unzulaessig("Die Liste der Vertragsarten hat sich inzwischen geändert. Bitte neu laden.")
    VertragsartService(db).reihenfolge(codes)
    return vertragsarten(db)


def vertragsart_loeschen(db, code: str) -> None:
    try:
        VertragsartService(db).loeschen(code)
    except ValueError as exc:
        raise _fehler(exc) from exc


# --- Nutzungsarten -----------------------------------------------------------------------------------------------
def nutzungsarten(db) -> list[dict[str, Any]]:
    zeilen = NutzungsartService(db).liste(nur_aktive=False, mit_anzahl=True)
    return _mit_version(db, "nutzungsart_katalog", "code",
                        [dict(z, herkunft=NutzungsartService.herkunft(z),
                              standard_preis_ha=float(z["standard_preis_ha"] or 0)) for z in zeilen])


def nutzungsart_anlegen(db, daten: dict) -> dict[str, Any]:
    try:
        neu = NutzungsartService(db).anlegen(str(daten.get("bezeichnung") or ""), float(daten.get("standard_preis_ha") or 0),
                                             bool(daten.get("ueberlagernd")), str(daten.get("beschreibung") or ""),
                                             str(daten.get("code") or ""))
    except ValueError as exc:
        raise _fehler(exc) from exc
    return next(z for z in nutzungsarten(db) if z["code"] == neu)


def nutzungsart_aendern(db, code: str, daten: dict, version: str | None) -> dict[str, Any]:
    _pruefen(db, "nutzungsart_katalog", "code", code, version, "Die Nutzungsart")
    try:
        NutzungsartService(db).aendern(code, str(daten.get("bezeichnung") or ""), float(daten.get("standard_preis_ha") or 0),
                                       bool(daten.get("ueberlagernd")), bool(daten.get("aktiv", True)),
                                       str(daten.get("beschreibung") or ""))
    except ValueError as exc:
        raise _fehler(exc) from exc
    return next(z for z in nutzungsarten(db) if z["code"] == code)


def nutzungsart_loeschen(db, code: str) -> None:
    try:
        NutzungsartService(db).loeschen(code)
    except ValueError as exc:
        raise _fehler(exc) from exc


# --- Einstellungen: Pachtzins, Pachtflächen, Aufgaben ------------------------------------------------------------
def einstellungen(db) -> dict[str, Any]:
    st = StammdatenService(db)
    return {"pachtzins_berechnet": st.pachtzins_berechnet(), "leere_lose": st.leere_lose_aktion(),
            "aufgaben": AufgabenService(db).einstellungen()}


def einstellungen_speichern(db, daten: dict) -> dict[str, Any]:
    """Nur die übergebenen Teile: pachtzins_berechnet, leere_lose (beenden|loeschen), aufgaben {…}."""
    st = StammdatenService(db)
    try:
        if "pachtzins_berechnet" in daten and bool(daten["pachtzins_berechnet"]) != st.pachtzins_berechnet():
            st.set_pachtzins_berechnet(bool(daten["pachtzins_berechnet"]))
        if "leere_lose" in daten:
            if daten["leere_lose"] not in (LEERE_LOSE_BEENDEN, LEERE_LOSE_LOESCHEN):
                raise ValueError("Unbekannte Einstellung für leer ausgehende Lose.")
            st.set_leere_lose_aktion(daten["leere_lose"])
        if "aufgaben" in daten:
            a = daten["aufgaben"] or {}
            AufgabenService(db).set_einstellungen([str(x) for x in a.get("vorschlaege") or []],
                                                  int(a.get("vorlauf_tage") or 0),
                                                  [str(x) for x in a.get("kategorien") or []])
    except (ValueError, TypeError) as exc:
        raise schreiben.Unzulaessig(str(exc)) from exc
    return einstellungen(db)


# --- Teil 2: Dokumente und Abläufe -------------------------------------------------------------------------------
def ablage(db, zuordnung: str) -> dict[str, Any]:
    """Ablage der Dokumente (Datenbank bzw. Dateisystem mit Basisverzeichnis aus Sicht der Arbeitsplätze) und ob der
    Server dieses Verzeichnis über die Pfadzuordnung erreicht."""
    from .ablage_pfade import Ablagezuordnung, NichtZugeordnet

    art, pfad = StammdatenService(db).dokument_ablage()
    erreichbar = None
    if art == "DATEISYSTEM" and pfad:
        try:
            Ablagezuordnung.aus_text(zuordnung).fuer_server(pfad)
            erreichbar = True
        except NichtZugeordnet:
            erreichbar = False
    return {"art": art, "pfad": pfad, "server_erreichbar": erreichbar, "zuordnung_eingerichtet": bool(zuordnung.strip())}


def ablage_speichern(db, art: str, pfad: str, zuordnung: str) -> dict[str, Any]:
    from .ablage_pfade import Ablagezuordnung, NichtZugeordnet

    # Ablage im Dateisystem nur unter einer Freigabe, die der Betrieb mit PACHT_ABLAGE_ZUORDNUNG eingebunden hat (#6) –
    # sonst könnte die Fachadministration den Server in beliebige Verzeichnisse schreiben lassen.
    if art == "DATEISYSTEM" and (pfad or "").strip():
        try:
            Ablagezuordnung.aus_text(zuordnung).fuer_server(pfad.strip())
        except NichtZugeordnet as exc:
            raise schreiben.Unzulaessig(f"{exc} Die Ablage im Dateisystem richtet der Betrieb ein; hier lassen sich "
                                        "nur Verzeichnisse unter den eingebundenen Freigaben wählen.") from exc
    try:
        StammdatenService(db).set_dokument_ablage(art, pfad)
    except ValueError as exc:
        raise _fehler(exc) from exc
    return ablage(db, zuordnung)


def sonstige(db) -> dict[str, Any]:
    from .dokumente import GESPERRTE_ENDUNGEN

    erg = StammdatenService(db).sonstige_einstellungen()
    erg["endungen"] = [e for e in erg["endungen"] if e not in GESPERRTE_ENDUNGEN]
    return erg


def sonstige_speichern(db, daten: dict) -> dict[str, Any]:
    from pachtkern.dokumente import endungen_liste

    from .dokumente import gesperrte

    roh = daten.get("endungen")
    endungen = [str(x) for x in roh or []] if isinstance(roh, list) else str(roh or "")
    if verboten := gesperrte(endungen_liste(", ".join(endungen) if isinstance(endungen, list) else endungen)):
        raise schreiben.Unzulaessig(f"Diese Dateitypen sind aus Sicherheitsgründen nie zulässig: "
                                    f"{', '.join('.' + e for e in verboten)}.")
    from .rumpf import DOKUMENT_OBERGRENZE_MB

    try:
        max_mb = float(daten.get("max_mb") or 0)
    except (ValueError, TypeError) as exc:
        raise schreiben.Unzulaessig("Bitte eine Höchstgröße in MB angeben.") from exc
    if max_mb > DOKUMENT_OBERGRENZE_MB:  # mehr nimmt der Server nicht an (Web #11)
        raise schreiben.Unzulaessig(f"Die Höchstgröße darf {DOKUMENT_OBERGRENZE_MB:g} MB nicht überschreiten.")
    try:
        StammdatenService(db).set_sonstige_einstellungen(
            endungen, max_mb, [str(x) for x in daten.get("vorschlaege") or []])
    except (ValueError, TypeError) as exc:
        raise schreiben.Unzulaessig(str(exc)) from exc
    return sonstige(db)


def texterkennung() -> dict[str, Any]:
    """Status der Texterkennung im Server (Worker und API nutzen dasselbe Image) – nur Anzeige."""
    from pachtkern.pdf_lesen import ocr_status

    st = ocr_status()
    return {k: st.get(k) for k in ("kann_ocr", "kann_lesen", "pdfium", "pdfium_version", "tesseract_version",
                                   "deutsch", "sprachen")} | {"tesseract": bool(st.get("tesseract"))}


def namensregeln(db) -> dict[str, Any]:
    from pachtkern import namensregeln as nr

    eigene = nr.eigene_regeln(StammdatenService(db).get_einstellung(nr.KEY_REGELN, ""))
    return {"kategorien": [{"code": k, "titel": t, "erklaerung": e, "eigene": eigene[k], "eingebaut": nr.eingebaut(k)}
                           for k, (t, e) in nr.KATEGORIEN.items()]}


def namensregeln_speichern(db, eigene: dict) -> dict[str, Any]:
    import json

    from pachtkern import namensregeln as nr

    StammdatenService(db).set_einstellung(nr.KEY_REGELN, json.dumps(nr.eigene_regeln(eigene), ensure_ascii=False))
    return namensregeln(db)


def namensregeln_probe(eigene: dict, text: str) -> dict[str, Any]:
    """Regelwerk (eingebaut plus die übergebenen eigenen Einträge) auf einen Parteiblock anwenden."""
    from dataclasses import asdict

    from pachtkern import namensregeln as nr

    p = nr.Regeln.aus_einstellung(nr.eigene_regeln(eigene)).zerlege(text[:2000])
    return {k: x for k, x in asdict(p).items() if k != "roh"} | {"art_text": nr.ART_TEXT.get(p.art, p.art)}


def vertraege(db) -> dict[str, Any]:
    from pachtkern import vertrag_kopie as vk
    from pachtkern import vertrag_sortierung as vso

    svc = vk.VertragKopieService(db)
    svc.ensure_schema()
    return {"sortierung": vso.lese_sortierung(db),
            "sortierungen": [{"code": c, "titel": t} for c, t in vso.SORTIERUNG_TEXT.items()],
            "felder": [{"code": f.code, "titel": f.titel, "hinweis": f.hinweis} for f in vk.FELDER],
            "gewaehlt": svc.felder()}


def vertraege_speichern(db, daten: dict) -> dict[str, Any]:
    from pachtkern import vertrag_kopie as vk
    from pachtkern import vertrag_sortierung as vso

    try:
        if "sortierung" in daten:
            vso.speichere_sortierung(db, str(daten["sortierung"]))
        if "gewaehlt" in daten:
            vk.VertragKopieService(db).set_felder([str(x) for x in daten["gewaehlt"] or []])
    except ValueError as exc:
        raise _fehler(exc) from exc
    return vertraege(db)


def aktionskatalog(db) -> dict[str, Any]:
    from pachtkern import vorgang as vg

    return {"aktionen": [dict(a, ebene_text=vg.EBENE_TEXT.get(a["ebene"], a["ebene"]), aenderbar=a["ebene"] != vg.TECHNISCH)
                         for a in vg.VorgangService(db).katalog()],
            "regeln": [{"code": c, "titel": t} for c, t in vg.BEGRUENDUNG_TEXT.items()]}


def aktionskatalog_speichern(db, eintraege: list[dict]) -> dict[str, Any]:
    """Bezeichnung und Begründungsregel (Pflicht, optional, keine); technische Einträge bleiben, wie sie sind."""
    from pachtkern import vorgang as vg

    svc = vg.VorgangService(db)
    alt = {a["code"]: a for a in svc.katalog()}
    geaendert = []
    for e in eintraege:
        a = alt.get(e.get("code"))
        if not a:
            raise schreiben.Unzulaessig(f"Unbekannte Aktion: {e.get('code')}")
        neu = {"code": a["code"], "bezeichnung": str(e.get("bezeichnung", a["bezeichnung"])),
               "begruendung": e.get("begruendung", a["begruendung"])}
        if a["ebene"] == vg.TECHNISCH and neu["begruendung"] != a["begruendung"]:
            raise schreiben.Unzulaessig(f"„{a['bezeichnung']}“ ist technisch – dort gibt es keine Begründung.")
        if (neu["bezeichnung"], neu["begruendung"]) != (a["bezeichnung"], a["begruendung"]):
            geaendert.append(neu)
    try:
        svc.katalog_speichern(geaendert)
    except ValueError as exc:
        raise _fehler(exc) from exc
    return aktionskatalog(db) | {"geaendert": len(geaendert)}


# --- Lageplan (#340): Inhalt, Übersichtsfenster, Logo, Kartenebenen ----------------------------------------------
def _logo_info(db) -> dict[str, Any] | None:
    import json

    from . import lageplan as lp

    try:
        roh = json.loads(StammdatenService(db).get_einstellung(lp.ld.KEY_LOGO, "") or "null")
    except ValueError:
        roh = None
    logo = lp.logo_lesen(db)
    if not roh or not logo:
        return None
    b, h = logo["breite"], logo["hoehe"]
    ausrichtung = "quadratisch" if abs(b - h) <= 0.02 * max(b, h) else ("Hochformat" if h > b else "Querformat")
    return {"name": roh.get("name") or f"logo.{roh.get('endung')}", "breite": round(b), "hoehe": round(h),
            "ausrichtung": ausrichtung, "bytes": len(logo["daten"])}


def lageplan(db, dienste: list[dict]) -> dict[str, Any]:
    from pachtkern import lageplan_daten as ld

    from . import kartendienste
    from . import lageplan as lp

    return {"inhalt": ld.lese_inhalt(db),
            "inhalte": [{"code": c, "text": ld.INHALT_TEXT[c]} for c in (ld.PACHTFLAECHEN, ld.FLURSTUECKE)],
            "uebersicht": ld.lese_uebersicht(db), "logo": _logo_info(db),
            "logo_max_mb": ld.LOGO_MAX_BYTES // 1024 // 1024, "logo_endungen": list(ld.LOGO_ENDUNGEN),
            "logozeile_mm": [ld.SCHRIFTFELD_B_MM, ld.LOGO_ZEILE_MM],
            "ebenen": lp.lese_ebenen(db), "dienste": [kartendienste.oeffentlich(d) for d in dienste]}


def lageplan_speichern(db, daten: dict, dienste: list[dict]) -> dict[str, Any]:
    """Nur die übergebenen Teile: inhalt, uebersicht, ebenen [{id, deckkraft}] (von unten nach oben)."""
    from pachtkern import lageplan_daten as ld

    from . import lageplan as lp

    st = StammdatenService(db)
    if "inhalt" in daten:
        if daten["inhalt"] not in (ld.PACHTFLAECHEN, ld.FLURSTUECKE):
            raise schreiben.Unzulaessig("Unbekannter Inhalt des Lageplans.")
        if daten["inhalt"] != ld.lese_inhalt(db):
            ld.speichere_inhalt(st, daten["inhalt"])
    if "uebersicht" in daten and bool(daten["uebersicht"]) != ld.lese_uebersicht(db):
        ld.speichere_uebersicht(st, bool(daten["uebersicht"]))
    if "ebenen" in daten:
        if not isinstance(daten["ebenen"], list):
            raise schreiben.Unzulaessig("Die Kartenebenen fehlen.")
        lp.speichere_ebenen(db, daten["ebenen"], dienste)
    return lageplan(db, dienste)


def lageplan_logo_speichern(db, daten: bytes, dateiname: str, dienste: list[dict]) -> dict[str, Any]:
    """Logo prüfen (Art, Größe, lesbar) und in den Stammdaten ablegen – Format wie im Plugin."""
    import base64
    import json
    from pathlib import PurePath

    from pachtkern import lageplan_daten as ld

    from . import lageplan as lp

    name = PurePath(dateiname or "logo").name[:200]
    endung = PurePath(name).suffix.lower().lstrip(".")
    if endung not in ld.LOGO_ENDUNGEN:
        raise schreiben.Unzulaessig(f"„{name}“: Als Logo gehen PNG-, JPG- und SVG-Dateien.")
    if len(daten) > ld.LOGO_MAX_BYTES:
        raise schreiben.Unzulaessig(f"„{name}“ ist {len(daten) / 1024 / 1024:.1f} MB groß; erlaubt sind höchstens "
                                    f"{ld.LOGO_MAX_BYTES // 1024 // 1024} MB.")
    endung = "jpg" if endung == "jpeg" else endung
    if not lp.logo_groesse(daten, endung):
        raise schreiben.Unzulaessig(f"„{name}“ lässt sich nicht als Bild lesen.")
    StammdatenService(db).set_einstellung(ld.KEY_LOGO, json.dumps(
        {"name": name, "endung": endung, "daten": base64.b64encode(daten).decode("ascii")}))
    return lageplan(db, dienste)


def lageplan_logo_entfernen(db, dienste: list[dict]) -> dict[str, Any]:
    from pachtkern import lageplan_daten as ld

    StammdatenService(db).set_einstellung(ld.KEY_LOGO, "")
    return lageplan(db, dienste)


def lageplan_logozeile(db) -> bytes:
    """Vorschau der Logozeile wie im Druck (PNG, 4 px je mm) – auch ein SVG-Logo kommt so nur als Bild zurück."""
    from pachtkern import lageplan_daten as ld

    from . import lageplan as lp

    logo = lp.logo_lesen(db)
    if not logo:
        raise HTTPException(404, "Es ist kein Logo hinterlegt.")
    b, h = ld.SCHRIFTFELD_B_MM, ld.LOGO_ZEILE_MM
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{b}mm" height="{h}mm" viewBox="0 0 {b} {h}">'
           f'<rect width="{b}" height="{h}" fill="white" stroke="black" stroke-width="0.35"/>'
           + lp._logo_svg(logo, 1.5, ld.LOGO_LUFT_MM, b - 3.0, h - 2 * ld.LOGO_LUFT_MM) + "</svg>")
    return lp.png(svg, dpi=int(4 * 25.4))


def lageplan_dienst_pruefen(db, dienst_id: str, dienste: list[dict]) -> dict[str, Any]:
    """Einen Kartendienst mit einem kleinen Ausschnitt aus der Mitte des Gemeindegebiets ausprobieren."""
    from . import kartendienste
    from . import karte

    d = next((x for x in dienste if x["id"] == dienst_id), None)
    if not d:
        raise HTTPException(404, "Diesen Kartendienst gibt es nicht.")
    a = karte.ausdehnung(db) or [500000.0, 5400000.0, 500200.0, 5400200.0]
    mx, my = (a[0] + a[2]) / 2, (a[1] + a[3]) / 2
    return kartendienste.pruefen(d, (mx - 100, my - 100, mx + 100, my + 100))


# --- Kartendienste (#341): optionale Dienste je Kommune ----------------------------------------------------------
def kartendienste(db, mandant_einstellungen: dict | None) -> dict[str, Any]:
    """Alle Dienste mit Herkunft: immer verfügbar (basemap.de), vom Betrieb eingerichtet (Steuerdatenbank) oder
    optional – diese schaltet die Kommune selbst ein (mit Hinweis, was dabei zu beachten ist)."""
    from . import kartendienste as kd
    from .karte import HINTERGRUND_STANDARD, OPTIONALE_DIENSTE

    an = set(kd.optionale_an(db))
    zeilen = [dict(kd.oeffentlich(d), herkunft="standard") for d in HINTERGRUND_STANDARD]
    zeilen += [dict(kd.oeffentlich(d), herkunft="optional", an=d["id"] in an, hinweis=d.get("hinweis") or "",
                    gruppe=d.get("gruppe") or "") for d in OPTIONALE_DIENSTE]
    zeilen += [dict(kd.oeffentlich(d), herkunft="eigen", an=bool(d.get("aktiv", True)), url=d.get("url") or "",
                    layer=d.get("layer") or "", matrixset=d.get("matrixset") or "", format=d.get("format") or "")
               for d in kd.eigene(db)]
    bekannt = {z["id"] for z in zeilen}
    zeilen += [dict(kd.oeffentlich(d), herkunft="betrieb") for d in kd.dienste(mandant_einstellungen)
               if d["id"] not in bekannt]
    return {"dienste": zeilen, "erlaubte_server": kd.erlaubte_server()}


def kartendienste_speichern(db, an: list[str], mandant_einstellungen: dict | None) -> dict[str, Any]:
    import json

    from . import kartendienste as kd
    from .karte import OPTIONALE_DIENSTE

    optional = {d["id"] for d in OPTIONALE_DIENSTE}
    unbekannt = [x for x in an if x not in optional]
    if unbekannt:
        raise schreiben.Unzulaessig(f"„{unbekannt[0]}“ ist kein optionaler Kartendienst.")
    StammdatenService(db).set_einstellung(kd.KEY_OPTIONAL, json.dumps(sorted(set(an))))
    return kartendienste(db, mandant_einstellungen)


# --- eigene Kartendienste (#423) ---------------------------------------------------------------------------------
def kartendienst_erkunden(typ: str, url: str) -> dict[str, Any]:
    from . import kartendienste as kd

    try:
        return kd.erkunden(typ, url)
    except kd.DienstFehler as exc:
        raise schreiben.Unzulaessig(str(exc)) from exc


def _eigene_schreiben(db, liste: list[dict]) -> None:
    import json

    from . import kartendienste as kd

    StammdatenService(db).set_einstellung(kd.KEY_EIGEN, json.dumps(
        [{k: d[k] for k in kd.EIGEN_FELDER if k in d} for d in liste], ensure_ascii=False))


def kartendienst_eigen_speichern(db, daten: dict, mandant_einstellungen: dict | None,
                                 dienst_id: str | None = None) -> dict[str, Any]:
    """Eigenen Dienst anlegen bzw. ändern. Gespeichert wird erst, wenn der Dienst ein Probebild aus dem
    Gemeindegebiet liefert; der Hinweis zu Nutzungsbedingungen und Datenschutz muss bestätigt sein."""
    from . import karte
    from . import kartendienste as kd

    titel, quelle = str(daten.get("titel") or "").strip(), str(daten.get("quelle") or "").strip()
    typ, url = str(daten.get("typ") or ""), str(daten.get("url") or "").strip()
    layer, art = str(daten.get("layer") or "").strip(), str(daten.get("art") or "hintergrund")
    if not titel or len(titel) > 80:
        raise schreiben.Unzulaessig("Bitte einen Titel angeben (höchstens 80 Zeichen).")
    if not quelle or len(quelle) > 200:
        raise schreiben.Unzulaessig("Bitte den Quellenvermerk angeben, den der Anbieter verlangt (höchstens 200 "
                                    "Zeichen) – er steht in jedem Druck.")
    if typ not in kd.TYPEN:
        raise schreiben.Unzulaessig("Bitte die Art des Dienstes wählen: WMS, WMTS oder ArcGIS-REST.")
    if typ in ("wms", "wmts") and not layer:
        raise schreiben.Unzulaessig("Bitte eine Ebene des Dienstes wählen.")
    if art not in kd.ARTEN:
        raise schreiben.Unzulaessig("Bitte wählen: Hintergrund oder Überlagerung.")
    if not daten.get("bestaetigt"):
        raise schreiben.Unzulaessig("Bitte bestätigen, dass die Nutzungsbedingungen des Dienstes die Verwendung "
                                    "erlauben.")
    liste = kd.eigene(db)
    if dienst_id is not None and not any(d["id"] == dienst_id for d in liste):
        raise HTTPException(404, "Diesen Kartendienst gibt es nicht.")
    neu_id = dienst_id or "eigen_" + str(1 + max([int(d["id"][6:]) for d in liste if d["id"][6:].isdigit()] or [0]))
    d = {"id": neu_id, "titel": titel, "typ": typ, "url": url, "quelle": quelle, "art": art,
         "aktiv": bool(daten.get("aktiv", True)), "herkunft": "eigen"}
    if layer:
        d["layer"] = layer
    if typ == "wmts" and daten.get("matrixset"):
        d["matrixset"] = str(daten["matrixset"])
    fmt = str(daten.get("format") or "")
    if fmt in ("image/png", "image/jpeg", "png", "jpg"):
        d["format"] = fmt
    try:
        kd.adresse_pruefen(url)
    except kd.DienstFehler as exc:
        raise schreiben.Unzulaessig(str(exc)) from exc
    a = karte.ausdehnung(db) or [500000.0, 5400000.0, 500200.0, 5400200.0]
    mx, my = (a[0] + a[2]) / 2, (a[1] + a[3]) / 2
    probe = kd.pruefen(d, (mx - 150, my - 150, mx + 150, my + 150))
    if not probe["ok"]:
        raise schreiben.Unzulaessig(f"Nicht gespeichert – {probe['meldung']}")
    liste = [x for x in liste if x["id"] != neu_id] + [d] if dienst_id is None else \
        [d if x["id"] == neu_id else x for x in liste]
    _eigene_schreiben(db, liste)
    if not d["aktiv"]:
        _aus_ebenen_nehmen(db, neu_id, mandant_einstellungen)
    return dict(kartendienste(db, mandant_einstellungen), meldung=probe["meldung"])


def _aus_ebenen_nehmen(db, dienst_id: str, mandant_einstellungen: dict | None) -> None:
    from . import kartendienste as kd
    from . import lageplan as lp

    ebenen = lp.lese_ebenen(db)
    if any(e["id"] == dienst_id for e in ebenen):
        lp.speichere_ebenen(db, [e for e in ebenen if e["id"] != dienst_id], kd.dienste(mandant_einstellungen, db))


def kartendienst_eigen_schalten(db, dienst_id: str, an: bool, mandant_einstellungen: dict | None) -> dict[str, Any]:
    from . import kartendienste as kd

    liste = kd.eigene(db)
    if not any(d["id"] == dienst_id for d in liste):
        raise HTTPException(404, "Diesen Kartendienst gibt es nicht.")
    _eigene_schreiben(db, [dict(d, aktiv=an) if d["id"] == dienst_id else d for d in liste])
    if not an:
        _aus_ebenen_nehmen(db, dienst_id, mandant_einstellungen)
    return kartendienste(db, mandant_einstellungen)


def kartendienst_eigen_loeschen(db, dienst_id: str, mandant_einstellungen: dict | None) -> dict[str, Any]:
    from . import kartendienste as kd

    liste = kd.eigene(db)
    if not any(d["id"] == dienst_id for d in liste):
        raise HTTPException(404, "Diesen Kartendienst gibt es nicht.")
    _eigene_schreiben(db, [d for d in liste if d["id"] != dienst_id])
    _aus_ebenen_nehmen(db, dienst_id, mandant_einstellungen)
    return kartendienste(db, mandant_einstellungen)
