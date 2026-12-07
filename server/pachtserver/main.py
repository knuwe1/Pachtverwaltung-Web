"""
FastAPI-Anwendung.
- Phase 0.1 (#268): Gesundheits- und Bereitschaftsprüfung
- Phase 0.2 (#269): Mandanten aus der Steuerdatenbank, eine Transaktion je Anfrage mit Prüfspur
- Phase 0.3 (#270): Anmeldung über OpenID Connect, fachliche Rollen und Rechte je Endpunkt
- Phase 0.5 (#272): Hintergrundaufgaben mit Fortschritt (Server-Sent Events)
- Phase 1.1 (#283): Listen seitenweise (Vertragsliste)
- Phase 1.2 (#284): Vertrag mit Reitern, persönliche Einstellungen
- Phase 1.3 (#285): Karte – Vektorkacheln, Ansichten, Ausdehnung
- Phase 1.4 (#286): Pächter und Flurstücke
- Phase 1.5 (#287): Globale Suche
- Phase 1.6 (#288): Dokumente, Aufgaben, Vorgänge und Statistik lesen
- Phase 1.7 (#289): Live-Aktualisierung (NOTIFY → Server-Sent Events)
- Phase 2.1 (#302): Schreiben mit Konfliktschutz, Begründungspflicht, Hinweis „wird gerade bearbeitet“
- Phase 2.2 (#303): Pächter anlegen, deaktivieren, reaktivieren, löschen
- Phase 2.3 (#304): Pächter-Doubletten – Arbeitsliste, Vergleich, Vereinigen
- Phase 2.4 (#305): Verträge anlegen, bearbeiten, löschen
- Phase 2.5 (#306): Verträge kopieren, vervielfältigen, zusammenführen, Klon-Kennzeichen
- Phase 2.6 (#307): Aufgaben bearbeiten
- Phase 2.7 (#308): Dokumente hochladen, Versionen, Angaben, löschen, Volltextsuche
- Phase 2.8 (#309): Vertragsscan mit Texterkennung, Dokumentenordner, Dokumentprüfung
- Phase 2.9 (#310): Vertragstext – Entwurf, PDF (WeasyPrint), ODT, Endfassung
- Phase 2.10 (#311): Stammdaten
- Phase 2.11 (#312): Vorgangsauszug und Integritätsprüfung
- Phase 3.1 (#333): Kartenbearbeitung – Ausschnitt, Prüfung vor dem Speichern, Teilen
- Phase 3.2 (#334): Pachtfläche anlegen (ganze Flurstücke)
- Phase 3.3 (#335): Pachtfläche bearbeiten – Umriss, Zuschnitt, Losangaben, Flächenprotokoll
- Phase 3.4 (#336): Pachtflächen beenden, wieder aktivieren, löschen, verschmelzen, umhängen
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from datetime import date
from pathlib import Path
from urllib.parse import unquote
from contextlib import asynccontextmanager
from typing import Iterator, Literal

import pachtkern
from pachtkern.lageplan_daten import LOGO_MAX_BYTES
import psycopg2
from fastapi import Body, Depends, FastAPI, HTTPException, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, StreamingResponse

from . import __version__, auftraege, flurstuecke as flurstueckdienst, karte, listen, paechter as paechterdienst
from . import gliederung as gliederungsdienst
from . import gliederung_pruefung
from . import aussendienst as aussendienstdienst
from . import serien_lageplaene
from . import protokoll
from . import kennzahlen
from . import zugriffsprotokoll as zugriffe
from . import bankdaten
from . import dateipruefung
from . import sicherung
from . import excel_import
from . import raeumliche_abfrage as raumdienst
from . import statistik_bericht, statistik_karte
from . import alkis_import
from . import fortfuehrungen
from . import paechter_paket
from . import ansichten as ansichtendienst
from . import suche as suchdienst, vertraege as vertragsdienst
from . import aufgaben as aufgabendienst, dokumente as dokumentdienst, statistik as statistikdienst
from . import kartendienste
from . import kartenkopie as kartenkopiedienst
from . import lageplan as lageplandienst
from . import vertragstext as vertragstextdienst
from . import geometrie as geometriedienst, pachtflaechen as pachtflaechendienst
from . import stammdaten as stammdatendienst
from . import dokumentenordner, dokumentpruefung, doubletten, live, schreiben, vertrag_aktionen, vertragsscan, vorgaenge as vorgangsdienst
from . import einstellungen as persoenlich
from . import rumpf
from .anmeldung import AnmeldeFehler, Anmeldung
from .bindung import Bindungen
from .config import Einstellungen
from .mandanten import Ausgelastet, Mandant, Mandantenverzeichnis
from .rechte import RECHTE, hat_recht, rechte_von
from .transaktion import Benutzer, TransaktionsDB, transaktion

WEB_CLIENT = "pachtverwaltung-web"
#: Höchstdauer eines Ereignisstroms (Server-Sent Events), auch bei länger gültigem Token (Web #18)
STROM_MAX_S = 15 * 60


def create_app(einstellungen: Einstellungen | None = None, anmeldung: Anmeldung | None = None,
               kennung_binden: bool | None = None) -> FastAPI:
    """`kennung_binden`: Kennung an die Konto-ID binden (#37); Vorgabe nur im Betrieb – Demo-Konten bekommen bei jedem
    Neuaufbau des Anmeldedienstes neue IDs, und Tests sollen nicht in die Demo-Datenbank schreiben."""
    e = einstellungen or Einstellungen.aus_umgebung()
    anm = anmeldung or _anmeldung_aus(e)
    verzeichnis = Mandantenverzeichnis(e.steuer_dsn, e.app_db_user, e.app_db_passwort) if e.steuer_dsn else None
    meldungen = live.Live(lambda kennung: verzeichnis.config(verzeichnis.mandant(kennung))) if verzeichnis else None

    @asynccontextmanager
    async def lebenszeit(_app):
        yield
        if meldungen:
            meldungen.schliessen()
        if verzeichnis:
            verzeichnis.schliessen()  # Verbindungspools beim Beenden schließen

    # Schnittstellenbeschreibung (/docs, /redoc, /openapi.json) nur in Entwicklung und Test (Sicherheit #15)
    offen = e.umgebung in ("entwicklung", "test")
    app = FastAPI(title="Kommunale Pachtverwaltung", version=__version__, lifespan=lebenszeit,
                  docs_url="/docs" if offen else None, redoc_url="/redoc" if offen else None,
                  openapi_url="/openapi.json" if offen else None)
    app.state.verzeichnis = verzeichnis
    protokoll.einrichten()
    app.add_middleware(protokoll.Zugriffsprotokoll)
    app.state.live = meldungen

    @app.exception_handler(schreiben.Konflikt)
    async def konflikt(_request, exc: schreiben.Konflikt):
        return JSONResponse({"detail": "Der Datensatz wurde inzwischen von jemand anderem geändert. Bitte je Feld "
                                       "entscheiden.", "konflikt": True, "version": exc.version,
                             "konflikte": jsonable_encoder(exc.konflikte), "aktuell": jsonable_encoder(exc.aktuell)},
                            status_code=409)

    @app.exception_handler(schreiben.Unzulaessig)
    async def unzulaessig(_request, exc: schreiben.Unzulaessig):
        return JSONResponse({"detail": str(exc)}, status_code=422)

    @app.exception_handler(psycopg2.Error)
    async def datenbankfehler(_request, exc: psycopg2.Error):
        fehlt = schreiben.begruendung_fehlt(exc)
        if fehlt:
            return JSONResponse(fehlt, status_code=422)
        # nur Art, SQLSTATE und Objekte – Meldung und DETAIL enthalten Feldwerte (Sicherheit #40)
        logging.getLogger("pachtserver").error("Datenbankfehler", exc_info=exc, extra={"fehler": protokoll.fehlertext(exc)})
        anfrage = protokoll.ANFRAGE.get()
        return JSONResponse({"detail": "Fehler in der Datenbank. Bitte erneut versuchen oder der Verwaltung melden"
                                       + (f" (Anfrage {anfrage})." if anfrage else "."), "anfrage": anfrage},
                            status_code=500)

    @app.exception_handler(Exception)
    async def unerwartet(_request, exc: Exception):
        """Unerwarteter Fehler: Starlette protokolliert ihn anschließend (über protokoll.Format, ohne Inhalte)."""
        anfrage = protokoll.ANFRAGE.get()
        return JSONResponse({"detail": "Unerwarteter Fehler. Bitte der Verwaltung melden"
                                       + (f" (Anfrage {anfrage})." if anfrage else "."), "anfrage": anfrage},
                            status_code=500)

    @app.exception_handler(paechterdienst.BegruendungFehlt)
    async def begruendung_dienst(_request, exc: Exception):
        return JSONResponse({"detail": str(exc), "begruendung_noetig": True}, status_code=422)

    @app.exception_handler(Ausgelastet)
    async def ausgelastet(_request, exc: Ausgelastet):
        return JSONResponse({"detail": str(exc)}, status_code=503, headers={"Retry-After": "5"})

    # --- Abhängigkeiten ---------------------------------------------------------------------------------------
    bindungen = Bindungen()
    bindung_pruefen = e.umgebung == "betrieb" if kennung_binden is None else kennung_binden

    def aktueller_mandant(mandant: str) -> Mandant:
        if verzeichnis is None:
            raise HTTPException(503, "Keine Steuerdatenbank konfiguriert (PACHT_STEUER_DSN).")
        m = verzeichnis.mandant(mandant)
        if m is None:
            raise HTTPException(404, f"Mandant „{mandant}“ ist nicht bekannt.")
        return m

    def anmeldebereich(m: Mandant) -> str:
        if not verzeichnis.bereich_eindeutig(m, mitnutzen_erlaubt=e.umgebung in ("entwicklung", "test")):
            raise HTTPException(503, f"Der Anmeldebereich der Kommune „{m.name}“ ist nicht eindeutig zugeordnet – "
                                     "Anmeldung gesperrt, bitte die Betreuung verständigen.")
        return m.bereich

    def aktueller_benutzer(request: Request, m: Mandant = Depends(aktueller_mandant)) -> Benutzer:
        """Person aus dem Zugriffstoken; das Token muss zum Anmeldebereich dieser Kommune gehören."""
        if anm is None:
            raise HTTPException(503, "Kein Anmeldedienst konfiguriert (PACHT_OIDC_URL).")
        kopf = request.headers.get("Authorization", "")
        token = kopf[7:].strip() if kopf[:7].lower() == "bearer " else ""
        bereich = anmeldebereich(m)
        try:
            b = anm.pruefe(token, bereich)
            # Kennung an das Konto gebunden (#37)
            if bindung_pruefen and not bindungen.passt(verzeichnis.pool(m), m.kennung, bereich, b.kennung, b.sub):
                raise AnmeldeFehler("Diese Kennung gehört zu einem anderen Konto. Bitte die Betreuung verständigen.",
                                    "bindung")
            return b
        except AnmeldeFehler as exc:
            kennzahlen.ANMELDUNG_FEHLER.labels(exc.grund).inc()
            raise HTTPException(401, str(exc), headers={"WWW-Authenticate": "Bearer"}) from exc

    def braucht_eines(*rechte: str):
        """Abhängigkeit: angemeldet und mit mindestens einem der Rechte (z. B. Aufgaben erledigen: bearbeiten oder
        Außendienst)."""
        def pruefen(b: Benutzer = Depends(aktueller_benutzer)) -> Benutzer:
            if not any(hat_recht(b.rollen, r) for r in rechte):
                raise HTTPException(403, f"Dafür fehlt Ihnen das Recht: {RECHTE[rechte[0]][0]}.")
            return b
        return pruefen

    def braucht(recht: str):
        """Abhängigkeit: angemeldet und mit diesem Recht – sonst 403 mit verständlicher Meldung."""
        if recht not in RECHTE:
            raise KeyError(recht)

        def pruefen(b: Benutzer = Depends(aktueller_benutzer)) -> Benutzer:
            if not hat_recht(b.rollen, recht):
                raise HTTPException(403, f"Dafür fehlt Ihnen das Recht: {RECHTE[recht][0]}.")
            return b
        return pruefen

    def db(request: Request, m: Mandant = Depends(aktueller_mandant),
           benutzer: Benutzer = Depends(aktueller_benutzer)) -> Iterator[TransaktionsDB]:
        # Begründung URL-kodiert (Kopfzeilen erlauben nur ISO-8859-1; Begründungen enthalten „…“ usw.)
        grund = unquote(request.headers.get("X-Pacht-Begruendung") or "") or None
        gv_text = request.headers.get("X-Pacht-Geschaeftsvorfall", "").strip()
        try:
            gv = int(gv_text) if gv_text else None
            if gv is not None and gv >= 0:
                raise ValueError
        except ValueError as exc:
            raise HTTPException(400, "X-Pacht-Geschaeftsvorfall: negative Kennung aus /geschaeftsvorfall.") from exc
        with transaktion(verzeichnis.pool(m), verzeichnis.config(m), benutzer, "Web", grund, gv) as t:
            if not t.geschaeftsvorfall_passt():
                raise HTTPException(400, "X-Pacht-Geschaeftsvorfall: unbekannte oder fremde Kennung – bitte über "
                                         "/geschaeftsvorfall eine neue holen.")
            yield t

    # Endpunkte nehmen die Transaktion nur über DB: scope="function" schließt sie (COMMIT) ab, bevor die Antwort gesendet
    # wird. Mit dem Standard (scope="request") käme der Erfolg beim Client vor dem COMMIT an – seine nächste Anfrage fände
    # den neuen Datensatz nicht, und ein scheiternder COMMIT bliebe ihm verborgen.
    DB = Depends(db, scope="function")

    def _mit_hinweisen(erg, hinweise: list[str]):
        """Hinweise der Dateiprüfung (#45, z. B. aktive PDF-Inhalte) an die Antwort hängen."""
        if hinweise and isinstance(erg, dict):
            return {**erg, "pruefhinweise": hinweise}
        return erg

    # --- Endpunkte --------------------------------------------------------------------------------------------
    @app.get("/api/gesundheit")
    def gesundheit():
        """Lebt der Dienst? Immer 200, solange der Prozess läuft. Version und Umgebung nur außerhalb des Betriebs."""
        return {"status": "ok", "version": __version__, "umgebung": e.umgebung} if offen else {"status": "ok"}

    @app.get("/metrics", include_in_schema=False)
    def metrics(request: Request):
        """Kennzahlen für Prometheus (#46). Nur im internen Netz: nginx reicht /metrics nicht weiter; mit
        PACHT_KENNZAHLEN_TOKEN zusätzlich nur mit diesem Bearer-Token."""
        if not kennzahlen.zugelassen(request.headers.get("Authorization")):
            raise HTTPException(401, "Kennzahlen nur mit gültigem Token.", headers={"WWW-Authenticate": "Bearer"})
        inhalt, art = kennzahlen.ausgabe(verzeichnis)
        return Response(inhalt, media_type=art)

    @app.get("/api/bereit")
    def bereit(response: Response):
        """Ist der Dienst einsatzbereit (Steuerdatenbank erreichbar)? Sonst 503."""
        if verzeichnis is None:
            response.status_code = 503
            return {"bereit": False, "steuerung": "keine Steuerdatenbank konfiguriert (PACHT_STEUER_DSN)"}
        try:
            anzahl = len(verzeichnis.alle())
        except psycopg2.Error as exc:
            # Einzelheiten (Host, Benutzer) nur ins Protokoll, nicht in die öffentliche Antwort (Sicherheit #15)
            logging.getLogger("pachtserver").warning("Bereitschaft: Steuerdatenbank nicht erreichbar",
                                                     extra={"fehler": protokoll.fehlertext(exc)})
            response.status_code = 503
            return {"bereit": False, "steuerung": "Steuerdatenbank nicht erreichbar"}
        return {"bereit": True, "steuerung": "ok", "mandanten": anzahl} if not offen else \
            {"bereit": True, "steuerung": "ok", "mandanten": anzahl, "version": __version__}

    @app.get("/api/mandanten")
    def mandanten():
        """Mandanten zur Auswahl (Kennung und Name; keine Verbindungsdaten)."""
        if verzeichnis is None:
            raise HTTPException(503, "Keine Steuerdatenbank konfiguriert (PACHT_STEUER_DSN).")
        return [{"kennung": m.kennung, "name": m.name} for m in verzeichnis.alle(frisch=True).values()]

    @app.get("/api/m/{mandant}/anmeldung")
    def anmeldedaten(m: Mandant = Depends(aktueller_mandant)):
        """Öffentliche Angaben für die Anmeldung im Browser (OIDC mit PKCE)."""
        if anm is None:
            raise HTTPException(503, "Kein Anmeldedienst konfiguriert (PACHT_OIDC_URL).")
        return {"authority": anm.aussteller(anmeldebereich(m)), "client_id": WEB_CLIENT}

    @app.get("/api/m/{mandant}/ich")
    def ich(m: Mandant = Depends(aktueller_mandant), b: Benutzer = Depends(aktueller_benutzer)):
        """Angemeldete Person mit Rollen und Rechten – die Oberfläche blendet danach Funktionen ein."""
        return {"kennung": b.kennung, "name": b.name, "mandant": m.kennung, "rollen": sorted(b.rollen),
                "rechte": sorted(rechte_von(b.rollen))}

    @app.get("/api/m/{mandant}/bereit", dependencies=[Depends(braucht("lesen"))])
    def mandant_bereit(m: Mandant = Depends(aktueller_mandant), t: TransaktionsDB = DB):
        """Datenbank des Mandanten erreichbar, Schema vorhanden?"""
        with t.get_cursor() as cur:
            cur.execute("SELECT to_regclass('pacht.vertrag') IS NOT NULL AS schema_ok, "
                        "current_setting('pacht.bearbeiter', true) AS bearbeiter;")
            r = cur.fetchone()
        return {"mandant": m.kennung, "name": m.name, "schema": r["schema_ok"], "bearbeiter": r["bearbeiter"]}

    @app.get("/api/m/{mandant}/info", dependencies=[Depends(braucht("lesen"))])
    def mandant_info(m: Mandant = Depends(aktueller_mandant), t: TransaktionsDB = DB):
        """Systemangaben für „Über die Pachtverwaltung“: Version, Kommune, Datenbank, Schema, Kartenquellen."""
        with t.get_cursor() as cur:
            cur.execute("""SELECT current_setting('server_version') AS pg,
                                  (SELECT extversion FROM pg_extension WHERE extname = 'postgis') AS postgis,
                                  to_regclass('pacht_migration.angewendet') IS NOT NULL
                                  AND has_table_privilege('pacht_migration.angewendet', 'SELECT') AS darf;""")
            r = dict(cur.fetchone())
            r["migration"] = None
            if r["darf"]:  # das Leserecht vergibt die nächste Migration (_rechte_erneuern)
                cur.execute("SELECT lpad(nummer::text, 4, '0') || '_' || name AS m FROM pacht_migration.angewendet "
                            "ORDER BY nummer DESC LIMIT 1;")
                r["migration"] = (cur.fetchone() or {}).get("m")
        quellen = list(dict.fromkeys(d["quelle"] for d in kartendienste.dienste(m.einstellungen, t) if d.get("quelle")))
        return {"version": __version__, "kern": pachtkern.__version__, "kommune": m.name, "mandant": m.kennung, "postgresql": r["pg"],
                "postgis": r["postgis"], "migration": r["migration"], "kartenquellen": quellen}

    @app.get("/api/m/{mandant}/vertraege", dependencies=[Depends(braucht("lesen"))])
    def vertraege(suche: str = "", status: str = "", filter: str = "alle", sortierung: str = "standard",
                  seite: int = 1, groesse: int = listen.GROESSE_STANDARD, ansicht: int | None = None,
                  raum: str = "", t: TransaktionsDB = DB):
        """Vertragsliste seitenweise (Fachdienste des Plugins): Suche, Status, Zusatzfilter, Sortierung, Ansicht und
        räumliche Abfrage (#373, Kurzform aus raeumliche_abfrage.als_text)."""
        nur, im_raum = ansichtendienst.vertrag_ids(t, ansicht), raumdienst.vertrag_ids(t, raum)
        if im_raum is not None:
            nur = im_raum if nur is None else nur & im_raum
        return vertragsdienst.vertragsliste(t, suche, status, filter, sortierung, seite, groesse, nur=nur)

    @app.get("/api/m/{mandant}/vertraege-filter", dependencies=[Depends(braucht("lesen"))])
    def vertraege_filter():
        """Auswahlwerte der Vertragsliste für die Oberfläche."""
        return {"status": list(vertragsdienst.STATUS),
                "filter": [{"code": k, "titel": t} for k, (t, _) in vertragsdienst.FILTER.items()],
                "sortierung": ["standard", *vertragsdienst.SPALTEN]}

    # --- Verträge bearbeiten (#305) -----------------------------------------------------------------------------
    @app.get("/api/m/{mandant}/vertrag-neu", dependencies=[Depends(braucht("bearbeiten"))])
    def vertrag_vorgaben(t: TransaktionsDB = DB):
        """Vorschlag der Vertragsnummer, Laufzeit und Auswahlwerte für das Formular."""
        return vertragsdienst.vorgaben(t)

    @app.post("/api/m/{mandant}/vertraege", status_code=201, dependencies=[Depends(braucht("bearbeiten"))])
    def vertrag_anlegen(daten: dict = Body(..., embed=True), t: TransaktionsDB = DB):
        return {"vertragsnummer": vertragsdienst.anlegen(t, daten)}

    @app.post("/api/m/{mandant}/vertraege-loeschen/pruefen", dependencies=[Depends(braucht("endgueltig_loeschen"))])
    def vertraege_loeschen_pruefen(nummern: list[str] = Body(..., embed=True), t: TransaktionsDB = DB):
        """Je Vertrag: Hindernisse (Pachtflächen, Dokumente, Nachträge) und was mit ihm entfällt."""
        return vertragsdienst.loeschen_pruefen(t, nummern)

    @app.post("/api/m/{mandant}/vertraege-loeschen", dependencies=[Depends(braucht("endgueltig_loeschen"))])
    def vertraege_loeschen(nummern: list[str] = Body(..., embed=True), t: TransaktionsDB = DB):
        """Löschen mit Begründung (Pflicht) und Eintrag im Löschprotokoll – nichts, wenn einer nicht löschbar ist."""
        return {"geloescht": vertragsdienst.loeschen(t, nummern)}

    @app.get("/api/m/{mandant}/vertrag-kopie", dependencies=[Depends(braucht("bearbeiten"))])
    def vertrag_kopie_vorgaben(nummer: str, anzahl: int = 1, t: TransaktionsDB = DB):
        """Ursprung, übernehmbare Angaben (Vorwahl aus den Stammdaten), Pachtflächen-Optionen, Dokumente, Nummern."""
        return vertrag_aktionen.kopie_vorgaben(t, nummer, anzahl)

    @app.post("/api/m/{mandant}/vertrag-kopie", status_code=201, dependencies=[Depends(braucht("bearbeiten"))])
    def vertrag_kopieren(nummer: str = Body(...), neue: list[dict] = Body(...), felder: list[str] = Body(...),
                         flaechen: str = Body("OHNE"), status: str = Body("ENTWURF"),
                         pachtbeginn: str | None = Body(None), pruefen: bool = Body(True),
                         dokument_arten: list[str] = Body(default_factory=list), t: TransaktionsDB = DB):
        """Kopie (ein neuer Vertrag) oder Vervielfältigung (mehrere, ohne Pachtflächen)."""
        return {"vertragsnummern": vertrag_aktionen.kopieren(t, nummer, neue, felder, flaechen, status, pachtbeginn,
                                                             pruefen, dokument_arten)}

    @app.post("/api/m/{mandant}/vertrag-klon", dependencies=[Depends(braucht("bearbeiten"))])
    def vertrag_klon(nummer: str = Body(...), erledigt: bool = Body(True), t: TransaktionsDB = DB):
        """Kennzeichen „Klon – noch zu prüfen“ abschließen (erledigt) bzw. wieder setzen."""
        vertrag_aktionen.pruefung_abschliessen(t, nummer, erledigt)
        return {"ok": True}

    @app.get("/api/m/{mandant}/vertrag-zusammenfuehren", dependencies=[Depends(braucht("endgueltig_loeschen"))])
    def vertrag_zusammenfuehren_vorgaben(nummer: str, t: TransaktionsDB = DB):
        """Verträge desselben Pächters zur Auswahl."""
        return vertrag_aktionen.zusammenfuehren_vorgaben(t, nummer)

    @app.post("/api/m/{mandant}/vertrag-zusammenfuehren/pruefen", dependencies=[Depends(braucht("endgueltig_loeschen"))])
    def vertrag_zusammenfuehren_pruefen(ziel: str = Body(...), quellen: list[str] = Body(...),
                                        t: TransaktionsDB = DB):
        return vertrag_aktionen.zusammenfuehren_pruefen(t, ziel, quellen)

    @app.post("/api/m/{mandant}/vertrag-zusammenfuehren", dependencies=[Depends(braucht("endgueltig_loeschen"))])
    def vertrag_zusammenfuehren(ziel: str = Body(...), quellen: list[str] = Body(...),
                                pauschalpacht: float | None = Body(None), t: TransaktionsDB = DB):
        """Quellverträge in den Zielvertrag überführen und löschen (eine Transaktion)."""
        return vertrag_aktionen.zusammenfuehren(t, ziel, quellen, pauschalpacht, e.ablage_zuordnung)

    # --- Vertragstext (#310) -----------------------------------------------------------------------------------
    def _datei(daten: bytes, mime: str, name: str, art: str = "inline", fehlend: list[str] | None = None,
               hinweise: list[str] | None = None) -> Response:
        from urllib.parse import quote as q

        kopf = {"Content-Disposition": f'{art}; filename="{name.encode("ascii", "replace").decode()}"; '
                                       f"filename*=UTF-8''{q(name)}",
                "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"}
        if fehlend is not None:  # fehlende Angaben (Platzhalter ohne Wert) für den Hinweis in der Oberfläche
            kopf["X-Pacht-Fehlend"] = q(",".join(fehlend))
        if hinweise:  # z. B. Kartendienst antwortet nicht (Lageplan ohne diese Ebene)
            kopf["X-Pacht-Hinweis"] = q("\n".join(hinweise))
        return Response(daten, media_type=mime, headers=kopf)

    @app.get("/api/m/{mandant}/vertragstext-platzhalter", dependencies=[Depends(braucht("lesen"))])
    def vertragstext_platzhalter():
        """Platzhalter nach Gruppen (Auswahl und Autovervollständigung im Editor) und Musterwerte."""
        return vertragstextdienst.platzhalter()

    @app.get("/api/m/{mandant}/vertraege/{nummer:path}/vertragstext", dependencies=[Depends(braucht("lesen"))])
    def vertragstext_lesen(nummer: str, t: TransaktionsDB = DB):
        """Entwurf (Web-Format) mit Version, passende Vorlagen, abgelegte Fassungen."""
        return vertragstextdienst.lesen(t, nummer)

    # --- Stammdaten (#311) -------------------------------------------------------------------------------------
    SD = [Depends(braucht("stammdaten_pflegen"))]

    @app.get("/api/m/{mandant}/stammdaten/ersteller", dependencies=SD)
    def stammdaten_ersteller(inaktive: bool = False, t: TransaktionsDB = DB):
        return stammdatendienst.ersteller(t, inaktive)

    @app.post("/api/m/{mandant}/stammdaten/ersteller", status_code=201, dependencies=SD)
    def stammdaten_ersteller_neu(daten: dict = Body(..., embed=True), t: TransaktionsDB = DB):
        return stammdatendienst.ersteller_speichern(t, None, daten, None)

    @app.put("/api/m/{mandant}/stammdaten/ersteller/{ersteller_id}", dependencies=SD)
    def stammdaten_ersteller_aendern(ersteller_id: int, daten: dict = Body(...), version: str | None = Body(...),
                                     t: TransaktionsDB = DB):
        return stammdatendienst.ersteller_speichern(t, ersteller_id, daten, version)

    @app.delete("/api/m/{mandant}/stammdaten/ersteller/{ersteller_id}", dependencies=SD)
    def stammdaten_ersteller_entfernen(ersteller_id: int, t: TransaktionsDB = DB):
        """Ausblenden – erzeugte Dokumente behalten ihren Ersteller-Text."""
        stammdatendienst.ersteller_entfernen(t, ersteller_id)
        return {"ok": True}

    @app.get("/api/m/{mandant}/stammdaten/vertragsarten", dependencies=SD)
    def stammdaten_vertragsarten(t: TransaktionsDB = DB):
        return stammdatendienst.vertragsarten(t)

    @app.post("/api/m/{mandant}/stammdaten/vertragsarten", status_code=201, dependencies=SD)
    def stammdaten_vertragsart_neu(bezeichnung: str = Body(...), code: str = Body(""), t: TransaktionsDB = DB):
        return stammdatendienst.vertragsart_anlegen(t, bezeichnung, code)

    @app.put("/api/m/{mandant}/stammdaten/vertragsarten-reihenfolge", dependencies=SD)
    def stammdaten_vertragsarten_reihenfolge(codes: list[str] = Body(..., embed=True), t: TransaktionsDB = DB):
        return stammdatendienst.vertragsarten_reihenfolge(t, codes)

    @app.put("/api/m/{mandant}/stammdaten/vertragsarten/{code}", dependencies=SD)
    def stammdaten_vertragsart_aendern(code: str, bezeichnung: str = Body(...), aktiv: bool = Body(...),
                                       version: str | None = Body(...), t: TransaktionsDB = DB):
        return stammdatendienst.vertragsart_aendern(t, code, bezeichnung, aktiv, version)

    @app.delete("/api/m/{mandant}/stammdaten/vertragsarten/{code}", dependencies=SD)
    def stammdaten_vertragsart_loeschen(code: str, t: TransaktionsDB = DB):
        stammdatendienst.vertragsart_loeschen(t, code)
        return {"ok": True}

    @app.get("/api/m/{mandant}/stammdaten/nutzungsarten", dependencies=SD)
    def stammdaten_nutzungsarten(t: TransaktionsDB = DB):
        return stammdatendienst.nutzungsarten(t)

    @app.post("/api/m/{mandant}/stammdaten/nutzungsarten", status_code=201, dependencies=SD)
    def stammdaten_nutzungsart_neu(daten: dict = Body(..., embed=True), t: TransaktionsDB = DB):
        return stammdatendienst.nutzungsart_anlegen(t, daten)

    @app.put("/api/m/{mandant}/stammdaten/nutzungsarten/{code}", dependencies=SD)
    def stammdaten_nutzungsart_aendern(code: str, daten: dict = Body(...), version: str | None = Body(...),
                                       t: TransaktionsDB = DB):
        return stammdatendienst.nutzungsart_aendern(t, code, daten, version)

    @app.delete("/api/m/{mandant}/stammdaten/nutzungsarten/{code}", dependencies=SD)
    def stammdaten_nutzungsart_loeschen(code: str, t: TransaktionsDB = DB):
        stammdatendienst.nutzungsart_loeschen(t, code)
        return {"ok": True}

    @app.get("/api/m/{mandant}/stammdaten/einstellungen", dependencies=SD)
    def stammdaten_einstellungen(t: TransaktionsDB = DB):
        """Pachtzins-Berechnung, leer ausgehende Lose, Aufgaben (Vorlauf, Vorschläge, Kategorien)."""
        return stammdatendienst.einstellungen(t)

    @app.put("/api/m/{mandant}/stammdaten/einstellungen", dependencies=SD)
    def stammdaten_einstellungen_speichern(daten: dict = Body(..., embed=True), t: TransaktionsDB = DB):
        return stammdatendienst.einstellungen_speichern(t, daten)

    @app.get("/api/m/{mandant}/stammdaten/ablage", dependencies=SD)
    def stammdaten_ablage(t: TransaktionsDB = DB):
        """Dokumentablage und ob der Server das Basisverzeichnis über die Pfadzuordnung erreicht."""
        return stammdatendienst.ablage(t, e.ablage_zuordnung)

    @app.put("/api/m/{mandant}/stammdaten/ablage", dependencies=SD)
    def stammdaten_ablage_speichern(art: str = Body(...), pfad: str = Body(""), t: TransaktionsDB = DB):
        return stammdatendienst.ablage_speichern(t, art, pfad, e.ablage_zuordnung)

    @app.get("/api/m/{mandant}/stammdaten/sonstige-dokumente", dependencies=SD)
    def stammdaten_sonstige(t: TransaktionsDB = DB):
        return stammdatendienst.sonstige(t)

    @app.put("/api/m/{mandant}/stammdaten/sonstige-dokumente", dependencies=SD)
    def stammdaten_sonstige_speichern(daten: dict = Body(..., embed=True), t: TransaktionsDB = DB):
        return stammdatendienst.sonstige_speichern(t, daten)

    # Lageplan (#340): Inhalt, Übersichtsfenster, Logo, Kartenebenen aus den Diensten der Kommune
    # Kartendienste (#341): optionale Dienste (z. B. Esri-Luftbild) je Kommune ein- und ausschalten
    @app.get("/api/m/{mandant}/stammdaten/kartendienste", dependencies=SD)
    def stammdaten_kartendienste(m: Mandant = Depends(aktueller_mandant), t: TransaktionsDB = DB):
        return stammdatendienst.kartendienste(t, m.einstellungen)

    @app.put("/api/m/{mandant}/stammdaten/kartendienste", dependencies=SD)
    def stammdaten_kartendienste_speichern(an: list[str] = Body(..., embed=True), m: Mandant = Depends(aktueller_mandant),
                                           t: TransaktionsDB = DB):
        return stammdatendienst.kartendienste_speichern(t, an, m.einstellungen)

    # eigene Kartendienste (#423): erkunden (Capabilities), anlegen/ändern mit Probebild, ein-/ausschalten, löschen
    @app.post("/api/m/{mandant}/stammdaten/kartendienste/erkunden", dependencies=SD)
    def stammdaten_kartendienst_erkunden(typ: str = Body(...), url: str = Body(...)):
        return stammdatendienst.kartendienst_erkunden(typ, url)

    @app.post("/api/m/{mandant}/stammdaten/kartendienste/eigen", status_code=201, dependencies=SD)
    def stammdaten_kartendienst_anlegen(daten: dict = Body(..., embed=True), m: Mandant = Depends(aktueller_mandant),
                                        t: TransaktionsDB = DB):
        return stammdatendienst.kartendienst_eigen_speichern(t, daten, m.einstellungen)

    @app.put("/api/m/{mandant}/stammdaten/kartendienste/eigen/{dienst_id}", dependencies=SD)
    def stammdaten_kartendienst_aendern(dienst_id: str, daten: dict = Body(..., embed=True),
                                        m: Mandant = Depends(aktueller_mandant), t: TransaktionsDB = DB):
        return stammdatendienst.kartendienst_eigen_speichern(t, daten, m.einstellungen, dienst_id)

    @app.put("/api/m/{mandant}/stammdaten/kartendienste/eigen/{dienst_id}/aktiv", dependencies=SD)
    def stammdaten_kartendienst_schalten(dienst_id: str, an: bool = Body(..., embed=True),
                                         m: Mandant = Depends(aktueller_mandant), t: TransaktionsDB = DB):
        return stammdatendienst.kartendienst_eigen_schalten(t, dienst_id, an, m.einstellungen)

    @app.delete("/api/m/{mandant}/stammdaten/kartendienste/eigen/{dienst_id}", dependencies=SD)
    def stammdaten_kartendienst_loeschen(dienst_id: str, m: Mandant = Depends(aktueller_mandant),
                                         t: TransaktionsDB = DB):
        return stammdatendienst.kartendienst_eigen_loeschen(t, dienst_id, m.einstellungen)

    @app.get("/api/m/{mandant}/stammdaten/lageplan", dependencies=SD)
    def stammdaten_lageplan(m: Mandant = Depends(aktueller_mandant), t: TransaktionsDB = DB):
        return stammdatendienst.lageplan(t, kartendienste.dienste(m.einstellungen, t))

    @app.put("/api/m/{mandant}/stammdaten/lageplan", dependencies=SD)
    def stammdaten_lageplan_speichern(daten: dict = Body(..., embed=True), m: Mandant = Depends(aktueller_mandant),
                                      t: TransaktionsDB = DB):
        return stammdatendienst.lageplan_speichern(t, daten, kartendienste.dienste(m.einstellungen, t))

    @app.post("/api/m/{mandant}/stammdaten/lageplan/logo", dependencies=SD)
    def stammdaten_lageplan_logo(dateiname: str, m: Mandant = Depends(aktueller_mandant),
                                 inhalt: bytes = Depends(rumpf.bis(LOGO_MAX_BYTES / rumpf.MB, "Das Logo")),
                                 t: TransaktionsDB = DB):
        """Logo als Rumpf der Anfrage (PNG, JPG, SVG)."""
        hinweise = dateipruefung.pruefen(inhalt, dateiname, "logo", t)
        return _mit_hinweisen(stammdatendienst.lageplan_logo_speichern(t, inhalt, dateiname,
                                                                      kartendienste.dienste(m.einstellungen, t)), hinweise)

    @app.delete("/api/m/{mandant}/stammdaten/lageplan/logo", dependencies=SD)
    def stammdaten_lageplan_logo_entfernen(m: Mandant = Depends(aktueller_mandant), t: TransaktionsDB = DB):
        return stammdatendienst.lageplan_logo_entfernen(t, kartendienste.dienste(m.einstellungen, t))

    @app.get("/api/m/{mandant}/stammdaten/lageplan/logozeile.png", dependencies=SD)
    def stammdaten_lageplan_logozeile(t: TransaktionsDB = DB):
        """Vorschau der Logozeile wie im Druck."""
        return _datei(stammdatendienst.lageplan_logozeile(t), "image/png", "Logozeile.png")

    @app.post("/api/m/{mandant}/stammdaten/lageplan/dienst-pruefen", dependencies=SD)
    def stammdaten_lageplan_dienst_pruefen(dienst: str = Body(..., embed=True),
                                           m: Mandant = Depends(aktueller_mandant), t: TransaktionsDB = DB):
        """Kartendienst mit einem kleinen Ausschnitt ausprobieren (am Zwischenspeicher vorbei)."""
        return stammdatendienst.lageplan_dienst_pruefen(t, dienst, kartendienste.dienste(m.einstellungen, t))

    # Kartenkopie (#341): Elemente des Textblocks, Vorgaben für Papier, Umriss und PNG – wie im Plugin
    @app.get("/api/m/{mandant}/stammdaten/kartenkopie", dependencies=SD)
    def stammdaten_kartenkopie(t: TransaktionsDB = DB):
        return kartenkopiedienst.stammdaten(t)

    @app.put("/api/m/{mandant}/stammdaten/kartenkopie", dependencies=SD)
    def stammdaten_kartenkopie_speichern(daten: dict = Body(..., embed=True), t: TransaktionsDB = DB):
        return kartenkopiedienst.stammdaten_speichern(t, daten)

    @app.get("/api/m/{mandant}/stammdaten/texterkennung", dependencies=SD)
    def stammdaten_texterkennung():
        return stammdatendienst.texterkennung()

    @app.get("/api/m/{mandant}/stammdaten/namensregeln", dependencies=SD)
    def stammdaten_namensregeln(t: TransaktionsDB = DB):
        return stammdatendienst.namensregeln(t)

    @app.put("/api/m/{mandant}/stammdaten/namensregeln", dependencies=SD)
    def stammdaten_namensregeln_speichern(eigene: dict = Body(..., embed=True), t: TransaktionsDB = DB):
        return stammdatendienst.namensregeln_speichern(t, eigene)

    @app.post("/api/m/{mandant}/stammdaten/namensregeln/probe", dependencies=SD)
    def stammdaten_namensregeln_probe(eigene: dict = Body(...), text: str = Body(...)):
        """Ausprobieren: Parteiblock mit dem Regelwerk zerlegen (ohne zu speichern)."""
        return stammdatendienst.namensregeln_probe(eigene, text)

    @app.get("/api/m/{mandant}/stammdaten/vertraege", dependencies=SD)
    def stammdaten_vertraege(t: TransaktionsDB = DB):
        """Sortierung der Verträge in Auswahllisten, Vorwahl der Angaben beim Kopieren."""
        return stammdatendienst.vertraege(t)

    @app.put("/api/m/{mandant}/stammdaten/vertraege", dependencies=SD)
    def stammdaten_vertraege_speichern(daten: dict = Body(..., embed=True), t: TransaktionsDB = DB):
        return stammdatendienst.vertraege_speichern(t, daten)

    @app.get("/api/m/{mandant}/stammdaten/aktionskatalog", dependencies=SD)
    def stammdaten_aktionskatalog(t: TransaktionsDB = DB):
        """Aktionen der Vorgänge mit Ebene und Begründungsregel (Pflicht, optional, keine)."""
        return stammdatendienst.aktionskatalog(t)

    @app.put("/api/m/{mandant}/stammdaten/aktionskatalog", dependencies=SD)
    def stammdaten_aktionskatalog_speichern(eintraege: list[dict] = Body(..., embed=True), t: TransaktionsDB = DB):
        return stammdatendienst.aktionskatalog_speichern(t, eintraege)

    # Stammdaten der Vertragstexte (#310): Vorlagen, Textbausteine, Verpächter, Umstellung
    SP = [Depends(braucht("stammdaten_pflegen"))]

    @app.get("/api/m/{mandant}/vertragstext-typen", dependencies=[Depends(braucht("lesen"))])
    def vertragstext_typen():
        """Abschnittsarten und Standardlayout (Formulare der Vorlagen und Bausteine)."""
        from pachtkern import vertragstext as vt
        from pachtkern import vertragstext_satz as vs

        return {"abschnitt_typen": [{"code": c, "titel": t} for c, t in vt.ABSCHNITT_TYPEN],
                "standard_layout": vertragstextdienst.inhalt_normalisieren(
                    {"layout": vs.standard_layout(), "abschnitte": []})["layout"]}

    @app.get("/api/m/{mandant}/vertragsbausteine", dependencies=SP)
    def vertragsbausteine(typ: str | None = None, art: str | None = None, inaktive: bool = False,
                          t: TransaktionsDB = DB):
        return vertragstextdienst.bausteine(t, typ, art, inaktive)

    @app.post("/api/m/{mandant}/vertragsbausteine/vorschau", dependencies=SP)
    def vertragsbaustein_vorschau(inhalt_html: str = Body(..., embed=True), t: TransaktionsDB = DB):
        daten, fehlend = vertragstextdienst.muster_pdf(t, None, inhalt_html, e.ablage_zuordnung)
        return _datei(daten, "application/pdf", "Vorschau Textbaustein.pdf", fehlend=fehlend)

    @app.get("/api/m/{mandant}/vertragsbausteine/{baustein_id}", dependencies=SP)
    def vertragsbaustein(baustein_id: int, t: TransaktionsDB = DB):
        """Baustein mit allen Versionen (Web-Format)."""
        return vertragstextdienst.baustein(t, baustein_id)

    @app.post("/api/m/{mandant}/vertragsbausteine", status_code=201, dependencies=SP)
    def vertragsbaustein_neu(daten: dict = Body(..., embed=True), t: TransaktionsDB = DB):
        return vertragstextdienst.baustein_speichern(t, None, daten, None)

    @app.put("/api/m/{mandant}/vertragsbausteine/{baustein_id}", dependencies=SP)
    def vertragsbaustein_aendern(baustein_id: int, daten: dict = Body(...), version: int | None = Body(...),
                                 t: TransaktionsDB = DB):
        """Geänderter Text wird eine neue Version; `version`: Stand beim Laden (sonst 409)."""
        return vertragstextdienst.baustein_speichern(t, baustein_id, daten, version)

    @app.get("/api/m/{mandant}/vertragsvorlagen", dependencies=SP)
    def vertragsvorlagen(inaktive: bool = False, t: TransaktionsDB = DB):
        return vertragstextdienst.vorlagen(t, inaktive)

    @app.post("/api/m/{mandant}/vertragsvorlagen/vorschau", dependencies=SP)
    def vertragsvorlage_vorschau(vorlage: dict = Body(..., embed=True), t: TransaktionsDB = DB):
        """Vorschau mit Musterwerten und den Standard-Bausteinen der Abschnitte."""
        daten, fehlend = vertragstextdienst.muster_pdf(t, vorlage, None, e.ablage_zuordnung)
        return _datei(daten, "application/pdf", "Vorschau Vertragsvorlage.pdf", fehlend=fehlend)

    @app.post("/api/m/{mandant}/vertragsvorlagen", status_code=201, dependencies=SP)
    def vertragsvorlage_neu(daten: dict = Body(..., embed=True), t: TransaktionsDB = DB):
        return vertragstextdienst.vorlage_speichern(t, None, daten, None)

    @app.get("/api/m/{mandant}/vertragsvorlagen/{vorlage_id}/bearbeiten", dependencies=SP)
    def vertragsvorlage_bearbeiten(vorlage_id: int, t: TransaktionsDB = DB):
        """Vorlage mit Version (Konfliktschutz), Layout im Web-Format und Bausteinen je Abschnitt."""
        return vertragstextdienst.vorlage_lesen(t, vorlage_id)

    @app.put("/api/m/{mandant}/vertragsvorlagen/{vorlage_id}", dependencies=SP)
    def vertragsvorlage_aendern(vorlage_id: int, daten: dict = Body(...), version: str | None = Body(...),
                                t: TransaktionsDB = DB):
        return vertragstextdienst.vorlage_speichern(t, vorlage_id, daten, version)

    @app.delete("/api/m/{mandant}/vertragsvorlagen/{vorlage_id}", dependencies=SP)
    def vertragsvorlage_loeschen(vorlage_id: int, t: TransaktionsDB = DB):
        vertragstextdienst.vorlage_loeschen(t, vorlage_id)
        return {"ok": True}

    @app.get("/api/m/{mandant}/vertragstext-verpaechter", dependencies=SP)
    def vertragstext_verpaechter(t: TransaktionsDB = DB):
        return vertragstextdienst.verpaechter(t)

    @app.put("/api/m/{mandant}/vertragstext-verpaechter", dependencies=SP)
    def vertragstext_verpaechter_speichern(angaben: dict = Body(..., embed=True), t: TransaktionsDB = DB):
        return vertragstextdienst.verpaechter_speichern(t, angaben)

    @app.get("/api/m/{mandant}/vertragstext-umstellung", dependencies=SP)
    def vertragstext_umstellung(t: TransaktionsDB = DB):
        """Bearbeitung nur im Web? Wie viele Texte sind noch nicht im Web-Format?"""
        return vertragstextdienst.umstellung_stand(t)

    @app.post("/api/m/{mandant}/vertragstext-umstellung", dependencies=SP)
    def vertragstext_umstellen(aktiv: bool = Body(True, embed=True), t: TransaktionsDB = DB):
        """Texte ins Web-Format übernehmen und den Editor des Plugins sperren (bzw. wieder freigeben)."""
        return vertragstextdienst.umstellen(t, aktiv)

    @app.post("/api/m/{mandant}/vertragsvorlagen/grundgerueste", dependencies=[Depends(braucht("stammdaten_pflegen"))])
    def vertragsvorlagen_grundgerueste(t: TransaktionsDB = DB):
        """Je Vertragsart ohne Vorlage ein Grundgerüst mit neutralen Bausteinen (wie im Plugin)."""
        return {"neu": vertragstextdienst.grundgerueste(t)}

    @app.get("/api/m/{mandant}/vertragsvorlagen/{vorlage_id}", dependencies=[Depends(braucht("bearbeiten"))])
    def vertragsvorlage_lesen(vorlage_id: int, vertragsart: str | None = None, t: TransaktionsDB = DB):
        return vertragstextdienst.vorlage_mit_bausteinen(t, vorlage_id, vertragsart)

    @app.post("/api/m/{mandant}/vertraege/{nummer:path}/vertragstext", status_code=201,
              dependencies=[Depends(braucht("bearbeiten"))])
    def vertragstext_anlegen(nummer: str, vorlage_id: int = Body(...), auswahl: dict | None = Body(None),
                             ersetzen: bool = Body(False), t: TransaktionsDB = DB):
        """Entwurf aus einer Vorlage (`auswahl`: Abschnitt-ID → Baustein-ID bzw. null für leer)."""
        return vertragstextdienst.anlegen(t, nummer, vorlage_id, auswahl, ersetzen)

    @app.put("/api/m/{mandant}/vertraege/{nummer:path}/vertragstext", dependencies=[Depends(braucht("bearbeiten"))])
    def vertragstext_speichern(nummer: str, version: str | None = Body(...), inhalt: dict = Body(...),
                               t: TransaktionsDB = DB):
        return vertragstextdienst.speichern(t, nummer, version, inhalt)

    @app.delete("/api/m/{mandant}/vertraege/{nummer:path}/vertragstext", dependencies=[Depends(braucht("bearbeiten"))])
    def vertragstext_loeschen(nummer: str, t: TransaktionsDB = DB):
        vertragstextdienst.loeschen(t, nummer)
        return {"ok": True}

    @app.get("/api/m/{mandant}/vertraege/{nummer:path}/vertragstext.pdf", dependencies=[Depends(braucht("drucken"))])
    def vertragstext_pdf(nummer: str, t: TransaktionsDB = DB):
        """Vorschau des gespeicherten Entwurfs mit den aktuellen Werten."""
        daten, fehlend = vertragstextdienst.vorschau_pdf(t, nummer, None, e.ablage_zuordnung)
        return _datei(daten, "application/pdf", f"Vertragstext {nummer} (Entwurf).pdf", fehlend=fehlend)

    @app.post("/api/m/{mandant}/vertraege/{nummer:path}/vertragstext/vorschau",
              dependencies=[Depends(braucht("drucken"))])
    def vertragstext_vorschau(nummer: str, inhalt: dict | None = Body(None, embed=True),
                              t: TransaktionsDB = DB):
        """Vorschau des Editor-Stands (auch ungespeichert) als PDF."""
        daten, fehlend = vertragstextdienst.vorschau_pdf(t, nummer, inhalt, e.ablage_zuordnung)
        return _datei(daten, "application/pdf", f"Vertragstext {nummer} (Entwurf).pdf", fehlend=fehlend)

    @app.post("/api/m/{mandant}/vertraege/{nummer:path}/vertragstext/odt", dependencies=[Depends(braucht("drucken"))])
    def vertragstext_odt(nummer: str, inhalt: dict | None = Body(None, embed=True), t: TransaktionsDB = DB):
        return _datei(vertragstextdienst.als_odt(t, nummer, inhalt, e.ablage_zuordnung),
                      "application/vnd.oasis.opendocument.text", f"Vertragstext {nummer}.odt", "attachment")

    @app.post("/api/m/{mandant}/vertraege/{nummer:path}/vertragstext/endfassung", status_code=201,
              dependencies=[Depends(braucht("bearbeiten")), Depends(braucht("drucken"))])
    def vertragstext_endfassung(nummer: str, inhalt: dict | None = Body(None, embed=True),
                                t: TransaktionsDB = DB):
        """PDF als neue aktive Version (Dokumentart Vertragstext); der Entwurf wird mitgespeichert."""
        return vertragstextdienst.endfassung(t, nummer, inhalt, e.ablage_zuordnung)

    @app.post("/api/m/{mandant}/vertraege/{nummer:path}/vertragstext/aus-fassung/{dokument_id}",
              dependencies=[Depends(braucht("bearbeiten"))])
    def vertragstext_aus_fassung(nummer: str, dokument_id: int, t: TransaktionsDB = DB):
        return vertragstextdienst.aus_fassung(t, nummer, dokument_id)

    # --- Lageplan ohne QGIS (#339), Recht drucken ----------------------------------------------------------------
    def _ebenen_wahl(ebenen: bool, auswahl: str | None) -> bool | list[str]:
        """`auswahl` (auch leer) wählt genau diese Kartenebenen, sonst gilt `ebenen` (#423)."""
        return [x for x in auswahl.split(",") if x][:20] if auswahl is not None and ebenen else ebenen

    @app.get("/api/m/{mandant}/vertraege/{nummer:path}/lageplan", dependencies=[Depends(braucht("drucken"))])
    def lageplan_uebersicht(nummer: str, m: Mandant = Depends(aktueller_mandant), t: TransaktionsDB = DB):
        """Inhalt, Kartenebenen, Blätter (Format, Maßstab), Ersteller zur Auswahl und die abgelegten Lagepläne."""
        return lageplandienst.uebersicht(t, nummer, kartendienste.dienste(m.einstellungen, t))

    @app.get("/api/m/{mandant}/vertraege/{nummer:path}/lageplan/blatt/{nr}.{format_}",
             dependencies=[Depends(braucht("drucken"))])
    def lageplan_blatt(nummer: str, nr: int, format_: str, ersteller_id: int | None = None, ebenen: bool = True,
                       auswahl: str | None = None, m: Mandant = Depends(aktueller_mandant),
                       t: TransaktionsDB = DB):
        """Ein Blatt als SVG, PNG (Vorschau) oder PDF – ohne es abzulegen; `ebenen=false`: ohne Luftbild o. Ä.;
        `auswahl`: genau diese Kartenebenen (Kennungen, durch Komma getrennt; #423)."""
        daten, mime, name, hinweise = lageplandienst.blatt(t, nummer, nr, format_, ersteller_id,
                                                           kartendienste.dienste(m.einstellungen, t),
                                                           _ebenen_wahl(ebenen, auswahl))
        return _datei(daten, mime, name, hinweise=hinweise)

    @app.get("/api/m/{mandant}/vertraege/{nummer:path}/lageplan.pdf", dependencies=[Depends(braucht("drucken"))])
    def lageplan_pdf(nummer: str, ersteller_id: int | None = None, ebenen: bool = True, auswahl: str | None = None,
                     m: Mandant = Depends(aktueller_mandant), t: TransaktionsDB = DB):
        """Alle Blätter als ein PDF – ohne es abzulegen."""
        daten, name, hinweise = lageplandienst.alle_pdf(t, nummer, ersteller_id,
                                                        kartendienste.dienste(m.einstellungen, t),
                                                        _ebenen_wahl(ebenen, auswahl))
        return _datei(daten, "application/pdf", name, hinweise=hinweise)

    @app.post("/api/m/{mandant}/vertraege/{nummer:path}/lageplan", status_code=201,
              dependencies=[Depends(braucht("bearbeiten")), Depends(braucht("drucken"))])
    def lageplan_ablegen(nummer: str, ersteller_id: int | None = Body(None), ebenen: bool | list[str] = Body(True),
                         m: Mandant = Depends(aktueller_mandant), t: TransaktionsDB = DB):
        """Alle Blätter als Lageplan am Vertrag ablegen (ersetzt die vorhandenen, wie im Plugin)."""
        return lageplandienst.ablegen(t, nummer, ersteller_id, e.ablage_zuordnung,
                                      kartendienste.dienste(m.einstellungen, t), ebenen)

    # Kartenkopie (#341): Auswahl aus Ansicht, Kartenausschnitt oder Verträgen; PDF und PNG, Vorschau als PNG
    @app.get("/api/m/{mandant}/kartenkopie", dependencies=[Depends(braucht("drucken"))])
    def kartenkopie_vorgaben(m: Mandant = Depends(aktueller_mandant), t: TransaktionsDB = DB):
        """Ansichten, Ersteller, Vorgaben aus den Stammdaten und die Kartenebenen zur Wahl."""
        return kartenkopiedienst.vorgaben(t, kartendienste.dienste(m.einstellungen, t))

    @app.post("/api/m/{mandant}/kartenkopie/planen", dependencies=[Depends(braucht("drucken"))])
    def kartenkopie_planen(daten: dict = Body(..., embed=True), m: Mandant = Depends(aktueller_mandant),
                           t: TransaktionsDB = DB):
        """Anzahl, zusammenhängende Gruppen, Format und Maßstab – ohne Bild."""
        return kartenkopiedienst.info(t, kartenkopiedienst.Anfrage.aus(daten), kartendienste.dienste(m.einstellungen, t))

    @app.post("/api/m/{mandant}/kartenkopie/vorschau.png", dependencies=[Depends(braucht("drucken"))])
    def kartenkopie_vorschau(daten: dict = Body(..., embed=True), m: Mandant = Depends(aktueller_mandant),
                             t: TransaktionsDB = DB):
        inhalt, mime, name, hinweise = kartenkopiedienst.datei(t, kartenkopiedienst.Anfrage.aus(daten), "png",
                                                               kartendienste.dienste(m.einstellungen, t), vorschau=True)
        return _datei(inhalt, mime, name, hinweise=hinweise)

    @app.post("/api/m/{mandant}/kartenkopie/kartenkopie.{format_}", dependencies=[Depends(braucht("drucken"))])
    def kartenkopie_datei(format_: str, daten: dict = Body(..., embed=True), m: Mandant = Depends(aktueller_mandant),
                          t: TransaktionsDB = DB):
        """Kartenkopie als PDF oder PNG (Auflösung aus den Stammdaten) zum Herunterladen."""
        inhalt, mime, name, hinweise = kartenkopiedienst.datei(t, kartenkopiedienst.Anfrage.aus(daten), format_,
                                                               kartendienste.dienste(m.einstellungen, t))
        return _datei(inhalt, mime, name, "attachment", hinweise=hinweise)

    # Serien-Lagepläne (#342): Hintergrundaufgabe; Ergebnis als ZIP und/oder am Vertrag abgelegt
    @app.post("/api/m/{mandant}/serien-lageplaene/pruefen", dependencies=[Depends(braucht("drucken"))])
    def serien_lageplaene_pruefen(daten: dict = Body(..., embed=True), t: TransaktionsDB = DB):
        """Wie viele Verträge die Auswahl umfasst (die ersten 50 Nummern) – vor dem Start."""
        return serien_lageplaene.pruefen(t, daten)

    @app.post("/api/m/{mandant}/serien-lageplaene", status_code=202, dependencies=[Depends(braucht("drucken"))])
    def serien_lageplaene_starten(daten: dict = Body(..., embed=True), t: TransaktionsDB = DB):
        return auftraege.oeffentlich(serien_lageplaene.starten(t, daten))

    @app.get("/api/m/{mandant}/serien-lageplaene/{auftrag_id}.zip", dependencies=[Depends(braucht("drucken"))])
    def serien_lageplaene_zip(auftrag_id: int, t: TransaktionsDB = DB):
        inhalt, name = serien_lageplaene.zip_datei(t, auftrag_id)
        return _datei(inhalt, "application/zip", name, "attachment")

    # --- Sicherung und Wiederherstellung (Phase 4.1, #367) -----------------------------------------------------
    @app.post("/api/m/{mandant}/sicherung", status_code=202, dependencies=[Depends(braucht("personendaten_exportieren"))])
    def sicherung_erstellen(t: TransaktionsDB = DB):
        """Sicherung als Hintergrundaufgabe; danach Download über /sicherung/{auftrag}.gpkg."""
        sicherung._ablage_pruefen(t)
        a = auftraege.anlegen(t, sicherung.ART_SICHERN, {})
        zugriffe.eintragen(t, "export", beschreibung=f"Sicherung (GeoPackage) beauftragt, Auftrag {a['id']}")
        return auftraege.oeffentlich(a)

    @app.get("/api/m/{mandant}/sicherung/{auftrag_id}.gpkg",
             dependencies=[Depends(braucht("personendaten_exportieren"))])
    def sicherung_herunterladen(auftrag_id: int, teil: str | None = None, t: TransaktionsDB = DB):
        inhalt, name = sicherung.datei(t, auftrag_id, teil)
        zugriffe.eintragen(t, "export", beschreibung=f"Sicherung heruntergeladen: {name}")
        return _datei(inhalt, "application/geopackage+sqlite3", name, "attachment")

    @app.post("/api/m/{mandant}/sicherung/pruefen", dependencies=[Depends(braucht("bestand_verwalten"))])
    def sicherung_pruefen(dateiname: str = "Sicherung.gpkg", inhalt: bytes = Depends(rumpf.bis(sicherung.MAX_MB)),
                          t: TransaktionsDB = DB):
        """GeoPackage als Rumpf der Anfrage: Metadaten, Zähler, Vorschau; bleibt für „einspielen“ in der Zwischenablage."""
        hinweise = dateipruefung.pruefen(inhalt, dateiname, "sicherung", t)
        return _mit_hinweisen(sicherung.pruefen(t, inhalt, dateiname), hinweise)

    @app.post("/api/m/{mandant}/sicherung/einspielen", status_code=202,
              dependencies=[Depends(braucht("bestand_verwalten"))])
    def sicherung_einspielen(datei_id: int = Body(...), modus: str = Body(...), t: TransaktionsDB = DB):
        return auftraege.oeffentlich(sicherung.einspielen_beauftragen(t, datei_id, modus))

    # --- Excel/ODS/CSV-Import (Phase 4.2, #368) ----------------------------------------------------------------
    @app.get("/api/m/{mandant}/import/excel/vorgaben", dependencies=[Depends(braucht("importieren"))])
    def excel_vorgaben(t: TransaktionsDB = DB):
        return excel_import.vorgaben(t)

    @app.post("/api/m/{mandant}/import/excel/datei", dependencies=[Depends(braucht("importieren"))])
    def excel_datei(dateiname: str, inhalt: bytes = Depends(rumpf.bis(excel_import.MAX_MB)),
                    t: TransaktionsDB = DB):
        """Tabelle als Rumpf der Anfrage → Zwischenablage; Blätter und Vorschlag für Bereich und Spalten."""
        hinweise = dateipruefung.pruefen(inhalt, dateiname, "tabelle", t)
        return _mit_hinweisen(excel_import.hochladen(t, inhalt, dateiname), hinweise)

    @app.post("/api/m/{mandant}/import/excel/blatt", dependencies=[Depends(braucht("importieren"))])
    def excel_blatt(datei_id: int = Body(...), blatt: str | None = Body(None), t: TransaktionsDB = DB):
        return excel_import.blatt(t, datei_id, blatt)

    @app.post("/api/m/{mandant}/import/excel/pruefen", status_code=202, dependencies=[Depends(braucht("importieren"))])
    def excel_pruefen(angaben: dict = Body(..., embed=True), t: TransaktionsDB = DB):
        return auftraege.oeffentlich(excel_import.pruefen_beauftragen(t, angaben))

    @app.post("/api/m/{mandant}/import/excel/import", status_code=202, dependencies=[Depends(braucht("importieren"))])
    def excel_importieren(pruef_auftrag_id: int = Body(...), modus: str = Body(...), paechter_praefix: str = Body(...),
                          ort: str = Body(""), t: TransaktionsDB = DB):
        return auftraege.oeffentlich(excel_import.import_beauftragen(t, pruef_auftrag_id, modus, paechter_praefix, ort))

    @app.get("/api/m/{mandant}/import/excel/{auftrag_id}/nacharbeit.csv",
             dependencies=[Depends(braucht("importieren"))])
    def excel_nacharbeit(auftrag_id: int, t: TransaktionsDB = DB):
        inhalt, name = excel_import.nacharbeit_csv(t, auftrag_id)
        zugriffe.eintragen(t, "export", beschreibung=f"Nacharbeitsliste des Excel-Imports: {name}")
        return _datei(inhalt, "text/csv; charset=utf-8", name, "attachment")

    # --- ALKIS-Import aus NAS (Phase 4.3, #369) ----------------------------------------------------------------
    @app.post("/api/m/{mandant}/import/alkis/datei", dependencies=[Depends(braucht("bestand_verwalten"))])
    def alkis_datei(dateiname: str, inhalt: bytes = Depends(rumpf.bis(alkis_import.MAX_MB)),
                    t: TransaktionsDB = DB):
        """NAS-Datei als Rumpf der Anfrage → Zwischenablage."""
        hinweise = dateipruefung.pruefen(inhalt, dateiname, "nas", t)
        return _mit_hinweisen(alkis_import.hochladen(t, inhalt, dateiname), hinweise)

    @app.post("/api/m/{mandant}/import/alkis/pruefen", status_code=202,
              dependencies=[Depends(braucht("bestand_verwalten"))])
    def alkis_pruefen(datei_id: int = Body(..., embed=True), t: TransaktionsDB = DB):
        return auftraege.oeffentlich(auftraege.anlegen(t, alkis_import.ART_PRUEFEN, {"datei_id": datei_id}))

    @app.post("/api/m/{mandant}/import/alkis/import", status_code=202,
              dependencies=[Depends(braucht("bestand_verwalten"))])
    def alkis_importieren(pruef_auftrag_id: int = Body(..., embed=True), t: TransaktionsDB = DB):
        return auftraege.oeffentlich(alkis_import.import_beauftragen(t, pruef_auftrag_id))

    # --- Pächter-Paket (Phase 4.5, #371) ------------------------------------------------------------------------
    @app.get("/api/m/{mandant}/paechter-paket/vorgaben", dependencies=[Depends(braucht("personendaten_exportieren"))])
    def paechter_paket_vorgaben(m: Mandant = Depends(aktueller_mandant), t: TransaktionsDB = DB):
        return paechter_paket.vorgaben(t, m.einstellungen)

    @app.post("/api/m/{mandant}/paechter-paket", status_code=202,
              dependencies=[Depends(braucht("personendaten_exportieren"))])
    def paechter_paket_erzeugen(ids: list[int] = Body(...), gemeinsam: bool = Body(False),
                                passwort: str | None = Body(None), versand: bool = Body(False),
                                m: Mandant = Depends(aktueller_mandant), t: TransaktionsDB = DB):
        erg = paechter_paket.beauftragen(t, ids, gemeinsam, passwort, versand, m.einstellungen)
        zugriffe.eintragen(t, "auskunft", "PAECHTER", sorted(set(ids)),
                           "Pächter-Paket (Auskunft)" + (" mit E-Mail-Versand" if versand else ""))
        return erg

    @app.get("/api/m/{mandant}/paechter-paket/{auftrag_id}/{teil}",
             dependencies=[Depends(braucht("personendaten_exportieren"))])
    def paechter_paket_datei(auftrag_id: int, teil: str, t: TransaktionsDB = DB):
        inhalt, name, art = paechter_paket.datei(t, auftrag_id, teil)
        zugriffe.eintragen(t, "export", beschreibung=f"Pächter-Paket heruntergeladen: {name}")
        return _datei(inhalt, art, name, "attachment")

    @app.put("/api/m/{mandant}/dokumente/{dokument_id}/fuer-paechter", dependencies=[Depends(braucht("bearbeiten"))])
    def dokument_fuer_paechter(dokument_id: int, freigegeben: bool = Body(..., embed=True),
                               t: TransaktionsDB = DB):
        return paechter_paket.freigeben(t, dokument_id, freigegeben)

    # --- ALKIS-Fortführungen als Arbeitsliste (Phase 4.4, #370) ------------------------------------------------
    @app.get("/api/m/{mandant}/fortfuehrungen", dependencies=[Depends(braucht("lesen"))])
    def fortfuehrungen_liste(status: str = "offen", vertrag: str | None = None, t: TransaktionsDB = DB):
        return fortfuehrungen.liste(t, status, vertrag)

    @app.get("/api/m/{mandant}/fortfuehrungen/historie", dependencies=[Depends(braucht("lesen"))])
    def fortfuehrungen_historie(vertrag: str | None = None, t: TransaktionsDB = DB):
        return fortfuehrungen.historie(t, vertrag)

    @app.get("/api/m/{mandant}/fortfuehrungen/{pacht_flaeche_id}", dependencies=[Depends(braucht("lesen"))])
    def fortfuehrung_detail(pacht_flaeche_id: int, t: TransaktionsDB = DB):
        return fortfuehrungen.detail(t, pacht_flaeche_id)

    @app.post("/api/m/{mandant}/fortfuehrungen/uebernehmen", dependencies=[Depends(braucht("bearbeiten"))])
    def fortfuehrungen_uebernehmen(ids: list[int] = Body(...), vermerk: str | None = Body(None),
                                   t: TransaktionsDB = DB):
        return fortfuehrungen.uebernehmen(t, ids, vermerk)

    @app.post("/api/m/{mandant}/fortfuehrungen/zurueckstellen", dependencies=[Depends(braucht("bearbeiten"))])
    def fortfuehrungen_zurueckstellen(ids: list[int] = Body(...), vermerk: str = Body(...),
                                      wiedervorlage: str | None = Body(None), t: TransaktionsDB = DB):
        return fortfuehrungen.zurueckstellen(t, ids, vermerk, wiedervorlage)

    @app.post("/api/m/{mandant}/fortfuehrungen/oeffnen", dependencies=[Depends(braucht("bearbeiten"))])
    def fortfuehrungen_oeffnen(ids: list[int] = Body(..., embed=True), t: TransaktionsDB = DB):
        return fortfuehrungen.wieder_oeffnen(t, ids)

    @app.patch("/api/m/{mandant}/vertraege/{nummer:path}", dependencies=[Depends(braucht("bearbeiten"))])
    def vertrag_aendern(nummer: str, version: str = Body(...), aenderungen: dict = Body(...),
                        basis: dict = Body(default_factory=dict), t: TransaktionsDB = DB):
        erg = vertragsdienst.aendern(t, nummer, version, aenderungen, basis)
        neue_nummer = str(aenderungen.get("vertragsnummer") or nummer).strip()
        return {**erg, "vertrag": vertragsdienst.vertrag(t, neue_nummer)}

    # --- Vertrag mit Reitern (#284) ----------------------------------------------------------------------------
    # --- Pachtfläche anlegen (#334) ----------------------------------------------------------------------------
    @app.get("/api/m/{mandant}/vertraege/{nummer:path}/pachtflaechen/vorgaben",
             dependencies=[Depends(braucht("bearbeiten"))])
    def pachtflaeche_vorgaben(nummer: str, t: TransaktionsDB = DB):
        return pachtflaechendienst.vorgaben(t, nummer)

    @app.get("/api/m/{mandant}/flurstuecke-waehlbar", dependencies=[Depends(braucht("bearbeiten"))])
    def flurstuecke_waehlbar(suche: str = "", nur_gemeinde: bool = True, gml_ids: str = "",
                             t: TransaktionsDB = DB):
        """Flurstücke für den Assistenten (gewählte zuerst), mit schon verpachteter Fläche und Nutzungsvorschlag."""
        ids = [g for g in gml_ids.split(",") if g.strip()]
        return {"flurstuecke": pachtflaechendienst.flurstuecke(t, suche, nur_gemeinde, ids),
                "nutzungsart_vorschlag": pachtflaechendienst.nutzungsart_vorschlag(t, ids)}

    @app.post("/api/m/{mandant}/vertraege/{nummer:path}/pachtflaechen/vorschau",
              dependencies=[Depends(braucht("bearbeiten"))])
    def pachtflaeche_vorschau(nummer: str, daten: dict = Body(..., embed=True), t: TransaktionsDB = DB):
        return pachtflaechendienst.vorschau(t, nummer, daten)

    # --- Pachtflächen-Aktionen (#336) – vor /pachtflaechen/{pid}, sonst hielte FastAPI „status“ für eine Nummer --
    def _status_recht(aktion: str, b: Benutzer) -> None:
        if aktion == "loeschen" and not hat_recht(b.rollen, "endgueltig_loeschen"):
            raise HTTPException(403, f"Dafür fehlt Ihnen das Recht: {RECHTE['endgueltig_loeschen'][0]}.")

    @app.post("/api/m/{mandant}/pachtflaechen/status/vorschau")
    def pachtflaechen_status_vorschau(ids: list[int] = Body(...), aktion: str = Body(...),
                                      b: Benutzer = Depends(braucht("bearbeiten")), t: TransaktionsDB = DB):
        _status_recht(aktion, b)
        return pachtflaechendienst.status_vorschau(t, ids, aktion)

    @app.post("/api/m/{mandant}/pachtflaechen/status")
    def pachtflaechen_status(ids: list[int] = Body(...), aktion: str = Body(...), beendet_am: str | None = Body(None),
                             neue_pauschalpacht: float | None = Body(None), b: Benutzer = Depends(braucht("bearbeiten")),
                             t: TransaktionsDB = DB):
        _status_recht(aktion, b)
        return pachtflaechendienst.status_ausfuehren(t, ids, aktion, beendet_am, neue_pauschalpacht)

    @app.post("/api/m/{mandant}/pachtflaechen/verschmelzen/vorschau", dependencies=[Depends(braucht("bearbeiten"))])
    def pachtflaechen_verschmelzen_vorschau(ids: list[int] = Body(..., embed=True), t: TransaktionsDB = DB):
        return pachtflaechendienst.verschmelzen_vorschau(t, ids)

    @app.post("/api/m/{mandant}/pachtflaechen/verschmelzen", dependencies=[Depends(braucht("bearbeiten"))])
    def pachtflaechen_verschmelzen(ids: list[int] = Body(...), fuehrend_id: int = Body(...),
                                   los_bezeichnung: str | None = Body(None), t: TransaktionsDB = DB):
        return pachtflaechendienst.verschmelzen(t, ids, fuehrend_id, los_bezeichnung)

    # --- Flurstück aufteilen, Gliederung (Phase 3.5, #337) ------------------------------------------------------
    @app.get("/api/m/{mandant}/gliederung", dependencies=[Depends(braucht("lesen"))])
    def gliederung_uebersicht(gml_ids: str, t: TransaktionsDB = DB):
        """Flurstück bzw. Gebiet (gml_ids mit Komma): Lose, Gliederung, Geometrien, Vorgaben für neue Lose."""
        return gliederungsdienst.uebersicht(t, gml_ids)

    # --- Außendienst (Phase 5, #397) -----------------------------------------------------------------------------
    @app.get("/api/m/{mandant}/aussendienst/naehe", dependencies=[Depends(braucht("lesen"))])
    def aussendienst_naehe(x: float, y: float, radius: int = 250, t: TransaktionsDB = DB):
        """Aktive Verträge mit Pachtflächen im Umkreis um einen Punkt (EPSG:25832), nach Entfernung."""
        return aussendienstdienst.naehe(t, x, y, radius)

    # Außendienst-Aufträge und Pakete (#398)
    @app.get("/api/m/{mandant}/aussendienst/einstellungen", dependencies=[Depends(braucht("lesen"))])
    def aussendienst_einstellungen(t: TransaktionsDB = DB):
        return aussendienstdienst.einstellungen(t)

    @app.put("/api/m/{mandant}/aussendienst/einstellungen", dependencies=[Depends(braucht("stammdaten_pflegen"))])
    def aussendienst_einstellungen_speichern(daten: dict = Body(...), t: TransaktionsDB = DB):
        return aussendienstdienst.einstellungen_speichern(t, daten)

    @app.get("/api/m/{mandant}/aussendienst/auftraege", dependencies=[Depends(braucht("aussendienst"))])
    def aussendienst_auftraege(nur_meine: bool = False, t: TransaktionsDB = DB):
        return aussendienstdienst.auftraege_liste(t, nur_meine)

    @app.post("/api/m/{mandant}/aussendienst/umfang", dependencies=[Depends(braucht("aussendienst"))])
    def aussendienst_umfang_vorschau(daten: dict = Body(...), t: TransaktionsDB = DB):
        """Was ein Paket mit dieser Auswahl enthielte (vor dem Anlegen des Auftrags)."""
        art = str(daten.get("art") or "")
        return aussendienstdienst.umfang(t, {"art": art, "auswahl": aussendienstdienst._auswahl_pruefen(
            art, daten.get("auswahl")), "hintergrund": str(daten.get("hintergrund") or ""),
            "weitere_dokumente": bool(daten.get("weitere_dokumente"))})

    @app.post("/api/m/{mandant}/aussendienst/auftraege", status_code=201, dependencies=[Depends(braucht("aussendienst"))])
    def aussendienst_auftrag_anlegen(daten: dict = Body(...), t: TransaktionsDB = DB):
        return aussendienstdienst.auftrag_anlegen(t, daten)

    @app.get("/api/m/{mandant}/aussendienst/auftraege/{auftrag_id}/umfang", dependencies=[Depends(braucht("aussendienst"))])
    def aussendienst_umfang(auftrag_id: int, t: TransaktionsDB = DB):
        return aussendienstdienst.umfang_von(t, auftrag_id)

    @app.post("/api/m/{mandant}/aussendienst/auftraege/{auftrag_id}/erledigt", status_code=204,
              dependencies=[Depends(braucht("aussendienst"))])
    def aussendienst_auftrag_erledigt(auftrag_id: int, t: TransaktionsDB = DB):
        aussendienstdienst.auftrag_erledigen(t, auftrag_id)

    @app.post("/api/m/{mandant}/aussendienst/auftraege/{auftrag_id}/paket", status_code=202,
              dependencies=[Depends(braucht("aussendienst"))])
    def aussendienst_paket_packen(auftrag_id: int, t: TransaktionsDB = DB):
        return aussendienstdienst.paket_beauftragen(t, auftrag_id)

    @app.post("/api/m/{mandant}/aussendienst/pakete/status", dependencies=[Depends(braucht("aussendienst"))])
    def aussendienst_pakete_status(ids: list[int] = Body(..., embed=True), t: TransaktionsDB = DB):
        return aussendienstdienst.status(t, ids)

    @app.get("/api/m/{mandant}/aussendienst/pakete/{paket_id}", dependencies=[Depends(braucht("aussendienst"))])
    def aussendienst_paket(paket_id: int, t: TransaktionsDB = DB):
        p = aussendienstdienst.paket_bereit(t, paket_id)
        return {k: p[k] for k in ("id", "auftrag_id", "titel", "status", "groesse", "bloecke", "gueltig_bis", "stand")}

    @app.get("/api/m/{mandant}/aussendienst/pakete/{paket_id}/bloecke/{nr}",
             dependencies=[Depends(braucht("aussendienst"))])
    def aussendienst_paket_block(paket_id: int, nr: int, t: TransaktionsDB = DB):
        aussendienstdienst.paket_bereit(t, paket_id)
        daten = aussendienstdienst.block(t, paket_id, nr)
        if not daten:
            raise HTTPException(404, "Block nicht gefunden.")
        return Response(daten, media_type="application/octet-stream", headers={"Cache-Control": "no-store"})

    @app.post("/api/m/{mandant}/aussendienst/pakete/{paket_id}/erhalten", dependencies=[Depends(braucht("aussendienst"))])
    def aussendienst_paket_erhalten(paket_id: int, geraet: str = Body("", embed=True), t: TransaktionsDB = DB):
        return aussendienstdienst.erhalten(t, paket_id, geraet)

    # Abgleich und Übernahme (#400)
    @app.post("/api/m/{mandant}/aussendienst/pakete/{paket_id}/erfassungen",
              dependencies=[Depends(braucht("aussendienst"))])
    def aussendienst_erfassung_empfangen(paket_id: int, erfassung: dict = Body(...), geraet: str = Body(""),
                                         t: TransaktionsDB = DB):
        """Eine Erfassung vom Gerät; wiederholt mit derselben Kennung ändert nichts."""
        return aussendienstdienst.erfassung_empfangen(t, paket_id, erfassung, geraet)

    @app.put("/api/m/{mandant}/aussendienst/erfassungen/{kennung}/fotos/{foto_kennung}",
             dependencies=[Depends(braucht("aussendienst"))])
    def aussendienst_foto_empfangen(kennung: str, foto_kennung: str, aufgenommen_am: str | None = None,
                                    x: float | None = None, y: float | None = None,
                                    inhalt: bytes = Depends(rumpf.bis(aussendienstdienst.MAX_FOTO_BYTE / rumpf.MB,
                                                                      "Das Foto")),
                                    t: TransaktionsDB = DB):
        """Foto (JPEG als Rumpf) zu einer übertragenen Erfassung; wiederholt ändert nichts."""
        dateipruefung.pruefen(inhalt, f"{foto_kennung}.foto", "foto", t)
        return aussendienstdienst.foto_empfangen(t, kennung, foto_kennung, inhalt, aufgenommen_am,
                                                 [x, y] if x is not None and y is not None else None)

    @app.get("/api/m/{mandant}/aussendienst/eingang", dependencies=[Depends(braucht_eines("bearbeiten", "aussendienst"))])
    def aussendienst_eingang(status: str = "neu", auftrag_id: int | None = None, t: TransaktionsDB = DB):
        return aussendienstdienst.eingang(t, status, auftrag_id)

    @app.get("/api/m/{mandant}/aussendienst/eingang/anzahl",
             dependencies=[Depends(braucht_eines("bearbeiten", "aussendienst"))])
    def aussendienst_eingang_anzahl(t: TransaktionsDB = DB):
        return {"neu": aussendienstdienst.anzahl_neu(t)}

    @app.get("/api/m/{mandant}/aussendienst/erfassungen/{erfassung_id}",
             dependencies=[Depends(braucht_eines("bearbeiten", "aussendienst"))])
    def aussendienst_erfassung(erfassung_id: int, t: TransaktionsDB = DB):
        return aussendienstdienst.erfassung(t, erfassung_id)

    @app.get("/api/m/{mandant}/aussendienst/fotos/{foto_id}",
             dependencies=[Depends(braucht_eines("bearbeiten", "aussendienst"))])
    def aussendienst_foto(foto_id: int, t: TransaktionsDB = DB):
        inhalt = aussendienstdienst.foto(t, foto_id)
        return Response(inhalt, media_type="image/png" if aussendienstdienst.bildart(inhalt) == "png" else "image/jpeg",
                        headers={"Cache-Control": "private, max-age=3600"})

    @app.post("/api/m/{mandant}/aussendienst/erfassungen/{erfassung_id}/uebernehmen",
              dependencies=[Depends(braucht("bearbeiten"))])
    def aussendienst_uebernehmen(erfassung_id: int, aktion: str = Body(...), daten: dict = Body({}),
                                 t: TransaktionsDB = DB):
        return aussendienstdienst.uebernehmen(t, erfassung_id, aktion, daten, e.ablage_zuordnung)

    @app.post("/api/m/{mandant}/aussendienst/erfassungen/{erfassung_id}/verwerfen",
              dependencies=[Depends(braucht("bearbeiten"))])
    def aussendienst_verwerfen(erfassung_id: int, grund: str = Body(..., embed=True), t: TransaktionsDB = DB):
        return aussendienstdienst.verwerfen(t, erfassung_id, grund)

    @app.post("/api/m/{mandant}/aussendienst/pakete/{paket_id}/widerrufen",
              dependencies=[Depends(braucht("aussendienst"))])
    def aussendienst_paket_widerrufen(paket_id: int, t: TransaktionsDB = DB):
        return aussendienstdienst.widerrufen(t, paket_id)

    @app.get("/api/m/{mandant}/gliederung/zusammenhang", dependencies=[Depends(braucht("lesen"))])
    def gliederung_zusammenhang(gml_ids: str, t: TransaktionsDB = DB):
        """Grenzen die Flurstücke (gml_ids mit Komma) aneinander? Mit Nummern und verständlicher Meldung (#390)."""
        return gliederungsdienst.zusammenhang(t, gml_ids)

    @app.post("/api/m/{mandant}/gliederung/teile", dependencies=[Depends(braucht("bearbeiten"))])
    def gliederung_teile(gml_ids: list[str] = Body(...), linien: list = Body([]), mit_gliederung: bool = Body(True),
                         flurstuecksgrenzen: bool = Body(False), t: TransaktionsDB = DB):
        return gliederungsdienst.teile(t, gml_ids, linien, mit_gliederung, flurstuecksgrenzen)

    @app.post("/api/m/{mandant}/gliederung/vorschau", dependencies=[Depends(braucht("bearbeiten"))])
    def gliederung_vorschau(gml_ids: list[str] = Body(...), teile: list = Body(...), t: TransaktionsDB = DB):
        return gliederungsdienst.vorschau(t, gml_ids, teile)

    @app.post("/api/m/{mandant}/gliederung/aufteilen", dependencies=[Depends(braucht("bearbeiten"))])
    def gliederung_aufteilen(gml_ids: list[str] = Body(...), teile: list = Body(...), vorlage: dict | None = Body(None),
                             pacht_neu: dict | None = Body(None), beendet_am: str | None = Body(None),
                             t: TransaktionsDB = DB):
        return gliederungsdienst.aufteilen(t, gml_ids, teile, vorlage, pacht_neu, beendet_am)

    @app.patch("/api/m/{mandant}/teilflaechen/{tid}", dependencies=[Depends(braucht("bearbeiten"))])
    def teilflaeche_umbenennen(tid: int, bezeichnung: str = Body(...), bemerkung: str | None = Body(None),
                               t: TransaktionsDB = DB):
        return gliederungsdienst.umbenennen(t, tid, bezeichnung, bemerkung)

    @app.post("/api/m/{mandant}/teilflaechen/zusammenlegen/vorschau", dependencies=[Depends(braucht("bearbeiten"))])
    def teilflaechen_zusammenlegen_vorschau(ids: list[int] = Body(..., embed=True), t: TransaktionsDB = DB):
        return gliederungsdienst.zusammenlegen_vorschau(t, ids)

    @app.post("/api/m/{mandant}/teilflaechen/zusammenlegen", dependencies=[Depends(braucht("bearbeiten"))])
    def teilflaechen_zusammenlegen(ids: list[int] = Body(..., embed=True), t: TransaktionsDB = DB):
        return gliederungsdienst.zusammenlegen(t, ids)

    @app.post("/api/m/{mandant}/teilflaechen/{tid}/zuordnen", dependencies=[Depends(braucht("bearbeiten"))])
    def teilflaeche_zuordnen(tid: int, vertragsnummer: str = Body(...), los_bezeichnung: str | None = Body(None),
                             vorlage: dict | None = Body(None), t: TransaktionsDB = DB):
        return gliederungsdienst.zuordnen(t, tid, vertragsnummer, los_bezeichnung, vorlage)

    # --- Gliederung prüfen und reparieren, Doppelverpachtung (Phase 3.6, #338) -------------------------------------
    @app.get("/api/m/{mandant}/gliederung/befunde", dependencies=[Depends(braucht("lesen"))])
    def gliederung_befunde(t: TransaktionsDB = DB):
        """Arbeitsliste: Befunde des jüngsten Prüflaufs (Aufgabe „gliederung_pruefen“), je Flurstück aktuell."""
        return gliederung_pruefung.arbeitsliste(t)

    @app.post("/api/m/{mandant}/gliederung/reparieren", dependencies=[Depends(braucht("bearbeiten"))])
    def gliederung_reparieren(eintraege: list[dict] = Body(..., embed=True), t: TransaktionsDB = DB):
        return gliederung_pruefung.reparieren(t, eintraege)

    @app.get("/api/m/{mandant}/doppelverpachtungen", dependencies=[Depends(braucht("lesen"))])
    def doppelverpachtungen(t: TransaktionsDB = DB):
        return gliederung_pruefung.doppelverpachtungen(t)

    @app.get("/api/m/{mandant}/pachtflaechen/{pid}/vertrag-wechsel", dependencies=[Depends(braucht("bearbeiten"))])
    def pachtflaeche_vertrag_wechsel_vorschau(pid: int, ziel: str, t: TransaktionsDB = DB):
        return pachtflaechendienst.vertrag_wechsel_vorschau(t, pid, ziel)

    @app.post("/api/m/{mandant}/pachtflaechen/{pid}/vertrag-wechsel", dependencies=[Depends(braucht("bearbeiten"))])
    def pachtflaeche_vertrag_wechseln(pid: int, ziel: str = Body(...), weiterverpachten_zum: str | None = Body(None),
                                      pacht_neu: dict | None = Body(None), t: TransaktionsDB = DB):
        return pachtflaechendienst.vertrag_wechseln(t, pid, ziel, weiterverpachten_zum, pacht_neu)

    # --- Pachtfläche bearbeiten (#335) -------------------------------------------------------------------------
    # Erweitert: gemeinsame Grenze zweier Pachtflächen verschieben (#347)
    @app.get("/api/m/{mandant}/pachtflaechen/{pid}/nachbarn", dependencies=[Depends(braucht("bearbeiten"))])
    def pachtflaeche_nachbarn(pid: int, t: TransaktionsDB = DB):
        """Aktive Pachtflächen mit gemeinsamer Grenze (Geometrie, Version, gemeinsame Grenze)."""
        return pachtflaechendienst.nachbarn(t, pid)

    @app.post("/api/m/{mandant}/pachtflaechen/{pid}/grenze/vorschau", dependencies=[Depends(braucht("bearbeiten"))])
    def pachtflaeche_grenze_vorschau(pid: int, nachbar_id: int = Body(...), geometrie: dict = Body(...),
                                     t: TransaktionsDB = DB):
        """Folgen für beide Flächen und Verträge (Probelauf, nichts gespeichert)."""
        return pachtflaechendienst.grenze_vorschau(t, pid, nachbar_id, geometrie)

    @app.post("/api/m/{mandant}/pachtflaechen/{pid}/grenze", dependencies=[Depends(braucht("bearbeiten"))])
    def pachtflaeche_grenze(pid: int, nachbar_id: int = Body(...), geometrie: dict = Body(...), version: str = Body(...),
                            nachbar_version: str = Body(...), t: TransaktionsDB = DB):
        """Beide Flächen speichern (eine Transaktion, Konfliktschutz über beide Versionen, Begründung)."""
        return pachtflaechendienst.grenze_speichern(t, pid, nachbar_id, geometrie, version, nachbar_version)

    @app.get("/api/m/{mandant}/pachtflaechen/{pid}", dependencies=[Depends(braucht("bearbeiten"))])
    def pachtflaeche_bearbeitung(pid: int, t: TransaktionsDB = DB):
        return pachtflaechendienst.bearbeitung(t, pid)

    @app.post("/api/m/{mandant}/pachtflaechen/{pid}/zuschnitt", dependencies=[Depends(braucht("bearbeiten"))])
    def pachtflaeche_zuschnitt(pid: int, art: str = Body(...), punkte: list = Body(...),
                               klickpunkte: list | None = Body(None), gewaehlt: list[int] | None = Body(None),
                               t: TransaktionsDB = DB):
        return pachtflaechendienst.zuschnitt(t, pid, art, punkte, klickpunkte, gewaehlt)

    @app.patch("/api/m/{mandant}/pachtflaechen/{pid}", dependencies=[Depends(braucht("bearbeiten"))])
    def pachtflaeche_aendern(pid: int, version: str = Body(...), geometrie: dict | None = Body(None),
                             angaben: dict | None = Body(None), t: TransaktionsDB = DB):
        return pachtflaechendienst.aendern(t, pid, version, geometrie, angaben)

    @app.post("/api/m/{mandant}/vertraege/{nummer:path}/pachtflaechen", status_code=201,
              dependencies=[Depends(braucht("bearbeiten"))])
    def pachtflaeche_anlegen(nummer: str, daten: dict = Body(..., embed=True), t: TransaktionsDB = DB):
        return pachtflaechendienst.anlegen(t, nummer, daten)

    @app.get("/api/m/{mandant}/vertraege/{nummer:path}/pachtflaechen", dependencies=[Depends(braucht("lesen"))])
    def vertrag_pachtflaechen(nummer: str, t: TransaktionsDB = DB):
        return vertragsdienst.pachtflaechen(t, vertragsdienst.vertrag(t, nummer)["id"])

    @app.get("/api/m/{mandant}/vertraege/{nummer:path}/dokumente", dependencies=[Depends(braucht("lesen"))])
    def vertrag_dokumente(nummer: str, t: TransaktionsDB = DB):
        return vertragsdienst.dokumente(t, vertragsdienst.vertrag(t, nummer)["id"])

    @app.get("/api/m/{mandant}/vertraege/{nummer:path}/aufgaben", dependencies=[Depends(braucht("lesen"))])
    def vertrag_aufgaben(nummer: str, erledigte: bool = False, t: TransaktionsDB = DB):
        return vertragsdienst.aufgaben(t, vertragsdienst.vertrag(t, nummer)["id"], erledigte)

    # --- Vorgangsauszug (#312), Recht vorgaenge_pruefen ---------------------------------------------------------
    @app.get("/api/m/{mandant}/vorgaenge/{objekt_art}/{schluessel}/auszug.pdf",
             dependencies=[Depends(braucht("vorgaenge_pruefen"))])
    def vorgang_auszug_pdf(objekt_art: str, schluessel: str, sicht: str = "fachlich", von: str = "", bis: str = "",
                           b: Benutzer = Depends(aktueller_benutzer), t: TransaktionsDB = DB):
        """Vorgangsauszug als PDF; Sicht und Zeitraum (JJJJ-MM-TT) wählbar."""
        daten, name, _v = vorgangsdienst.auszug_pdf(t, objekt_art, schluessel, sicht, von, bis, e.ablage_zuordnung,
                                                    bank=hat_recht(b.rollen, "bankverbindung_sehen"))
        zugriffe.eintragen(t, "export", objekt_art.upper(), schluessel, f"Vorgangsauszug (PDF): {name}")
        return _datei(daten, "application/pdf", name)

    @app.get("/api/m/{mandant}/vorgaenge/{objekt_art}/{schluessel}/auszug.csv",
             dependencies=[Depends(braucht("vorgaenge_pruefen"))])
    def vorgang_auszug_csv(objekt_art: str, schluessel: str, sicht: str = "fachlich", von: str = "", bis: str = "",
                           b: Benutzer = Depends(aktueller_benutzer), t: TransaktionsDB = DB):
        text, name = vorgangsdienst.auszug_csv(t, objekt_art, schluessel, sicht, von, bis,
                                               bank=hat_recht(b.rollen, "bankverbindung_sehen"))
        zugriffe.eintragen(t, "export", objekt_art.upper(), schluessel, f"Vorgangsauszug (CSV): {name}")
        return _datei(text.encode("utf-8"), "text/csv; charset=utf-8", name, "attachment")

    @app.get("/api/m/{mandant}/integritaet", dependencies=[Depends(braucht("vorgaenge_pruefen"))])
    def integritaet_stand(t: TransaktionsDB = DB):
        """Letzte Integritätsprüfung (Bericht) und wie viele Vorgangseinträge noch nicht versiegelt sind."""
        return vorgangsdienst.letzte_pruefung(t)

    @app.post("/api/m/{mandant}/vorgaenge/VERTRAG/{vertrag_id}/auszug/ablegen", status_code=201,
              dependencies=[Depends(braucht("vorgaenge_pruefen")), Depends(braucht("bearbeiten"))])
    def vorgang_auszug_ablegen(vertrag_id: int, sicht: str = Body("fachlich"), von: str = Body(""), bis: str = Body(""),
                               b: Benutzer = Depends(aktueller_benutzer), t: TransaktionsDB = DB):
        """Auszug als sonstiges Dokument am Vertrag ablegen (wie im Plugin)."""
        return vorgangsdienst.auszug_ablegen(t, vertrag_id, sicht, von, bis, e.ablage_zuordnung,
                                             bank=hat_recht(b.rollen, "bankverbindung_sehen"))

    @app.get("/api/m/{mandant}/vertraege/{nummer:path}/vorgang")
    def vertrag_vorgang(nummer: str, bearbeitung: bool = False, b: Benutzer = Depends(braucht("lesen")),
                        t: TransaktionsDB = DB):
        return vertragsdienst.vorgang(t, vertragsdienst.vertrag(t, nummer)["id"], bearbeitung,
                                      bank=hat_recht(b.rollen, "bankverbindung_sehen"))

    @app.get("/api/m/{mandant}/vertraege/{nummer:path}/ausdehnung", dependencies=[Depends(braucht("lesen"))])
    def vertrag_ausdehnung(nummer: str, t: TransaktionsDB = DB):
        """Ausdehnung der aktiven Pachtflächen (EPSG:25832) – „Auf Vertrag zoomen“."""
        return {"ausdehnung": karte.vertrag_ausdehnung(t, vertragsdienst.vertrag(t, nummer)["id"])}

    # zuletzt: die Nummer darf Schrägstriche enthalten, die Reiter-Routen oben gehen vor
    @app.get("/api/m/{mandant}/vertraege/{nummer:path}", dependencies=[Depends(braucht("lesen"))])
    def vertrag(nummer: str, m: Mandant = Depends(aktueller_mandant), t: TransaktionsDB = DB):
        v = vertragsdienst.vertrag(t, nummer)
        zugriffe.lesezugriff(t, m.einstellungen, "VERTRAG", v["id"])
        try:  # Doppelverpachtung und Gliederungsbefunde auf seinen Flurstücken (#338)
            v["flaechenhinweise"] = gliederung_pruefung.vertrag_hinweise(t, v["id"], v["vertragsnummer"])
        except Exception:  # noqa: BLE001 – nur ein Hinweis
            v["flaechenhinweise"] = []
        return v

    # --- Schreiben (#302) ----------------------------------------------------------------------------------------
    @app.post("/api/m/{mandant}/geschaeftsvorfall", dependencies=[Depends(braucht("bearbeiten"))])
    def geschaeftsvorfall(t: TransaktionsDB = DB):
        """Kennung für Assistenten über mehrere Anfragen (Kopf X-Pacht-Geschaeftsvorfall in jeder weiteren Anfrage)."""
        return {"geschaeftsvorfall": t.neuer_geschaeftsvorfall()}

    @app.post("/api/m/{mandant}/bearbeitung", dependencies=[Depends(braucht("bearbeiten"))])
    def bearbeitung_melden(objekt_art: str = Body(...), schluessel: str = Body(...), aktiv: bool = Body(True),
                           b: Benutzer = Depends(aktueller_benutzer), t: TransaktionsDB = DB):
        """„Wird gerade bearbeitet“: alle 30 s erneuern, beim Schließen mit aktiv=false abmelden. Nur ein Hinweis,
        keine Sperre."""
        if objekt_art not in ("VERTRAG", "PAECHTER", "FLURSTUECK", "AUFGABE", "DOKUMENT") or len(schluessel) > 60:
            raise HTTPException(422, "Unbekanntes Objekt.")
        nutzlast = json.dumps({"objekt": {"art": objekt_art, "schluessel": schluessel},
                               "person": {"kennung": b.kennung, "name": b.name}, "aktiv": aktiv}, ensure_ascii=False)
        with t.get_cursor() as cur:
            cur.execute("SELECT pg_notify(%s, %s);", (live.KANAL_BEARBEITUNG, nutzlast))
        return {"ok": True}

    @app.get("/api/m/{mandant}/paechter-neu", dependencies=[Depends(braucht("bearbeiten"))])
    def paechter_neu_vorgaben(t: TransaktionsDB = DB):
        """Vorschlag der Pächternummer und Auswahl der Rollen für das Formular „Neuer Pächter“."""
        return {"partei_nr": paechterdienst.nummer_vorschlag(t),
                "rollen": [{"code": k, "titel": v} for k, v in paechterdienst.ROLLEN.items()]}

    @app.post("/api/m/{mandant}/paechter-pruefen", dependencies=[Depends(braucht("bearbeiten"))])
    def paechter_pruefen(daten: dict = Body(..., embed=True), ohne_id: int | None = Body(None),
                         t: TransaktionsDB = DB):
        """Mögliche Doubletten zu den eingegebenen Angaben (vor dem Anlegen)."""
        return {"aehnliche": paechterdienst.aehnliche(t, daten, ohne_id)}

    @app.post("/api/m/{mandant}/paechter", status_code=201)
    def paechter_anlegen(daten: dict = Body(..., embed=True), b: Benutzer = Depends(braucht("bearbeiten")),
                         t: TransaktionsDB = DB):
        neu = paechterdienst.anlegen(t, daten, bank=hat_recht(b.rollen, "bankverbindung_sehen"))
        return {"id": neu}

    @app.post("/api/m/{mandant}/paechter-bezuege", dependencies=[Depends(braucht("bearbeiten"))])
    def paechter_bezuege(ids: list[int] = Body(..., embed=True), t: TransaktionsDB = DB):
        """Je Pächter: Verträge (alle Stände), Bewirtschafter-Angaben, Aufgabenlisten – vor dem Entfernen."""
        return paechterdienst.bezuege(t, ids)

    @app.post("/api/m/{mandant}/paechter-entfernen/{aktion}")
    def paechter_entfernen(aktion: str, ids: list[int] = Body(..., embed=True),
                           b: Benutzer = Depends(braucht("bearbeiten")), t: TransaktionsDB = DB):
        """deaktivieren | reaktivieren | loeschen – nur Pächter ohne Vertrag; löschen mit Recht endgueltig_loeschen."""
        if aktion == "loeschen" and not hat_recht(b.rollen, "endgueltig_loeschen"):
            raise HTTPException(403, f"Dafür fehlt Ihnen das Recht: {RECHTE['endgueltig_loeschen'][0]}.")
        return paechterdienst.entfernen(t, aktion, ids)

    @app.get("/api/m/{mandant}/doubletten", dependencies=[Depends(braucht("bearbeiten"))])
    def doubletten_liste(t: TransaktionsDB = DB):
        """Arbeitsliste: Ergebnis des jüngsten Suchlaufs (Aufgabe „paechter_doubletten“), laufend bereinigt."""
        return doubletten.arbeitsliste(t)

    @app.post("/api/m/{mandant}/doubletten/vergleich")
    def doubletten_vergleich(ids: list[int] = Body(..., embed=True), b: Benutzer = Depends(braucht("bearbeiten")),
                             t: TransaktionsDB = DB):
        bank = hat_recht(b.rollen, "bankverbindung_sehen")
        if bank:
            zugriffe.eintragen(t, "bankverbindung", "PAECHTER", sorted(set(ids)), "Doubletten-Vergleich")
        return doubletten.vergleich(t, ids, bank=bank)

    @app.post("/api/m/{mandant}/doubletten/vorschau", dependencies=[Depends(braucht("bearbeiten"))])
    def doubletten_vorschau(ziel: int = Body(...), quellen: list[int] = Body(...), t: TransaktionsDB = DB):
        return doubletten.vorschau(t, ziel, quellen)

    @app.post("/api/m/{mandant}/doubletten/keine", dependencies=[Depends(braucht("bearbeiten"))])
    def doubletten_keine(a: int = Body(...), b: int = Body(...), t: TransaktionsDB = DB):
        doubletten.keine_doublette(t, a, b)
        return {"ok": True}

    @app.post("/api/m/{mandant}/doubletten/vereinigen")
    def doubletten_vereinigen(ziel: int = Body(...), quellen: list[int] = Body(...), werte: dict = Body(default={}),
                              behandlung: str = Body("loeschen"), b: Benutzer = Depends(braucht("bearbeiten")),
                              t: TransaktionsDB = DB):
        """Quell-Pächter in den Ziel-Pächter vereinigen; Quellen löschen (Recht endgueltig_loeschen) oder deaktivieren."""
        if behandlung == "loeschen" and not hat_recht(b.rollen, "endgueltig_loeschen"):
            raise HTTPException(403, "Quell-Pächter löschen darf nur die Fachadministration – bitte „deaktivieren“.")
        return doubletten.vereinigen(t, ziel, quellen, werte, behandlung,
                                     bank=hat_recht(b.rollen, "bankverbindung_sehen"))

    @app.patch("/api/m/{mandant}/paechter/{partei_id}")
    def paechter_aendern(partei_id: int, version: str = Body(...), aenderungen: dict = Body(...),
                         basis: dict = Body(default_factory=dict), b: Benutzer = Depends(braucht("bearbeiten")),
                         t: TransaktionsDB = DB):
        """Angaben eines Pächters ändern (nur geänderte Felder, Konfliktschutz über `version`)."""
        erg = paechterdienst.aendern(t, partei_id, version, aenderungen, basis,
                                     bank=hat_recht(b.rollen, "bankverbindung_sehen"))
        return {**erg, "paechter": paechterdienst.stammsatz(t, partei_id, bank=hat_recht(b.rollen, "bankverbindung_sehen"))}

    # --- Live-Aktualisierung (#289) ----------------------------------------------------------------------------
    def strom_ende(b: Benutzer) -> float:
        """Ende eines Ereignisstroms: Ablauf des Tokens, höchstens STROM_MAX_S ab jetzt (Web #18). Danach verbindet
        sich der Client mit frischem Token neu – Rechteentzug und Sperre greifen so spätestens dann."""
        return min(b.gueltig_bis or float("inf"), time.time() + STROM_MAX_S)

    @app.get("/api/m/{mandant}/aenderungen", dependencies=[Depends(braucht("lesen"))])
    async def aenderungen(m: Mandant = Depends(aktueller_mandant), b: Benutzer = Depends(aktueller_benutzer),
                          hoechstens: int = 0):
        """Änderungen an Verträgen, Pächtern und Flurstücken als Server-Sent Events – aus Plugin und Web, sobald sie
        gespeichert sind. Herzschlag alle 25 s. `hoechstens` beendet den Strom nach so vielen Meldungen (Tests).
        Endet spätestens mit dem Ablauf des Tokens bzw. nach STROM_MAX_S (Ereignis „erneuern“, Web #18)."""
        lauscher = meldungen.lauscher(m.kennung)
        return StreamingResponse(live.strom(lauscher, hoechstens=max(0, hoechstens), bis=strom_ende(b)),
                                 media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    # --- Dokumente, Aufgaben, Vorgänge, Statistik (#288) -------------------------------------------------------
    @app.get("/api/m/{mandant}/dokumente/{dokument_id}/inhalt", dependencies=[Depends(braucht("lesen"))])
    def dokument_inhalt(dokument_id: int, herunterladen: bool = False, t: TransaktionsDB = DB):
        """Inhalt zur Vorschau (PDF, Bilder, Text) oder zum Herunterladen."""
        return dokumentdienst.inhalt(t, dokument_id, e.ablage_zuordnung, herunterladen)

    # --- Dokumente bearbeiten (#308) -------------------------------------------------------------------------
    @app.get("/api/m/{mandant}/dokument-vorgaben", dependencies=[Depends(braucht("lesen"))])
    def dokument_vorgaben(t: TransaktionsDB = DB):
        """Hochladbare Arten mit zugelassenen Endungen, Höchstgröße, Vorschläge für Bezeichnungen."""
        return dokumentdienst.vorgaben(t)

    @app.post("/api/m/{mandant}/vertraege/{nummer:path}/dokumente", status_code=201,
              dependencies=[Depends(braucht("bearbeiten"))])
    def dokument_hochladen(nummer: str, art: str, dateiname: str, bezeichnung: str = "",
                           datum: str | None = None, bemerkung: str = "", aktiv: bool = True,
                           inhalt: bytes = Depends(rumpf.bis(rumpf.DOKUMENT_OBERGRENZE_MB)),
                           t: TransaktionsDB = DB):
        """Datei als Inhalt der Anfrage (kein Formular-Upload); Angaben in der Adresse. Gelesen wird höchstens die
        Obergrenze, bevor die Transaktion beginnt; danach gilt die Grenze der Kommune."""
        grenze = int(dokumentdienst.vorgaben(t)["max_mb"] * 1024 * 1024)
        if len(inhalt) > grenze:
            raise HTTPException(413, f"Die Datei ist größer als {grenze / 1024 / 1024:g} MB.")
        hinweise = dateipruefung.pruefen(inhalt, dateiname, "scan" if art == dokumentdienst.SCAN else "dokument", t)
        vid = vertragsdienst.vertrag(t, nummer)["id"]
        neu = dokumentdienst.hochladen(t, vid, art, inhalt, dateiname, bezeichnung, datum, bemerkung, aktiv,
                                       e.ablage_zuordnung)
        return _mit_hinweisen({"id": neu}, hinweise)

    @app.get("/api/m/{mandant}/dokumente/{dokument_id}/angaben", dependencies=[Depends(braucht("lesen"))])
    def dokument_angaben(dokument_id: int, t: TransaktionsDB = DB):
        return dokumentdienst.angaben(t, dokument_id)

    @app.patch("/api/m/{mandant}/dokumente/{dokument_id}", dependencies=[Depends(braucht("bearbeiten"))])
    def dokument_aendern(dokument_id: int, version: str = Body(...), aenderungen: dict = Body(...),
                         basis: dict = Body(default_factory=dict), t: TransaktionsDB = DB):
        """Bezeichnung, Datum, Bemerkung eines sonstigen Dokuments (mit Konfliktschutz)."""
        return dokumentdienst.angaben_aendern(t, dokument_id, version, aenderungen, basis)

    @app.post("/api/m/{mandant}/dokumente/{dokument_id}/aktiv", dependencies=[Depends(braucht("bearbeiten"))])
    def dokument_aktiv(dokument_id: int, t: TransaktionsDB = DB):
        """Diese Version eines versionierten Dokuments zur aktiven machen."""
        dokumentdienst.aktiv_setzen(t, dokument_id)
        return {"ok": True}

    @app.delete("/api/m/{mandant}/dokumente/{dokument_id}", dependencies=[Depends(braucht("bearbeiten"))])
    def dokument_loeschen(dokument_id: int, t: TransaktionsDB = DB):
        """Löschen; Datei der Dateiablage erst nach dem Bestätigen entfernen."""
        dokumentdienst.loeschen(t, dokument_id, e.ablage_zuordnung)
        return {"ok": True}

    @app.get("/api/m/{mandant}/dokumente-suche", dependencies=[Depends(braucht("lesen"))])
    def dokumente_suche(text: str = "", t: TransaktionsDB = DB):
        """Volltextsuche im erkannten Text (deutsche Stammformen, Wortfolgen in Anführungszeichen)."""
        return dokumentdienst.suche(t, text)

    # --- Vertragsscan (#309) ----------------------------------------------------------------------------------
    @app.get("/api/m/{mandant}/vertragsscan-vorgaben", dependencies=[Depends(braucht("bearbeiten"))])
    def vertragsscan_vorgaben(t: TransaktionsDB = DB):
        """Nächste Nummern, Nutzungs- und Vertragsarten, übernehmbare Felder, Texterkennung verfügbar?"""
        return vertragsscan.vorgaben(t)

    @app.post("/api/m/{mandant}/vertragsscan", status_code=202, dependencies=[Depends(braucht("bearbeiten"))])
    def vertragsscan_hochladen(dateiname: str, inhalt: bytes = Depends(rumpf.bis(rumpf.DOKUMENT_OBERGRENZE_MB)),
                               t: TransaktionsDB = DB):
        """PDF als Rumpf der Anfrage → Zwischenablage → Hintergrundaufgabe „vertragsscan_analysieren“."""
        max_mb = dokumentdienst.vorgaben(t)["max_mb"]
        hinweise = dateipruefung.pruefen(inhalt, dateiname, "pdf", t)
        datei_id = vertragsscan.ablegen(t, inhalt, dateiname, max_mb)
        a = auftraege.anlegen(t, vertragsscan.ART, {"datei_id": datei_id})
        return _mit_hinweisen({"datei_id": datei_id, "auftrag": auftraege.oeffentlich(a)}, hinweise)

    @app.get("/api/m/{mandant}/vertragsscan/{datei_id}", dependencies=[Depends(braucht("bearbeiten"))])
    def vertragsscan_ergebnis(datei_id: int, t: TransaktionsDB = DB):
        """Ergebnis der Analyse (nach Abschluss der Hintergrundaufgabe), auch nach Neuladen der Seite."""
        d = vertragsscan._datei(t, datei_id, mit_inhalt=False)
        if not d["analyse"]:
            raise HTTPException(409, "Die Analyse läuft noch.")
        return d["analyse"]

    @app.get("/api/m/{mandant}/vertragsscan/{datei_id}/inhalt", dependencies=[Depends(braucht("bearbeiten"))])
    def vertragsscan_inhalt(datei_id: int, t: TransaktionsDB = DB):
        d = vertragsscan._datei(t, datei_id)
        return Response(bytes(d["inhalt"]), media_type="application/pdf",
                        headers={"Content-Disposition": "inline", "X-Content-Type-Options": "nosniff",
                                 "Cache-Control": "private, no-store"})

    @app.post("/api/m/{mandant}/vertragsscan/{datei_id}/anlegen", status_code=201,
              dependencies=[Depends(braucht("bearbeiten"))])
    def vertragsscan_anlegen(datei_id: int, daten: dict = Body(..., embed=True), t: TransaktionsDB = DB):
        return vertragsscan.anlegen(t, datei_id, daten, e.ablage_zuordnung)

    @app.post("/api/m/{mandant}/vertragsscan/{datei_id}/vergleich", dependencies=[Depends(braucht("bearbeiten"))])
    def vertragsscan_vergleich(datei_id: int, vertragsnummer: str = Body(...), werte: dict = Body(...),
                               t: TransaktionsDB = DB):
        """Abweichungen erkannt ↔ gespeichert für einen bestehenden Vertrag."""
        vertragsscan._datei(t, datei_id, mit_inhalt=False)
        return vertragsscan.vergleich(t, vertragsnummer, werte)

    @app.post("/api/m/{mandant}/vertragsscan/{datei_id}/zuordnen", dependencies=[Depends(braucht("bearbeiten"))])
    def vertragsscan_zuordnen(datei_id: int, vertragsnummer: str = Body(...), aktiv: bool = Body(True),
                              uebernehmen: dict = Body(default_factory=dict), t: TransaktionsDB = DB):
        return vertragsscan.zuordnen(t, datei_id, vertragsnummer, aktiv, uebernehmen, e.ablage_zuordnung)

    @app.delete("/api/m/{mandant}/vertragsscan/{datei_id}", dependencies=[Depends(braucht("bearbeiten"))])
    def vertragsscan_verwerfen(datei_id: int, t: TransaktionsDB = DB):
        vertragsscan.verwerfen(t, datei_id)
        return {"ok": True}

    # --- Dokumentenordner (#309) -------------------------------------------------------------------------------
    @app.get("/api/m/{mandant}/dokumentenordner", dependencies=[Depends(braucht("importieren"))])
    def dokumentenordner_vorgaben(m: Mandant = Depends(aktueller_mandant), t: TransaktionsDB = DB):
        """Eingangsordner eingerichtet? Höchstgröße, Höchstzahl, Texterkennung."""
        return dokumentenordner.vorgaben(t, m.einstellungen)

    @app.post("/api/m/{mandant}/dokumentenordner/stapel", dependencies=[Depends(braucht("importieren"))])
    def dokumentenordner_stapel():
        return {"stapel": dokumentenordner.stapel_anlegen()}

    @app.post("/api/m/{mandant}/dokumentenordner/stapel/{stapel}/datei", dependencies=[Depends(braucht("importieren"))])
    def dokumentenordner_datei(stapel: str, relativ: str, geaendert: int | None = None,
                               inhalt: bytes = Depends(rumpf.bis(rumpf.DOKUMENT_OBERGRENZE_MB)),
                               t: TransaktionsDB = DB):
        """Eine PDF-Datei des Ordners als Rumpf; `relativ`: Pfad im Ordner, `geaendert`: Änderungszeit (ms)."""
        max_mb = dokumentdienst.vorgaben(t)["max_mb"]
        hinweise = dateipruefung.pruefen(inhalt, relativ, "pdf", t)
        return _mit_hinweisen(dokumentenordner.datei_hinzufuegen(t, stapel, relativ, inhalt, geaendert, max_mb),
                              hinweise)

    @app.post("/api/m/{mandant}/dokumentenordner/stapel/{stapel}/zip", dependencies=[Depends(braucht("importieren"))])
    def dokumentenordner_zip(stapel: str, inhalt: bytes = Depends(rumpf.bis(rumpf.ZIP_OBERGRENZE_MB, "Das ZIP-Archiv")),
                             t: TransaktionsDB = DB):
        """ZIP-Archiv als Rumpf (höchstens 20-fache Höchstgröße eines Dokuments, mindestens 200 MB)."""
        max_mb = dokumentdienst.vorgaben(t)["max_mb"]
        grenze_mb = max(20 * max_mb, 200)
        if len(inhalt) > grenze_mb * rumpf.MB:
            raise rumpf.zu_gross(grenze_mb, "Das ZIP-Archiv")
        dateipruefung.pruefen(inhalt, "Ordner.zip", "zip", t)
        return dokumentenordner.zip_hinzufuegen(t, stapel, inhalt, max_mb)

    @app.delete("/api/m/{mandant}/dokumentenordner/stapel/{stapel}", dependencies=[Depends(braucht("importieren"))])
    def dokumentenordner_verwerfen(stapel: str, t: TransaktionsDB = DB):
        return {"geloescht": dokumentenordner.stapel_verwerfen(t, stapel)}

    @app.post("/api/m/{mandant}/dokumentenordner/pruefen", status_code=202,
              dependencies=[Depends(braucht("importieren"))])
    def dokumentenordner_pruefen(stapel: str | None = Body(None), eingang: bool = Body(False),
                                 uebersprungen: list[str] = Body(default_factory=list), t: TransaktionsDB = DB):
        """Prüfen (Simulation) als Hintergrundaufgabe: hochgeladener Stapel oder Eingangsordner der Kommune."""
        parameter = {"eingang": True} if eingang else {"stapel": stapel, "uebersprungen": uebersprungen[:2000]}
        return auftraege.oeffentlich(auftraege.anlegen(t, dokumentenordner.ART_PRUEFEN, parameter))

    @app.post("/api/m/{mandant}/dokumentenordner/ausfuehren", status_code=202,
              dependencies=[Depends(braucht("importieren"))])
    def dokumentenordner_ausfuehren(plan_id: int = Body(..., embed=True), t: TransaktionsDB = DB):
        """Den geprüften Plan umsetzen (Hintergrundaufgabe); die Begründung aus dem Kopf gilt für alle Vorgänge."""
        return auftraege.oeffentlich(auftraege.anlegen(t, dokumentenordner.ART_AUSFUEHREN,
                                                       {"plan_id": plan_id, "grund": t.grund or None}))

    @app.post("/api/m/{mandant}/dokumentenordner/datei/{datei_id}/vertragsscan", status_code=202,
              dependencies=[Depends(braucht("importieren"))])
    def dokumentenordner_einzeln(datei_id: int, t: TransaktionsDB = DB):
        """Liegengebliebene Datei einzeln im Vertragsscan prüfen."""
        return {"datei_id": datei_id, "auftrag": auftraege.oeffentlich(dokumentenordner.liegengebliebene_pruefen(t, datei_id))}

    # --- Dokumentprüfung (#309) --------------------------------------------------------------------------------
    @app.get("/api/m/{mandant}/dokumentpruefung", dependencies=[Depends(braucht("bearbeiten"))])
    def dokumentpruefung_listen(abgeschlossene: bool = False, t: TransaktionsDB = DB):
        """Aufgaben mit gespeicherter Prüfliste (auch aus dem Plugin), neueste zuerst."""
        return dokumentpruefung.uebersicht(t, abgeschlossene)

    @app.post("/api/m/{mandant}/dokumentpruefung", status_code=202, dependencies=[Depends(braucht("bearbeiten"))])
    def dokumentpruefung_starten(vertragsnummer: str | None = Body(None, embed=True), t: TransaktionsDB = DB):
        """Prüfung als Hintergrundaufgabe (alle Verträge oder einer); das Ergebnis wird Prüfliste einer Aufgabe."""
        return auftraege.oeffentlich(auftraege.anlegen(t, dokumentpruefung.ART, {"vertragsnummer": vertragsnummer}))

    @app.get("/api/m/{mandant}/dokumentpruefung/{aufgabe_id}", dependencies=[Depends(braucht("bearbeiten"))])
    def dokumentpruefung_lesen(aufgabe_id: int, t: TransaktionsDB = DB):
        return dokumentpruefung.lesen(t, aufgabe_id)

    @app.patch("/api/m/{mandant}/dokumentpruefung/{aufgabe_id}/{dokument_id}",
               dependencies=[Depends(braucht("bearbeiten"))])
    def dokumentpruefung_markieren(aufgabe_id: int, dokument_id: int, erledigt: bool | None = Body(None),
                                   notiz: str | None = Body(None), t: TransaktionsDB = DB):
        """Haken und Notiz eines Eintrags."""
        return dokumentpruefung.markieren(t, aufgabe_id, dokument_id, erledigt, notiz)

    @app.get("/api/m/{mandant}/dokumentpruefung/{aufgabe_id}/{dokument_id}/paechter",
             dependencies=[Depends(braucht("bearbeiten"))])
    def dokumentpruefung_paechter(aufgabe_id: int, dokument_id: int, t: TransaktionsDB = DB):
        return dokumentpruefung.paechter_kandidaten(t, aufgabe_id, dokument_id)

    @app.post("/api/m/{mandant}/dokumentpruefung/{aufgabe_id}/{dokument_id}/{aktion}",
              dependencies=[Depends(braucht("bearbeiten"))])
    def dokumentpruefung_korrigieren(aufgabe_id: int, dokument_id: int, aktion: str, daten: dict = Body(default={}),
                                     t: TransaktionsDB = DB):
        """`zuordnen` {vertragsnummer}, `art` {art}, `paechter` {paechter_id | neu}, `neu_lesen` – liefert die Liste."""
        return dokumentpruefung.korrigieren(t, aufgabe_id, dokument_id, aktion, daten)

    @app.get("/api/m/{mandant}/aufgaben")
    def aufgaben_liste(ansicht: str = "faellig", suche: str = "", sortierung: str = "faellig", seite: int = 1,
                       groesse: int = listen.GROESSE_STANDARD, b: Benutzer = Depends(braucht("lesen")),
                       t: TransaktionsDB = DB):
        """Arbeitskorb (fällig, meine zuerst), meine offenen, alle offenen, abgeschlossene."""
        return aufgabendienst.liste(t, b.kennung, ansicht, suche, sortierung, seite, groesse)

    @app.get("/api/m/{mandant}/aufgaben-ansichten", dependencies=[Depends(braucht("lesen"))])
    def aufgaben_ansichten():
        return {"ansichten": [{"code": k, "titel": v} for k, v in aufgabendienst.ANSICHTEN.items()],
                "sortierung": list(aufgabendienst.SPALTEN)}

    @app.get("/api/m/{mandant}/aufgaben/{aufgabe_id}", dependencies=[Depends(braucht("lesen"))])
    def aufgabe_detail(aufgabe_id: int, t: TransaktionsDB = DB):
        return aufgabendienst.detail_mit_version(t, aufgabe_id)

    # --- Aufgaben bearbeiten (#307) ------------------------------------------------------------------------------
    @app.get("/api/m/{mandant}/aufgabe-vorgaben", dependencies=[Depends(braucht("lesen"))])
    def aufgabe_vorgaben(t: TransaktionsDB = DB):
        """Vorschläge, Kategorien, Bearbeiter, Auswahlwerte und Katalog des Kriterien-Baukastens."""
        return aufgabendienst.vorgaben(t)

    @app.post("/api/m/{mandant}/aufgaben", status_code=201, dependencies=[Depends(braucht("bearbeiten"))])
    def aufgabe_anlegen(daten: dict = Body(...), objekte: dict | None = Body(None), abfrage: dict | None = Body(None),
                        t: TransaktionsDB = DB):
        """Neue Aufgabe, optional mit Checkliste aus einer Auswahl ({art, ids}) oder aus Kriterien (abfrage)."""
        return {"id": aufgabendienst.anlegen(t, daten, objekte, abfrage)}

    @app.patch("/api/m/{mandant}/aufgaben/{aufgabe_id}", dependencies=[Depends(braucht("bearbeiten"))])
    def aufgabe_aendern(aufgabe_id: int, version: str = Body(...), aenderungen: dict = Body(...),
                        basis: dict = Body(default_factory=dict), t: TransaktionsDB = DB):
        erg = aufgabendienst.aendern(t, aufgabe_id, version, aenderungen, basis)
        return {**erg, "aufgabe": aufgabendienst.detail_mit_version(t, aufgabe_id)}

    @app.post("/api/m/{mandant}/aufgaben/{aufgabe_id}/notizen", status_code=201,
              dependencies=[Depends(braucht_eines("bearbeiten", "aussendienst"))])
    def aufgabe_notiz(aufgabe_id: int, text: str = Body(..., embed=True), t: TransaktionsDB = DB):
        return {"id": aufgabendienst.notiz(t, aufgabe_id, text)}

    @app.patch("/api/m/{mandant}/aufgaben/{aufgabe_id}/objekte/{objekt_id}",
               dependencies=[Depends(braucht_eines("bearbeiten", "aussendienst"))])
    def aufgabe_objekt(aufgabe_id: int, objekt_id: int, erledigt: bool | None = Body(None),
                       notiz: str | None = Body(None), t: TransaktionsDB = DB):
        """Eintrag der Checkliste abhaken bzw. Notiz setzen (auch im Außendienst)."""
        aufgabendienst.objekt_aendern(t, aufgabe_id, objekt_id, erledigt, notiz, False)
        return {"ok": True}

    @app.delete("/api/m/{mandant}/aufgaben/{aufgabe_id}/objekte/{objekt_id}", dependencies=[Depends(braucht("bearbeiten"))])
    def aufgabe_objekt_entfernen(aufgabe_id: int, objekt_id: int, t: TransaktionsDB = DB):
        aufgabendienst.objekt_aendern(t, aufgabe_id, objekt_id, None, None, True)
        return {"ok": True}

    @app.post("/api/m/{mandant}/aufgaben/{aufgabe_id}/objekte", dependencies=[Depends(braucht("bearbeiten"))])
    def aufgabe_objekte_hinzufuegen(aufgabe_id: int, art: str = Body(...), ids: list[int] = Body(...),
                                    t: TransaktionsDB = DB):
        return {"neu": aufgabendienst.objekte_hinzufuegen(t, aufgabe_id, art, ids)}

    @app.post("/api/m/{mandant}/aufgabe-kriterien/pruefen", dependencies=[Depends(braucht("bearbeiten"))])
    def aufgabe_kriterien_pruefen(abfrage: dict = Body(..., embed=True), t: TransaktionsDB = DB):
        return aufgabendienst.kriterien_pruefen(t, abfrage)

    @app.put("/api/m/{mandant}/aufgaben/{aufgabe_id}/kriterien", dependencies=[Depends(braucht("bearbeiten"))])
    def aufgabe_kriterien(aufgabe_id: int, abfrage: dict | None = Body(None, embed=True), t: TransaktionsDB = DB):
        """Kriterien speichern (null entfernt sie) und die Liste ermitteln."""
        return {"neu": aufgabendienst.kriterien_setzen(t, aufgabe_id, abfrage)}

    # zuletzt: /aufgaben/{id}/{art} darf …/notizen, …/objekte und …/kriterien nicht abfangen
    @app.post("/api/m/{mandant}/aufgaben/{aufgabe_id}/{art}")
    def aufgabe_aktion(aufgabe_id: int, art: str, notiz: str = Body("", embed=True), datum: str | None = Body(None, embed=True),
                       b: Benutzer = Depends(braucht_eines("bearbeiten", "aussendienst")),
                       t: TransaktionsDB = DB):
        """erledigen | verwerfen | wieder_oeffnen | wiedervorlage | loeschen. Erledigen auch im Außendienst."""
        if art not in ("erledigen",) and not hat_recht(b.rollen, "bearbeiten"):
            raise HTTPException(403, f"Dafür fehlt Ihnen das Recht: {RECHTE['bearbeiten'][0]}.")
        return aufgabendienst.aktion(t, aufgabe_id, art, notiz, datum)

    @app.get("/api/m/{mandant}/vorgaenge/{objekt_art}/{schluessel}")
    def vorgangsakte(objekt_art: str, schluessel: str, sicht: str = "fachlich", b: Benutzer = Depends(braucht("lesen")),
                     t: TransaktionsDB = DB):
        """Akte eines Vertrags (Schlüssel = ID), Pächters (ID) oder Flurstücks (gml_id) mit verknüpften Vorgängen.
        Technische Einträge (Sichten „komplett“, „technisch“) nur mit Recht vorgaenge_pruefen (Web #8)."""
        if sicht in vorgangsdienst.SICHTEN_PRUEFUNG and not hat_recht(b.rollen, "vorgaenge_pruefen"):
            raise HTTPException(403, f"Dafür fehlt Ihnen das Recht: {RECHTE['vorgaenge_pruefen'][0]}.")
        bank = hat_recht(b.rollen, "bankverbindung_sehen")
        if bank and objekt_art.upper() == "PAECHTER":  # Änderungen der Bankverbindung stehen im Klartext darin
            zugriffe.eintragen(t, "bankverbindung", "PAECHTER", schluessel, "Vorgangsakte angesehen")
        return vorgangsdienst.akte(t, objekt_art.upper(), schluessel, sicht, bank=bank)

    @app.get("/api/m/{mandant}/journal")
    def journal(von: str = "", bis: str = "", objekt_art: str = "", sicht: str = "fachlich", aktion: str = "",
                akteur: str = "", quelle: str = "", suche: str = "", seite: int = 1,
                groesse: int = listen.GROESSE_STANDARD, b: Benutzer = Depends(braucht("vorgaenge_pruefen")),
                t: TransaktionsDB = DB):
        return vorgangsdienst.journal(t, seite, groesse, von=von, bis=bis, objekt_art=objekt_art, sicht=sicht,
                                      aktion=aktion, akteur=akteur, quelle=quelle, suche=suche,
                                      bank=hat_recht(b.rollen, "bankverbindung_sehen"))

    @app.get("/api/m/{mandant}/zugriffe", dependencies=[Depends(braucht("vorgaenge_pruefen"))])
    def zugriffsprotokoll(von: str = "", bis: str = "", aktion: str = "", kennung: str = "", objekt_art: str = "",
                          schluessel: str = "", seite: int = 1, groesse: int = 50, m: Mandant = Depends(aktueller_mandant),
                          t: TransaktionsDB = DB):
        """Zugriffsprotokoll (#44): Exporte, Auskünfte, Bankverbindungen und – wenn eingeschaltet – Lesezugriffe."""
        try:
            erg = zugriffe.liste(t, seite, groesse, von=von, bis=bis, aktion=aktion, kennung=kennung,
                                 objekt_art=objekt_art.upper(), schluessel=schluessel)
        except ValueError as exc:
            raise HTTPException(400, "Zeitraum: Datum als JJJJ-MM-TT angeben.") from exc
        return {**erg, "lesen_protokolliert": zugriffe.lesen_protokollieren(m.einstellungen),
                "aufbewahrung_tage": zugriffe.aufbewahrung_tage(m.einstellungen)}

    @app.get("/api/m/{mandant}/journal-filter", dependencies=[Depends(braucht("vorgaenge_pruefen"))])
    def journal_filter(t: TransaktionsDB = DB):
        return vorgangsdienst.filterwerte(t)

    @app.get("/api/m/{mandant}/journal.csv")
    def journal_export(von: str = "", bis: str = "", objekt_art: str = "", sicht: str = "fachlich", aktion: str = "",
                       akteur: str = "", quelle: str = "", suche: str = "",
                       b: Benutzer = Depends(braucht("vorgaenge_pruefen")), t: TransaktionsDB = DB):
        text = vorgangsdienst.journal_csv(t, von=von, bis=bis, objekt_art=objekt_art, sicht=sicht, aktion=aktion,
                                          akteur=akteur, quelle=quelle, suche=suche,
                                          bank=hat_recht(b.rollen, "bankverbindung_sehen"))
        zugriffe.eintragen(t, "export", beschreibung="Vorgangsjournal (CSV)")
        return Response(text.encode("utf-8"), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="vorgangsjournal.csv"',
                                 "Cache-Control": "private, no-store"})

    @app.get("/api/m/{mandant}/statistik/kennzahlen", dependencies=[Depends(braucht("lesen"))])
    def statistik_kennzahlen(t: TransaktionsDB = DB):
        return statistikdienst.kennzahlen(t)

    @app.get("/api/m/{mandant}/statistik/auswertungen", dependencies=[Depends(braucht("lesen"))])
    def statistik_katalog(t: TransaktionsDB = DB):
        return statistikdienst.katalog(t)

    @app.get("/api/m/{mandant}/statistik/auswertungen/{code}", dependencies=[Depends(braucht("lesen"))])
    def statistik_auswertung(code: str, m: Mandant = Depends(aktueller_mandant), t: TransaktionsDB = DB):
        return statistikdienst.ausfuehren(t, code, auswertung_verbinder(m),
                                          datenbankmeldung=hat_recht(t.benutzer.rollen, "eigene_auswertungen"))

    # --- Statistik pflegen, Export, Bericht, Stichtage, Kartenthemen (Phase 4.8, #374) ---------------------------
    EIGENE = [Depends(braucht("eigene_auswertungen"))]

    def auswertung_verbinder(m: Mandant):
        """Verbindung des nur lesenden Auswertungsbenutzers (eigenes SQL); None, wenn nicht eingerichtet."""
        if not e.auswertung_db_user:
            return None

        def verbinden():
            c = m.config(e.auswertung_db_user, e.auswertung_db_passwort)
            return psycopg2.connect(**c.verbindungsparameter(connect_timeout=5, application_name="pachtserver-auswertung"))
        return verbinden

    @app.get("/api/m/{mandant}/statistik/auswertungen/{code}/export",
             dependencies=[Depends(braucht("personendaten_exportieren"))])
    def statistik_export(code: str, format: str = "xlsx", m: Mandant = Depends(aktueller_mandant),
                         t: TransaktionsDB = DB):
        inhalt, name, mime = statistikdienst.export(t, code, format, auswertung_verbinder(m))
        zugriffe.eintragen(t, "export", beschreibung=f"Auswertung {code}: {name}")
        return _datei(inhalt, mime, name, "attachment")

    @app.get("/api/m/{mandant}/statistik/eigene", dependencies=EIGENE)
    def statistik_eigene(t: TransaktionsDB = DB):
        return statistikdienst.eigene_liste(t)

    @app.get("/api/m/{mandant}/statistik/baukasten", dependencies=EIGENE)
    def statistik_baukasten(t: TransaktionsDB = DB):
        return statistikdienst.baukasten_vorgaben(t)

    @app.post("/api/m/{mandant}/statistik/eigene/vorschau", dependencies=EIGENE)
    def statistik_eigene_vorschau(daten: dict = Body(..., embed=True), m: Mandant = Depends(aktueller_mandant),
                                  t: TransaktionsDB = DB):
        """Eigene Auswertung aus der ungespeicherten Definition ausführen (Baukasten oder SQL)."""
        return statistikdienst.vorschau(t, daten, auswertung_verbinder(m))

    @app.post("/api/m/{mandant}/statistik/eigene", status_code=201, dependencies=EIGENE)
    def statistik_eigene_anlegen(daten: dict = Body(..., embed=True), m: Mandant = Depends(aktueller_mandant),
                                 t: TransaktionsDB = DB):
        return statistikdienst.eigene_speichern(t, None, daten, auswertung_verbinder(m))

    @app.put("/api/m/{mandant}/statistik/eigene/{auswertung_id}", dependencies=EIGENE)
    def statistik_eigene_aendern(auswertung_id: int, daten: dict = Body(..., embed=True),
                                 m: Mandant = Depends(aktueller_mandant), t: TransaktionsDB = DB):
        return statistikdienst.eigene_speichern(t, auswertung_id, daten, auswertung_verbinder(m))

    @app.delete("/api/m/{mandant}/statistik/eigene/{auswertung_id}", dependencies=EIGENE)
    def statistik_eigene_loeschen(auswertung_id: int, t: TransaktionsDB = DB):
        return statistikdienst.eigene_loeschen(t, auswertung_id)

    @app.get("/api/m/{mandant}/statistik/stichtage", dependencies=[Depends(braucht("lesen"))])
    def statistik_stichtage(t: TransaktionsDB = DB):
        return statistikdienst.stichtage(t)

    @app.post("/api/m/{mandant}/statistik/stichtage", status_code=201, dependencies=EIGENE)
    def statistik_stichtag_speichern(stichtag: date | None = Body(None, embed=True), t: TransaktionsDB = DB):
        """Kennzahlen von heute unter dem Stichtag speichern (ein vorhandener wird ersetzt)."""
        return statistikdienst.stichtag_speichern(t, stichtag)

    @app.delete("/api/m/{mandant}/statistik/stichtage/{stichtag}", dependencies=EIGENE)
    def statistik_stichtag_loeschen(stichtag: date, t: TransaktionsDB = DB):
        return statistikdienst.stichtag_loeschen(t, stichtag)

    @app.get("/api/m/{mandant}/statistik/bericht", dependencies=[Depends(braucht("drucken"))])
    def statistik_bericht_vorgaben(t: TransaktionsDB = DB):
        return statistik_bericht.vorgaben(t)

    @app.post("/api/m/{mandant}/statistik/bericht", status_code=202, dependencies=[Depends(braucht("drucken"))])
    def statistik_bericht_beauftragen(codes: list = Body(...), ueberblick: bool = Body(True),
                                      tabellen: bool = Body(True), diagramme: bool = Body(True),
                                      m: Mandant = Depends(aktueller_mandant), t: TransaktionsDB = DB):
        """Statistikbericht (PDF) als Hintergrundaufgabe."""
        return statistik_bericht.beauftragen(t, codes, ueberblick, tabellen, diagramme, m.name)

    @app.get("/api/m/{mandant}/statistik/bericht/{auftrag_id}.pdf", dependencies=[Depends(braucht("drucken"))])
    def statistik_bericht_datei(auftrag_id: int, t: TransaktionsDB = DB):
        inhalt, name = statistik_bericht.datei(t, auftrag_id)
        return _datei(inhalt, "application/pdf", name, "attachment")

    @app.get("/api/m/{mandant}/statistik/themen", dependencies=[Depends(braucht("lesen"))])
    def statistik_themen(t: TransaktionsDB = DB):
        return statistik_karte.themen(t)

    @app.get("/api/m/{mandant}/statistik/themen/{code}", dependencies=[Depends(braucht("lesen"))])
    def statistik_thema(code: str, t: TransaktionsDB = DB):
        """Legende: Klassen mit Farbe, Anzahl und Hektar."""
        return statistik_karte.legende(t, code)

    @app.get("/api/m/{mandant}/statistik/themen/{code}/kacheln/{z}/{x}/{y}.mvt",
             dependencies=[Depends(braucht("lesen"))])
    def statistik_thema_kachel(code: str, z: int, x: int, y: int, t: TransaktionsDB = DB):
        return Response(statistik_karte.kachel(t, code, z, x, y), media_type="application/vnd.mapbox-vector-tile",
                        headers={"Cache-Control": "private, max-age=30"})

    @app.post("/api/m/{mandant}/statistik/themen.gpkg", dependencies=[Depends(braucht("personendaten_exportieren"))])
    def statistik_themen_gpkg(codes: list = Body(..., embed=True), t: TransaktionsDB = DB):
        inhalt, name = statistik_karte.gpkg(t, codes)
        zugriffe.eintragen(t, "export", beschreibung=f"Kartenthemen (GeoPackage): {name}")
        return _datei(inhalt, "application/geopackage+sqlite3", name, "attachment")

    @app.get("/api/m/{mandant}/statistik/eigentuemer", dependencies=[Depends(braucht("stammdaten_pflegen"))])
    def statistik_eigentuemer(t: TransaktionsDB = DB):
        """„Eigentümer der Kommune“ für das Kartenthema der kommunalen Flurstücke, mit Vorschlägen aus ALKIS."""
        return statistik_karte.eigentuemer(t)

    @app.put("/api/m/{mandant}/statistik/eigentuemer", dependencies=[Depends(braucht("stammdaten_pflegen"))])
    def statistik_eigentuemer_speichern(eigentuemer: str = Body(..., embed=True), t: TransaktionsDB = DB):
        return statistik_karte.eigentuemer_speichern(t, eigentuemer)

    # --- Globale Suche (#287) -------------------------------------------------------------------------------
    @app.get("/api/m/{mandant}/suche", dependencies=[Depends(braucht("lesen"))])
    def globale_suche(text: str = "", t: TransaktionsDB = DB):
        """Verträge, Pächter und Flurstücke zu einem Suchtext (ab 2 Zeichen), je Gruppe die besten Treffer."""
        return suchdienst.suche(t, text)

    # --- Pächter und Flurstücke (#286) -------------------------------------------------------------------------
    @app.get("/api/m/{mandant}/paechter")
    def paechter_liste(suche: str = "", filter: str = "aktiv", sortierung: str = "name", seite: int = 1,
                       groesse: int = listen.GROESSE_STANDARD, ansicht: int | None = None,
                       b: Benutzer = Depends(braucht("lesen")), t: TransaktionsDB = DB):
        # ohne Bankverbindung (Datensparsamkeit, #44): die zeigt nur das Detail, und das steht im Zugriffsprotokoll
        return paechterdienst.liste(t, suche, filter, sortierung, seite, groesse, bank=False,
                                    nur=ansichtendienst.paechter_ids(t, ansicht))

    @app.get("/api/m/{mandant}/paechter-filter", dependencies=[Depends(braucht("lesen"))])
    def paechter_filter():
        return {"filter": [{"code": k, "titel": v[0]} for k, v in paechterdienst.FILTER.items()],
                "sortierung": list(paechterdienst.SPALTEN)}

    @app.get("/api/m/{mandant}/paechter/{partei_id}")
    def paechter_detail(partei_id: int, b: Benutzer = Depends(braucht("lesen")),
                        m: Mandant = Depends(aktueller_mandant), t: TransaktionsDB = DB):
        bank = hat_recht(b.rollen, "bankverbindung_sehen")
        d = paechterdienst.detail(t, partei_id, bank=bank)
        if bank and any(d.get(k) for k in bankdaten.BANK):
            zugriffe.eintragen(t, "bankverbindung", "PAECHTER", partei_id, "Pächter angesehen")
        zugriffe.lesezugriff(t, m.einstellungen, "PAECHTER", partei_id)
        return d

    @app.get("/api/m/{mandant}/flurstuecke", dependencies=[Depends(braucht("lesen"))])
    def flurstueck_suche(suche: str = "", t: TransaktionsDB = DB):
        """Suche mit der Syntax des Plugins: „102/1“, „Flur 3 102“, „Musterstadt 102“, Kennzeichen, Eigentümer;
        mehrere Teile mit „;“."""
        return flurstueckdienst.suche(t, suche)

    @app.get("/api/m/{mandant}/flurstuecke/{gml_id}", dependencies=[Depends(braucht("lesen"))])
    def flurstueck_detail(gml_id: str, t: TransaktionsDB = DB):
        f = flurstueckdienst.detail(t, gml_id)
        try:  # Befund der Gliederung (#338)
            f["befunde"] = gliederung_pruefung.befunde_flurstueck(t, gml_id)
        except Exception:  # noqa: BLE001 – nur ein Hinweis
            f["befunde"] = []
        return f

    # --- Karte (#285) ------------------------------------------------------------------------------------------
    @app.get("/api/m/{mandant}/karte", dependencies=[Depends(braucht("lesen"))])
    def karte_einstellungen(m: Mandant = Depends(aktueller_mandant), t: TransaktionsDB = DB):
        return karte.einstellungen(t, m.einstellungen)

    @app.get("/api/m/{mandant}/ansichten", dependencies=[Depends(braucht("lesen"))])
    def ansichten(t: TransaktionsDB = DB):
        """Ansichten (Kartenfilter-Vorlagen des Plugins); „anwendbar“ nur mit gespeicherten Regeln."""
        return karte.ansichten(t)

    # --- Ansichten pflegen (Phase 4.6, #372) ---------------------------------------------------------------------
    PFLEGE = [Depends(braucht("stammdaten_pflegen"))]

    @app.get("/api/m/{mandant}/ansichten/verwaltung", dependencies=[Depends(braucht("lesen"))])
    def ansichten_verwaltung(t: TransaktionsDB = DB):
        """Ansichten mit Regeln und Kurztexten; dazu die persönlich gewählte („meine“)."""
        return ansichtendienst.liste(t)

    @app.get("/api/m/{mandant}/ansichten/katalog", dependencies=PFLEGE)
    def ansichten_katalog(t: TransaktionsDB = DB):
        return ansichtendienst.katalog(t)

    @app.get("/api/m/{mandant}/ansichten/vorschlaege", dependencies=PFLEGE)
    def ansichten_vorschlaege(feld: str, t: TransaktionsDB = DB):
        return ansichtendienst.vorschlaege(t, feld)

    @app.post("/api/m/{mandant}/ansichten/zaehlen", dependencies=PFLEGE)
    def ansichten_zaehlen(regeln: list = Body(...), kombination: str = Body("AND"), t: TransaktionsDB = DB):
        return ansichtendienst.zaehlen(t, regeln, kombination)

    @app.post("/api/m/{mandant}/ansichten/gebiet", dependencies=PFLEGE)
    def ansichten_gebiet(geojson: dict = Body(...), lage: str = Body("schneidet"), t: TransaktionsDB = DB):
        return ansichtendienst.gebiet(t, geojson, lage)

    @app.post("/api/m/{mandant}/ansichten", status_code=201, dependencies=PFLEGE)
    def ansicht_anlegen(name: str = Body(...), beschreibung: str = Body(""), kombination: str = Body("AND"),
                        regeln: list = Body(...), t: TransaktionsDB = DB):
        return ansichtendienst.speichern(t, None, name, beschreibung, kombination, regeln)

    @app.put("/api/m/{mandant}/ansichten/{ansicht_id}", dependencies=PFLEGE)
    def ansicht_aendern(ansicht_id: int, name: str = Body(...), beschreibung: str = Body(""),
                        kombination: str = Body("AND"), regeln: list = Body(...), t: TransaktionsDB = DB):
        return ansichtendienst.speichern(t, ansicht_id, name, beschreibung, kombination, regeln)

    @app.delete("/api/m/{mandant}/ansichten/{ansicht_id}", dependencies=PFLEGE)
    def ansicht_loeschen(ansicht_id: int, t: TransaktionsDB = DB):
        return ansichtendienst.loeschen(t, ansicht_id)

    @app.put("/api/m/{mandant}/ansicht-meine", dependencies=[Depends(braucht("lesen"))])
    def ansicht_waehlen(ansicht: int | None = Body(None, embed=True), t: TransaktionsDB = DB):
        """Persönliche Ansicht für Karte, Vertrags- und Pächterliste (das Plugin behält seine eigene)."""
        return ansichtendienst.waehlen(t, ansicht)

    # --- Räumliche Abfrage (Phase 4.7, #373) ----------------------------------------------------------------
    LESEN = [Depends(braucht("lesen"))]

    @app.get("/api/m/{mandant}/raum/vorgaben", dependencies=LESEN)
    def raum_vorgaben(m: Mandant = Depends(aktueller_mandant), b: Benutzer = Depends(braucht("lesen")),
                      t: TransaktionsDB = DB):
        return {"modi": [{"code": k, "titel": v} for k, v in raumdienst.MODI.items()],
                "kbs": [{"code": k, "titel": v} for k, v in raumdienst.KBS.items()],
                "wfs": [{"id": d["id"], "titel": d.get("titel") or d["id"]} for d in raumdienst.wfs_dienste(m.einstellungen)],
                "gebiete": raumdienst.gebiete(t), "darf_speichern": hat_recht(b.rollen, "stammdaten_pflegen"),
                "darf_exportieren": hat_recht(b.rollen, "personendaten_exportieren")}

    @app.post("/api/m/{mandant}/raum/datei", dependencies=LESEN)
    def raum_datei(dateiname: str, inhalt: bytes = Depends(rumpf.bis(raumdienst.MAX_MB)),
                   t: TransaktionsDB = DB):
        """Gebietsdatei (GeoJSON, GeoPackage, Shape als ZIP) in die Zwischenablage: Ebenen und Felder.
        Synchron (Thread-Pool): das Lesen der Datei blockiert nicht die Ereignisschleife (Web #11)."""
        hinweise = dateipruefung.pruefen(inhalt, dateiname, "gebiet", t)
        return _mit_hinweisen(raumdienst.hochladen(t, inhalt, dateiname), hinweise)

    @app.get("/api/m/{mandant}/raum/wfs/{dienst}", dependencies=LESEN)
    def raum_wfs_typen(dienst: str, m: Mandant = Depends(aktueller_mandant)):
        return {"typen": raumdienst.wfs_typen(m.einstellungen, dienst)}

    @app.post("/api/m/{mandant}/raum/wfs/{dienst}", dependencies=LESEN)
    def raum_wfs_laden(dienst: str, typ: str = Body(..., embed=True), m: Mandant = Depends(aktueller_mandant),
                       t: TransaktionsDB = DB):
        return raumdienst.wfs_laden(t, m.einstellungen, dienst, typ)

    @app.post("/api/m/{mandant}/raum/vorschau", dependencies=LESEN)
    def raum_vorschau(datei_id: int = Body(...), ebene: str | None = Body(None), namensfeld: str = Body(""),
                      srid: int | None = Body(None), t: TransaktionsDB = DB):
        """Objekte der geladenen Datei bzw. des WFS-Abrufs für die Karte (#389), ohne zu speichern."""
        return raumdienst.vorschau(t, datei_id, ebene, namensfeld, srid)

    @app.post("/api/m/{mandant}/raum/gebiete", status_code=201, dependencies=LESEN)
    def raum_gebiet_anlegen(datei_id: int | None = Body(None), ebene: str | None = Body(None),
                            namensfeld: str = Body(""), srid: int | None = Body(None),
                            geometrie: dict | None = Body(None), name: str = Body(""),
                            t: TransaktionsDB = DB):
        """Gebiet für die Abfrage aus einer geladenen Datei bzw. einem WFS-Abruf oder aus einer Zeichnung."""
        if geometrie is not None:
            return raumdienst.aus_zeichnung(t, geometrie, name)
        if datei_id is None:
            raise HTTPException(422, "Bitte eine Datei laden oder ein Gebiet zeichnen.")
        return raumdienst.aus_datei(t, datei_id, ebene, namensfeld, srid, name)

    @app.get("/api/m/{mandant}/raum/gebiete/{gebiet_id}", dependencies=LESEN)
    def raum_gebiet(gebiet_id: int, t: TransaktionsDB = DB):
        return raumdienst.gebiet(t, gebiet_id)

    @app.put("/api/m/{mandant}/raum/gebiete/{gebiet_id}", dependencies=PFLEGE)
    def raum_gebiet_speichern(gebiet_id: int, name: str = Body(...), beschreibung: str = Body(""),
                              t: TransaktionsDB = DB):
        """Gebiet für alle speichern (auch für Ansichten)."""
        return raumdienst.speichern(t, gebiet_id, name, beschreibung)

    @app.delete("/api/m/{mandant}/raum/gebiete/{gebiet_id}", dependencies=PFLEGE)
    def raum_gebiet_loeschen(gebiet_id: int, t: TransaktionsDB = DB):
        return raumdienst.loeschen(t, gebiet_id)

    @app.post("/api/m/{mandant}/raum/gebiete/{gebiet_id}/ansicht", dependencies=PFLEGE)
    def raum_gebiet_fuer_ansicht(gebiet_id: int, lage: str = Body("schneidet", embed=True),
                                 t: TransaktionsDB = DB):
        """Gespeichertes Gebiet als Gebiet einer Lage-Regel (#372)."""
        return raumdienst.fuer_ansicht(t, gebiet_id, lage)

    @app.post("/api/m/{mandant}/raum/auswerten", dependencies=LESEN)
    def raum_auswerten(gebiet: int = Body(...), modus: str = Body("schneidet"), abstand_m: float = Body(0),
                       mindestanteil: float = Body(0), nur_aktive: bool = Body(False),
                       t: TransaktionsDB = DB):
        return raumdienst.auswerten(t, raumdienst.parameter(gebiet, modus, abstand_m, mindestanteil, nur_aktive))

    @app.get("/api/m/{mandant}/raum/export", dependencies=[Depends(braucht("personendaten_exportieren"))])
    def raum_export(raum: str, format: str = "xlsx", t: TransaktionsDB = DB):
        inhalt, name, mime = raumdienst.export(t, raumdienst.aus_text(raum), format)
        zugriffe.eintragen(t, "export", beschreibung=f"Räumliche Abfrage: {name}")
        return _datei(inhalt, mime, name, "attachment")

    @app.get("/api/m/{mandant}/kacheln/{ebene}/{z}/{x}/{y}.mvt", dependencies=[Depends(braucht("lesen"))])
    def kachel(ebene: str, z: int, x: int, y: int, ansicht: int | None = None, t: TransaktionsDB = DB):
        if ebene == "flurstuecke":
            daten = karte.flurstuecke_kachel(t, z, x, y, ansicht)
        elif ebene == "pachtflaechen":
            daten = karte.pachtflaechen_kachel(t, z, x, y, ansicht)
        else:
            raise HTTPException(404, "Unbekannte Ebene.")
        return Response(daten, media_type="application/vnd.mapbox-vector-tile",
                        headers={"Cache-Control": "private, max-age=30"})

    # --- Kartenbearbeitung (#333) ------------------------------------------------------------------------------
    @app.get("/api/m/{mandant}/karte/ausschnitt", dependencies=[Depends(braucht("lesen"))])
    def karte_ausschnitt(bbox: str, t: TransaktionsDB = DB):
        """Flurstücke, Pachtflächen und Teilflächen im Ausschnitt (zum Zeichnen und Fangen)."""
        return geometriedienst.ausschnitt(t, bbox)

    @app.post("/api/m/{mandant}/geometrie/pruefen")
    def geometrie_pruefen(geometrie: dict = Body(...), pacht_flaeche_id: int | None = Body(None),
                          vertrag_id: int | None = Body(None), b: Benutzer = Depends(braucht("lesen")),
                          t: TransaktionsDB = DB):
        """Prüfung vor dem Speichern; der Probelauf über die Trigger nur mit dem Recht „bearbeiten“."""
        return geometriedienst.pruefen(t, geometrie, pacht_flaeche_id, vertrag_id,
                                 probelauf=hat_recht(b.rollen, "bearbeiten"))

    @app.post("/api/m/{mandant}/geometrie/teilen", dependencies=[Depends(braucht("lesen"))])
    def geometrie_teilen(gml_ids: list[str] = Body(...), art: str = Body(...), punkte: list | None = Body(None),
                         linien: list | None = Body(None), frei: bool = Body(False), t: TransaktionsDB = DB):
        """Teile eines oder mehrerer Flurstücke an Linie, Ausschnitt oder mehreren Linien (Vorschau, speichert nichts)."""
        return geometriedienst.teilen(t, gml_ids, art, punkte, linien, frei)

    # --- persönliche Einstellungen (#284) ----------------------------------------------------------------------
    def _schluessel_pruefen(schluessel: str):
        if not persoenlich.SCHLUESSEL.match(schluessel):
            raise HTTPException(400, "Ungültiger Schlüssel.")

    @app.get("/api/m/{mandant}/einstellungen/{schluessel}", dependencies=[Depends(braucht("lesen"))])
    def einstellung_lesen(schluessel: str, t: TransaktionsDB = DB):
        _schluessel_pruefen(schluessel)
        return {"schluessel": schluessel, "wert": persoenlich.lesen(t, schluessel)}

    @app.delete("/api/m/{mandant}/einstellungen/{schluessel}", dependencies=[Depends(braucht("lesen"))])
    def einstellung_loeschen(schluessel: str, t: TransaktionsDB = DB):
        """z. B. einen Entwurf verwerfen (entwurf.…)."""
        _schluessel_pruefen(schluessel)
        persoenlich.loeschen(t, schluessel)
        return {"schluessel": schluessel}

    @app.put("/api/m/{mandant}/einstellungen/{schluessel}", dependencies=[Depends(braucht("lesen"))])
    def einstellung_speichern(schluessel: str, wert=Body(..., embed=True), t: TransaktionsDB = DB):
        _schluessel_pruefen(schluessel)
        if len(json.dumps(wert)) > persoenlich.MAX_BYTES:
            raise HTTPException(413, "Einstellung zu groß.")
        persoenlich.speichern(t, schluessel, wert)
        return {"schluessel": schluessel, "wert": wert}

    # --- Hintergrundaufgaben (#272) ---------------------------------------------------------------------------
    @app.get("/api/m/{mandant}/aufgaben-arten")
    def aufgaben_arten(b: Benutzer = Depends(braucht("lesen"))):
        """Hintergrundaufgaben, die die angemeldete Person starten darf."""
        return [{"art": a.art, "titel": a.titel} for a in auftraege.AUFGABEN.values()
                if a.direkt and hat_recht(b.rollen, a.recht)]

    @app.post("/api/m/{mandant}/auftraege", status_code=202)
    def auftrag_anlegen(art: str = Body(...), parameter: dict = Body(default={}),
                        b: Benutzer = Depends(braucht("lesen")), t: TransaktionsDB = DB):
        aufgabe = auftraege.AUFGABEN.get(art)
        if aufgabe is None:
            raise HTTPException(400, f"Unbekannte Aufgabe „{art}“.")
        if not hat_recht(b.rollen, aufgabe.recht):
            raise HTTPException(403, f"Dafür fehlt Ihnen das Recht: {RECHTE[aufgabe.recht][0]}.")
        if not aufgabe.direkt:  # startet nur ihr eigener Endpunkt, der die Parameter prüft (Web #9, #10)
            raise HTTPException(400, f"„{aufgabe.titel}“ lässt sich hier nicht starten.")
        try:
            auftraege.parameter_pruefen(aufgabe, parameter)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return auftraege.oeffentlich(auftraege.anlegen(t, art, parameter))

    @app.get("/api/m/{mandant}/auftraege", dependencies=[Depends(braucht("lesen"))])
    def auftrag_liste(ausgeblendete: Literal["alle", "ohne", "nur"] = "alle",
                      b: Benutzer = Depends(aktueller_benutzer), t: TransaktionsDB = DB):
        """Die eigenen Aufträge, neueste zuerst; die Startseite fragt `ausgeblendete=ohne` (#415)."""
        return [auftraege.oeffentlich(a) for a in auftraege.liste(t, b.kennung, ausgeblendete=ausgeblendete)]

    @app.get("/api/m/{mandant}/auftraege-ausgeblendet", dependencies=[Depends(braucht("lesen"))])
    def auftrag_ausgeblendet(b: Benutzer = Depends(aktueller_benutzer), t: TransaktionsDB = DB):
        return {"anzahl": auftraege.anzahl_ausgeblendet(t, b.kennung)}

    @app.post("/api/m/{mandant}/auftraege/erledigte-ausblenden", dependencies=[Depends(braucht("lesen"))])
    def auftraege_erledigte_ausblenden(b: Benutzer = Depends(aktueller_benutzer), t: TransaktionsDB = DB):
        return {"ausgeblendet": auftraege.erledigte_ausblenden(t, b.kennung)}

    @app.post("/api/m/{mandant}/auftraege/{auftrag_id}/ausblenden", dependencies=[Depends(braucht("lesen"))])
    def auftrag_ausblenden(auftrag_id: int, aus: bool = Body(True, embed=True),
                           b: Benutzer = Depends(aktueller_benutzer), t: TransaktionsDB = DB):
        """Meldung aus- (aus=true) bzw. wieder einblenden – nur beendete Aufträge."""
        a = auftraege.ausblenden(t, auftrag_id, b.kennung, aus)
        if a is None:
            if auftraege.lesen(t, auftrag_id, b.kennung) is None:
                raise HTTPException(404, "Auftrag nicht gefunden.")
            raise HTTPException(409, "Laufende Aufträge lassen sich nicht ausblenden, nur abbrechen.")
        return auftraege.oeffentlich(a)

    @app.get("/api/m/{mandant}/auftraege/{auftrag_id}", dependencies=[Depends(braucht("lesen"))])
    def auftrag_lesen(auftrag_id: int, b: Benutzer = Depends(aktueller_benutzer), t: TransaktionsDB = DB):
        a = auftraege.lesen(t, auftrag_id, b.kennung)
        if a is None:
            raise HTTPException(404, "Auftrag nicht gefunden.")
        return auftraege.oeffentlich(a)

    @app.post("/api/m/{mandant}/auftraege/{auftrag_id}/abbrechen", dependencies=[Depends(braucht("lesen"))])
    def auftrag_abbrechen(auftrag_id: int, b: Benutzer = Depends(aktueller_benutzer), t: TransaktionsDB = DB):
        a = auftraege.abbrechen(t, auftrag_id, b.kennung)
        if a is None:
            raise HTTPException(404, "Auftrag nicht gefunden.")
        return auftraege.oeffentlich(a)

    @app.get("/api/m/{mandant}/auftraege/{auftrag_id}/verlauf", dependencies=[Depends(braucht("lesen"))])
    def auftrag_verlauf(auftrag_id: int, m: Mandant = Depends(aktueller_mandant),
                        b: Benutzer = Depends(aktueller_benutzer)):
        """Fortschritt als Server-Sent Events, bis der Auftrag beendet ist (höchstens 30 Minuten)."""
        pool = verzeichnis.pool(m)

        def stand() -> dict | None:
            conn = pool.getconn()
            try:
                conn.autocommit = True
                a = auftraege.zustand_lesen(conn, auftrag_id) if conn else None
            except (psycopg2.Error, TypeError):
                a = None
            finally:
                conn.autocommit = False
                pool.putconn(conn)
            return a if a and a["angelegt_kennung"] == b.kennung else None

        if stand() is None:
            raise HTTPException(404, "Auftrag nicht gefunden.")

        bis = strom_ende(b)

        async def ereignisse():
            zuletzt = None
            for _ in range(3600):
                if time.time() >= bis:  # Token abgelaufen: der Client verbindet sich neu (Web #18)
                    return
                a = await asyncio.to_thread(stand)
                if a is None:
                    return
                text = json.dumps(auftraege.oeffentlich(a), default=str, ensure_ascii=False)
                if text != zuletzt:
                    zuletzt = text
                    yield f"data: {text}\n\n"
                if a["status"] in auftraege.ENDE:
                    return
                await asyncio.sleep(0.5)

        return StreamingResponse(ereignisse(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    return app


def _anmeldung_aus(e: Einstellungen) -> Anmeldung | None:
    """OIDC aus der Konfiguration. Nur in der Umgebung „test“ darf ein fester Prüfschlüssel aus einer Datei statt
    der Schlüssel des Anmeldedienstes genutzt werden (Lasttest mit mehreren Prozessen, #283)."""
    if not e.oidc_url:
        return None
    datei = os.environ.get("PACHT_TEST_PRUEFSCHLUESSEL_DATEI", "")
    if datei:
        if e.umgebung != "test":
            raise RuntimeError("PACHT_TEST_PRUEFSCHLUESSEL_DATEI ist nur in der Umgebung „test“ erlaubt.")
        from cryptography.hazmat.primitives.serialization import load_pem_public_key
        return Anmeldung(e.oidc_url, e.oidc_intern_url, e.oidc_clients,
                         schluessel=load_pem_public_key(Path(datei).read_bytes()))
    return Anmeldung(e.oidc_url, e.oidc_intern_url, e.oidc_clients)


app = create_app()
