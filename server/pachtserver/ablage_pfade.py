"""
Dateisystem-Ablage im Parallelbetrieb (Prüfauftrag #274, Konzept Kap. 5).

Das Plugin speichert bei Ablage DATEISYSTEM den vollständigen Pfad, wie ihn der Arbeitsplatz sieht – unter Windows
z. B. „Z:\\Pacht\\PV-1\\scan.pdf“ oder „\\\\server\\freigabe\\Pacht\\PV-1\\scan.pdf“. Der Linux-Server bindet dieselbe
Freigabe unter einem eigenen Pfad ein (z. B. /mnt/pacht). Diese Zuordnung übersetzt in beide Richtungen:

- fuer_server: gespeicherter Pfad → Pfad im Server (Lesen, Löschen)
- fuer_arbeitsplatz: Pfad im Server → so zu speichern, dass das Plugin die Datei findet (Schreiben)

Konfiguration je Mandant bzw. Server, z. B. PACHT_ABLAGE_ZUORDNUNG="Z:\\Pacht=/mnt/pacht;\\\\srv\\daten\\Pacht=/mnt/pacht"
(mehrere Einträge mit „;“ getrennt; der erste gilt beim Schreiben).
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import PurePosixPath


class NichtZugeordnet(ValueError):
    """Für diesen Pfad ist keine Zuordnung zwischen Arbeitsplatz und Server eingerichtet."""


def _unterhalb(pfad: PurePosixPath, wurzel: str, gespeichert: str) -> PurePosixPath:
    """Der Pfad muss auch nach Auflösen symbolischer Verknüpfungen unter der eingebundenen Freigabe liegen (#6) – eine
    Verknüpfung in der Freigabe darf nicht z. B. auf Programmverzeichnisse des Servers zeigen."""
    echt, basis = os.path.realpath(pfad), os.path.realpath(wurzel)
    if echt != basis and not echt.startswith(basis.rstrip("/") + "/"):
        raise NichtZugeordnet(f"Der Ablagepfad „{gespeichert}“ führt aus der Dateiablage hinaus und wird nicht "
                              "verwendet.")
    return pfad


def _normal(pfad: str) -> str:
    """Einheitliche Schreibweise zum Vergleichen: Schrägstriche, ohne abschließenden, Groß/Klein egal bei Windows."""
    p = pfad.replace("\\", "/").rstrip("/")
    windows = bool(re.match(r"^[A-Za-z]:/", p)) or p.startswith("//")
    return p.lower() if windows else p


@dataclass(frozen=True)
class Eintrag:
    arbeitsplatz: str
    server: str

    @property
    def windows(self) -> bool:
        return "\\" in self.arbeitsplatz or bool(re.match(r"^[A-Za-z]:", self.arbeitsplatz))


class Ablagezuordnung:
    def __init__(self, eintraege: list[Eintrag]):
        # längste Präfixe zuerst, damit verschachtelte Freigaben richtig zugeordnet werden
        self.eintraege = eintraege
        self._lesen = sorted(eintraege, key=lambda e: len(e.arbeitsplatz), reverse=True)

    @classmethod
    def aus_text(cls, text: str) -> "Ablagezuordnung":
        eintraege = []
        for teil in filter(None, (t.strip() for t in (text or "").split(";"))):
            if "=" not in teil:
                raise ValueError(f"Zuordnung ohne „=“: {teil}")
            arbeitsplatz, server = (x.strip() for x in teil.rsplit("=", 1))
            if not server.startswith("/"):
                raise ValueError(f"Serverpfad muss absolut sein: {server}")
            eintraege.append(Eintrag(arbeitsplatz, server.rstrip("/") or "/"))
        return cls(eintraege)

    def fuer_server(self, gespeichert: str) -> PurePosixPath:
        if ".." in gespeichert.replace("\\", "/").split("/"):
            raise NichtZugeordnet(f"Der Ablagepfad „{gespeichert}“ enthält „..“ und wird nicht gelesen.")
        n = _normal(gespeichert)
        for e in self._lesen:
            basis = _normal(e.arbeitsplatz)
            if n == basis or n.startswith(basis + "/"):
                rest = gespeichert.replace("\\", "/").rstrip("/")[len(basis):].lstrip("/")
                return _unterhalb(PurePosixPath(e.server) / rest if rest else PurePosixPath(e.server), e.server,
                                  gespeichert)
        # Ohne Zuordnung gibt es keine Ablage im Dateisystem – früher galt dann jeder absolute Pfad, womit die
        # Fachadministration über Stammdaten → Ablage in beliebige Serververzeichnisse schreiben konnte (#6).
        # Linux überall mit demselben Pfad: Zuordnung auf sich selbst, z. B. „/srv/pacht=/srv/pacht“.
        raise NichtZugeordnet(f"Für den Ablagepfad „{gespeichert}“ ist keine Zuordnung eingerichtet "
                              "(PACHT_ABLAGE_ZUORDNUNG).")

    def fuer_arbeitsplatz(self, server_pfad: str | PurePosixPath) -> str:
        s = str(server_pfad).rstrip("/")
        if not self.eintraege:
            raise NichtZugeordnet("Für die Ablage im Dateisystem ist keine Zuordnung eingerichtet "
                                  "(PACHT_ABLAGE_ZUORDNUNG).")
        e = self.eintraege[0]
        if not (s == e.server or s.startswith(e.server.rstrip("/") + "/")):
            raise NichtZugeordnet(f"„{s}“ liegt nicht unter {e.server}.")
        rest = s[len(e.server.rstrip("/")):].lstrip("/")
        if not rest:
            return e.arbeitsplatz
        if e.windows:
            return e.arbeitsplatz.rstrip("\\") + "\\" + rest.replace("/", "\\")
        return e.arbeitsplatz.rstrip("/") + "/" + rest
