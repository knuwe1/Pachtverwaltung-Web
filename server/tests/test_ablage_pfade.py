"""Pfadzuordnung der Dateisystem-Ablage zwischen Arbeitsplatz und Server (#274)."""
from pathlib import PurePosixPath

import pytest

from pachtserver.ablage_pfade import Ablagezuordnung, NichtZugeordnet

Z = Ablagezuordnung.aus_text(r"Z:\Pacht=/mnt/pacht; \\srv\daten\Pacht=/mnt/pacht; \\srv\daten\Pacht\Archiv=/mnt/archiv")


@pytest.mark.parametrize("gespeichert, server", [
    (r"Z:\Pacht\PV-2024-001\scan.pdf", "/mnt/pacht/PV-2024-001/scan.pdf"),
    (r"z:\pacht\PV-2024-001\Scan.PDF", "/mnt/pacht/PV-2024-001/Scan.PDF"),      # Laufwerk/Ordner ohne Groß/Klein
    (r"\\srv\daten\Pacht\PV-1\a b.pdf", "/mnt/pacht/PV-1/a b.pdf"),             # UNC-Pfad, Leerzeichen
    (r"\\SRV\Daten\Pacht\Archiv\alt.pdf", "/mnt/archiv/alt.pdf"),              # längste Zuordnung gewinnt
    ("Z:/Pacht/PV-1/x.pdf", "/mnt/pacht/PV-1/x.pdf"),                           # Schrägstriche
])
def test_fuer_server(gespeichert, server):
    assert Z.fuer_server(gespeichert) == PurePosixPath(server)


def test_fuer_arbeitsplatz_rundweg():
    gespeichert = Z.fuer_arbeitsplatz("/mnt/pacht/PV-2025-002/Lageplan.svg")
    assert gespeichert == r"Z:\Pacht\PV-2025-002\Lageplan.svg"
    assert Z.fuer_server(gespeichert) == PurePosixPath("/mnt/pacht/PV-2025-002/Lageplan.svg")


def test_nicht_zugeordnet():
    with pytest.raises(NichtZugeordnet, match="keine Zuordnung"):
        Z.fuer_server(r"Y:\Anderes\x.pdf")
    with pytest.raises(NichtZugeordnet):
        Z.fuer_arbeitsplatz("/tmp/x.pdf")


def test_ohne_zuordnung_keine_dateiablage():
    """Früher galt ohne Zuordnung jeder absolute Pfad – so ließ sich z. B. in site-packages schreiben (#6)."""
    leer = Ablagezuordnung.aus_text("")
    for pfad in ("/srv/pacht/PV-1/x.pdf", "/usr/local/lib/python3.12/site-packages/x.pth"):
        with pytest.raises(NichtZugeordnet, match="keine Zuordnung"):
            leer.fuer_server(pfad)
    with pytest.raises(NichtZugeordnet):
        leer.fuer_arbeitsplatz("/srv/pacht/PV-1/x.pdf")


def test_linux_ueberall_mit_zuordnung_auf_sich_selbst():
    z = Ablagezuordnung.aus_text("/srv/pacht=/srv/pacht")
    assert z.fuer_server("/srv/pacht/PV-1/x.pdf") == PurePosixPath("/srv/pacht/PV-1/x.pdf")
    assert z.fuer_arbeitsplatz("/srv/pacht/PV-1/x.pdf") == "/srv/pacht/PV-1/x.pdf"
    with pytest.raises(NichtZugeordnet):
        z.fuer_server("/usr/local/lib/python3.12/site-packages/x.pth")


def test_verknuepfung_aus_der_freigabe_hinaus(tmp_path):
    """Eine symbolische Verknüpfung in der Freigabe darf nicht aus ihr herausführen (#6)."""
    freigabe, aussen = tmp_path / "freigabe", tmp_path / "aussen"
    (freigabe / "PV-1").mkdir(parents=True)
    aussen.mkdir()
    (freigabe / "PV-2").symlink_to(aussen)
    (freigabe / "intern").symlink_to(freigabe / "PV-1")
    z = Ablagezuordnung.aus_text(rf"Z:\Pacht={freigabe}")
    assert z.fuer_server(r"Z:\Pacht\PV-1\neu.pdf") == PurePosixPath(freigabe / "PV-1" / "neu.pdf")
    assert z.fuer_server(r"Z:\Pacht\intern\a.pdf") == PurePosixPath(freigabe / "intern" / "a.pdf")
    with pytest.raises(NichtZugeordnet, match="hinaus"):
        z.fuer_server(r"Z:\Pacht\PV-2\x.pth")


def test_linux_arbeitsplatz_mit_anderem_pfad():
    z = Ablagezuordnung.aus_text("/home/nutzer/pacht=/mnt/pacht")
    assert z.fuer_server("/home/nutzer/pacht/PV-1/x.pdf") == PurePosixPath("/mnt/pacht/PV-1/x.pdf")
    assert z.fuer_arbeitsplatz("/mnt/pacht/PV-1/x.pdf") == "/home/nutzer/pacht/PV-1/x.pdf"


@pytest.mark.parametrize("text", ["ohne-gleich", r"Z:\Pacht=relativ/pfad"])
def test_fehlerhafte_zuordnung(text):
    with pytest.raises(ValueError):
        Ablagezuordnung.aus_text(text)


def test_kein_ausbruch_aus_der_freigabe():
    """Ein gespeicherter Pfad mit „..“ darf nicht aus der eingebundenen Freigabe herausführen (#288)."""
    with pytest.raises(NichtZugeordnet, match=r"\.\."):
        Z.fuer_server(r"Z:\Pacht\..\..\etc\passwd")
    with pytest.raises(NichtZugeordnet):
        Ablagezuordnung.aus_text("").fuer_server("/srv/pacht/../../etc/passwd")
