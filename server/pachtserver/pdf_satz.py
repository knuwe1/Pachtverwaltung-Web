"""
PDF-Erzeugung mit WeasyPrint ohne Zugriff auf Dateien und Netz (Sicherheitsprüfung 12/2026, #5).

WeasyPrint lädt Bilder, Stylesheets, Schriften und Anhänge über einen `url_fetcher`; der Standard kann `file://` und
`http(s)://`. Alle Druckvorlagen der Web-Anwendung betten ihre Ressourcen als `data:`-URI ein (Logo, Lageplan,
Diagramme, Bilder im Vertragstext) – geladen wird deshalb nichts anderes. Ein Verweis auf eine Datei oder Adresse,
etwa aus eingeschleustem HTML oder einem verschachtelten SVG-Bild, bleibt leer, statt Serverdateien ins PDF zu holen
oder Dienste im internen Netz abzurufen.

Texte, die in ein `<style>`-Element gelangen (Schriftname, Fußzeile), gehen nur über `css_text` hinein.
"""
from __future__ import annotations

import re

#: Schriftname, wie ihn Layout und Vorlagen speichern – z. B. „Sans Serif“, „Liberation Serif“, „DejaVu Sans Mono“
SCHRIFT = re.compile(r"^\w[\w .\-]{0,59}$")
STANDARD_SCHRIFT = "Sans Serif"
#: Zeichen, die in einer CSS-Zeichenkette unverändert bleiben dürfen
_CSS_SICHER = re.compile(r"[\w .,:;!?()\[\]/+\-–—'€§&%°@#*=]")


class ExterneRessource(ValueError):
    """Eine Druckvorlage verweist auf eine Datei oder Netzadresse statt auf eingebettete Daten."""


_KLASSE = None


def _fetcher_klasse():
    """Fetcher-Klasse erst beim ersten Druck bauen (WeasyPrint wird nur dann geladen)."""
    global _KLASSE
    if _KLASSE is None:
        from weasyprint.urls import URLFetcher

        class NurEingebettet(URLFetcher):
            """Lädt nur `data:`-URIs. Doppelt abgesichert: eigene Prüfung in `fetch` und die Protokoll-Liste von
            WeasyPrint (`allowed_protocols`); Weiterleitungen sind ohnehin aus. WeasyPrint lässt eine abgelehnte
            Ressource weg und setzt das Dokument fort (ab WeasyPrint 68 ist der Fetcher eine Klasse)."""

            def __init__(self, **kwargs):
                super().__init__(allowed_protocols=("data",), allow_redirects=False, **kwargs)

            def fetch(self, url, headers=None):
                if not str(url).lower().startswith("data:"):
                    raise ExterneRessource(f"Im Druck sind nur eingebettete Daten erlaubt, nicht {str(url)[:80]!r}.")
                return super().fetch(url, headers)

        _KLASSE = NurEingebettet
    return _KLASSE


def nur_eingebettet():
    """Neuer `url_fetcher` für WeasyPrint, der nur `data:`-URIs lädt."""
    return _fetcher_klasse()()


def html_zu_pdf(dokument: str, **optionen) -> bytes:
    """HTML als PDF – ohne Dateisystem- und Netzzugriff, ohne Basisadresse. Nie `stylesheets=` oder `xmp_metadata=`
    übergeben: Diese Parameter umgingen den Fetcher bis WeasyPrint 69 (GHSA-jf6q-chmf-3h3v)."""
    from weasyprint import HTML

    if "stylesheets" in optionen or "xmp_metadata" in optionen:
        raise ValueError("stylesheets/xmp_metadata sind im Druck nicht vorgesehen (Fetcher-Umgehung).")
    return HTML(string=dokument, base_url=None, url_fetcher=nur_eingebettet()).write_pdf(**optionen)


def css_text(wert: object) -> str:
    """Inhalt einer CSS-Zeichenkette in doppelten Anführungszeichen: alles außer unbedenklichen Zeichen als
    CSS-Escape (`\\3c ` statt `<`) – damit kann der Text weder die Zeichenkette noch das `<style>`-Element verlassen."""
    return "".join(c if _CSS_SICHER.fullmatch(c) else f"\\{ord(c):x} " for c in str(wert))


def schrift_gueltig(wert: object) -> bool:
    return isinstance(wert, str) and bool(SCHRIFT.fullmatch(wert.strip()))


def schrift(wert: object) -> str:
    """Schriftname für den Satz; ungültige Werte (Sonderzeichen, zu lang, kein Text) ergeben die Standardschrift."""
    return wert.strip() if schrift_gueltig(wert) else STANDARD_SCHRIFT
