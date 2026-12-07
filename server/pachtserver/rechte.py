"""
Fachliche Rollen und Rechte (Konzept Kap. 4, #270). Die API prüft das Recht bei jedem Aufruf; die Rollen kommen
aus dem Anmeldedienst (Keycloak: Realm-Rollen, Claim realm_access.roles).

Die Matrix „Recht × Rolle“ ist hier die einzige Quelle; Kapitel 8 der Dokumentation (kern/docs/08-sicherheit.md) zeigt sie, ein Test
hält beide gleich.
"""
from __future__ import annotations

AUSKUNFT = "auskunft"
SACHBEARBEITUNG = "sachbearbeitung"
AUSSENDIENST = "aussendienst"
FACHADMINISTRATION = "fachadministration"
MANDANTENADMINISTRATION = "mandantenadministration"
PRUEFUNG = "pruefung"
ROLLEN = (AUSKUNFT, SACHBEARBEITUNG, AUSSENDIENST, FACHADMINISTRATION, MANDANTENADMINISTRATION, PRUEFUNG)

ALLE = frozenset(ROLLEN)

#: Recht → (Beschreibung, Rollen)
RECHTE: dict[str, tuple[str, frozenset[str]]] = {
    "lesen": ("Verträge, Pächter, Flächen, Dokumente, Aufgaben, Vorgangsakten und Statistik ansehen", ALLE),
    "bankverbindung_sehen": ("IBAN und Kassenzeichen von Pächtern sehen",
                             frozenset({SACHBEARBEITUNG, FACHADMINISTRATION, MANDANTENADMINISTRATION, PRUEFUNG})),
    "bearbeiten": ("Verträge, Pächter, Pachtflächen, Dokumente und Aufgaben anlegen und ändern",
                   frozenset({SACHBEARBEITUNG, FACHADMINISTRATION})),
    "drucken": ("Lageplan, Kartenkopie, Vertragstext und Berichte erzeugen",
                frozenset({SACHBEARBEITUNG, FACHADMINISTRATION})),
    "personendaten_exportieren": ("Exporte mit personenbezogenen Daten: Pächter-Paket, GeoPackage-Sicherung, "
                                  "Listen mit Pächterangaben, Auskunft nach Art. 15 DSGVO",
                                  frozenset({SACHBEARBEITUNG, FACHADMINISTRATION, MANDANTENADMINISTRATION})),
    "aussendienst": ("Außendienst-Paket laden, Feststellungen erfassen, Aufgaben unterwegs erledigen",
                     frozenset({AUSSENDIENST, SACHBEARBEITUNG})),
    "endgueltig_loeschen": ("Verträge, Pächter und Pachtflächen endgültig löschen", frozenset({FACHADMINISTRATION})),
    "stammdaten_pflegen": ("Stammdaten, Vorlagen, Textbausteine und Ansichten pflegen", frozenset({FACHADMINISTRATION})),
    "eigene_auswertungen": ("eigene Auswertungen anlegen, auch als SQL (nur lesend)", frozenset({FACHADMINISTRATION})),
    "importieren": ("Excel-Import, Dokumentenordner verarbeiten", frozenset({FACHADMINISTRATION})),
    "vorgaenge_pruefen": ("Vorgangsjournal, Integritätsprüfung und Vorgangsauszüge",
                          frozenset({PRUEFUNG, FACHADMINISTRATION, MANDANTENADMINISTRATION})),
    "bestand_verwalten": ("ALKIS-Import und Fortführung, Sicherung wiederherstellen, Bestand ersetzen",
                          frozenset({MANDANTENADMINISTRATION})),
}


def rechte_von(rollen: frozenset[str] | set[str]) -> frozenset[str]:
    return frozenset(r for r, (_, berechtigt) in RECHTE.items() if berechtigt & set(rollen))


def hat_recht(rollen: frozenset[str] | set[str], recht: str) -> bool:
    if recht not in RECHTE:
        raise KeyError(f"unbekanntes Recht: {recht}")
    return bool(RECHTE[recht][1] & set(rollen))
