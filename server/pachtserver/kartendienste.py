"""
Kartendienste im Druck (#340): Luftbild (DOP) und Hintergrundkarten als WMS- bzw. WMTS-Ausschnitt in Druckauflösung
für Lageplan und Kartenkopie – ohne QGIS.

- **Welche Dienste** es gibt, legt der Betrieb fest: die Grundkarten von basemap.de (karte.HINTERGRUND_STANDARD) und je
  Mandant weitere aus der Steuerdatenbank (mandant.einstellungen → "hintergrund", z. B. das Luftbild des Landes). Die
  Fachadministration wählt in den Stammdaten nur aus diesen aus – der Server ruft keine frei eingegebenen Adressen ab.
- **WMS**: ein GetMap (1.3.0, EPSG:25832) über den Kartenrahmen. **ArcGIS-REST-MapServer**: ein „export“ in
  EPSG:25832 (der Dienst projiziert selbst, z. B. Esri World Imagery). **WMTS**: Kacheln der passenden Stufe aus dem
  Kachelgitter der Capabilities (REST-Vorlage oder KVP), zusammengesetzt und auf den Rahmen zugeschnitten.
- **Eigene Dienste** (#423) richtet die Fachadministration in den Stammdaten ein (KEY_EIGEN). Ihre Adressen prüft
  der Server bei jedem Abruf, auch nach Weiterleitungen: nur https und öffentliche Server – interne Server der
  Kommune nur, wenn der Betrieb sie freigibt (PACHT_KARTEN_ERLAUBTE_SERVER). So lässt sich über die Anwendung kein
  internes System abfragen.
- **Zwischenspeicher** auf dem Dateisystem (je Abruf-Adresse, mit Verfallszeit und Obergrenze): Vorschau, PDF und
  Ablage desselben Blatts holen den Ausschnitt nur einmal; Kacheln werden zwischen Verträgen wiederverwendet.
- **Zeitlimit** je Abruf und für den ganzen Ausschnitt. Antwortet ein Dienst nicht, entsteht der Plan ohne diese
  Ebene mit einer verständlichen Meldung; für eine Minute gilt der Dienst als gestört, damit mehrere Blätter nicht
  jedes Mal auf das Zeitlimit warten.

Umgebung: PACHT_KARTEN_ZWISCHENSPEICHER (Verzeichnis), PACHT_KARTEN_ZWISCHENSPEICHER_TAGE (Standard 7),
PACHT_KARTEN_ZWISCHENSPEICHER_MB (Standard 500), PACHT_KARTEN_ZEITLIMIT (Sekunden je Abruf, Standard 10),
PACHT_KARTEN_ERLAUBTE_SERVER (interne Server für eigene Dienste, durch Komma getrennt; „.beispiel.local“ erlaubt
alle Server darunter).
"""
from __future__ import annotations

import hashlib
import http.client
import io
import ipaddress
import json
import math
import os
import random
import re
import socket
import ssl
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .karte import HINTERGRUND_STANDARD, OPTIONALE_DIENSTE

#: Druckauflösung der Ausschnitte (je Dienst über "dpi" änderbar)
DPI = 200
#: größte Bildkante eines WMS-Abrufs (viele Dienste begrenzen auf 4096 oder weniger; je Dienst "max_px")
MAX_PX = 4000
#: höchstens so viele WMTS-Kacheln je Ausschnitt
MAX_KACHELN = 400
#: Gesamtzeit für einen Ausschnitt (Sekunden), unabhängig von der Zahl der Kacheln
GESAMT_S = 30.0
#: so lange gilt ein Dienst nach einem Fehler als gestört (Sekunden)
GESTOERT_S = 60.0
#: Meter je Pixel bei Maßstabszahl 1 (OGC: 0,28 mm Pixel)
PIXEL_M = 0.00028
AGENT = "Pachtverwaltung-Lageplan/1.0"
#: größte Antwort eines Dienstes in MB (Bild, Capabilities); PACHT_KARTEN_MAX_MB (Web #18)
MAX_ANTWORT_MB = 25

#: WMS, WMTS und ArcGIS-REST-MapServer (Bild über „export“ in EPSG:25832)
TYPEN = ("wms", "wmts", "arcgis")

_gestoert: dict[str, tuple[float, str]] = {}
_caps: dict[str, tuple[float, "Kachelgitter"]] = {}
_sperre = threading.Lock()


class DienstFehler(Exception):
    """Der Dienst lieferte kein Bild; die Meldung ist für die Oberfläche gedacht."""


def _zahl(name: str, standard: float) -> float:
    try:
        return float(os.environ.get(name, "") or standard)
    except ValueError:
        return standard


def zeitlimit(d: dict | None = None) -> float:
    """Zeitlimit je Abruf: je Dienst ("zeitlimit" in Sekunden, z. B. für langsame Dienste), sonst aus der Umgebung."""
    try:
        if d and d.get("zeitlimit"):
            return float(d["zeitlimit"])
    except (TypeError, ValueError):
        pass
    return _zahl("PACHT_KARTEN_ZEITLIMIT", 10.0)


_dienst_zeitlimit = threading.local()


# --------------------------------------------------------------------------------------------------------------
# Adressen eigener Dienste prüfen
# --------------------------------------------------------------------------------------------------------------
def erlaubte_server() -> list[str]:
    """Vom Betrieb freigegebene interne Server (Namen oder IP-Adressen; „.x.local“ = alle darunter)."""
    return [t.strip().lower() for t in os.environ.get("PACHT_KARTEN_ERLAUBTE_SERVER", "").split(",") if t.strip()]


def _freigegeben(host: str) -> bool:
    host = host.lower().rstrip(".")
    return any(host == e or (e.startswith(".") and host.endswith(e)) for e in erlaubte_server())


def adresse_pruefen(url: str) -> None:
    """Adresse eines eigenen Dienstes: nur https an öffentliche Server, interne nur nach Freigabe durch den Betrieb.
    DienstFehler mit verständlicher Meldung."""
    try:
        teile = urllib.parse.urlsplit(url)
        host = teile.hostname or ""
        teile.port  # noqa: B018 – wirft bei ungültigem Port
    except ValueError as exc:
        raise DienstFehler("Die Adresse ist ungültig.") from exc
    if teile.scheme not in ("https", "http") or not host:
        raise DienstFehler("Bitte eine vollständige Adresse angeben, die mit https:// beginnt.")
    if teile.username or teile.password:
        raise DienstFehler("Zugangsdaten in der Adresse sind nicht erlaubt.")
    if _freigegeben(host):
        return
    if teile.scheme != "https":
        raise DienstFehler("Nur verschlüsselte Adressen (https://) sind erlaubt – interne Server ohne https gibt der "
                           "Betrieb frei.")
    _oeffentliche_adresse(host, teile.port or 443)


def _oeffentliche_adresse(host: str, port: int) -> str:
    """Name auflösen; alle Adressen müssen öffentlich sein. Liefert die erste – mit ihr wird verbunden, damit der Name
    zwischen Prüfung und Abruf nicht auf eine interne Adresse umgelenkt werden kann (DNS-Rebinding, Web #18)."""
    try:
        adressen = [a[4][0] for a in socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)]
    except OSError as exc:
        raise DienstFehler(f"Den Server „{host}“ gibt es nicht (Name nicht auflösbar).") from exc
    for a in adressen:
        ip = ipaddress.ip_address(a.split("%")[0])
        if not ip.is_global:
            raise DienstFehler(f"„{host}“ ist ein interner Server. Interne Kartendienste der Kommune gibt der Betrieb "
                               "frei (Liste erlaubter Server).")
    if not adressen:
        raise DienstFehler(f"Den Server „{host}“ gibt es nicht (Name nicht auflösbar).")
    return adressen[0]


class _GeprueftHTTPS(http.client.HTTPSConnection):
    """HTTPS zur geprüften Adresse; Zertifikat und SNI weiter für den Namen (Web #18). Über einen Proxy oder zu einem
    vom Betrieb freigegebenen Server wie gewohnt."""

    def connect(self):
        if self._tunnel_host or _freigegeben(self.host):
            return super().connect()
        ip = _oeffentliche_adresse(self.host, self.port)
        sock = socket.create_connection((ip, self.port), self.timeout, self.source_address)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


class _GeprueftHTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(_GeprueftHTTPS, req, context=self._context)


class _Weiterleitung(urllib.request.HTTPRedirectHandler):
    """Weiterleitungen eigener Dienste nur an erlaubte Adressen."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: N802 – urllib
        adresse_pruefen(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_streng_oeffnen = urllib.request.build_opener(_Weiterleitung, _GeprueftHTTPSHandler(context=ssl.create_default_context()))


def _lesen(r) -> bytes:
    """Antwort lesen, höchstens PACHT_KARTEN_MAX_MB (Web #18)."""
    grenze = int(_zahl("PACHT_KARTEN_MAX_MB", MAX_ANTWORT_MB) * 1024 * 1024)
    daten = r.read(grenze + 1)
    if len(daten) > grenze:
        raise DienstFehler(f"Der Dienst liefert mehr als {grenze // (1024 * 1024)} MB – bitte einen kleineren "
                           "Ausschnitt oder einen anderen Dienst wählen.")
    return daten


def _streng(d: dict) -> bool:
    return d.get("herkunft") == "eigen"


def _speicher() -> Path:
    return Path(os.environ.get("PACHT_KARTEN_ZWISCHENSPEICHER") or Path(tempfile.gettempdir()) / "pacht-karten")


# --------------------------------------------------------------------------------------------------------------
# Dienste
# --------------------------------------------------------------------------------------------------------------
#: Einstellung der Kommune: eingeschaltete optionale Dienste (Liste der Kennungen)
KEY_OPTIONAL = "karte.optionale_dienste"


def optionale_an(db) -> list[str]:
    import json

    from pachtkern.dokumente import StammdatenService

    try:
        roh = json.loads(StammdatenService(db).get_einstellung(KEY_OPTIONAL, "") or "[]")
    except (ValueError, TypeError):
        return []
    return [str(x) for x in roh] if isinstance(roh, list) else []


#: Einstellung der Kommune: eigene Dienste (#423), Liste von Dienst-Beschreibungen
KEY_EIGEN = "karte.eigene_dienste"
#: Felder eines eigenen Dienstes
EIGEN_FELDER = ("id", "titel", "typ", "url", "layer", "matrixset", "format", "quelle", "art", "aktiv")
ARTEN = ("hintergrund", "ueberlagerung")


def eigene(db) -> list[dict[str, Any]]:
    """Eigene Dienste der Kommune (auch deaktivierte), mit herkunft="eigen"."""
    from pachtkern.dokumente import StammdatenService

    try:
        roh = json.loads(StammdatenService(db).get_einstellung(KEY_EIGEN, "") or "[]")
    except (ValueError, TypeError):
        return []
    return [dict({k: d.get(k) for k in EIGEN_FELDER if d.get(k) is not None}, herkunft="eigen")
            for d in roh if isinstance(d, dict) and str(d.get("id", "")).startswith("eigen_")] if isinstance(roh, list) else []


def dienste(mandant_einstellungen: dict | None, db=None) -> list[dict[str, Any]]:
    """Alle Dienste, die der Kommune zur Verfügung stehen: Standard, die in ihren Stammdaten eingeschalteten
    optionalen und eigenen (nur mit `db`) und die aus der Steuerdatenbank – ohne doppelte Kennungen."""
    an = set(optionale_an(db)) if db is not None else set()
    eigen = [d for d in eigene(db) if d.get("aktiv", True)] if db is not None else []
    alle, ids = [], set()
    for d in (HINTERGRUND_STANDARD + [d for d in OPTIONALE_DIENSTE if d["id"] in an] + eigen
              + list((mandant_einstellungen or {}).get("hintergrund") or [])):
        if isinstance(d, dict) and d.get("id") and d.get("url") and d.get("typ") in TYPEN \
                and d["id"] not in ids:
            ids.add(d["id"])
            alle.append(d)
    return alle


def oeffentlich(d: dict) -> dict[str, Any]:
    """Was die Oberfläche von einem Dienst sieht (ohne Adresse)."""
    return {"id": d["id"], "titel": d.get("titel") or d["id"], "typ": d["typ"], "quelle": d.get("quelle") or "",
            "art": d.get("art") or "hintergrund"}


# --------------------------------------------------------------------------------------------------------------
# Abruf mit Zwischenspeicher
# --------------------------------------------------------------------------------------------------------------
def _datei(url: str) -> Path:
    return _speicher() / hashlib.sha256(url.encode("utf-8")).hexdigest()[:40]


def _aufraeumen() -> None:
    """Verfallene Einträge löschen und auf die Obergrenze kürzen (älteste zuerst)."""
    ordner = _speicher()
    grenze = time.time() - _zahl("PACHT_KARTEN_ZWISCHENSPEICHER_TAGE", 7) * 86400
    max_bytes = _zahl("PACHT_KARTEN_ZWISCHENSPEICHER_MB", 500) * 1024 * 1024
    try:
        eintraege = [(p, p.stat()) for p in ordner.iterdir() if p.is_file()]
    except OSError:
        return
    bleiben, summe = [], 0
    for p, st in sorted(eintraege, key=lambda x: x[1].st_mtime, reverse=True):
        if st.st_mtime < grenze or summe + st.st_size > max_bytes:
            p.unlink(missing_ok=True)
        else:
            summe += st.st_size
            bleiben.append(p)


def abrufen(url: str, frist: float, bild: bool = True, zwischenspeicher: bool = True, streng: bool = False) -> bytes:
    """Inhalt einer Adresse (aus dem Zwischenspeicher, sonst abgerufen). `frist`: monotone Endzeit. `streng`: Adresse
    eines eigenen Dienstes – vor dem Abruf und bei jeder Weiterleitung geprüft (adresse_pruefen)."""
    pfad = _datei(url)
    tage = _zahl("PACHT_KARTEN_ZWISCHENSPEICHER_TAGE", 7)
    if zwischenspeicher:
        try:
            if time.time() - pfad.stat().st_mtime < tage * 86400:
                return pfad.read_bytes()
        except OSError:
            pass
    if streng:
        adresse_pruefen(url)
    rest = frist - time.monotonic()
    if rest <= 0.5:
        raise TimeoutError
    anfrage = urllib.request.Request(url, headers={"User-Agent": AGENT})
    oeffnen = _streng_oeffnen.open if streng else urllib.request.urlopen
    with oeffnen(anfrage, timeout=min(getattr(_dienst_zeitlimit, "s", None) or zeitlimit(), rest)) as r:  # noqa: S310 – hinterlegte bzw. geprüfte Dienste
        art = (r.headers.get("Content-Type") or "").lower()
        daten = _lesen(r)
    if bild and not art.startswith("image/"):
        text = daten[:2000].decode("utf-8", "replace")
        raise DienstFehler("Der Dienst meldet einen Fehler"
                           + (f": {_fehlertext(text)}" if _fehlertext(text) else " statt eines Bildes."))
    if zwischenspeicher:
        try:
            pfad.parent.mkdir(parents=True, exist_ok=True)
            tmp = pfad.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
            tmp.write_bytes(daten)
            tmp.replace(pfad)
            if random.random() < 0.05:
                _aufraeumen()
        except OSError:
            pass
    return daten


def _fehlertext(xml: str) -> str:
    """Text einer OGC-ServiceException bzw. einer ArcGIS-Fehlermeldung (JSON), gekürzt."""
    import json

    try:
        fehler = json.loads(xml).get("error") or {}
        return " ".join(str(fehler.get("message") or "").split())[:200]
    except (ValueError, AttributeError):
        pass
    try:
        wurzel = ET.fromstring(xml)
    except ET.ParseError:
        return ""
    texte = [" ".join((e.text or "").split()) for e in wurzel.iter() if (e.text or "").strip()]
    return (texte[0][:200] if texte else "")


# --------------------------------------------------------------------------------------------------------------
# WMS
# --------------------------------------------------------------------------------------------------------------
def _mit_parametern(url: str, werte: dict[str, str]) -> str:
    teile = urllib.parse.urlsplit(url)
    vorhanden = {k.upper(): (k, v) for k, v in urllib.parse.parse_qsl(teile.query, keep_blank_values=True)}
    for k, v in werte.items():
        vorhanden[k.upper()] = (k, v)
    return urllib.parse.urlunsplit(teile._replace(query=urllib.parse.urlencode(list(vorhanden.values()))))


def _wms(d: dict, bbox: tuple, px: tuple[int, int], frist: float, frisch: bool = False) -> bytes:
    b, h = px
    url = _mit_parametern(d["url"], {
        "SERVICE": "WMS", "VERSION": "1.3.0", "REQUEST": "GetMap", "LAYERS": d.get("layer") or "",
        "STYLES": d.get("stil") or "", "CRS": "EPSG:25832", "BBOX": ",".join(f"{v:.2f}" for v in bbox),
        "WIDTH": str(b), "HEIGHT": str(h), "FORMAT": d.get("format") or "image/png", "TRANSPARENT": "TRUE"})
    return abrufen(url, frist, zwischenspeicher=not frisch, streng=_streng(d))


# --------------------------------------------------------------------------------------------------------------
# ArcGIS-REST-MapServer
# --------------------------------------------------------------------------------------------------------------
#: größte Kante eines ArcGIS-Exports; größere Ausschnitte werden in Stücken parallel geholt (der Dienst projiziert
#: jedes Bild selbst – große Bilder dauern lange und schwanken stark)
ARCGIS_STUECK_PX = 1024


#: so oft wird ein ArcGIS-Export nach einem Serverfehler mit halber Auflösung wiederholt
ARCGIS_VERSUCHE = 3


def _arcgis(d: dict, bbox: tuple, px: tuple[int, int], frist: float, frisch: bool = False) -> bytes:
    """Bild über „export“ in höchstens der Auflösung, die der Dienst hat, auf `px` vergrößert.

    Dienste wie Esri World Imagery liefern feiner als ihre Bilder (je nach Gegend etwa 0,3 m je Pixel) statt eines
    Bildes einen Serverfehler („Error: bytes“, HTTP 500) – beim Lageplan in großem Maßstab also gar nichts. Deshalb:
    nie feiner als "min_m_px" des Dienstes, und nach einem Serverfehler mit halber Auflösung erneut versuchen."""
    from PIL import Image

    mpx = (bbox[2] - bbox[0]) / px[0]  # m je Pixel im Druck
    f = min(1.0, mpx / float(d["min_m_px"])) if d.get("min_m_px") else 1.0
    for versuch in range(ARCGIS_VERSUCHE):
        holen = (max(1, round(px[0] * f)), max(1, round(px[1] * f)))
        try:
            daten = _arcgis_export(d, bbox, holen, frist, frisch)
            break
        except urllib.error.HTTPError as exc:
            if exc.code < 500 or versuch == ARCGIS_VERSUCHE - 1:
                raise
            f /= 2
    if holen == px:
        return daten
    bild = Image.open(io.BytesIO(daten)).convert("RGBA").resize(px, Image.Resampling.BICUBIC)
    puffer = io.BytesIO()
    bild.save(puffer, format="PNG")
    return puffer.getvalue()


def _arcgis_export(d: dict, bbox: tuple, px: tuple[int, int], frist: float, frisch: bool = False) -> bytes:
    """Bild über „export“ – der Server projiziert selbst nach EPSG:25832; große Ausschnitte in Stücken."""
    from concurrent.futures import ThreadPoolExecutor

    from PIL import Image

    sp, ze = math.ceil(px[0] / ARCGIS_STUECK_PX), math.ceil(px[1] / ARCGIS_STUECK_PX)
    mx, my = (bbox[2] - bbox[0]) / px[0], (bbox[3] - bbox[1]) / px[1]  # m je Pixel
    stuecke = []
    for j in range(ze):
        for i in range(sp):
            x0, y0 = i * ARCGIS_STUECK_PX, j * ARCGIS_STUECK_PX
            b, h = min(ARCGIS_STUECK_PX, px[0] - x0), min(ARCGIS_STUECK_PX, px[1] - y0)
            welt = (bbox[0] + x0 * mx, bbox[3] - (y0 + h) * my, bbox[0] + (x0 + b) * mx, bbox[3] - y0 * my)
            url = _mit_parametern(d["url"].rstrip("/") + "/export", {
                "bbox": ",".join(f"{v:.2f}" for v in welt), "bboxSR": "25832", "imageSR": "25832",
                "size": f"{b},{h}", "format": d.get("format") or "png", "transparent": "true", "f": "image",
                **({"layers": d["layer"]} if d.get("layer") else {})})
            stuecke.append((x0, y0, url))
    if len(stuecke) == 1:
        return abrufen(stuecke[0][2], frist, zwischenspeicher=not frisch, streng=_streng(d))
    limit = getattr(_dienst_zeitlimit, "s", None)

    def holen(url: str) -> bytes:
        _dienst_zeitlimit.s = limit  # gilt je Thread
        return abrufen(url, frist, zwischenspeicher=not frisch, streng=_streng(d))

    with ThreadPoolExecutor(max_workers=min(6, len(stuecke))) as pool:
        daten = list(pool.map(holen, [u for _, _, u in stuecke]))
    bild = Image.new("RGBA", px, (0, 0, 0, 0))
    for (x0, y0, _), roh in zip(stuecke, daten):
        bild.paste(Image.open(io.BytesIO(roh)).convert("RGBA"), (x0, y0))
    puffer = io.BytesIO()
    bild.save(puffer, format="PNG")
    return puffer.getvalue()


# --------------------------------------------------------------------------------------------------------------
# WMTS
# --------------------------------------------------------------------------------------------------------------
@dataclass
class Stufe:
    kennung: str
    aufloesung: float  # m je Pixel
    links: float
    oben: float
    kachel_b: int
    kachel_h: int
    spalten: int
    zeilen: int


@dataclass
class Kachelgitter:
    vorlage: str  # REST-Vorlage mit {TileMatrix}, {TileRow}, {TileCol} – oder KVP-Adresse
    kvp: bool
    stufen: list[Stufe]
    format: str
    stil: str
    matrixset: str


def _lokal(e: ET.Element) -> str:
    return e.tag.rsplit("}", 1)[-1]


def _kinder(e: ET.Element, name: str) -> list[ET.Element]:
    return [k for k in e if _lokal(k) == name]


def _kind_text(e: ET.Element, name: str) -> str:
    k = next(iter(_kinder(e, name)), None)
    return (k.text or "").strip() if k is not None else ""


def lies_capabilities(xml: bytes, d: dict) -> Kachelgitter:
    try:
        wurzel = ET.fromstring(xml)
    except ET.ParseError as exc:
        raise DienstFehler("Die Beschreibung des Dienstes (Capabilities) ist nicht lesbar.") from exc
    inhalt = next((e for e in wurzel.iter() if _lokal(e) == "Contents"), None)
    if inhalt is None:
        raise DienstFehler("Die Beschreibung des Dienstes (Capabilities) ist nicht lesbar.")
    ebene = next((e for e in _kinder(inhalt, "Layer") if _kind_text(e, "Identifier") == d.get("layer")), None)
    if ebene is None:
        raise DienstFehler(f"Der Dienst bietet die Ebene „{d.get('layer')}“ nicht (mehr) an.")
    sets = {_kind_text(s, "Identifier"): s for s in _kinder(inhalt, "TileMatrixSet")}
    verknuepft = [_kind_text(x, "TileMatrixSet") for x in _kinder(ebene, "TileMatrixSetLink")]
    kandidaten = [d["matrixset"]] if d.get("matrixset") else verknuepft
    matrixset = next((k for k in kandidaten if k in sets and "25832" in _kind_text(sets[k], "SupportedCRS")), None)
    if not matrixset:
        raise DienstFehler("Der Dienst bietet kein Kachelgitter in EPSG:25832 an.")
    stufen = []
    for m in _kinder(sets[matrixset], "TileMatrix"):
        x, y = (float(v) for v in _kind_text(m, "TopLeftCorner").split()[:2])
        stufen.append(Stufe(_kind_text(m, "Identifier"), float(_kind_text(m, "ScaleDenominator")) * PIXEL_M, x, y,
                            int(_kind_text(m, "TileWidth")), int(_kind_text(m, "TileHeight")),
                            int(_kind_text(m, "MatrixWidth")), int(_kind_text(m, "MatrixHeight"))))
    stil = next((_kind_text(s, "Identifier") for s in _kinder(ebene, "Style") if s.get("isDefault") == "true"),
                None) or next((_kind_text(s, "Identifier") for s in _kinder(ebene, "Style")), "default")
    formate = [_kind_text(ebene, "Format")] if _kinder(ebene, "Format") else []
    res = [r for r in _kinder(ebene, "ResourceURL") if r.get("resourceType") == "tile"]
    if res:
        r = next((x for x in res if x.get("format") == d.get("format")), res[0])
        return Kachelgitter(r.get("template") or "", False, stufen, r.get("format") or "", stil, matrixset)
    kvp = next((e.get("{http://www.w3.org/1999/xlink}href") for e in wurzel.iter()
                if _lokal(e) == "Get" and e.get("{http://www.w3.org/1999/xlink}href")), None)
    if not kvp:
        raise DienstFehler("Der Dienst nennt keine Adresse für Kacheln.")
    return Kachelgitter(kvp, True, stufen, d.get("format") or (formate[0] if formate else "image/png"), stil, matrixset)


def _gitter(d: dict, frist: float, frisch: bool = False) -> Kachelgitter:
    with _sperre:
        c = _caps.get(d["url"] + "|" + (d.get("layer") or ""))
    if c and not frisch and time.monotonic() - c[0] < 86400:
        return c[1]
    g = lies_capabilities(abrufen(d["url"], frist, bild=False, zwischenspeicher=not frisch, streng=_streng(d)), d)
    with _sperre:
        _caps[d["url"] + "|" + (d.get("layer") or "")] = (time.monotonic(), g)
    return g


def _kachel_url(g: Kachelgitter, d: dict, s: Stufe, zeile: int, spalte: int) -> str:
    if g.kvp:
        return _mit_parametern(g.vorlage, {
            "SERVICE": "WMTS", "VERSION": "1.0.0", "REQUEST": "GetTile", "LAYER": d.get("layer") or "",
            "STYLE": g.stil, "FORMAT": g.format, "TILEMATRIXSET": g.matrixset, "TILEMATRIX": s.kennung,
            "TILEROW": str(zeile), "TILECOL": str(spalte)})
    werte = {"TileMatrixSet": g.matrixset, "TileMatrix": s.kennung, "TileRow": str(zeile), "TileCol": str(spalte),
             "Style": g.stil, "style": g.stil}
    url = g.vorlage
    for k, v in werte.items():
        url = url.replace("{" + k + "}", v)
    return url


def _wmts(d: dict, bbox: tuple, px: tuple[int, int], frist: float, frisch: bool = False) -> bytes:
    from PIL import Image

    g = _gitter(d, frist, frisch)
    ziel = (bbox[2] - bbox[0]) / px[0]
    # feinste Stufe, die nicht feiner als nötig ist (sonst zu viele Kacheln); sonst die feinste vorhandene
    passend = sorted((s for s in g.stufen if s.aufloesung <= ziel * 1.5), key=lambda s: -s.aufloesung)
    s = passend[0] if passend else min(g.stufen, key=lambda s: s.aufloesung)
    kb, kh = s.kachel_b * s.aufloesung, s.kachel_h * s.aufloesung
    sp0, sp1 = max(0, math.floor((bbox[0] - s.links) / kb)), min(s.spalten - 1, math.floor((bbox[2] - s.links) / kb))
    ze0, ze1 = max(0, math.floor((s.oben - bbox[3]) / kh)), min(s.zeilen - 1, math.floor((s.oben - bbox[1]) / kh))
    if sp1 < sp0 or ze1 < ze0:
        raise DienstFehler("Der Dienst deckt diesen Ausschnitt nicht ab.")
    if (sp1 - sp0 + 1) * (ze1 - ze0 + 1) > MAX_KACHELN:
        raise DienstFehler("Der Ausschnitt braucht zu viele Kacheln.")
    mosaik = Image.new("RGBA", ((sp1 - sp0 + 1) * s.kachel_b, (ze1 - ze0 + 1) * s.kachel_h), (0, 0, 0, 0))
    for zeile in range(ze0, ze1 + 1):
        for spalte in range(sp0, sp1 + 1):
            try:
                daten = abrufen(_kachel_url(g, d, s, zeile, spalte), frist, zwischenspeicher=not frisch,
                                streng=_streng(d))
            except urllib.error.HTTPError as exc:
                if exc.code in (400, 404):  # Rand des Dienstgebiets: Kachel fehlt, Rest bleibt
                    continue
                raise
            kachel = Image.open(io.BytesIO(daten)).convert("RGBA")
            mosaik.paste(kachel, ((spalte - sp0) * s.kachel_b, (zeile - ze0) * s.kachel_h))
    x0, y0 = s.links + sp0 * kb, s.oben - ze0 * kh
    ausschnitt = mosaik.crop((round((bbox[0] - x0) / s.aufloesung), round((y0 - bbox[3]) / s.aufloesung),
                              round((bbox[2] - x0) / s.aufloesung), round((y0 - bbox[1]) / s.aufloesung)))
    if ausschnitt.size != px:  # Stufe ist bis zu 1,5-mal gröber oder feiner als nötig
        ausschnitt = ausschnitt.resize(px, Image.LANCZOS)
    puffer = io.BytesIO()
    ausschnitt.save(puffer, format="PNG")
    return puffer.getvalue()


# --------------------------------------------------------------------------------------------------------------
# Ausschnitt
# --------------------------------------------------------------------------------------------------------------
def pixel(d: dict, breite_mm: float, hoehe_mm: float) -> tuple[int, int]:
    """Bildgröße für einen Rahmen in Druckauflösung, auf die größte Kante des Dienstes begrenzt."""
    dpi = float(d.get("dpi") or DPI)
    b, h = breite_mm / 25.4 * dpi, hoehe_mm / 25.4 * dpi
    f = min(1.0, float(d.get("max_px") or MAX_PX) / max(b, h))
    return max(1, round(b * f)), max(1, round(h * f))


def bild_fuer_svg(daten: bytes) -> tuple[str, bytes]:
    """(MIME, Daten) zum Einbetten: deckende Bilder als JPEG (klein), mit Transparenz als PNG."""
    from PIL import Image

    bild = Image.open(io.BytesIO(daten))
    bild.load()
    if bild.mode in ("RGBA", "LA", "P"):
        rgba = bild.convert("RGBA")
        if rgba.getextrema()[3][0] < 255:
            puffer = io.BytesIO()
            rgba.save(puffer, format="PNG", optimize=True)
            return "image/png", puffer.getvalue()
        bild = rgba
    puffer = io.BytesIO()
    bild.convert("RGB").save(puffer, format="JPEG", quality=85)
    return "image/jpeg", puffer.getvalue()


def ausschnitt(d: dict, bbox: tuple, breite_mm: float, hoehe_mm: float, frisch: bool = False) -> tuple[str, bytes]:
    """Kartenausschnitt (EPSG:25832) eines Dienstes für einen Rahmen von breite_mm × hoehe_mm → (MIME, Daten).
    DienstFehler mit verständlicher Meldung, wenn der Dienst nicht (rechtzeitig) liefert. `frisch`: am
    Zwischenspeicher vorbei (Dienst prüfen)."""
    titel = d.get("titel") or d["id"]
    with _sperre:
        st = _gestoert.get(d["id"])
    if st and time.monotonic() - st[0] < GESTOERT_S:
        raise DienstFehler(st[1])
    frist = time.monotonic() + max(GESAMT_S, 2 * zeitlimit(d))
    _dienst_zeitlimit.s = zeitlimit(d)
    try:
        px = pixel(d, breite_mm, hoehe_mm)
        daten = {"wms": _wms, "wmts": _wmts, "arcgis": _arcgis}[d["typ"]](d, bbox, px, frist, frisch)
        return bild_fuer_svg(daten)
    except DienstFehler as exc:
        meldung = f"Kartendienst „{titel}“: {exc}"
    except (TimeoutError, OSError) as exc:  # auch urllib.error.URLError, socket.timeout
        if isinstance(exc, urllib.error.HTTPError):
            meldung = f"Kartendienst „{titel}“ antwortet mit Fehler {exc.code}."
        elif isinstance(exc, TimeoutError) or "timed out" in str(exc):
            meldung = f"Kartendienst „{titel}“ antwortet nicht (Zeitlimit {zeitlimit(d):g} s)."
        else:
            meldung = f"Kartendienst „{titel}“ ist nicht erreichbar."
    except Exception:  # noqa: BLE001 – unlesbares Bild o. Ä.
        meldung = f"Kartendienst „{titel}“ lieferte kein lesbares Bild."
    with _sperre:
        _gestoert[d["id"]] = (time.monotonic(), meldung)
    raise DienstFehler(meldung)


def pruefen(d: dict, bbox: tuple) -> dict[str, Any]:
    """Dienst ausprobieren (Stammdaten): kleiner Ausschnitt ohne Zwischenspeicher und ohne Störungs-Gedächtnis."""
    with _sperre:
        _gestoert.pop(d["id"], None)
    start = time.monotonic()
    try:
        ausschnitt(dict(d, dpi=50), bbox, 100.0, 100.0, frisch=True)
    except DienstFehler as exc:
        with _sperre:
            _gestoert.pop(d["id"], None)
        return {"ok": False, "meldung": str(exc)}
    return {"ok": True, "meldung": f"Kartendienst „{d.get('titel') or d['id']}“ liefert ein Bild "
                                   f"({(time.monotonic() - start):.1f} s)."}


# --------------------------------------------------------------------------------------------------------------
# Eigenen Dienst erkunden (#423)
# --------------------------------------------------------------------------------------------------------------
def _crs_25832(werte: list[str]) -> bool:
    return any(re.search(r"(^|[:/])25832$", w.strip()) for w in werte)


def erkunden(typ: str, url: str) -> dict[str, Any]:
    """Beschreibung eines Dienstes lesen: Titel und Ebenen, je Ebene, ob sie in EPSG:25832 liefert (WMTS: welche
    Kachelgitter). Nur geprüfte Adressen; DienstFehler mit verständlicher Meldung."""
    if typ not in TYPEN:
        raise DienstFehler("Unbekannte Art des Dienstes.")
    url = url.strip()
    adresse_pruefen(url)
    frist = time.monotonic() + 30
    _dienst_zeitlimit.s = 20
    try:
        if typ == "arcgis":
            basis = url.rstrip("/")
            if not re.search(r"/(MapServer|ImageServer)$", basis, re.I):
                raise DienstFehler("Die Adresse eines ArcGIS-Dienstes endet auf /MapServer.")
            info = json.loads(abrufen(_mit_parametern(basis, {"f": "json"}), frist, bild=False,
                                      zwischenspeicher=False, streng=True))
            if "error" in info:
                raise DienstFehler(f"Der Dienst meldet: {info['error'].get('message') or 'Fehler'}")
            ebenen = [{"name": str(e["id"]), "titel": e.get("name") or str(e["id"]), "passt": True}
                      for e in info.get("layers") or [] if "id" in e]
            return {"titel": info.get("documentInfo", {}).get("Title") or info.get("mapName") or "",
                    "quelle": info.get("copyrightText") or "", "ebenen": ebenen, "url": basis}
        if typ == "wms":
            caps = _mit_parametern(url, {"SERVICE": "WMS", "REQUEST": "GetCapabilities", "VERSION": "1.3.0"})
        else:
            caps = url
        roh = abrufen(caps, frist, bild=False, zwischenspeicher=False, streng=True)
    except json.JSONDecodeError as exc:
        raise DienstFehler("Unter der Adresse antwortet kein ArcGIS-Dienst.") from exc
    except urllib.error.HTTPError as exc:
        raise DienstFehler(f"Der Dienst antwortet mit Fehler {exc.code}.") from exc
    except (TimeoutError, OSError) as exc:
        raise DienstFehler("Der Dienst ist nicht erreichbar oder antwortet nicht rechtzeitig.") from exc
    try:
        wurzel = ET.fromstring(roh)
    except ET.ParseError as exc:
        raise DienstFehler("Unter der Adresse steht keine Dienstbeschreibung (Capabilities).") from exc
    if _lokal(wurzel) in ("ServiceExceptionReport", "ExceptionReport"):
        raise DienstFehler(f"Der Dienst meldet einen Fehler: {_fehlertext(roh.decode('utf-8', 'replace'))}")
    if typ == "wms":
        if _lokal(wurzel) not in ("WMS_Capabilities", "WMT_MS_Capabilities"):
            raise DienstFehler("Unter der Adresse antwortet kein WMS.")
        ebenen: list[dict] = []

        def gehe(e: ET.Element, geerbt: list[str]) -> None:
            crs = geerbt + [c.text or "" for c in _kinder(e, "CRS") + _kinder(e, "SRS")]
            name = _kind_text(e, "Name")
            if name:
                ebenen.append({"name": name, "titel": _kind_text(e, "Title") or name, "passt": _crs_25832(crs)})
            for k in _kinder(e, "Layer"):
                gehe(k, crs)

        cap = next((c for c in _kinder(wurzel, "Capability")), None)
        for e in _kinder(cap, "Layer") if cap is not None else []:
            gehe(e, [])
        dienst = next(iter(_kinder(wurzel, "Service")), None)
        return {"titel": _kind_text(dienst, "Title") if dienst is not None else "",
                "quelle": _kind_text(dienst, "AccessConstraints") if dienst is not None else "",
                "ebenen": ebenen, "url": url}
    # WMTS
    inhalt = next(iter(_kinder(wurzel, "Contents")), None)
    if _lokal(wurzel) != "Capabilities" or inhalt is None:
        raise DienstFehler("Unter der Adresse steht keine WMTS-Beschreibung (WMTSCapabilities.xml).")
    gitter = {_kind_text(t, "Identifier") for t in _kinder(inhalt, "TileMatrixSet")
              if _crs_25832([_kind_text(t, "SupportedCRS")])}
    ebenen = []
    for e in _kinder(inhalt, "Layer"):
        sets = [_kind_text(l, "TileMatrixSet") for l in _kinder(e, "TileMatrixSetLink")]
        passend = [x for x in sets if x in gitter]
        ebenen.append({"name": _kind_text(e, "Identifier"), "titel": _kind_text(e, "Title") or _kind_text(e, "Identifier"),
                       "passt": bool(passend), "matrixsets": passend})
    ident = next(iter(_kinder(wurzel, "ServiceIdentification")), None)
    return {"titel": _kind_text(ident, "Title") if ident is not None else "",
            "quelle": _kind_text(ident, "AccessConstraints") if ident is not None else "", "ebenen": ebenen, "url": url}


def zuruecksetzen() -> None:
    """Gedächtnis für gestörte Dienste und Capabilities leeren (Tests)."""
    with _sperre:
        _gestoert.clear()
        _caps.clear()
