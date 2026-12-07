"""
Bildvergleich Lageplan Plugin ↔ Web (#339): die Lagepläne des Demobestands, gesetzt vom QGIS-Layout des Plugins
(Referenzen in tests/referenz, erzeugt mit `make lageplan-referenz`) und vom Renderer der Web-Anwendung.

Verglichen werden Format, Maßstab und Blattzahl (exakt), das Seitenbild (unscharf, mittlere Abweichung) und die Lage
der roten Umrisse (Überdeckung der Rotmasken). Bewusst anders als im Plugin: Hausschrift des Containers, Flächen mit
deutschem Komma („4,00 ha“ statt „4 ha“), lange Beschriftungen umgebrochen – das bleibt unter den Schwellwerten.
"""
import io
import json
from datetime import date
from pathlib import Path

import numpy as np
import psycopg2.pool
import pytest
from PIL import Image, ImageFilter

from pachtserver import lageplan as lp
from pachtserver.transaktion import Benutzer, transaktion

import wegwerf

pytestmark = pytest.mark.skipif(not wegwerf.VORHANDEN, reason="keine Eigentümer-Zugangsdaten (PACHT_ADMIN_*)")
REFERENZ = Path(__file__).parent / "referenz"
ANGABEN = json.loads((REFERENZ / "lageplan.json").read_text(encoding="utf-8"))
#: wie scripts/lageplan_referenz.py
ERSTELLER, STICHTAG, DPI = "Maria Muster, Liegenschaften", date(2026, 11, 28), 100
FAELLE = sorted({tuple(n.removeprefix("lageplan_").removesuffix(".png").rsplit("_", 2)[:2]) for n in ANGABEN})
#: Schwellwerte: mittlere Abweichung der unscharfen Graustufenbilder (0–255) und Überdeckung der roten Umrisse
#: (kalibriert: passende Blätter 1,4–1,6 und 0,86–0,93; fremde Blätter ab 6,4 bzw. höchstens 0,2;
#: um 5 mm versetzte Karte 5,5 bzw. 0,37)
MAX_ABWEICHUNG, MIN_UEBERDECKUNG = 3.5, 0.8


@pytest.fixture(scope="module")
def db():
    with wegwerf.wegwerf_mandant() as (_kennung, cfg):
        pool = psycopg2.pool.SimpleConnectionPool(1, 2, host=cfg.host, port=cfg.port, dbname=cfg.database,
                                                  user=cfg.user, password=cfg.password)
        try:
            with transaktion(pool, cfg, Benutzer("m.muster", "Maria Muster"), "Web") as t:
                yield t
        finally:
            pool.closeall()


def grau(bild: Image.Image) -> np.ndarray:
    return np.asarray(bild.convert("L").filter(ImageFilter.GaussianBlur(3)), float)


def rot(bild: Image.Image) -> np.ndarray:
    """Rote Umrisse ohne die dunkelrote Beschriftung der Lose (verbreitert, damit Kantenglättung nicht zählt)."""
    r, g, b = (np.asarray(k, int) for k in bild.convert("RGB").split())
    maske = Image.fromarray(((r > 195) & (g < 90) & (b < 90)).astype(np.uint8) * 255)
    return np.asarray(maske.filter(ImageFilter.MaxFilter(5))) > 0


@pytest.mark.parametrize("nummer,inhalt", FAELLE)
def test_bildvergleich(db, nummer, inhalt):
    plan = lp.plane(db, nummer, inhalt=inhalt, uebersicht=True)
    for nr, blatt in enumerate(plan.blaetter, start=1):
        name = f"lageplan_{nummer}_{inhalt}_{nr}.png"
        soll = ANGABEN[name]
        assert (blatt.format, blatt.massstab, len(plan.blaetter)) == (soll["format"], soll["massstab"],
                                                                      soll["blaetter"]), name
        ref = Image.open(REFERENZ / name)
        web = Image.open(io.BytesIO(lp.png(lp.blatt_svg(db, plan, nr, ERSTELLER, STICHTAG), DPI)))
        web = web.resize(ref.size) if web.size != ref.size else web
        abweichung = float(np.abs(grau(web) - grau(ref)).mean())
        a, b = rot(web), rot(ref)
        ueberdeckung = float((a & b).sum() / max(1, (a | b).sum()))
        print(f"{name}: Abweichung {abweichung:.2f}, Überdeckung rot {ueberdeckung:.2f}")
        assert abweichung < MAX_ABWEICHUNG, f"{name}: mittlere Abweichung {abweichung:.2f}"
        assert ueberdeckung > MIN_UEBERDECKUNG, f"{name}: rote Umrisse decken sich nur zu {ueberdeckung:.2f}"
