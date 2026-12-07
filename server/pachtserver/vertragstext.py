"""
Vertragstext im Web (Phase 2.9, #310) über den Fachdienst des Plugins (core/vertragstext.py): Entwurf je Vertrag aus
einer Vorlage, bearbeiten (Web-Format, Konfliktschutz), Vorschau als PDF, ODT, Endfassung als neue Version der
Dokumentart VERTRAGSTEXT (Metadaten wie im Plugin: Vorlage, Bausteine, eingefrorene Werte, Entwurf als Quelle).

Platzhalter, Nummerierung und Zusammensetzen bleiben die des Fachdienstes; der Satz (PDF, ODT) kommt aus
`vertragstext_druck`. Entwürfe werden beim Speichern ins Web-Format gebracht (`vertragstext_format`).
"""
from __future__ import annotations

import base64
import json
from datetime import datetime
from typing import Any

from fastapi import HTTPException

from pachtkern import vertragstext as vt
from pachtkern import vertragstext_satz as vs
from pachtkern.dokumente import DokumentService, safe_filename

from . import schreiben
from .dokumente import WebStammdaten, _arbeitsplatzpfad, _inhalt_lesen, text_speichern
from .pdf_satz import schrift_gueltig
from .vertraege import vertrag as vertrag_lesen
from .vertragstext_druck import odt, pdf
from .vertragstext_format import FORMAT, inhalt_normalisieren, normalisieren

MIME = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "gif": "image/gif", "svg": "image/svg+xml"}


def _layout_pruefen(layout: dict) -> None:
    """Schriftname nur aus Buchstaben, Ziffern, Leerzeichen, Punkt und Bindestrich (er steht im Stylesheet des PDFs)."""
    if "schrift" in layout and layout["schrift"] not in (None, "") and not schrift_gueltig(layout["schrift"]):
        raise schreiben.Unzulaessig("Die Schrift ist ungültig: Bitte nur den Namen der Schrift angeben "
                                    "(Buchstaben, Ziffern, Leerzeichen, Punkt, Bindestrich; höchstens 60 Zeichen).")


def _dienst(db) -> vt.VertragstextService:
    """Fachdienst ohne die Sperre „nur im Web“ – die Web-Anwendung ist der Ort der Bearbeitung."""
    return vt.VertragstextService(db, sperre_beachten=False)


def _px(mm: float) -> int:
    return round(mm / 25.4 * 96)


def _bild(daten: bytes, mime: str, breite_mm: float | None = None, hoehe_mm: float | None = None) -> str:
    attr = (f' width="{_px(breite_mm)}"' if breite_mm else "") + (f' height="{_px(hoehe_mm)}"' if hoehe_mm else "")
    return f'<img src="data:{mime};base64,{base64.b64encode(daten).decode("ascii")}"{attr}>'


#: Einstellung des Logos wie im Plugin (core/lageplan.py: KEY_LOGO) – dort mit Qt, deshalb hier nur gelesen
KEY_LOGO = "lageplan.logo"


def _logo(db, zuordnung: str) -> str | None:
    try:
        roh = json.loads(WebStammdaten(db, zuordnung).get_einstellung(KEY_LOGO, "") or "null")
        if not roh or roh.get("endung") not in MIME:
            return None
        return _bild(base64.b64decode(roh["daten"]), MIME[roh["endung"]], hoehe_mm=14)
    except (ValueError, KeyError, TypeError):
        return None


def _lageplan(db, vertrag_id: int, zuordnung: str) -> str | None:
    """Erstes Blatt des aktiven Lageplans: SVG direkt, PDF als Bild der ersten Seite."""
    with db.get_cursor() as cur:
        cur.execute("""SELECT id, dateiname, mime_type FROM pacht.dokument WHERE vertrag_id = %s
                       AND dokument_art_code = 'LAGEPLAN' AND ist_aktiv ORDER BY blatt_nr NULLS FIRST, id LIMIT 1;""",
                    (vertrag_id,))
        d = cur.fetchone()
    if not d:
        return None
    try:
        inhalt = _inhalt_lesen(db, d["id"], zuordnung)
    except Exception:  # noqa: BLE001 – Datei fehlt: der Platzhalter bleibt leer und wird gemeldet
        return None
    name, mime = d["dateiname"].lower(), (d["mime_type"] or "").lower()
    if name.endswith(".svg") or "svg" in mime:
        return _bild(inhalt, "image/svg+xml", breite_mm=160)
    if name.endswith(".pdf") or "pdf" in mime:
        import io

        import pypdfium2 as pdfium

        seite = pdfium.PdfDocument(inhalt)[0]
        puffer = io.BytesIO()
        seite.render(scale=200 / 72).to_pil().save(puffer, format="PNG")
        return _bild(puffer.getvalue(), "image/png", breite_mm=160)
    endung = name.rsplit(".", 1)[-1]
    return _bild(inhalt, MIME[endung], breite_mm=160) if endung in MIME else None


def werte(db, vertrag_id: int, zuordnung: str) -> dict[str, Any]:
    w = _dienst(db).werte(vertrag_id)
    w["Bild.Logo"] = _logo(db, zuordnung)
    w["Bild.Lageplan"] = _lageplan(db, vertrag_id, zuordnung)
    return w


def _version(db, vertrag_id: int) -> str | None:
    with db.get_cursor() as cur:
        cur.execute("SELECT xmin::text AS v FROM pacht.vertragstext_entwurf WHERE vertrag_id = %s;", (vertrag_id,))
        r = cur.fetchone()
    return r["v"] if r else None


def _fassungen(db, vertrag_id: int) -> list[dict[str, Any]]:
    with db.get_cursor() as cur:
        cur.execute("""SELECT id, titel, version, ist_aktiv, erstellt_am, ersteller,
                              (metadaten -> 'quelle') IS NOT NULL AS mit_entwurf,
                              COALESCE(metadaten -> 'fehlend', '[]'::jsonb) AS fehlend
                       FROM pacht.dokument WHERE vertrag_id = %s AND dokument_art_code = %s
                       ORDER BY version DESC NULLS LAST, id DESC;""", (vertrag_id, vt.DOKUMENT_ART))
        return [dict(r) for r in cur.fetchall()]


# --- Lesen ------------------------------------------------------------------------------------------------------
def platzhalter() -> dict[str, Any]:
    return {"gruppen": [{"gruppe": g, "eintraege": [{"schluessel": s, "text": t} for s, t in liste]}
                        for g, liste in vs.gruppen()],
            "nur_kopf_fuss": sorted(vs.NUR_KOPF_FUSS), "musterwerte": {k: v for k, v in vs.MUSTERWERTE.items()
                                                                      if not k.startswith("_")}}


def lesen(db, nummer: str) -> dict[str, Any]:
    v = vertrag_lesen(db, nummer)
    svc = _dienst(db)
    entwurf = svc.entwurf(v["id"])
    if entwurf is not None:
        if entwurf.get("format") != FORMAT:  # alter Stand aus dem Plugin (Qt-HTML): zum Bearbeiten umwandeln
            entwurf = {**inhalt_normalisieren(entwurf), "_bearbeiter": entwurf.get("_bearbeiter"),
                       "_aktualisiert_am": entwurf.get("_aktualisiert_am")}
        entwurf = {k: v_ for k, v_ in entwurf.items() if not k.startswith("_")} | {
            "bearbeiter": entwurf.get("_bearbeiter"), "aktualisiert_am": entwurf.get("_aktualisiert_am")}
    return {"vertragsnummer": v["vertragsnummer"], "vertrag_id": v["id"], "entwurf": entwurf,
            "version": _version(db, v["id"]), "vorlagen": svc.liste_vorlagen(v.get("vertragsart")),
            "fassungen": _fassungen(db, v["id"]), "abschnitt_typen": [{"code": c, "titel": t}
                                                                      for c, t in vt.ABSCHNITT_TYPEN],
            "standard_layout": vs.standard_layout()}


def grundgerueste(db) -> int:
    return _dienst(db).grundgerueste_anlegen(db.benutzer.akteur)


def vorlage_mit_bausteinen(db, vorlage_id: int, vertragsart: str | None) -> dict[str, Any]:
    """Vorlage samt den je Abschnitt wählbaren Bausteinen (für „Aus Vorlage anlegen“)."""
    svc = _dienst(db)
    try:
        v = svc.vorlage(vorlage_id)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
    for a in v["abschnitte"]:
        a["bausteine"] = [{"id": b["id"], "bezeichnung": b["bezeichnung"], "version": b["version"]}
                          for b in svc.liste_bausteine(a["abschnitt_typ"], vertragsart)]
    return v


# --- Schreiben --------------------------------------------------------------------------------------------------
def anlegen(db, nummer: str, vorlage_id: int, auswahl: dict | None, ersetzen: bool) -> dict[str, Any]:
    v = vertrag_lesen(db, nummer)
    svc = _dienst(db)
    if svc.entwurf(v["id"]) is not None and not ersetzen:
        raise schreiben.Unzulaessig("Für diesen Vertrag gibt es schon einen Entwurf.")
    try:
        inhalt = svc.entwurf_aus_vorlage(vorlage_id, {int(k): (int(b) if b else None)
                                                      for k, b in (auswahl or {}).items()})
    except ValueError as exc:
        raise schreiben.Unzulaessig(str(exc)) from exc
    svc.entwurf_speichern(v["id"], inhalt_normalisieren(inhalt), db.benutzer.akteur)
    return lesen(db, nummer)


def speichern(db, nummer: str, version: str | None, inhalt: dict) -> dict[str, Any]:
    """Ganzen Entwurf speichern; ist er inzwischen (auch im Plugin) geändert worden → 409 mit dem aktuellen Stand."""
    v = vertrag_lesen(db, nummer)
    with db.get_cursor() as cur:
        cur.execute("SELECT xmin::text AS v, bearbeiter FROM pacht.vertragstext_entwurf WHERE vertrag_id = %s "
                    "FOR UPDATE;", (v["id"],))
        r = cur.fetchone()
    if (r["v"] if r else None) != version:
        raise HTTPException(409, f"Der Entwurf wurde inzwischen{' von ' + r['bearbeiter'] if r and r['bearbeiter'] else ''} "
                                 "geändert. Bitte neu laden – Ihre Änderungen bleiben im Editor, bis Sie neu laden.")
    if not isinstance(inhalt.get("abschnitte"), list):
        raise schreiben.Unzulaessig("Der Entwurf braucht Abschnitte.")
    sauber = {k: inhalt.get(k) for k in ("vorlage_id", "vorlage", "titel", "layout", "abschnitte", "anlagen")}
    sauber["layout"] = {k: x for k, x in (sauber.get("layout") or {}).items() if k in vs.standard_layout()}
    _layout_pruefen(sauber["layout"])
    sauber["abschnitte"] = [{k: a.get(k) for k in ("titel", "abschnitt_typ", "nummeriert", "pflicht", "aktiv", "html",
                                                   "herkunft")} for a in sauber["abschnitte"]]
    sauber["anlagen"] = [str(x)[:300] for x in (sauber.get("anlagen") or [])][:50]
    _dienst(db).entwurf_speichern(v["id"], inhalt_normalisieren(sauber), db.benutzer.akteur)
    return {"version": _version(db, v["id"])}


def loeschen(db, nummer: str) -> None:
    _dienst(db).entwurf_loeschen(vertrag_lesen(db, nummer)["id"])


def _inhalt(db, vertrag_id: int, inhalt: dict | None) -> dict:
    """Übergebener (ungespeicherter) Stand des Editors – sonst der gespeicherte Entwurf."""
    if inhalt is not None:
        return inhalt_normalisieren(inhalt)
    e = _dienst(db).entwurf(vertrag_id)
    if e is None:
        raise HTTPException(404, "Für diesen Vertrag gibt es noch keinen Entwurf.")
    return inhalt_normalisieren({k: x for k, x in e.items() if not k.startswith("_")})


def satz(db, nummer: str, inhalt: dict | None, zuordnung: str) -> tuple[vs.Satz, dict, dict]:
    v = vertrag_lesen(db, nummer)
    quelle = _inhalt(db, v["id"], inhalt)
    w = werte(db, v["id"], zuordnung)
    return vt.VertragstextService.satz(quelle, w), quelle, w


def vorschau_pdf(db, nummer: str, inhalt: dict | None, zuordnung: str) -> tuple[bytes, list[str]]:
    s, _q, _w = satz(db, nummer, inhalt, zuordnung)
    return pdf(s), s.fehlend


def als_odt(db, nummer: str, inhalt: dict | None, zuordnung: str) -> bytes:
    s, _q, _w = satz(db, nummer, inhalt, zuordnung)
    return odt(s)


def endfassung(db, nummer: str, inhalt: dict | None, zuordnung: str) -> dict[str, Any]:
    """Wie `VertragstextService.endfassung` im Plugin, mit dem PDF aus WeasyPrint."""
    v = vertrag_lesen(db, nummer)
    s, quelle, w = satz(db, nummer, inhalt, zuordnung)
    daten = pdf(s)
    nr = str(w.get("Vertrag.Nummer") or v["id"])
    titel = f"{(quelle.get('titel') or 'Vertragstext').strip()} {nr}"
    meta = {"vorlage": quelle.get("vorlage"), "vorlage_id": quelle.get("vorlage_id"),
            "bausteine": [dict(a["herkunft"], abschnitt=a.get("titel")) for a in quelle.get("abschnitte") or []
                          if a.get("herkunft") and a.get("aktiv", True)],
            "werte": vt.VertragstextService.eingefrorene_werte(w), "fehlend": s.fehlend, "quelle": quelle,
            "satz": "web"}
    st = WebStammdaten(db, zuordnung)
    try:
        dokument_id = DokumentService(db, st).add_version(v["id"], vt.DOKUMENT_ART, {
            "titel": titel[:255],
            "dateiname": f"Vertragstext_{safe_filename(nr)}_{datetime.now():%Y%m%d-%H%M%S}.pdf",
            "mime_type": "application/pdf", "inhalt": daten, "ersteller": db.benutzer.akteur,
            "metadaten": json.loads(json.dumps(meta, default=str))})
    except ValueError as exc:
        raise schreiben.Unzulaessig(str(exc)) from exc
    _arbeitsplatzpfad(db, dokument_id, st)
    text_speichern(db, dokument_id, daten, "vertragstext.pdf")
    _dienst(db).entwurf_speichern(v["id"], quelle, db.benutzer.akteur)
    with db.get_cursor() as cur:
        cur.execute("SELECT version FROM pacht.dokument WHERE id = %s;", (dokument_id,))
        version = cur.fetchone()["version"]
    return {"dokument_id": dokument_id, "version": version, "fehlend": s.fehlend, "titel": titel}


def aus_fassung(db, nummer: str, dokument_id: int) -> dict[str, Any]:
    """Den Entwurf einer abgelegten Fassung wieder als aktuellen Entwurf übernehmen."""
    v = vertrag_lesen(db, nummer)
    with db.get_cursor() as cur:
        cur.execute("SELECT metadaten FROM pacht.dokument WHERE id = %s AND vertrag_id = %s AND dokument_art_code = %s;",
                    (dokument_id, v["id"], vt.DOKUMENT_ART))
        r = cur.fetchone()
    if not r:
        raise HTTPException(404, "Diese Fassung gibt es nicht.")
    try:
        quelle = _dienst(db).entwurf_aus_dokument(v["id"], r["metadaten"] or {}, db.benutzer.akteur)
    except ValueError as exc:
        raise schreiben.Unzulaessig(str(exc)) from exc
    _dienst(db).entwurf_speichern(v["id"], inhalt_normalisieren(quelle), db.benutzer.akteur)
    return lesen(db, nummer)


# --- Stammdaten: Vorlagen, Textbausteine, Verpächter (#310, Recht stammdaten_pflegen) ---------------------------
def _zeit(r: dict) -> dict:
    return {k: (x.isoformat() if isinstance(x, datetime) else x) for k, x in r.items()}


def bausteine(db, typ: str | None, art: str | None, inaktive: bool) -> list[dict[str, Any]]:
    return [_zeit({k: x for k, x in b.items() if k != "inhalt_html"})
            for b in _dienst(db).liste_bausteine(typ or None, art or None, nur_aktive=not inaktive)]


def baustein(db, baustein_id: int) -> dict[str, Any]:
    svc = _dienst(db)
    try:
        b = svc.baustein(baustein_id)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
    b["inhalt_html"] = normalisieren(b["inhalt_html"])
    b["versionen"] = [_zeit(dict(v, inhalt_html=normalisieren(v["inhalt_html"]))) for v in svc.versionen(baustein_id)]
    return _zeit(b)


def baustein_speichern(db, baustein_id: int | None, daten: dict, version: int | None) -> dict[str, Any]:
    """Neu oder geändert; ein geänderter Text wird eine neue Version. `version`: Stand beim Laden (Konfliktschutz)."""
    svc = _dienst(db)
    if baustein_id is not None:
        with db.get_cursor() as cur:
            cur.execute("SELECT id FROM pacht.textbaustein WHERE id = %s FOR UPDATE;", (baustein_id,))
            if not cur.fetchone():
                raise HTTPException(404, "Den Textbaustein gibt es nicht (mehr).")
            cur.execute("SELECT max(version) AS v, (array_agg(bearbeiter ORDER BY version DESC))[1] AS wer "
                        "FROM pacht.textbaustein_version WHERE baustein_id = %s;", (baustein_id,))
            r = cur.fetchone()
        if r["v"] != version:
            raise HTTPException(409, f"Der Textbaustein wurde inzwischen geändert (Version {r['v']}"
                                     f"{', ' + r['wer'] if r['wer'] else ''}). Bitte neu laden.")
    try:
        bid = svc.baustein_speichern(baustein_id, str(daten.get("bezeichnung") or ""), str(daten.get("abschnitt_typ") or ""),
                                     normalisieren(daten.get("inhalt_html")), [str(a) for a in daten.get("vertragsarten") or []],
                                     bool(daten.get("aktiv", True)), db.benutzer.akteur)
    except ValueError as exc:
        raise schreiben.Unzulaessig(str(exc)) from exc
    return baustein(db, bid)


def vorlagen(db, inaktive: bool) -> list[dict[str, Any]]:
    return _dienst(db).liste_vorlagen(nur_aktive=not inaktive)


def _vorlage_version(db, vorlage_id: int) -> str | None:
    with db.get_cursor() as cur:
        cur.execute("SELECT xmin::text AS v FROM pacht.vertragsvorlage WHERE id = %s;", (vorlage_id,))
        r = cur.fetchone()
    return r["v"] if r else None


def vorlage_lesen(db, vorlage_id: int) -> dict[str, Any]:
    v = vorlage_mit_bausteinen(db, vorlage_id, None)
    v["layout"] = inhalt_normalisieren({"layout": v["layout"], "abschnitte": []})["layout"]
    v["version"] = _vorlage_version(db, vorlage_id)
    return v


def vorlage_speichern(db, vorlage_id: int | None, daten: dict, version: str | None) -> dict[str, Any]:
    if vorlage_id is not None:
        with db.get_cursor() as cur:
            cur.execute("SELECT xmin::text AS v FROM pacht.vertragsvorlage WHERE id = %s FOR UPDATE;", (vorlage_id,))
            r = cur.fetchone()
        if not r:
            raise HTTPException(404, "Die Vorlage gibt es nicht (mehr).")
        if r["v"] != version:
            raise HTTPException(409, "Die Vorlage wurde inzwischen geändert. Bitte neu laden.")
    layout = inhalt_normalisieren({"layout": daten.get("layout") or {}, "abschnitte": []})["layout"]
    _layout_pruefen(layout)
    sauber = {"id": vorlage_id, "bezeichnung": daten.get("bezeichnung"), "vertragsart_code": daten.get("vertragsart_code"),
              "titel": daten.get("titel"), "aktiv": daten.get("aktiv", True), "layout": layout,
              "abschnitte": [{k: a.get(k) for k in ("titel", "abschnitt_typ", "pflicht", "nummeriert",
                                                    "standard_baustein_id")} for a in daten.get("abschnitte") or []]}
    try:
        vid = _dienst(db).vorlage_speichern(sauber)
    except ValueError as exc:
        raise schreiben.Unzulaessig(str(exc)) from exc
    return vorlage_lesen(db, vid)


def vorlage_loeschen(db, vorlage_id: int) -> None:
    _dienst(db).vorlage_loeschen(vorlage_id)


def verpaechter(db) -> dict[str, str]:
    return _dienst(db).verpaechter()


def verpaechter_speichern(db, angaben: dict) -> dict[str, str]:
    _dienst(db).set_verpaechter({f: str(angaben.get(f) or "") for f in vt.VERPAECHTER_FELDER})
    return verpaechter(db)


def muster_pdf(db, vorlage: dict | None, baustein_html: str | None, zuordnung: str) -> tuple[bytes, list[str]]:
    """Vorschau mit den Musterwerten (Demobestand): eine Vorlage mit ihren Standard-Bausteinen oder ein Baustein."""
    werte = dict(vs.MUSTERWERTE, **{"Bild.Logo": _logo(db, zuordnung)})
    vp = verpaechter(db)
    for feld, schluessel in (("name", "Verpächter.Name"), ("anschrift", "Verpächter.Anschrift"), ("ort", "Verpächter.Ort"),
                             ("vertreten", "Verpächter.Vertreten")):
        if vp.get(feld):
            werte[schluessel] = vp[feld]
    if baustein_html is not None:
        inhalt = {"titel": "", "layout": {"unterschrift": False, "anlagenverzeichnis": False},
                  "abschnitte": [{"titel": "", "html": baustein_html, "nummeriert": False}]}
    else:
        svc = _dienst(db)
        abschnitte = []
        for a in (vorlage or {}).get("abschnitte") or []:
            html_text = ""
            if a.get("standard_baustein_id"):
                try:
                    html_text = svc.baustein(int(a["standard_baustein_id"]))["inhalt_html"]
                except ValueError:
                    html_text = ""
            abschnitte.append({"titel": a.get("titel") or "", "html": html_text, "nummeriert": bool(a.get("nummeriert", True))})
        inhalt = {"titel": (vorlage or {}).get("titel") or "", "layout": (vorlage or {}).get("layout") or {},
                  "abschnitte": abschnitte, "anlagen": ["Lageplan"]}
    s = vt.VertragstextService.satz(inhalt_normalisieren(inhalt), werte)
    return pdf(s), s.fehlend


# --- Umstellung: Qt-HTML → Web-Format, Bearbeitung nur noch im Web ----------------------------------------------
def umstellung_stand(db) -> dict[str, Any]:
    svc = _dienst(db)
    bausteine_alt = sum(1 for b in svc.liste_bausteine(nur_aktive=False)
                        if normalisieren(b["inhalt_html"]) != b["inhalt_html"])
    vorlagen_alt = 0
    for v in svc.liste_vorlagen(nur_aktive=False):
        lay = svc.vorlage(v["id"])["layout"]
        if any(normalisieren(lay.get(k)) != (lay.get(k) or "") for k in ("kopf_html", "fuss_html", "kopf_erste_seite_html")):
            vorlagen_alt += 1
    with db.get_cursor() as cur:
        cur.execute("SELECT count(*) AS n FROM pacht.vertragstext_entwurf WHERE coalesce(inhalt ->> 'format', '') <> %s;",
                    (FORMAT,))
        entwuerfe_alt = cur.fetchone()["n"]
    return {"nur_im_web": svc.nur_im_web(), "bausteine": bausteine_alt, "vorlagen": vorlagen_alt,
            "entwuerfe": entwuerfe_alt}


def umstellen(db, aktiv: bool) -> dict[str, Any]:
    """Alle Texte einmalig ins Web-Format bringen (Bausteine als neue Version) und die Bearbeitung auf das Web
    festlegen – bzw. mit `aktiv=False` dem Plugin wieder erlauben (Rückweg im Parallelbetrieb)."""
    svc = _dienst(db)
    n = {"bausteine": 0, "vorlagen": 0, "entwuerfe": 0}
    if aktiv:
        for b in svc.liste_bausteine(nur_aktive=False):
            neu = normalisieren(b["inhalt_html"])
            if neu != b["inhalt_html"]:
                svc.baustein_speichern(b["id"], b["bezeichnung"], b["abschnitt_typ"], neu, b["vertragsarten"], b["aktiv"],
                                       f"Umstellung Web-Format – {db.benutzer.akteur}")
                n["bausteine"] += 1
        for v in svc.liste_vorlagen(nur_aktive=False):
            voll = svc.vorlage(v["id"])
            layout = inhalt_normalisieren({"layout": voll["layout"], "abschnitte": []})["layout"]
            if layout != voll["layout"]:
                with db.get_cursor() as cur:
                    cur.execute("UPDATE pacht.vertragsvorlage SET layout = %s::jsonb, aktualisiert_am = now() WHERE id = %s;",
                                (json.dumps(layout), v["id"]))
                n["vorlagen"] += 1
        with db.get_cursor() as cur:
            cur.execute("SELECT vertrag_id, inhalt, bearbeiter FROM pacht.vertragstext_entwurf "
                        "WHERE coalesce(inhalt ->> 'format', '') <> %s;", (FORMAT,))
            alt = [dict(r) for r in cur.fetchall()]
        for e in alt:
            svc.entwurf_speichern(e["vertrag_id"], inhalt_normalisieren(e["inhalt"]), e["bearbeiter"] or db.benutzer.akteur)
            n["entwuerfe"] += 1
    with db.get_cursor() as cur:
        cur.execute("INSERT INTO pacht.einstellung (schluessel, wert) VALUES (%s, %s) ON CONFLICT (schluessel) "
                    "DO UPDATE SET wert = EXCLUDED.wert, aktualisiert_am = now();",
                    (vt.KEY_BEARBEITUNG, vt.NUR_WEB if aktiv else "plugin"))
    return {"umgestellt": n, **umstellung_stand(db)}
