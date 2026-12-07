"""
Vertragsliste der Web-Anwendung (Phase 1, #283) aus den Fachdiensten des Plugins: PachtRepository.list_vertraege,
fällige Aufgaben (AufgabenService) und Klon-Kennzeichen (VertragKopieService) – wie im Navigator des Plugins
(ui/panels/vertraege_panel.py), die Zusatzfilter hier mit festen Codes statt Anzeigetexten.
"""
from __future__ import annotations

from typing import Any, Callable

from pachtkern import vertrag_sortierung as vs
from pachtkern.aufgaben import AufgabenService
from pachtkern.repository import PachtRepository
from pachtkern.vertrag_kopie import VertragKopieService

from . import listen

STATUS = ("AKTIV", "ENTWURF", "GEKUENDIGT", "ABGELAUFEN", "RUHEND")


def _arten(v: dict) -> set[str]:
    return {d["art"] for d in (v.get("dokumente") or [])}


#: Zusatzfilter wie DOK_FILTER im Plugin – Code → (Bezeichnung, Prüfung)
FILTER: dict[str, tuple[str, Callable[[dict], bool]]] = {
    "alle": ("Dokumente: alle", lambda v: True),
    "mit_dokumenten": ("mit Dokumenten", lambda v: bool(_arten(v))),
    "ohne_dokumente": ("ohne Dokumente", lambda v: not _arten(v)),
    "ohne_scan": ("ohne Vertragsscan", lambda v: "VERTRAG_SCAN" not in _arten(v)),
    "ohne_lageplan": ("ohne Lageplan", lambda v: "LAGEPLAN" not in _arten(v)),
    "ohne_vertragstext": ("ohne Vertragstext", lambda v: "VERTRAGSTEXT" not in _arten(v)),
    "aufgabe_faellig": ("mit fälliger Aufgabe", lambda v: bool(v.get("aufgaben_faellig"))),
    "klon": ("Klone, noch zu prüfen", lambda v: bool(v.get("klon_pruefen"))),
    "fortfuehrung": ("mit offener ALKIS-Fortführung", lambda v: bool(v.get("hat_fortfuehrung"))),
}

#: sortierbare Spalten (zusätzlich „standard“: Einstellung vertraege.sortierung – Pächter oder Vertragsnummer)
SPALTEN = ("vertragsnummer", "paechter_name", "status", "vertragsart", "pachtbeginn", "pachtende", "gesamt_flaeche_ha",
           "jahrespacht_eur", "anzahl_lose", "aktenzeichen", "aufgaben_faellig")


def vertragsliste(db, suche: str = "", status: str = "", filter_: str = "alle", sortierung: str = "standard",
                  seite: int = 1, groesse: int = listen.GROESSE_STANDARD, nur: set[int] | None = None) -> dict[str, Any]:
    """`nur`: nur diese Verträge (Ansicht, #372)."""
    if status and status not in STATUS:
        raise listen.HTTPException(400, f"Unbekannter Status „{status}“.")
    if filter_ not in FILTER:
        raise listen.HTTPException(400, f"Unbekannter Filter „{filter_}“.")
    vertraege = PachtRepository(db).list_vertraege(search_text=suche, status_filter=status)
    try:
        faellig = AufgabenService(db).faellige_je_vertrag()
    except Exception:  # noqa: BLE001 – Aufgaben noch nicht eingerichtet
        faellig = {}
    try:
        klone = VertragKopieService(db).kennzeichen()
    except Exception:  # noqa: BLE001
        klone = {}
    for v in vertraege:
        v["aufgaben_faellig"] = faellig.get(v["id"], 0)
        k = klone.get(v["id"])
        v["klon_pruefen"] = bool(k and k["pruefen"])
        v["kopiert_aus"] = k["ursprung_nummer"] if k else None
    pruef = FILTER[filter_][1]
    treffer = [v for v in vertraege if pruef(v) and (nur is None or v["id"] in nur)]
    if sortierung in ("", "standard"):
        treffer = vs.sortieren(treffer, vs.lese_sortierung(db))
        sortierung = "standard"
    else:
        treffer = listen.sortiere(treffer, sortierung, SPALTEN)
    erg = listen.seite(treffer, seite, groesse, sortierung)
    erg["ungefiltert"] = len(vertraege)
    return erg


# --- Detail (Phase 1.2, #284) – Reiter wie im Detailbereich des Plugins ---------------------------------------------
def vertrag(db, nummer: str) -> dict[str, Any]:
    """Übersicht: dieselbe Zeile wie in der Vertragsliste (wie im Plugin), dazu Bezeichnung der Vertragsart,
    fällige Aufgaben und Klon-Kennzeichen. Bei mehreren Versionen gilt die aktuelle."""
    treffer = [v for v in PachtRepository(db).list_vertraege(search_text=nummer) if v["vertragsnummer"] == nummer]
    if not treffer:
        raise listen.HTTPException(404, f"Vertrag „{nummer}“ nicht gefunden.")
    v = next((t for t in treffer if t.get("ist_aktuelle_version")), max(treffer, key=lambda t: t.get("version") or 0))
    try:
        from pachtkern.vertragsarten import VertragsartService
        v["vertragsart_text"] = VertragsartService(db).bezeichnungen().get(v.get("vertragsart"), v.get("vertragsart"))
    except Exception:  # noqa: BLE001
        v["vertragsart_text"] = v.get("vertragsart")
    try:
        v["aufgaben_faellig"] = AufgabenService(db).faellige_je_vertrag().get(v["id"], 0)
    except Exception:  # noqa: BLE001
        v["aufgaben_faellig"] = 0
    try:
        k = VertragKopieService(db).kennzeichen().get(v["id"])
        v["klon_pruefen"], v["kopiert_aus"] = bool(k and k["pruefen"]), (k["ursprung_nummer"] if k else None)
    except Exception:  # noqa: BLE001
        v["klon_pruefen"], v["kopiert_aus"] = False, None
    # Kopfdaten zum Bearbeiten (die Listenzeile enthält nicht alle) und Versionskennung (#305)
    with db.get_cursor() as cur:
        cur.execute(f"SELECT {', '.join(FELDER)}, xmin::text AS zeilenversion FROM pacht.vertrag WHERE id = %s;",
                    (v["id"],))
        kopf = dict(cur.fetchone())
    v.update(kopf)
    return v


def pachtflaechen(db, vertrag_id: int) -> list[dict[str, Any]]:
    """Lose mit ihren ALKIS-Flurstücksbezügen (wie Reiter „Pachtflächen“)."""
    repo = PachtRepository(db)
    lose = repo.list_flaechen_for_vertrag(vertrag_id)
    for lo in lose:
        lo.pop("geom", None)
        lo["flurstuecke"] = repo.list_flurstueck_refs_for_flaeche(lo["pacht_flaeche_id"])
        for r in lo["flurstuecke"]:
            r.pop("geom", None)
            r.pop("flurstueck_geom_snapshot", None)
    return lose


def dokumente(db, vertrag_id: int) -> list[dict[str, Any]]:
    """Dokumente ohne Inhalt; der Ablagepfad bleibt intern."""
    from pachtkern.dokumente import DokumentService, StammdatenService

    erg = DokumentService(db, StammdatenService(db)).list_dokumente(vertrag_id)
    with db.get_cursor() as cur:  # Freigabe für das Pächter-Paket (#371)
        cur.execute("SELECT id, fuer_paechter FROM pacht.dokument WHERE vertrag_id = %s;", (vertrag_id,))
        frei = {r["id"]: r["fuer_paechter"] for r in cur.fetchall()}
    for d in erg:
        d.pop("dateipfad", None)
        d["fuer_paechter"] = bool(frei.get(d["id"]))
    return erg


def aufgaben(db, vertrag_id: int, mit_erledigten: bool = False) -> list[dict[str, Any]]:
    return AufgabenService(db).list_fuer_vertrag(vertrag_id, mit_erledigten=mit_erledigten)


def vorgang(db, vertrag_id: int, mit_bearbeitung: bool = False, bank: bool = False) -> dict[str, Any]:
    """Vorgangsakte des Vertrags (fachliche Sicht, auf Wunsch mit Bearbeitungen)."""
    from pachtkern.vorgang import BEARBEITUNG, FACHLICH, VorgangService

    svc = VorgangService(db)
    vg = svc.vorgang("VERTRAG", vertrag_id)
    if vg is None:
        return {"vorgang": None, "aktionen": []}
    ebenen = (FACHLICH, BEARBEITUNG) if mit_bearbeitung else (FACHLICH,)
    from .bankdaten import aktionen_schwaerzen

    return {"vorgang": dict(vg.__dict__, titel=vg.titel),
            "aktionen": aktionen_schwaerzen(svc.aktionen(vg.id, ebenen=ebenen), bank)}


# --- Bearbeiten (Phase 2.4, #305) -------------------------------------------------------------------------------
import re  # noqa: E402
from datetime import date  # noqa: E402

from . import schreiben  # noqa: E402

#: Kopfdaten wie im Vertragsdialog des Plugins (ui/vertrag_dialog.py)
FELDER = ("vertragsnummer", "paechter_id", "vertragsart", "status", "pachtbeginn", "pachtende",
          "kuendigungsfrist_monate", "auto_verlaengerung_jahre", "zahlungsweise", "pachtzins_pauschal_eur",
          "aktenzeichen", "besondere_vereinbarungen")
ZAHLUNGSWEISEN = {"JAEHRLICH": "jährlich", "HALBJAEHRLICH": "halbjährlich", "QUARTALSWEISE": "vierteljährlich",
                  "MONATLICH": "monatlich"}


def _datum(w) -> date | None:
    if w in (None, ""):
        return None
    if isinstance(w, date):
        return w
    try:
        return date.fromisoformat(str(w)[:10])
    except ValueError as exc:
        raise schreiben.Unzulaessig(f"Ungültiges Datum „{w}“.") from exc


def vorgaben(db) -> dict[str, Any]:
    """Auswahlwerte und Vorschläge für das Formular (wie der Vertragsdialog des Plugins)."""
    from pachtkern.dokumente import pachtzins_berechnet
    from pachtkern.vertragsarten import VertragsartService

    jahr = date.today().year
    praefix = f"PV-{jahr}-"
    with db.get_cursor() as cur:
        cur.execute("SELECT max(substring(vertragsnummer FROM %s)::int) AS n FROM pacht.vertrag "
                    "WHERE vertragsnummer ~ %s;", (f"^{re.escape(praefix)}(\\d+)$", f"^{re.escape(praefix)}\\d+$"))
        n = cur.fetchone()["n"] or 0
    return {"vertragsnummer": f"{praefix}{n + 1:03d}", "pachtbeginn": f"{jahr}-10-01", "pachtende": f"{jahr + 6}-09-30",
            "arten": [{"code": a["code"], "titel": a["bezeichnung"], "aktiv": a.get("aktiv", True)}
                      for a in VertragsartService(db).liste()],
            "status": list(STATUS), "zahlungsweisen": [{"code": k, "titel": t} for k, t in ZAHLUNGSWEISEN.items()],
            "pachtzins_berechnet": pachtzins_berechnet(db)}


def pruefen(db, daten: dict, vertrag_id: int | None = None, alt: dict | None = None) -> None:
    """Prüfung vor dem Speichern; `daten` enthält nur die geänderten Felder (beim Anlegen alle)."""
    from pachtkern.vertragsarten import VertragsartService

    g = {**(alt or {}), **daten}
    if "vertragsnummer" in daten:
        nr = str(daten["vertragsnummer"] or "").strip()
        if not nr:
            raise schreiben.Unzulaessig("Bitte eine Vertragsnummer angeben.")
        with db.get_cursor() as cur:
            cur.execute("SELECT 1 FROM pacht.vertrag WHERE vertragsnummer = %s AND id IS DISTINCT FROM %s;",
                        (nr, vertrag_id))
            if cur.fetchone():
                raise schreiben.Unzulaessig(f"Die Vertragsnummer {nr} ist schon vergeben.")
    if "paechter_id" in daten:
        with db.get_cursor() as cur:
            cur.execute("SELECT aktiv FROM pacht.partei WHERE id = %s;", (daten["paechter_id"],))
            r = cur.fetchone()
        if not r:
            raise schreiben.Unzulaessig("Bitte einen vorhandenen Pächter wählen.")
    if "status" in daten and daten["status"] not in STATUS:
        raise schreiben.Unzulaessig("Unbekannter Status.")
    if "zahlungsweise" in daten and daten["zahlungsweise"] not in ZAHLUNGSWEISEN:
        raise schreiben.Unzulaessig("Unbekannte Zahlungsweise.")
    if "vertragsart" in daten and daten["vertragsart"] not in {a["code"] for a in VertragsartService(db).liste()}:
        raise schreiben.Unzulaessig("Unbekannte Vertragsart.")
    beginn, ende = _datum(g.get("pachtbeginn")), _datum(g.get("pachtende"))
    if "pachtbeginn" in daten and not beginn:
        raise schreiben.Unzulaessig("Bitte den Pachtbeginn angeben.")
    if beginn and ende and ende < beginn:
        raise schreiben.Unzulaessig("Das Pachtende liegt vor dem Pachtbeginn.")
    for feld, titel, hoechstens in (("kuendigungsfrist_monate", "Kündigungsfrist", 60),
                                    ("auto_verlaengerung_jahre", "Verlängerung", 20)):
        if feld in daten:
            try:
                if not 0 <= int(daten[feld]) <= hoechstens:
                    raise ValueError
            except (TypeError, ValueError) as exc:
                raise schreiben.Unzulaessig(f"{titel}: eine ganze Zahl von 0 bis {hoechstens}.") from exc
    if daten.get("pachtzins_pauschal_eur") not in (None, ""):
        try:
            if float(str(daten["pachtzins_pauschal_eur"]).replace(",", ".")) < 0:
                raise ValueError
        except ValueError as exc:
            raise schreiben.Unzulaessig("Jahrespacht: ein Betrag ab 0.") from exc


def anlegen(db, daten: dict) -> str:
    fremd = sorted(set(daten) - set(FELDER))
    if fremd:
        raise schreiben.Unzulaessig(f"Unbekannte Felder: {', '.join(fremd)}.")
    werte = {k: (None if isinstance(daten.get(k), str) and not daten[k].strip() else daten.get(k)) for k in FELDER}
    werte = {**{"vertragsart": "LANDPACHT", "status": "AKTIV", "kuendigungsfrist_monate": 6,
                "auto_verlaengerung_jahre": 1, "zahlungsweise": "JAEHRLICH"},
             **{k: w for k, w in werte.items() if w is not None}}
    for k in FELDER:
        werte.setdefault(k, None)
    if werte["paechter_id"] is None:
        raise schreiben.Unzulaessig("Bitte einen Pächter wählen.")
    pruefen(db, werte)
    PachtRepository(db).save_vertrag({**werte, "id": None})
    return str(werte["vertragsnummer"]).strip()


def aendern(db, nummer: str, version: str, aenderungen: dict, basis: dict) -> dict[str, Any]:
    v = vertrag(db, nummer)
    pruefen(db, aenderungen, v["id"], {k: v.get(k) for k in FELDER})
    return schreiben.aendern(db, "pacht.vertrag", v["id"], version, aenderungen, basis, FELDER)


def loeschen_pruefen(db, nummern: list[str]) -> list[dict[str, Any]]:
    from pachtkern.vertrag_loeschen import VertragLoeschenService

    svc = VertragLoeschenService(db)
    erg = svc.pruefen([vertrag(db, n)["id"] for n in nummern])
    for r in erg:
        r["mit_text"] = svc.mit_text(r["mit"])
    return erg


def loeschen(db, nummern: list[str]) -> list[str]:
    from pachtkern.vertrag_loeschen import VertragLoeschenService

    from .paechter import BegruendungFehlt

    try:
        return VertragLoeschenService(db).loeschen([vertrag(db, n)["id"] for n in nummern], db.grund,
                                                   db.benutzer.akteur)
    except ValueError as exc:
        if "Grund" in str(exc) or "Begründung" in str(exc):
            raise BegruendungFehlt("Für das Löschen eines Vertrags ist eine Begründung vorgeschrieben.") from exc
        raise schreiben.Unzulaessig(str(exc)) from exc
