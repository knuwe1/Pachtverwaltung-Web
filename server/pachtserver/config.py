"""Einstellungen nur aus Umgebungsvariablen (Konzept Kap. 16) – keine Zugangsdaten im Code oder Image.

Geheimnisse (#41): Zu jeder Variable `X` darf statt des Werts `X_FILE` mit dem Pfad einer Datei gesetzt sein (Docker- bzw.
Kubernetes-Secrets, z. B. /run/secrets/pacht_app_db_passwort). Der Inhalt der Datei ist der Wert (ohne abschließenden
Zeilenumbruch); `X_FILE` hat Vorrang. So stehen Passwörter nicht in der Prozessumgebung (sichtbar über /proc, docker
inspect, Absturzberichte).
"""
from __future__ import annotations

import os
from dataclasses import dataclass


class GeheimnisFehlt(RuntimeError):
    """`X_FILE` zeigt auf eine Datei, die es nicht gibt oder die nicht lesbar ist."""


def wert(name: str, standard: str | None = "") -> str | None:
    """Wert der Einstellung `name`: aus der Datei in `name_FILE`, sonst aus der Umgebung, sonst `standard`."""
    datei = os.environ.get(f"{name}_FILE", "")
    if datei:
        try:
            with open(datei, encoding="utf-8") as f:
                return f.read().rstrip("\r\n")
        except OSError as exc:
            raise GeheimnisFehlt(f"{name}_FILE: Datei nicht lesbar ({type(exc).__name__}).") from exc
    return os.environ.get(name, standard)


@dataclass(frozen=True)
class Einstellungen:
    #: Verbindung zur Steuerdatenbank (technischer Benutzer, nur lesend), z. B. "host=db dbname=pacht_steuerung …"
    steuer_dsn: str
    #: technischer Benutzer für alle Mandanten-Datenbanken (Rolle pacht_arbeitsplatz)
    app_db_user: str
    app_db_passwort: str
    #: „entwicklung“, „test“, „pilot“, „betrieb“
    umgebung: str
    #: Anmeldedienst (OIDC): Adresse für Browser und Aussteller, interne Adresse für die API, erlaubte Clients
    oidc_url: str = ""
    oidc_intern_url: str = ""
    oidc_clients: frozenset[str] = frozenset({"pachtverwaltung-web"})
    #: nur lesender Datenbankbenutzer (Rolle pacht_auswertung) für eigene SQL-Auswertungen
    auswertung_db_user: str = ""
    auswertung_db_passwort: str = ""
    #: Dateisystem-Ablage: Pfade der Arbeitsplätze → Pfade im Server (ablage_pfade.py)
    ablage_zuordnung: str = ""

    @classmethod
    def aus_umgebung(cls) -> "Einstellungen":
        return cls(
            steuer_dsn=wert("PACHT_STEUER_DSN"),
            app_db_user=wert("PACHT_APP_DB_USER"),
            app_db_passwort=wert("PACHT_APP_DB_PASSWORT"),
            umgebung=os.environ.get("PACHT_UMGEBUNG", "betrieb"),  # ohne Angabe: Betrieb (#7)
            oidc_url=os.environ.get("PACHT_OIDC_URL", ""),
            oidc_intern_url=os.environ.get("PACHT_OIDC_INTERN_URL", ""),
            oidc_clients=frozenset(c.strip() for c in os.environ.get(
                "PACHT_OIDC_CLIENTS", "pachtverwaltung-web").split(",") if c.strip()),
            auswertung_db_user=wert("PACHT_AUSWERTUNG_DB_USER"),
            auswertung_db_passwort=wert("PACHT_AUSWERTUNG_DB_PASSWORT"),
            ablage_zuordnung=os.environ.get("PACHT_ABLAGE_ZUORDNUNG", ""),
        )
