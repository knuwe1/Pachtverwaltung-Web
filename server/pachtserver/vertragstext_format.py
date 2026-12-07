"""
Web-Format der Vertragstexte (#310): bereinigtes, semantisches HTML – eine feste Teilmenge, die der Web-Editor
(TipTap) erzeugt, WeasyPrint setzt und das Plugin (QTextDocument) weiter anzeigt und druckt.

`normalisieren()` macht aus beliebigem HTML – vor allem dem Qt-HTML des Plugin-Editors (`<span style="font-weight:600">`,
`-qt-…`-Eigenschaften, ganze Dokumente mit `<head>`) – dieses Format. Alles außerhalb der Teilmenge fällt weg; das ist
zugleich der Schutz vor eingeschleustem Code (Skripte, Ereignis-Attribute, fremde Adressen in Bildern).

Erlaubt:
- Blöcke: p, h1–h4 (Ausrichtung `text-align`, Seitenumbruch davor `page-break-before: always`), ul/ol/li, br,
  table/thead/tbody/tr/th/td (colspan, rowspan, Ausrichtung)
- Zeichen: strong, em, u, s, span mit Farbe (#rrggbb)
- Bilder: nur eingebettet (data:image/png|jpeg|gif|svg+xml), Breite/Höhe in px bzw. mm
- Platzhalter «Gruppe.Feld» sind gewöhnlicher Text und bleiben unverändert.
"""
from __future__ import annotations

import html
import re
from html.parser import HTMLParser

FORMAT = "web-1"
BLOCK = {"p", "h1", "h2", "h3", "h4", "li", "th", "td"}
ERLAUBT = BLOCK | {"ul", "ol", "table", "thead", "tbody", "tr", "strong", "em", "u", "s", "span", "br", "img"}
LEER = {"br", "img"}
#: Elemente ohne schließendes Tag
VOID = LEER | {"meta", "link", "hr", "input", "col", "wbr", "area", "base", "source"}
UMBENENNEN = {"b": "strong", "i": "em", "strike": "s", "del": "s", "ins": "u", "h5": "h4", "h6": "h4", "div": "p",
              "caption": "p"}
WEG_MIT_INHALT = {"script", "style", "head", "title", "iframe", "object", "embed", "template", "svg", "math",
                  "noscript", "textarea", "select", "button"}
_FARBE = re.compile(r"^#[0-9a-fA-F]{6}$")
_RGB = re.compile(r"^rgb\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})\s*\)$")


def _hex(farbe: str) -> str:
    """#rrggbb; rgb(r, g, b) aus dem Browser wird umgerechnet."""
    m = _RGB.match(farbe)
    if m:
        return "#" + "".join(f"{min(int(x), 255):02x}" for x in m.groups())
    return farbe
_BILD = re.compile(r"^data:image/(png|jpeg|gif|svg\+xml);base64,[A-Za-z0-9+/=\s]+$")
_MASS = re.compile(r"^\d{1,4}(\.\d+)?(px|mm)?$")


def _stil(stil: str | None) -> dict[str, str]:
    aus = {}
    for teil in (stil or "").split(";"):
        if ":" in teil:
            k, v = teil.split(":", 1)
            aus[k.strip().lower()] = v.strip().lower()
    return aus


def _ausrichtung(attrs: dict, stil: dict) -> str | None:
    a = stil.get("text-align") or (attrs.get("align") or "").lower()
    return a if a in ("left", "center", "right", "justify") else None


class _Bereiniger(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.aus: list[str] = []
        self.offen: list[str | None] = []  # je geöffnetem Element: ausgegebenes Tag bzw. None (übersprungen)
        self.weg = 0  # Tiefe in Elementen, deren Inhalt wegfällt
        self.im_body = False
        self.implizit = False  # selbst geöffneter Absatz um losen Inhalt

    _TRAEGER = {"p", "h1", "h2", "h3", "h4", "li", "td", "th"}
    _STRUKTUR = _TRAEGER | {"ul", "ol", "table", "thead", "tbody", "tr"}

    def _im_block(self) -> bool:
        return self.implizit or any(t in self._TRAEGER for t in self.offen if t)

    def _inline(self) -> None:
        """Vor losem Inhalt außerhalb jedes Blocks einen Absatz öffnen."""
        if not self._im_block() and not any(t in self._STRUKTUR for t in self.offen if t):
            self.aus.append("<p>")
            self.implizit = True

    def _block(self) -> None:
        if self.implizit:
            self.aus.append("</p>")
            self.implizit = False

    # --- Elemente -------------------------------------------------------------------------------------------
    def handle_starttag(self, tag, attrs_liste):
        tag = tag.lower()
        attrs = {k.lower(): (v or "") for k, v in attrs_liste}
        if tag == "body":
            self.im_body = True
            return
        if self.weg or tag in WEG_MIT_INHALT:
            if tag not in VOID:
                self.weg += 1
            return
        tag = UMBENENNEN.get(tag, tag)
        stil = _stil(attrs.get("style"))
        if tag == "img" and not _BILD.match(attrs.get("src", "")):
            return  # fremde Adresse: das Bild fällt weg (und öffnet keinen Absatz)
        if tag in self._STRUKTUR:
            self._block()
        elif tag in ERLAUBT:
            self._inline()
        if tag == "span":
            self._span(attrs, stil)
            return
        if tag not in ERLAUBT:
            if tag not in VOID:
                self.offen.append(None)
            return
        if tag == "img":
            self._bild(attrs, stil)
            return
        if tag == "br":
            self.aus.append("<br>")
            return
        teile = []
        if tag in BLOCK:
            css = []
            a = _ausrichtung(attrs, stil)
            if a and a != "left":
                css.append(f"text-align: {a}")
            if stil.get("page-break-before") == "always" or stil.get("break-before") == "page":
                css.append("page-break-before: always")
            if css:
                teile.append(f' style="{"; ".join(css)}"')
            if tag in ("td", "th"):
                for k in ("colspan", "rowspan"):
                    if attrs.get(k, "").isdigit() and attrs[k] != "1":
                        teile.append(f' {k}="{int(attrs[k])}"')
        self.aus.append(f"<{tag}{''.join(teile)}>")
        self.offen.append(tag)

    def _span(self, attrs, stil):
        """Qt-Zeichenformate werden zu strong/em/u/s, Farbe bleibt als span; sonst fällt der span weg."""
        tags = []
        gewicht = stil.get("font-weight", "")
        if gewicht in ("bold", "bolder") or (gewicht.isdigit() and int(gewicht) >= 600):
            tags.append("strong")
        if stil.get("font-style") == "italic":
            tags.append("em")
        deko = stil.get("text-decoration", "")
        if "underline" in deko:
            tags.append("u")
        if "line-through" in deko:
            tags.append("s")
        farbe = _hex(stil.get("color", ""))
        if _FARBE.match(farbe) and farbe not in ("#000000",):
            self.aus.append(f'<span style="color: {farbe}">')
            tags.insert(0, "span")
            tags_auf = tags[1:]
        else:
            tags_auf = tags
        for t in tags_auf:
            self.aus.append(f"<{t}>")
        self.offen.append("|".join(reversed(tags)) or None)

    def _bild(self, attrs, stil):
        src = attrs.get("src", "")
        if not _BILD.match(src):
            return
        teile = [f'<img src="{html.escape(re.sub(r"\s+", "", src))}"']
        for k in ("width", "height"):
            wert = (stil.get(k) or attrs.get(k) or "").strip()
            if _MASS.match(wert):
                teile.append(f' {k}="{wert if not wert.endswith("px") else wert[:-2]}"')
        alt = attrs.get("alt", "")
        teile.append(f' alt="{html.escape(alt[:200])}"')
        self.aus.append("".join(teile) + ">")

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag == "body":
            self.im_body = False
            return
        if tag in VOID:
            return
        if self.weg:
            self.weg -= 1
            return
        if not self.offen:
            return
        oben = self.offen.pop()
        if oben:
            for t in oben.split("|"):
                self.aus.append(f"</{t}>")

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag.lower() not in VOID:
            self.handle_endtag(tag)

    def handle_data(self, data):
        if self.weg:
            return
        if not data.strip() and not self._im_block():
            return  # Zeilenumbrüche zwischen Blöcken
        self._inline()
        self.aus.append(html.escape(data, quote=False))

    def handle_comment(self, data):
        pass

    def ergebnis(self) -> str:
        self._block()
        while self.offen:
            oben = self.offen.pop()
            if oben:
                for t in oben.split("|"):
                    self.aus.append(f"</{t}>")
        return "".join(self.aus)


def normalisieren(text: str | None) -> str:
    """Beliebiges HTML (auch Qt-HTML) → Web-Format. Idempotent."""
    if not text:
        return ""
    m = re.search(r"<body[^>]*>(.*)</body>", text, re.S | re.I)
    p = _Bereiniger()
    p.feed(m.group(1) if m else text)
    p.close()
    aus = p.ergebnis()
    # Leerraum zwischen Blöcken entfernen
    aus = re.sub(r">\s+<(/?)(p|h[1-4]|ul|ol|li|table|thead|tbody|tr|td|th)\b", r"><\1\2", aus).strip()
    # Qt: leerer Absatz besteht aus <br>
    aus = re.sub(r"<p([^>]*)><br></p>", r"<p\1></p>", aus)
    return aus


def inhalt_normalisieren(inhalt: dict) -> dict:
    """Entwurf (titel, layout, abschnitte, anlagen) mit allen HTML-Teilen im Web-Format."""
    aus = dict(inhalt)
    aus["abschnitte"] = [dict(a, html=normalisieren(a.get("html"))) for a in inhalt.get("abschnitte") or []]
    layout = dict(inhalt.get("layout") or {})
    for k in ("kopf_html", "fuss_html", "kopf_erste_seite_html"):
        if k in layout:
            layout[k] = normalisieren(layout[k])
    aus["layout"] = layout
    aus["format"] = FORMAT
    return aus
