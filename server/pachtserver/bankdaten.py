"""
Bankverbindung von Pächtern (IBAN, Kassenzeichen, SEPA-Mandat): sichtbar nur mit dem Recht „bankverbindung_sehen“.

Eine Quelle für die Felder (Pächterliste, Detail, Doubletten) und das Schwärzen in Vorgangseinträgen (Web #8): Der
Trigger der Vorgänge protokolliert Änderungen an `pacht.partei` im Klartext („IBAN: alt → neu“), technische Einträge
und „Pächter gelöscht“ enthalten die ganze Zeile.
"""
from __future__ import annotations

import re
from typing import Any

#: Spalte in pacht.partei → Bezeichnung in den Vorgangstexten (pacht.vorgang_feld)
FELDER = {"iban": "IBAN", "kassenzeichen_hkr": "Kassenzeichen", "sepa_mandat_ref": "SEPA-Mandat"}
BANK = tuple(FELDER)
AUSGEBLENDET = "(ausgeblendet)"

# „IBAN: DE12… → DE34…“ als Teil eines Änderungstexts („Ort: A → B; IBAN: … → …“)
_TEXT = re.compile(r"(^|;\s*)(" + "|".join(re.escape(t) for t in FELDER.values()) + r"):[^;]*")


def text_schwaerzen(text: str | None) -> str | None:
    if not text:
        return text
    return _TEXT.sub(lambda m: f"{m.group(1)}{m.group(2)}: {AUSGEBLENDET}", text)


def _wert(w: Any) -> Any:
    if isinstance(w, list):  # Änderung [alt, neu]
        return [_wert(x) for x in w]
    return None if w in (None, "") else AUSGEBLENDET


def details_schwaerzen(w: Any) -> Any:
    """Bankfelder in beliebig geschachtelten Details (Änderung, ganze Zeile) ersetzen."""
    if isinstance(w, dict):
        return {k: (_wert(v) if k in FELDER else details_schwaerzen(v)) for k, v in w.items()}
    if isinstance(w, list):
        return [details_schwaerzen(x) for x in w]
    return w


def aktionen_schwaerzen(aktionen: list[dict[str, Any]], bank: bool) -> list[dict[str, Any]]:
    """Vorgangseinträge ohne Bankverbindung, wenn das Recht fehlt (Text, Begründung und Details)."""
    if bank:
        return aktionen
    for a in aktionen:
        for k in ("text", "grund"):
            if k in a:
                a[k] = text_schwaerzen(a[k])
        if a.get("details") is not None:
            a["details"] = details_schwaerzen(a["details"])
    return aktionen
