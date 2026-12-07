"""Einstellungen und Geheimnisse aus Dateien (*_FILE, Sicherheit #41) – ohne Datenbank."""
import pytest

from pachtserver import config
from pachtserver.config import Einstellungen, GeheimnisFehlt, wert


def test_wert_aus_umgebung_und_datei(tmp_path, monkeypatch):
    monkeypatch.setenv("PACHT_TEST_GEHEIM", "aus-der-umgebung")
    monkeypatch.delenv("PACHT_TEST_GEHEIM_FILE", raising=False)
    assert wert("PACHT_TEST_GEHEIM") == "aus-der-umgebung"
    datei = tmp_path / "geheim"
    datei.write_text("aus-der-datei\n", encoding="utf-8")
    monkeypatch.setenv("PACHT_TEST_GEHEIM_FILE", str(datei))
    assert wert("PACHT_TEST_GEHEIM") == "aus-der-datei"  # Datei hat Vorrang, Zeilenumbruch entfernt
    monkeypatch.delenv("PACHT_TEST_GEHEIM")
    assert wert("PACHT_TEST_GEHEIM") == "aus-der-datei"


def test_fehlende_datei_bricht_ab_ohne_pfad_im_text(monkeypatch):
    monkeypatch.setenv("PACHT_TEST_GEHEIM_FILE", "/run/secrets/gibt-es-nicht")
    with pytest.raises(GeheimnisFehlt, match="PACHT_TEST_GEHEIM_FILE") as fehler:
        wert("PACHT_TEST_GEHEIM")
    assert "gibt-es-nicht" not in str(fehler.value)


def test_standard(monkeypatch):
    monkeypatch.delenv("PACHT_TEST_FEHLT", raising=False)
    monkeypatch.delenv("PACHT_TEST_FEHLT_FILE", raising=False)
    assert wert("PACHT_TEST_FEHLT") == "" and wert("PACHT_TEST_FEHLT", None) is None


def test_einstellungen_lesen_passwoerter_aus_dateien(tmp_path, monkeypatch):
    for name, inhalt in (("PACHT_APP_DB_PASSWORT", "app-geheim"), ("PACHT_STEUER_DSN", "host=db password=steuer"),
                         ("PACHT_AUSWERTUNG_DB_PASSWORT", "lese-geheim")):
        datei = tmp_path / name.lower()
        datei.write_text(inhalt, encoding="utf-8")
        monkeypatch.delenv(name, raising=False)
        monkeypatch.setenv(f"{name}_FILE", str(datei))
    e = Einstellungen.aus_umgebung()
    assert (e.app_db_passwort, e.steuer_dsn, e.auswertung_db_passwort) == (
        "app-geheim", "host=db password=steuer", "lese-geheim")


def test_alle_geheimen_variablen_ueber_wert():
    """Passwörter und DSNs nur über config.wert lesen – sonst wirkt *_FILE nicht."""
    import re
    from pathlib import Path

    quelle = Path(config.__file__).parent
    for datei in quelle.glob("*.py"):
        text = datei.read_text(encoding="utf-8")
        treffer = re.findall(r"os\.environ(?:\.get)?\s*[\[(]\s*[\"'](\w*(?:PASSWORT|PASSWORD|DSN)\w*)", text)
        assert not treffer, f"{datei.name}: {treffer}"
