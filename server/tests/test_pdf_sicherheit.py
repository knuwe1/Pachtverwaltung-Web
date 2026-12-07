"""PDF-Erzeugung ohne Datei- und Netzzugriff (Sicherheitsprüfung 12/2026, #5): Verweise auf Dateien oder Adressen –
ob aus eingeschleustem HTML, aus dem Schriftnamen im Stylesheet oder in einem eingebetteten SVG – landen nicht im PDF
und lösen keinen Abruf aus. Eingebettete Daten (data:) funktionieren weiter."""
import base64
import re
import zlib

import pytest

from pachtserver import pdf_satz
from pachtserver.pdf_satz import ExterneRessource, css_text, html_zu_pdf, nur_eingebettet, schrift
from pachtserver.vertragstext_druck import _css, pdf
from vertragstext_muster import ARTEN, satz

MARKE = "GEHEIM-7f3c1a9e-INHALT"


@pytest.fixture
def geheim(tmp_path):
    datei = tmp_path / "geheim.txt"
    datei.write_text(MARKE)
    return datei


def enthaelt(pdf_daten: bytes, text: str) -> bool:
    """Text im PDF – auch in komprimierten Strömen (eingebettete Dateien sind Flate-komprimiert)."""
    if text.encode() in pdf_daten:
        return True
    for m in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", pdf_daten, re.S):
        try:
            if text.encode() in zlib.decompress(m.group(1)):
                return True
        except zlib.error:
            pass
    return False


@pytest.mark.parametrize("url", ["file:///etc/hostname", "FILE:///etc/passwd", "http://127.0.0.1:9/x",
                                 "https://beispiel.example/a.png", "ftp://x/y", "/etc/hostname", "geheim.txt"])
def test_fetcher_lehnt_dateien_und_adressen_ab(url):
    with pytest.raises(ExterneRessource):
        nur_eingebettet().fetch(url)


def test_fetcher_laedt_data_uri():
    antwort = nur_eingebettet().fetch("data:text/plain;base64," + base64.b64encode(b"hallo").decode())
    assert antwort.read() == b"hallo"


def test_fetcher_auch_ohne_eigene_pruefung_nur_data():
    """Zweite Sicherung: die Protokoll-Liste von WeasyPrint lässt ebenfalls nur data: zu."""
    from weasyprint.urls import URLFetcher

    f = nur_eingebettet()
    with pytest.raises(ValueError, match="disallowed protocol"):
        URLFetcher.fetch(f, "file:///etc/hostname")


def test_kein_netzabruf(monkeypatch):
    """Für Dateien und Adressen wird gar keine Verbindung geöffnet (nur data: erreicht urllib)."""
    import urllib.request

    geoeffnet = []
    original = urllib.request.OpenerDirector.open

    def oeffnen(self, anfrage, *args, **kwargs):
        url = anfrage if isinstance(anfrage, str) else anfrage.full_url
        geoeffnet.append(url)
        return original(self, anfrage, *args, **kwargs)

    monkeypatch.setattr(urllib.request.OpenerDirector, "open", oeffnen)
    html_zu_pdf('<img src="http://127.0.0.1:9/bild.png"><link rel="stylesheet" href="http://127.0.0.1:9/a.css">'
                '<img src="file:///etc/hostname"><img src="data:image/gif;base64,'
                'R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7">')
    assert geoeffnet and all(u.startswith("data:") for u in geoeffnet)


@pytest.mark.parametrize("option", ["stylesheets", "xmp_metadata"])
def test_umgehende_optionen_abgelehnt(option):
    with pytest.raises(ValueError):
        html_zu_pdf("<p>x</p>", **{option: ["file:///etc/hostname"]})


@pytest.mark.parametrize("schnipsel", [
    '<link rel="attachment" href="file://{pfad}">',
    '<img src="file://{pfad}">',
    '<link rel="stylesheet" href="file://{pfad}">',
    '<style>@import url("file://{pfad}");</style>',
    '<object data="file://{pfad}"></object>',
])
def test_dateiverweise_bleiben_leer(geheim, schnipsel):
    daten = html_zu_pdf(f"<html><body><p>Text</p>{schnipsel.format(pfad=geheim)}</body></html>")
    assert daten.startswith(b"%PDF")
    assert not enthaelt(daten, MARKE)
    assert b"/EmbeddedFile" not in daten


def test_svg_bild_laedt_keine_dateien(geheim):
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="10" height="10">'
           f'<image href="file://{geheim}" width="10" height="10"/></svg>')
    daten = html_zu_pdf(f'<img src="data:image/svg+xml;base64,{base64.b64encode(svg.encode()).decode()}">')
    assert not enthaelt(daten, MARKE)


def test_eingebettete_anlage_bleibt_moeglich():
    """data:-Verweise werden weiter verarbeitet (Gegenprobe: der Nachweis oben würde einen Anhang erkennen)."""
    daten = html_zu_pdf('<link rel="attachment" href="data:text/plain;base64,'
                        + base64.b64encode(MARKE.encode()).decode() + '">')
    assert b"/EmbeddedFile" in daten and enthaelt(daten, MARKE)


# --- Schriftname im Stylesheet des Vertragstexts --------------------------------------------------------------------
ANGRIFF = "x</style><link rel=attachment href=file://{pfad}><style>"


def test_vertragstext_schrift_bricht_nicht_aus_dem_stylesheet_aus(geheim):
    s = satz(ARTEN[0])
    s.layout["schrift"] = ANGRIFF.format(pfad=geheim)
    daten = pdf(s)
    assert not enthaelt(daten, MARKE)
    assert b"/EmbeddedFile" not in daten


def test_css_ohne_rohtext():
    css = _css({"schrift": 'a"; } body { color: red } </style><script>'})
    assert "</style" not in css and "<" not in css and "color: red" not in css


@pytest.mark.parametrize("wert, erwartet", [
    ("Liberation Sans", "Liberation Sans"), (" DejaVu Sans Mono ", "DejaVu Sans Mono"), ("Noto Sans-Bold", "Noto Sans-Bold"),
    ("Schöne Schrift 2.0", "Schöne Schrift 2.0"),
    ("", pdf_satz.STANDARD_SCHRIFT), (None, pdf_satz.STANDARD_SCHRIFT), (12, pdf_satz.STANDARD_SCHRIFT),
    ('Arial"', pdf_satz.STANDARD_SCHRIFT), ("x</style>", pdf_satz.STANDARD_SCHRIFT), ("a;b", pdf_satz.STANDARD_SCHRIFT),
    ("A" * 61, pdf_satz.STANDARD_SCHRIFT), ("Zeile\nzwei", pdf_satz.STANDARD_SCHRIFT),
])
def test_schrift(wert, erwartet):
    assert schrift(wert) == erwartet


@pytest.mark.parametrize("text", ['"', "\\", "</style>", "a\nb", "}", "{", "<!--", " "])
def test_css_text_maskiert(text):
    aus = css_text(text)
    assert not set(aus) & set('"<>{}\n ') and "\\\\" not in aus


def test_css_text_laesst_normalen_text():
    assert css_text("Vorgangsauszug V-2026-0001 – Gemeinde Musterstadt (Amt 3)") == \
        "Vorgangsauszug V-2026-0001 – Gemeinde Musterstadt (Amt 3)"
    assert css_text('Gemeinde "Musterstadt"') == "Gemeinde \\22 Musterstadt\\22 "


def test_layout_pruefen():
    from pachtserver.schreiben import Unzulaessig
    from pachtserver.vertragstext import _layout_pruefen

    _layout_pruefen({"schrift": "Liberation Serif"})
    _layout_pruefen({"schrift": ""})
    _layout_pruefen({})
    with pytest.raises(Unzulaessig):
        _layout_pruefen({"schrift": ANGRIFF.format(pfad="/etc/hostname")})
