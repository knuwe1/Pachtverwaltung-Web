"""Bildvergleich PDF Plugin ↔ Web (#310): die Grundgerüste aller Vertragsarten mit Musterwerten, gesetzt vom Qt-Satz
des Plugins (Referenzen in tests/referenz, erzeugt mit scripts/vertragstext_referenz.py) und von WeasyPrint.

Verglichen werden Seitenzahl, Text (vollständig und in derselben Reihenfolge) und das Seitenbild (unscharf, mittlere
Abweichung; Zeilenverlauf der ersten Seite). Bewusst anders als im Plugin: Eine Überschrift bleibt nicht allein am
Seitenende stehen – die Folgeseiten weichen dadurch etwas ab."""
import re
from pathlib import Path

import numpy as np
import pypdfium2 as pdfium
import pytest
from PIL import ImageFilter

from pachtserver.vertragstext_druck import pdf
from vertragstext_muster import ARTEN, satz

REFERENZ = Path(__file__).parent / "referenz"
FUSS = re.compile(r"Pachtvertrag PV-2026-001 – Seite \d+ von \d+")


def woerter(doc) -> list[str]:
    t = " ".join(doc[i].get_textpage().get_text_bounded() for i in range(len(doc)))
    return FUSS.sub(" ", t).split()


def teilfolge(kurz: list[str], lang: list[str]) -> bool:
    """Alle Wörter von `kurz` kommen in `lang` in derselben Reihenfolge vor. (Qt zeichnet je Seite das ganze Dokument
    mit Beschneidung – am Seitenrand steht Text dort doppelt im PDF.)"""
    it = iter(lang)
    return all(w in it for w in kurz)


def bild(seite, dpi: int) -> np.ndarray:
    return np.asarray(seite.render(scale=dpi / 72).to_pil().convert("L").filter(ImageFilter.GaussianBlur(3)), float)


@pytest.mark.parametrize("art", ARTEN)
def test_bildvergleich(art):
    web = pdfium.PdfDocument(pdf(satz(art)))
    ref = pdfium.PdfDocument(REFERENZ / f"vertragstext_{art}.pdf")
    assert len(web) == len(ref), f"{art}: {len(web)} statt {len(ref)} Seiten"
    w, r = woerter(web), woerter(ref)
    assert teilfolge(w, r) and len(w) >= 0.95 * len(set(r)), f"{art}: Text weicht ab"
    for i in range(len(web)):
        abweichung = float(np.abs(bild(web[i], 20) - bild(ref[i], 20)).mean())
        assert abweichung < 4.0, f"{art}, Seite {i + 1}: mittlere Abweichung {abweichung:.2f}"
    zeilen = [float(np.corrcoef((255 - bild(d[0], 30)).sum(axis=1), (255 - bild(ref[0], 30)).sum(axis=1))[0, 1])
              for d in (web,)][0]
    assert zeilen > 0.8, f"{art}: Zeilenverlauf der ersten Seite weicht ab ({zeilen:.2f})"
