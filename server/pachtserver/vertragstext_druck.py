"""
Satz der Vertragstexte im Web (#310): PDF mit WeasyPrint statt Qt (`core/vertragstext_satz.py`), ODT selbst
erzeugt. Zusammensetzen, Nummerierung und Platzhalter kommen unverändert aus dem Fachdienst des Plugins
(`vertragstext_satz.zusammensetzen`, `ersetzen`); hier entsteht nur die Ausgabe.

PDF: CSS-Seitenregeln (A4, Ränder aus dem Layout), Kopf- und Fußzeile als laufende Elemente je Seite, eigener Kopf der
ersten Seite (Briefbogen), „Seite x von y“ über Seitenzähler, Seitenumbruch vor einem Absatz.
ODT: Fließtext mit Absatz- und Zeichenformaten, Listen, Tabellen, eingebetteten Bildern; Kopf- und Fußzeile mit
Seitenfeldern und eigener erster Seite – also auch das, was die ODT-Ausgabe des Plugins nicht konnte.
"""
from __future__ import annotations

import base64
import html
import io
import re
import zipfile
from html.parser import HTMLParser
from xml.sax.saxutils import escape as xml

from pachtkern import vertragstext_satz as vs

from .pdf_satz import css_text, html_zu_pdf
from .pdf_satz import schrift as schrift_fuer_satz
from .vertragstext_format import normalisieren

SEITE, SEITEN = "⟦SEITE⟧", "⟦SEITEN⟧"


def _kopf_fuss(vorlage: str | None, werte: dict) -> str:
    """Kopf-/Fußzeile: Seitenzahlen als Marken, übrige Platzhalter ersetzt, Web-Format."""
    if not vorlage:
        return ""
    t = (vorlage or "").replace("«Seite.Nummer»", SEITE).replace("«Seite.Anzahl»", SEITEN)
    return normalisieren(vs.ersetzen(t, werte, []))


def _kopf_erste(lay: dict) -> str | None:
    return lay.get("kopf_erste_seite_html") if lay.get("briefbogen") and lay.get("kopf_erste_seite_html") else None


# --- PDF --------------------------------------------------------------------------------------------------------
def _css(lay: dict) -> str:
    f = lambda k: float(lay.get(k) or 0)  # noqa: E731
    schrift = css_text(schrift_fuer_satz(lay.get("schrift")))
    erste = ("@page :first { @top-center { content: element(kopf1); } }" if _kopf_erste(lay) else "")
    return f"""
    @page {{
      size: A4;
      margin: {f('rand_oben_mm') + f('kopf_hoehe_mm')}mm {f('rand_rechts_mm')}mm
              {f('rand_unten_mm') + f('fuss_hoehe_mm')}mm {f('rand_links_mm')}mm;
      @top-center {{ content: element(kopf); vertical-align: top; padding-top: {f('rand_oben_mm')}mm; width: 100%; }}
      @bottom-center {{ content: element(fuss); vertical-align: top; width: 100%; }}
    }}
    {erste}
    .kopf {{ position: running(kopf); }}
    .kopf1 {{ position: running(kopf1); }}
    .fuss {{ position: running(fuss); }}
    .seite::after {{ content: counter(page); }}
    .seiten::after {{ content: counter(pages); }}
    /* Abstände und Überschriften wie die Voreinstellungen des Qt-Satzes im Plugin (Bildvergleich #310) */
    body {{ font-family: "{schrift}", "Liberation Sans", "DejaVu Sans", sans-serif; font-size: {f('schriftgroesse')}pt;
            line-height: 1.15; }}
    h1 {{ font-size: 1.6em; margin: 18px 0 12px; }}
    h2 {{ font-size: 1.5em; margin: 16px 0 12px; }}
    h3 {{ font-size: 1.2em; margin: 14px 0 12px; }}
    h4 {{ font-size: 1em; margin: 12px 0; }}
    h1, h2, h3, h4 {{ page-break-after: avoid; }}
    p {{ margin: 12px 0; orphans: 2; widows: 2; }}
    body > h1:first-child, .kopf + h1, .fuss + h1, .kopf1 + h1 {{ margin-top: 0; }}
    table {{ border-collapse: collapse; page-break-inside: auto; }}
    tr {{ page-break-inside: avoid; }}
    td, th {{ vertical-align: top; line-height: 1.1; }}
    /* Rahmen aus border="1" fest wie im Qt-Satz (dünn, grau) – nicht aus den Voreinstellungen von WeasyPrint (ab 70 anders) */
    table[border]:not([border="0"]), table[border]:not([border="0"]) > * > tr > td,
    table[border]:not([border="0"]) > * > tr > th {{ border: 0.5pt solid #808080; }}
    table {{ margin: -12px 0 0; }}  /* wie Qt: kein Absatzabstand vor einer Tabelle */
    .kopf p, .kopf1 p, .fuss p {{ margin: 0; }}
    img {{ max-width: 100%; }}
    """


def _umbruch_vor_ueberschrift(rumpf: str) -> str:
    """Seitenumbruch am ersten Absatz eines Abschnitts gilt für dessen Überschrift (sonst bleibt sie allein zurück)."""
    return re.sub(r'<h3>(.*?)</h3>\s*<(p|h4|ul|ol|table)( style="[^"]*?)page-break-before: always;?\s*("?)',
                  lambda m: f'<h3 style="page-break-before: always">{m.group(1)}</h3><{m.group(2)}'
                            + (m.group(3).rstrip("; ") + '"' if m.group(3).strip() not in (' style="', '') else ""),
                  rumpf).replace(' style=""', "")


def _laufend(text: str) -> str:
    return text.replace(SEITE, '<span class="seite"></span>').replace(SEITEN, '<span class="seiten"></span>')


def pdf(satz: vs.Satz) -> bytes:
    lay, werte = satz.layout, satz.werte
    teile = []
    for klasse, vorlage in (("kopf", lay.get("kopf_html")), ("kopf1", _kopf_erste(lay)), ("fuss", lay.get("fuss_html"))):
        inhalt = _kopf_fuss(vorlage, werte)
        if inhalt:
            teile.append(f'<div class="{klasse}">{_laufend(inhalt)}</div>')
    dokument = (f"<!doctype html><html lang='de'><head><meta charset='utf-8'><style>{_css(lay)}</style></head>"
                f"<body>{''.join(teile)}{_umbruch_vor_ueberschrift(satz.rumpf_html)}</body></html>")
    return html_zu_pdf(dokument, presentational_hints=True)


# --- ODT --------------------------------------------------------------------------------------------------------
NS = ('xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
      'xmlns:style="urn:oasis:names:tc:opendocument:xmlns:style:1.0" '
      'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" '
      'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
      'xmlns:draw="urn:oasis:names:tc:opendocument:xmlns:drawing:1.0" '
      'xmlns:fo="urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0" '
      'xmlns:xlink="http://www.w3.org/1999/xlink" '
      'xmlns:svg="urn:oasis:names:tc:opendocument:xmlns:svg-compatible:1.0" office:version="1.3"')
_PX_CM = 2.54 / 96


class _Odf(HTMLParser):
    """Web-Format (bzw. Satz-HTML) → ODF-Text; Formate werden als automatische Stile gesammelt."""

    def __init__(self, stile: dict, bilder: list):
        super().__init__(convert_charrefs=True)
        self.stile, self.bilder = stile, bilder  # gemeinsam für Inhalt, Kopf und Fuß
        self.aus: list[str] = []
        self.stapel: list[tuple[str, str]] = []  # (html-tag, schließendes ODF)
        self.zeichen: list[dict] = []  # aktive Zeichenformate
        self.absatz_offen = False
        self.tabellen: list[dict] = []
        self.listen = 0

    # Stile
    def _absatzstil(self, ausrichtung: str | None, umbruch: bool, ueberschrift: int | None = None) -> str:
        teile = []
        if ausrichtung in ("center", "right", "justify"):
            teile.append(f'fo:text-align="{ {"right": "end", "center": "center", "justify": "justify"}[ausrichtung] }"')
        if umbruch:
            teile.append('fo:break-before="page"')
        eltern = f"Heading_20_{ueberschrift}" if ueberschrift else "Standard"
        schluessel = ("P", eltern, tuple(teile))
        if schluessel not in self.stile:
            name = f"P{len([k for k in self.stile if k[0] == 'P']) + 1}"
            self.stile[schluessel] = (name, f'<style:style style:name="{name}" style:family="paragraph" '
                                            f'style:parent-style-name="{eltern}"><style:paragraph-properties '
                                            f'{" ".join(teile)}/></style:style>')
        return self.stile[schluessel][0]

    def _textstil(self) -> str | None:
        z = {}
        for f in self.zeichen:
            z.update(f)
        if not z:
            return None
        teile = []
        if z.get("fett"):
            teile.append('fo:font-weight="bold"')
        if z.get("kursiv"):
            teile.append('fo:font-style="italic"')
        if z.get("unter"):
            teile.append('style:text-underline-style="solid" style:text-underline-width="auto" '
                         'style:text-underline-color="font-color"')
        if z.get("durch"):
            teile.append('style:text-line-through-style="solid"')
        if z.get("farbe"):
            teile.append(f'fo:color="{z["farbe"]}"')
        schluessel = ("T", tuple(teile))
        if schluessel not in self.stile:
            name = f"T{len([k for k in self.stile if k[0] == 'T']) + 1}"
            self.stile[schluessel] = (name, f'<style:style style:name="{name}" style:family="text">'
                                            f'<style:text-properties {" ".join(teile)}/></style:style>')
        return self.stile[schluessel][0]

    # Absätze
    def _absatz_auf(self, stil: str = "Standard", tag: str = "text:p", ebene: int | None = None):
        if self.absatz_offen:
            self._absatz_zu()
        attr = f' text:outline-level="{ebene}"' if ebene else ""
        self.aus.append(f'<{tag} text:style-name="{stil}"{attr}>')
        self.absatz_offen = tag

    def _absatz_zu(self):
        if self.absatz_offen:
            self.aus.append(f"</{self.absatz_offen}>")
            self.absatz_offen = False

    def _brauche_absatz(self):
        if not self.absatz_offen:
            self._absatz_auf()

    def _text(self, t: str):
        if not t:
            return
        self._brauche_absatz()
        stil = self._textstil()
        teile = re.split(f"({SEITE}|{SEITEN})", t)
        inhalt = "".join('<text:page-number text:select-page="current"/>' if x == SEITE else
                         "<text:page-count/>" if x == SEITEN else _leerraum(xml(x)) for x in teile)
        self.aus.append(f'<text:span text:style-name="{stil}">{inhalt}</text:span>' if stil else inhalt)

    # HTML-Ereignisse
    def handle_starttag(self, tag, attrs_liste):
        attrs = {k: (v or "") for k, v in attrs_liste}
        stil = attrs.get("style", "")
        ausrichtung = (re.search(r"text-align:\s*(\w+)", stil) or [None, attrs.get("align")])[1]
        umbruch = "page-break-before: always" in stil
        if tag in ("p", "h1", "h2", "h3", "h4"):
            ebene = int(tag[1]) if tag != "p" else None
            self._absatz_auf(self._absatzstil(ausrichtung, umbruch, ebene), "text:h" if ebene else "text:p", ebene)
            self.stapel.append((tag, ""))
        elif tag in ("strong", "b"):
            self.zeichen.append({"fett": True}); self.stapel.append((tag, "z"))  # noqa: E702
        elif tag in ("em", "i"):
            self.zeichen.append({"kursiv": True}); self.stapel.append((tag, "z"))  # noqa: E702
        elif tag == "u":
            self.zeichen.append({"unter": True}); self.stapel.append((tag, "z"))  # noqa: E702
        elif tag == "s":
            self.zeichen.append({"durch": True}); self.stapel.append((tag, "z"))  # noqa: E702
        elif tag == "span":
            m = re.search(r"color:\s*(#[0-9a-fA-F]{6})", stil)
            self.zeichen.append({"farbe": m.group(1)} if m else {}); self.stapel.append((tag, "z"))  # noqa: E702
        elif tag == "br":
            self._brauche_absatz()
            self.aus.append("<text:line-break/>")
        elif tag in ("ul", "ol"):
            self._absatz_zu()
            self.aus.append(f'<text:list text:style-name="{"L_num" if tag == "ol" else "L_punkt"}">')
            self.listen += 1
            self.stapel.append((tag, "</text:list>"))
        elif tag == "li":
            self._absatz_zu()
            self.aus.append("<text:list-item>")
            self.stapel.append((tag, "</text:list-item>"))
        elif tag == "table":
            self._absatz_zu()
            n = len(self.tabellen) + 1
            rahmen = str(attrs.get("border") or "0") not in ("", "0") or "border" in stil
            self.tabellen.append({"start": len(self.aus), "spalten": 0, "zeile": 0, "name": f"Tabelle{n}",
                                  "zelle": "Zelle" if rahmen else "ZelleOhne"})
            self.aus.append("")  # Platzhalter für den Tabellenkopf (Spaltenzahl erst am Ende bekannt)
            self.stapel.append((tag, "</table:table>"))
        elif tag == "tr":
            self.tabellen[-1]["zeile"] = 0
            self.aus.append("<table:table-row>")
            self.stapel.append((tag, "</table:table-row>"))
        elif tag in ("td", "th"):
            self._absatz_zu()
            spann = int(attrs.get("colspan") or 1) if str(attrs.get("colspan") or "1").isdigit() else 1
            t = self.tabellen[-1]
            t["zeile"] += spann
            t["spalten"] = max(t["spalten"], t["zeile"])
            attr = f' table:number-columns-spanned="{spann}"' if spann > 1 else ""
            self.aus.append(f'<table:table-cell table:style-name="{t["zelle"]}" office:value-type="string"{attr}>')
            if tag == "th":
                self.zeichen.append({"fett": True})
            self.stapel.append((tag, "</table:table-cell>" + ("".join('<table:covered-table-cell/>'
                                                                       for _ in range(spann - 1)))))
        elif tag == "img":
            self._bild(attrs)
        else:
            self.stapel.append((tag, ""))

    def _bild(self, attrs):
        m = re.match(r"data:image/(png|jpeg|gif|svg\+xml);base64,(.*)$", attrs.get("src", ""), re.S)
        if not m:
            return
        endung = {"svg+xml": "svg", "jpeg": "jpg"}.get(m.group(1), m.group(1))
        name = f"Pictures/bild{len(self.bilder) + 1}.{endung}"
        self.bilder.append((name, base64.b64decode(m.group(2)), f"image/{m.group(1)}"))
        breite = _laenge(attrs.get("width")) or 4.0
        hoehe = _laenge(attrs.get("height")) or breite * 0.5
        if attrs.get("width") and not attrs.get("height"):
            hoehe = breite * 0.5
        self._brauche_absatz()
        self.aus.append(f'<draw:frame draw:name="bild{len(self.bilder)}" text:anchor-type="as-char" '
                        f'svg:width="{breite:.2f}cm" svg:height="{hoehe:.2f}cm"><draw:image xlink:href="{name}" '
                        'xlink:type="simple" xlink:show="embed" xlink:actuate="onLoad"/></draw:frame>')

    def handle_endtag(self, tag):
        while self.stapel:
            oben, schluss = self.stapel.pop()
            if oben in ("p", "h1", "h2", "h3", "h4"):
                self._absatz_zu()
            elif schluss == "z":
                if self.zeichen:
                    self.zeichen.pop()
            elif oben in ("td", "th"):
                if not self._in_zelle_inhalt():
                    self.aus.append('<text:p text:style-name="Standard"/>')
                self._absatz_zu()
                if oben == "th" and self.zeichen:
                    self.zeichen.pop()
                self.aus.append(schluss)
            elif oben == "li":
                self._absatz_zu()
                self.aus.append(schluss)
            elif oben in ("ul", "ol"):
                self.listen -= 1
                self.aus.append(schluss)
            elif oben == "table":
                t = self.tabellen.pop()
                spalten = max(1, t["spalten"])
                self.aus[t["start"]] = (f'<table:table table:name="{t["name"]}" table:style-name="Tabelle">'
                                        f'<table:table-column table:number-columns-repeated="{spalten}"/>')
                self.aus.append(schluss)
            elif schluss:
                self.aus.append(schluss)
            if oben == tag or (tag == "b" and oben == "strong") or (tag == "i" and oben == "em"):
                break

    def _in_zelle_inhalt(self) -> bool:
        """Hat die aktuelle Zelle schon einen Absatz? (Sonst braucht ODF einen leeren.)"""
        for i in range(len(self.aus) - 1, -1, -1):
            if self.aus[i].startswith("<table:table-cell"):
                return any(x.startswith(("<text:p", "<text:h", "<text:list", "<table:table ")) for x in self.aus[i + 1:])
        return True

    def handle_data(self, data):
        if not data.strip() and not self.absatz_offen:
            return
        self._text(data)

    def ergebnis(self) -> str:
        self._absatz_zu()
        return "".join(self.aus)


def _leerraum(t: str) -> str:
    """Mehrfache Leerzeichen bleiben erhalten (ODF fasst sie sonst zusammen)."""
    return re.sub(r"  +", lambda m: " " + f'<text:s text:c="{len(m.group(0)) - 1}"/>', t)


def _laenge(wert: str | None) -> float | None:
    """Breite/Höhe aus dem HTML (px bei 96 dpi oder mm) in cm."""
    if not wert:
        return None
    m = re.match(r"^\s*([\d.]+)\s*(mm|px)?\s*$", str(wert))
    if not m:
        return None
    zahl = float(m.group(1))
    return zahl / 10 if m.group(2) == "mm" else zahl * _PX_CM


def odt(satz: vs.Satz) -> bytes:
    lay, werte = satz.layout, satz.werte
    stile: dict = {}
    bilder: list = []

    def umsetzen(text: str) -> str:
        p = _Odf(stile, bilder)
        p.feed(text or "")
        p.close()
        return p.ergebnis()

    rumpf = umsetzen(_umbruch_vor_ueberschrift(satz.rumpf_html))
    kopf = umsetzen(_kopf_fuss(lay.get("kopf_html"), werte))
    kopf1 = umsetzen(_kopf_fuss(_kopf_erste(lay), werte)) if _kopf_erste(lay) else ""
    fuss = umsetzen(_kopf_fuss(lay.get("fuss_html"), werte))
    automatisch = "".join(x[1] for x in stile.values())
    f = lambda k: float(lay.get(k) or 0) / 10  # noqa: E731  mm → cm
    schrift = html.escape(str(lay.get("schrift") or "Liberation Sans"))
    groesse = float(lay.get("schriftgroesse") or 10.5)

    styles = f"""<?xml version="1.0" encoding="UTF-8"?>
<office:document-styles {NS}>
<office:font-face-decls><style:font-face style:name="{schrift}" svg:font-family="'{schrift}'"/></office:font-face-decls>
<office:styles>
<style:default-style style:family="paragraph"><style:text-properties style:font-name="{schrift}" fo:font-size="{groesse}pt" fo:language="de" fo:country="DE"/></style:default-style>
<style:style style:name="Standard" style:family="paragraph"><style:paragraph-properties fo:margin-bottom="0.15cm"/></style:style>
<style:style style:name="Heading_20_1" style:display-name="Heading 1" style:family="paragraph" style:parent-style-name="Standard"><style:paragraph-properties fo:margin-bottom="0.3cm" fo:keep-with-next="always"/><style:text-properties fo:font-size="{groesse * 1.6:.1f}pt" fo:font-weight="bold"/></style:style>
<style:style style:name="Heading_20_2" style:display-name="Heading 2" style:family="paragraph" style:parent-style-name="Standard"><style:paragraph-properties fo:keep-with-next="always"/><style:text-properties fo:font-size="{groesse * 1.35:.1f}pt" fo:font-weight="bold"/></style:style>
<style:style style:name="Heading_20_3" style:display-name="Heading 3" style:family="paragraph" style:parent-style-name="Standard"><style:paragraph-properties fo:margin-top="0.35cm" fo:keep-with-next="always"/><style:text-properties fo:font-size="{groesse * 1.1:.1f}pt" fo:font-weight="bold"/></style:style>
<style:style style:name="Heading_20_4" style:display-name="Heading 4" style:family="paragraph" style:parent-style-name="Standard"><style:paragraph-properties fo:keep-with-next="always"/><style:text-properties fo:font-weight="bold"/></style:style>
<text:list-style style:name="L_punkt"><text:list-level-style-bullet text:level="1" text:bullet-char="•"><style:list-level-properties text:list-level-position-and-space-mode="label-alignment"><style:list-level-label-alignment text:label-followed-by="listtab" text:list-tab-stop-position="0.6cm" fo:text-indent="-0.6cm" fo:margin-left="0.6cm"/></style:list-level-properties></text:list-level-style-bullet></text:list-style>
<text:list-style style:name="L_num"><text:list-level-style-number text:level="1" style:num-format="1" style:num-suffix="."><style:list-level-properties text:list-level-position-and-space-mode="label-alignment"><style:list-level-label-alignment text:label-followed-by="listtab" text:list-tab-stop-position="0.6cm" fo:text-indent="-0.6cm" fo:margin-left="0.6cm"/></style:list-level-properties></text:list-level-style-number></text:list-style>
</office:styles>
<office:automatic-styles>
<style:page-layout style:name="Seite"><style:page-layout-properties fo:page-width="21cm" fo:page-height="29.7cm" style:print-orientation="portrait" fo:margin-top="{f('rand_oben_mm')}cm" fo:margin-bottom="{f('rand_unten_mm')}cm" fo:margin-left="{f('rand_links_mm')}cm" fo:margin-right="{f('rand_rechts_mm')}cm"/>
<style:header-style><style:header-footer-properties fo:min-height="{f('kopf_hoehe_mm')}cm" fo:margin-bottom="0cm"/></style:header-style>
<style:footer-style><style:header-footer-properties fo:min-height="{f('fuss_hoehe_mm')}cm" fo:margin-top="0cm"/></style:footer-style>
</style:page-layout>
{automatisch}
</office:automatic-styles>
<office:master-styles><style:master-page style:name="Standard" style:page-layout-name="Seite">
<style:header>{kopf or '<text:p text:style-name="Standard"/>'}</style:header>
{f'<style:header-first>{kopf1}</style:header-first>' if kopf1 else ''}
<style:footer>{fuss or '<text:p text:style-name="Standard"/>'}</style:footer>
</style:master-page></office:master-styles>
</office:document-styles>"""
    content = f"""<?xml version="1.0" encoding="UTF-8"?>
<office:document-content {NS}>
<office:automatic-styles>
<style:style style:name="Tabelle" style:family="table"><style:table-properties style:width="{(210 - float(lay.get('rand_links_mm') or 0) - float(lay.get('rand_rechts_mm') or 0)) / 10:.2f}cm" table:align="margins"/></style:style>
<style:style style:name="Zelle" style:family="table-cell"><style:table-cell-properties fo:padding="0.06cm" fo:border="0.5pt solid #000000"/></style:style>
<style:style style:name="ZelleOhne" style:family="table-cell"><style:table-cell-properties fo:padding="0.06cm" fo:border="none"/></style:style>
{automatisch}
</office:automatic-styles>
<office:body><office:text>{rumpf}</office:text></office:body>
</office:document-content>"""
    manifest = ('<?xml version="1.0" encoding="UTF-8"?>\n<manifest:manifest xmlns:manifest="urn:oasis:names:tc:'
                'opendocument:xmlns:manifest:1.0" manifest:version="1.3">'
                '<manifest:file-entry manifest:full-path="/" manifest:media-type="application/vnd.oasis.opendocument.text"/>'
                '<manifest:file-entry manifest:full-path="content.xml" manifest:media-type="text/xml"/>'
                '<manifest:file-entry manifest:full-path="styles.xml" manifest:media-type="text/xml"/>'
                + "".join(f'<manifest:file-entry manifest:full-path="{n}" manifest:media-type="{m}"/>'
                          for n, _d, m in bilder) + "</manifest:manifest>")
    puffer = io.BytesIO()
    with zipfile.ZipFile(puffer, "w") as z:
        z.writestr(zipfile.ZipInfo("mimetype"), "application/vnd.oasis.opendocument.text",
                   compress_type=zipfile.ZIP_STORED)
        z.writestr("content.xml", content, compress_type=zipfile.ZIP_DEFLATED)
        z.writestr("styles.xml", styles, compress_type=zipfile.ZIP_DEFLATED)
        z.writestr("META-INF/manifest.xml", manifest, compress_type=zipfile.ZIP_DEFLATED)
        for name, daten, _m in bilder:
            z.writestr(name, daten, compress_type=zipfile.ZIP_DEFLATED)
    return puffer.getvalue()
