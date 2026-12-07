#!/usr/bin/env python3
"""
Bildvergleich Lageplan Plugin ↔ Web mit echten Lageplänen der Pilotkopie (Abnahme Phase 3, #343) – nur lokal.

    make lageplan-pilot-vergleich AUSGABE=/pfad/ausserhalb/des/repos

1. `referenz` (am Arbeitsplatz, QGIS-Python): wählt 20 Verträge mit aktiven Pachtflächen gleichmäßig verteilt aus der
   Pilotkopie (Mandant „pilot“, `make web-pilot`) und rendert ihre Lagepläne mit dem QGIS-Layout des Plugins (100 dpi).
2. `vergleich` (im Container der API): setzt dieselben Lagepläne mit dem Renderer der Web-Anwendung und vergleicht
   Format, Maßstab, Blattzahl, Seitenbild und rote Umrisse mit denselben Maßen und Schwellwerten wie
   server/tests/test_lageplan_bildvergleich.py. Das Seitenbild wird für die Grenze ohne Flurstücksbeschriftung
   verglichen: QGIS setzt sie mit eigenen Regeln (Schwerpunkt, Kollisionen, Fläche als „0.1 ha“), was im dichten
   echten Bestand die Abweichung bestimmt, ohne etwas über die Karte zu sagen. Der Wert mit Beschriftung wird als
   Kennzahl mit ausgegeben; Los-Bezeichnung, Gliederung, Schriftfeld und Übersicht sind in beiden Bildern enthalten.

Datenschutz: beide Seiten verbinden sich **nur lesend** (default_transaction_read_only). Bilder und die Zuordnung
laufende Nummer ↔ Vertrag liegen nur im Ausgabeordner, der außerhalb des Repos liegen muss; ausgegeben werden nur
laufende Nummern und Kennzahlen (für den Abnahmebericht). Ohne Hintergrundbild (Zusatzlayer bzw. Kartenebenen), mit
dem Logo aus den Stammdaten, Ersteller und Datum fest.
"""
import json
import os
import sys
from datetime import date
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
ANZAHL, DPI, ERSTELLER, STICHTAG = 20, 100, "Abnahme Phase 3", date(2026, 11, 28)
MAX_ABWEICHUNG, MIN_UEBERDECKUNG = 3.5, 0.8  # wie der Bildvergleich in der CI


def ausgabe_ordner() -> Path:
    ziel = Path(os.environ.get("AUSGABE", "")).resolve()
    if not os.environ.get("AUSGABE") or ziel == REPO or REPO in ziel.parents:
        raise SystemExit("Bitte AUSGABE auf einen Ordner außerhalb des Repos setzen (echte Daten).")
    ziel.mkdir(parents=True, exist_ok=True)
    return ziel


def referenz() -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ["PGOPTIONS"] = "-c default_transaction_read_only=on"  # nur lesen
    # Plugin-Repository: PACHT_PLUGIN_REPO, sonst der Klon daneben (neuer bzw. alter Ordnername)
    plugin_repo = Path(os.environ.get("PACHT_PLUGIN_REPO") or next(
        (p for p in (REPO.parent / "Pachtverwaltung-QGIS", REPO.parent / "PachtvertragApp") if p.is_dir()),
        REPO.parent / "Pachtverwaltung-QGIS"))
    sys.path.insert(0, str(plugin_repo / "qgis_plugin"))
    from qgis.core import QgsApplication, QgsLayoutExporter, QgsProject
    from qgis.PyQt.QtCore import QSize

    ziel = ausgabe_ordner()
    app = QgsApplication([], False)
    app.initQgis()
    from kommunal_pacht.core import lageplan as lp
    from kommunal_pacht.core.db import DatabaseManager
    from pachtkern.dokumente import StammdatenService
    from kommunal_pacht.core.layer_manager import PachtLayerManager

    db = DatabaseManager()
    with db.get_cursor() as cur:
        cur.execute("""SELECT v.id, v.vertragsnummer FROM pacht.vertrag v
                       WHERE EXISTS (SELECT 1 FROM pacht.pacht_flaeche pf WHERE pf.vertrag_id = v.id AND pf.aktiv
                                     AND pf.geom IS NOT NULL) ORDER BY v.vertragsnummer;""")
        alle = [dict(r) for r in cur.fetchall()]
    schritt = max(1, len(alle) // ANZAHL)
    auswahl = alle[::schritt][:ANZAHL]
    inhalt = lp.lese_inhalt(db)
    logo = lp.lese_logo(StammdatenService(db))  # wie der Lageplan-Dialog
    angaben = {"inhalt": inhalt, "faelle": []}
    for i, v in enumerate(auswahl, start=1):
        with db.get_cursor() as cur:
            cur.execute("""SELECT v.id, v.vertragsnummer, p.nachname_oder_firma || COALESCE(', ' || p.vorname, '')
                                  AS paechter_name
                           FROM pacht.vertrag v LEFT JOIN pacht.partei p ON p.id = v.paechter_id WHERE v.id = %s;""",
                        (v["id"],))
            vertrag = dict(cur.fetchone())
        gen = lp.LageplanGenerator(db, None, QgsProject.instance(), zusatz_layer=[], logo=logo, inhalt=inhalt)
        try:
            flst, blaetter = gen.plane(vertrag["id"])
        except Exception as exc:  # noqa: BLE001 – z. B. keine aktuellen Flurstücke
            angaben["faelle"].append({"nr": i, "vertrag": v["vertragsnummer"], "fehler": str(exc)[:200]})
            print(f"Fall {i:2d}: Plugin plant keinen Lageplan ({type(exc).__name__})")
            continue
        gen.layers = gen.druck_layer(flst, vertrag["id"])
        fall = {"nr": i, "vertrag": v["vertragsnummer"], "blaetter": []}
        for nr, blatt in enumerate(blaetter, start=1):
            layout = gen.build_layout(vertrag, blatt, [flst[j] for j in blatt.indizes], ERSTELLER, STICHTAG, nr,
                                      len(blaetter))
            breite, hoehe = (210, 297) if blatt.format == lp.HOCH else (297, 210)
            groesse = QSize(round(breite / 25.4 * DPI), round(hoehe / 25.4 * DPI))
            name = f"plugin_{i:02d}_{nr}.png"
            QgsLayoutExporter(layout).renderPageToImage(0, groesse).save(str(ziel / name), "PNG")
            # zweites Bild ohne Flurstücksbeschriftung (QGIS setzt sie mit eigenen Regeln, siehe Kopf)
            alkis = [l for l in gen.layers if l.name() == PachtLayerManager.LAYER_ALKIS_AKTUELL]
            for l in alkis:
                l.setLabelsEnabled(False)
            QgsLayoutExporter(layout).renderPageToImage(0, groesse).save(str(ziel / ("ohne_" + name)), "PNG")
            for l in alkis:
                l.setLabelsEnabled(True)
            fall["blaetter"].append({"datei": name, "format": blatt.format, "massstab": blatt.massstab})
        angaben["faelle"].append(fall)
        print(f"Fall {i:2d}: {len(blaetter)} Blatt/Blätter")
    (ziel / "faelle.json").write_text(json.dumps(angaben, indent=1, ensure_ascii=False), encoding="utf-8")
    app.exitQgis()


def vergleich() -> None:
    import io

    import numpy as np
    import psycopg2.pool
    from PIL import Image, ImageFilter

    from pachtserver import lageplan as lp
    from pachtserver.transaktion import Benutzer, transaktion
    from kommunal_pacht.core.db import DbConfig

    ziel = Path(os.environ["AUSGABE"])
    angaben = json.loads((ziel / "faelle.json").read_text(encoding="utf-8"))
    cfg = DbConfig(host=os.environ.get("PACHT_STEUER_HOST", "db"), port=5432, database="pacht_pilot",
                   user=os.environ["PACHT_ADMIN_USER"], password=os.environ["PACHT_ADMIN_PASSWORT"])
    pool = psycopg2.pool.SimpleConnectionPool(1, 2, host=cfg.host, port=cfg.port, dbname=cfg.database, user=cfg.user,
                                              password=cfg.password, options="-c default_transaction_read_only=on")

    def grau(b):
        return np.asarray(b.convert("L").filter(ImageFilter.GaussianBlur(3)), float)

    def rot(b):
        r, g, bl = (np.asarray(k, int) for k in b.convert("RGB").split())
        m = Image.fromarray(((r > 195) & (g < 90) & (bl < 90)).astype(np.uint8) * 255)
        return np.asarray(m.filter(ImageFilter.MaxFilter(5))) > 0

    zeilen, bestanden, blaetter_gesamt = [], 0, 0
    with transaktion(pool, cfg, Benutzer("abnahme", "Abnahme"), "Web") as db:
        for fall in angaben["faelle"]:
            if "fehler" in fall:
                zeilen.append((fall["nr"], "Plugin ohne Lageplan", None, None, None, None))
                continue
            try:
                plan = lp.plane(db, fall["vertrag"], inhalt=angaben["inhalt"])
            except Exception as exc:  # noqa: BLE001
                zeilen.append((fall["nr"], f"Web ohne Lageplan ({type(exc).__name__})", None, None, False, None))
                continue
            gleich = [(b.format, b.massstab) for b in plan.blaetter] == \
                [(b["format"], b["massstab"]) for b in fall["blaetter"]]
            ok = gleich
            abw, abw_mit, ueb = [], [], []
            for nr, soll in enumerate(fall["blaetter"], start=1):
                if nr > len(plan.blaetter):
                    break
                for praefix, beschriften, liste in (("", True, abw_mit), ("ohne_", False, abw)):
                    ref = Image.open(ziel / (praefix + soll["datei"]))
                    svg = lp.blatt_svg(db, plan, nr, ERSTELLER, STICHTAG, flst_beschriften=beschriften)
                    web = Image.open(io.BytesIO(lp.png(svg, DPI)))
                    web.save(ziel / f"{praefix}web_{fall['nr']:02d}_{nr}.png")
                    web = web.resize(ref.size) if web.size != ref.size else web
                    liste.append(float(np.abs(grau(web) - grau(ref)).mean()))
                    if beschriften:
                        a, b = rot(web), rot(ref)
                        ueb.append(float((a & b).sum() / max(1, (a | b).sum())))
            ok &= bool(abw) and max(abw) < MAX_ABWEICHUNG and min(ueb) > MIN_UEBERDECKUNG
            bestanden += ok
            blaetter_gesamt += len(fall["blaetter"])
            zeilen.append((fall["nr"], f"{len(fall['blaetter'])} Blatt" + ("" if gleich else ", Format/Maßstab abweichend"),
                           max(abw) if abw else None, min(ueb) if ueb else None, ok, max(abw_mit) if abw_mit else None))
    pool.closeall()
    print(f"Bildvergleich echte Lagepläne (Pilotkopie, Inhalt {angaben['inhalt']}), {DPI} dpi")
    print(f"{'Fall':>4}  {'Blätter / Format':<34} {'Abweichung':>10} {'Überdeckung':>11} {'mit Flst.-Beschr.':>17}  Ergebnis")

    def zahl(x, breite):
        return f"{'–' if x is None else f'{x:.2f}':>{breite}}"
    for nr, text, abw, ueb, ok, mit in zeilen:
        print(f"{nr:>4}  {text:<34} {zahl(abw, 10)} {zahl(ueb, 11)} {zahl(mit, 17)}  "
              f"{'–' if ok is None else 'bestanden' if ok else 'NICHT bestanden'}")
    werte = [z for z in zeilen if z[2] is not None]
    if werte:
        print(f"Bestanden: {bestanden} von {len(zeilen)} Verträgen ({blaetter_gesamt} Blätter); Abweichung ohne "
              f"Flurstücksbeschriftung {min(z[2] for z in werte):.2f}–{max(z[2] for z in werte):.2f} (Grenze "
              f"{MAX_ABWEICHUNG}), Überdeckung {min(z[3] for z in werte):.2f}–{max(z[3] for z in werte):.2f} (Grenze "
              f"{MIN_UEBERDECKUNG}); mit Flurstücksbeschriftung (Kennzahl) "
              f"{min(z[5] for z in werte):.2f}–{max(z[5] for z in werte):.2f}")

if __name__ == "__main__":
    {"referenz": referenz, "vergleich": vergleich}[sys.argv[1]]()
