"""
Abnahme Phase 2 (#313): Paralleltest Plugin ↔ Web-Anwendung auf einem Wegwerf-Mandanten.

Plugin-Fachdienste (über den DatabaseManager des Plugins, Quelle „QGIS“) und die API ändern abwechselnd dieselben
Pächter, Verträge, Aufgaben, Dokumente, Vertragstexte und Stammdaten. Geprüft wird:
- jeder veraltete Stand im Web wird erkannt (409), nichts wird still überschrieben;
- Dokumente aus dem Web sind im Plugin lesbar, Dokumente aus dem Plugin im Web (Abnahmekriterium);
- die Vorgänge enthalten die Schritte beider Seiten mit Akteur und Quelle;
- die Prüfsummenkette bleibt gültig (Fachdienst des Plugins, Prüfung und Versiegelung).
"""
import dataclasses
import tempfile
from datetime import date
from pathlib import Path

import psycopg2
import pytest
from fastapi.testclient import TestClient

from pachtkern import vertragstext as vt
from pachtkern.aufgaben import AufgabenService
from pachtkern.db import DatabaseManager
from pachtkern.dokumente import DokumentService, StammdatenService
from pachtkern.repository import PachtRepository
from pachtkern.vertragsarten import VertragsartService
from pachtkern.vorgang import VorgangService
from pachtserver.config import Einstellungen
from pachtserver.main import create_app

import tokens
import wegwerf
from pdf_beispiel import pdf_mit_text

pytestmark = pytest.mark.skipif(not wegwerf.VORHANDEN, reason="keine Eigentümer-Zugangsdaten (PACHT_ADMIN_*)")
MARIA = tokens.kopf()
VERA = tokens.kopf(benutzer="v.verwaltung", name="Vera Verwaltung", rollen=("fachadministration",))


@pytest.fixture(scope="module")
def umgebung():
    with wegwerf.wegwerf_mandant() as (kennung, cfg):
        e = dataclasses.replace(Einstellungen.aus_umgebung(), umgebung="test")
        with TestClient(create_app(e, anmeldung=tokens.anmeldung())) as c:
            yield c, f"/api/m/{kennung}", cfg


def abfrage(cfg, sql_text, *werte):
    conn = psycopg2.connect(host=cfg.host, port=cfg.port, dbname=cfg.database, user=cfg.user, password=cfg.password)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute(sql_text, werte)
        erg = cur.fetchall() if cur.description else None
    conn.close()
    return erg


class Plugin:
    """Das Plugin am Arbeitsplatz: eigener DatabaseManager, Quelle „QGIS“."""

    def __init__(self, cfg):
        self.db = DatabaseManager(cfg)

    def sql(self, text, *werte):
        with self.db.sitzung(quelle="QGIS (Paralleltest)"), self.db.get_cursor(commit=True) as cur:
            cur.execute(text, werte)

    def vertrag_aendern(self, nummer, **felder):
        repo = PachtRepository(self.db)
        v = next(x for x in repo.list_vertraege(search_text=nummer) if x["vertragsnummer"] == nummer)
        daten = {k: v.get(k) for k in ("id", "vertragsnummer", "paechter_id", "vertragsart", "status", "pachtbeginn",
                                        "pachtende", "kuendigungsfrist_monate", "auto_verlaengerung_jahre",
                                        "zahlungsweise", "pachtzins_pauschal_eur", "aktenzeichen",
                                        "besondere_vereinbarungen")}
        with self.db.sitzung(quelle="QGIS (Paralleltest)"):
            repo.save_vertrag({**daten, **felder})


def patch(c, pfad, stand, aenderungen, kopf=MARIA, versionsfeld="version"):
    return c.patch(pfad, headers=kopf, json={"version": stand[versionsfeld], "aenderungen": aenderungen,
                                             "basis": {k: stand.get(k) for k in aenderungen}})


def test_parallelbetrieb(umgebung):
    c, b, cfg = umgebung
    plugin = Plugin(cfg)
    (vid,) = abfrage(cfg, "SELECT id FROM pacht.vertrag WHERE vertragsnummer = 'PV-2025-002';")[0]
    (pid,) = abfrage(cfg, "SELECT paechter_id FROM pacht.vertrag WHERE id = %s;", vid)[0]

    # 1. Pächter: Web ändert, Plugin ändert dasselbe Feld, Web mit veraltetem Stand → 409
    p = c.get(f"{b}/paechter/{pid}", headers=MARIA).json()
    r = patch(c, f"{b}/paechter/{pid}", p, {"telefon": "0251 1"})
    assert r.status_code == 200, r.text
    plugin.sql("UPDATE pacht.partei SET telefon = '0251 2 (QGIS)' WHERE id = %s;", pid)
    r = patch(c, f"{b}/paechter/{pid}", r.json()["paechter"], {"telefon": "0251 3"})
    assert r.status_code == 409 and r.json()["konflikte"][0]["aktuell"] == "0251 2 (QGIS)"

    # 2. Vertrag: Plugin über PachtRepository, Web mit veraltetem Stand → 409; danach Web mit frischem Stand
    v = c.get(f"{b}/vertraege/PV-2025-002", headers=MARIA).json()
    plugin.vertrag_aendern("PV-2025-002", aktenzeichen="AZ-QGIS-1")
    r = patch(c, f"{b}/vertraege/PV-2025-002", v, {"aktenzeichen": "AZ-WEB-1"}, versionsfeld="zeilenversion")
    assert r.status_code == 409
    v = c.get(f"{b}/vertraege/PV-2025-002", headers=MARIA).json()
    assert patch(c, f"{b}/vertraege/PV-2025-002", v, {"aktenzeichen": "AZ-WEB-2"},
                 versionsfeld="zeilenversion").status_code == 200
    assert abfrage(cfg, "SELECT aktenzeichen FROM pacht.vertrag WHERE id = %s;", vid) == [("AZ-WEB-2",)]

    # 3. Aufgabe: im Web angelegt, im Plugin (AufgabenService) geändert, Web veraltet → 409; Plugin erledigt
    aid = c.post(f"{b}/aufgaben", headers=MARIA, json={"daten": {"titel": "Paralleltest", "bezug": "FEST",
                                                                  "faellig_am": date.today().isoformat(),
                                                                  "vertrag_id": vid}}).json()["id"]
    a = c.get(f"{b}/aufgaben/{aid}", headers=MARIA).json()
    svc = AufgabenService(plugin.db)
    with plugin.db.sitzung(quelle="QGIS (Paralleltest)"):
        svc.speichern({**svc.get(aid), "titel": "Paralleltest (QGIS)"}, "Plugin")
    assert patch(c, f"{b}/aufgaben/{aid}", a, {"titel": "Paralleltest (Web)"}).status_code == 409
    with plugin.db.sitzung(quelle="QGIS (Paralleltest)"):
        svc.erledigen(aid, "im Plugin erledigt", "Plugin")
    assert c.get(f"{b}/aufgaben/{aid}", headers=MARIA).json()["status"] == "ERLEDIGT"

    # 4. Dokumente: Web lädt hoch → Plugin liest; Plugin legt ab → Web liest; Angaben mit Konflikt
    inhalt = pdf_mit_text(["Paralleltest Web", "Wegerecht am Feldrand"])
    r = c.post(f"{b}/vertraege/PV-2025-002/dokumente?art=SONSTIGES&dateiname=Web.pdf&bezeichnung=Aus%20dem%20Web",
               headers={**MARIA, "Content-Type": "application/pdf"}, content=inhalt)
    assert r.status_code == 201, r.text
    did = r.json()["id"]
    dok = DokumentService(plugin.db, StammdatenService(plugin.db))
    assert dok.read_inhalt(did) == inhalt, "Dokument aus dem Web im Plugin lesbar (Abnahme)"
    aus_plugin = pdf_mit_text(["Paralleltest QGIS"])
    with tempfile.TemporaryDirectory() as tmp:
        datei = Path(tmp) / "Plugin.pdf"
        datei.write_bytes(aus_plugin)
        with plugin.db.sitzung(quelle="QGIS (Paralleltest)"):
            did2 = dok.add_sonstiges(vid, datei, "Aus dem Plugin", date.today(), "", "Plugin")
    assert c.get(f"{b}/dokumente/{did2}/inhalt", headers=MARIA).content == aus_plugin
    ang = c.get(f"{b}/dokumente/{did}/angaben", headers=MARIA).json()
    with plugin.db.sitzung(quelle="QGIS (Paralleltest)"):
        dok.update_angaben(did, "Titel aus QGIS", date.today(), "")
    assert patch(c, f"{b}/dokumente/{did}", ang, {"titel": "Titel aus dem Web"}).status_code == 409

    # 5. Vertragstext: Entwurf im Web, Plugin speichert dazwischen → 409; nach der Umstellung ist das Plugin gesperrt
    vorlage = vt.VertragstextService(plugin.db)
    vorlage.grundgerueste_anlegen("Plugin")
    vl = next(x for x in c.get(f"{b}/vertraege/PV-2025-002/vertragstext", headers=MARIA).json()["vorlagen"])
    stand = c.post(f"{b}/vertraege/PV-2025-002/vertragstext", headers=MARIA, json={"vorlage_id": vl["id"]}).json()
    vorlage.entwurf_speichern(vid, {**stand["entwurf"], "titel": "Titel aus QGIS"}, "Plugin")
    assert c.put(f"{b}/vertraege/PV-2025-002/vertragstext", headers=MARIA,
                 json={"version": stand["version"], "inhalt": stand["entwurf"]}).status_code == 409
    c.post(f"{b}/vertragstext-umstellung", headers=VERA, json={"aktiv": True})
    with pytest.raises(vt.VertragstextGesperrt):
        vt.VertragstextService(plugin.db).entwurf_speichern(vid, stand["entwurf"], "Plugin")

    # 6. Stammdaten: Vertragsart im Plugin umbenannt, Web veraltet → 409
    art = next(x for x in c.get(f"{b}/stammdaten/vertragsarten", headers=VERA).json() if x["code"] == "JAGDPACHT")
    VertragsartService(plugin.db).aendern("JAGDPACHT", "Jagdpacht (QGIS)", True)
    assert c.put(f"{b}/stammdaten/vertragsarten/JAGDPACHT", headers=VERA,
                 json={"bezeichnung": "Jagdpacht (Web)", "aktiv": True, "version": art["version"]}).status_code == 409

    # Vorgänge: beide Seiten mit Akteur und Quelle; Prüfkette gültig
    quellen = {q for (q,) in abfrage(cfg, """SELECT DISTINCT a.quelle FROM pacht.vorgang_aktion a JOIN pacht.vorgang g
                                            ON g.id = a.vorgang_id WHERE g.objekt_art = 'VERTRAG'
                                            AND g.objekt_schluessel = %s;""", str(vid))}
    assert any(q.startswith("QGIS") for q in quellen) and any(q.startswith("Web") for q in quellen), quellen
    akteure = {a for (a,) in abfrage(cfg, """SELECT DISTINCT a.akteur FROM pacht.vorgang_aktion a JOIN pacht.vorgang g
                                            ON g.id = a.vorgang_id WHERE g.objekt_schluessel = %s
                                            AND a.quelle LIKE 'Web%%';""", str(vid))}
    assert "Maria Muster (m.muster)" in akteure
    assert abfrage(cfg, "SELECT count(*) FROM pacht.fn_vorgang_pruefen();")[0][0] == 0
    erg = VorgangService(plugin.db).integritaet(versiegeln=True)
    assert erg["ok"] and not erg["befunde"], erg["befunde"][:3]


def test_pachtzins_berechnung_wirkt_in_der_api(umgebung):
    """Fachregel aus tests/test_db_workflows.py (test_19): Einstellung „Pachtzins aus den Pachtlosen“ ändert die
    Jahrespacht der Verträge ohne Pauschalpacht – auch in der API."""
    c, b, cfg = umgebung
    nummer = "PV-2023-003"  # im Demobestand mit Pauschalpacht – hier ohne, damit die Berechnung greift
    Plugin(cfg).sql("UPDATE pacht.vertrag SET pachtzins_pauschal_eur = NULL WHERE vertragsnummer = %s;", nummer)
    werte = {}
    for berechnet in (False, True):
        c.put(f"{b}/stammdaten/einstellungen", headers=VERA, json={"daten": {"pachtzins_berechnet": berechnet}})
        werte[berechnet] = c.get(f"{b}/vertraege/{nummer}", headers=MARIA).json()["jahrespacht_eur"]
    assert werte[True] and werte[True] > 0 and werte[False] != werte[True], werte


def test_telefonnummer_wie_datum(umgebung):
    """Gefunden im Lasttest (#313): Eine Telefonnummer im Muster JJJJ-MM-TT ließ die Änderung scheitern, weil der
    Vorgangstext sie als Datum umwandeln wollte. Jetzt bleibt sie Text; echte Daten werden weiter umgewandelt."""
    c, b, cfg = umgebung
    p = c.get(f"{b}/paechter/3", headers=MARIA).json()
    r = patch(c, f"{b}/paechter/3", p, {"telefon": "0521-55-66"})
    assert r.status_code == 200, r.text
    text = abfrage(cfg, """SELECT a.text FROM pacht.vorgang_aktion a JOIN pacht.vorgang g ON g.id = a.vorgang_id
                           WHERE g.objekt_art = 'PAECHTER' AND g.objekt_schluessel = '3' ORDER BY a.id DESC LIMIT 1;""")[0][0]
    # seit Core #11 ohne den Wert der Telefonnummer
    assert "Telefon:" in text and "(neuer Wert)" in text and "0521-55-66" not in text, text
    assert abfrage(cfg, "SELECT pacht.fn_vorgang_wert('\"2026-10-01\"'::jsonb), pacht.fn_vorgang_wert('\"0000-16-26\"'::jsonb);") == \
        [("01.10.2026", "0000-16-26")]
