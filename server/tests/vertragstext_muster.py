"""Gemeinsame Eingaben für den Bildvergleich Plugin ↔ Web (#310): Grundgerüste je Vertragsart mit Musterwerten –
ohne Datenbank, damit Plugin (Qt) und Server (WeasyPrint) exakt dasselbe setzen."""
from pachtkern import vertragstext as vt
from pachtkern import vertragstext_satz as vs

ARTEN = list(vt.VertragstextService.GRUNDGERUESTE)


def satz(art: str) -> vs.Satz:
    titel, typen = vt.VertragstextService.GRUNDGERUESTE[art]
    abschnitte = [vs.Abschnitt(titel=vt.TYP_TITEL[t], nummeriert=t != "VERTRAGSPARTEIEN",
                               html=vt.GRUNDBAUSTEINE.get(t) or vt._hinweis(f"Regelung zu „{vt.TYP_TITEL[t]}“ eintragen"))
                  for t in typen]
    # dieselbe Schrift in beiden Sätzen (Liberation Sans: Laufweite wie Arial, im Server-Image enthalten)
    layout = dict(vs.standard_layout(), kopf_html="", schrift="Liberation Sans")
    return vs.zusammensetzen(abschnitte, layout, dict(vs.MUSTERWERTE), titel=titel, anlagen=["Lageplan"])
