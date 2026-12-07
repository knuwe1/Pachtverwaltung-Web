"""Betrieb (#47): Passwort der Steuerdatenbank aus der Secret-Datei, leere Datenbank für eine neue Kommune."""
import uuid

import pytest

from pachtserver import verwaltung
from pachtserver.mandanten import Mandantenverzeichnis

import wegwerf


def test_passwort_der_steuerdatenbank_aus_datei():
    """Steht im DSN kein Passwort, gilt das des technischen Benutzers (PACHT_APP_DB_PASSWORT_FILE)."""
    ohne = Mandantenverzeichnis("host=db dbname=pacht_steuerung user=pacht_app sslmode=verify-full", "pacht_app", "geheim")
    assert ohne._steuer_passwort() == {"password": "geheim"}
    mit = Mandantenverzeichnis("host=db dbname=pacht_steuerung user=pacht_app password=alt", "pacht_app", "geheim")
    assert mit._steuer_passwort() == {}
    assert Mandantenverzeichnis("host=db dbname=x", "pacht_app", "")._steuer_passwort() == {}


@pytest.mark.skipif(not wegwerf.VORHANDEN, reason="keine Eigentümer-Zugangsdaten (PACHT_ADMIN_*)")
def test_datenbank_anlegen_ohne_demodaten(capsys):
    name = f"pacht_betrieb_{uuid.uuid4().hex[:6]}"
    try:
        verwaltung.datenbank_anlegen(wegwerf.HOST, wegwerf.PORT, name)
        conn = wegwerf._admin(name)
        with conn.cursor() as cur:
            cur.execute("SELECT to_regclass('pacht.vertrag') IS NOT NULL, (SELECT count(*) FROM pacht.vertrag), "
                        "(SELECT count(*) FROM pacht.partei), "
                        "EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'pacht_arbeitsplatz');")
            assert cur.fetchone() == (True, 0, 0, True)  # Schema und Rolle da, keine Musterstadt-Daten
        conn.close()
        verwaltung.datenbank_anlegen(wegwerf.HOST, wegwerf.PORT, name)  # wiederholbar
        assert "schon vorhanden" in capsys.readouterr().out
        with pytest.raises(SystemExit):
            verwaltung.datenbank_anlegen(wegwerf.HOST, wegwerf.PORT, "Böse; DROP")
    finally:
        conn = wegwerf._admin("postgres")
        with conn.cursor() as cur:
            cur.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE);')
        conn.close()


@pytest.mark.skipif(not wegwerf.VORHANDEN, reason="keine Eigentümer-Zugangsdaten (PACHT_ADMIN_*)")
def test_testmandant_anlegen_und_entfernen(capsys):
    """Testmandant für den Penetrationstest (#51): Demodaten mit markierten Pächtern; entfernen löscht nur ihn."""
    kennung = f"pt-{uuid.uuid4().hex[:6]}"
    name = "pacht_" + kennung.replace("-", "_")
    try:
        verwaltung.datenbank_anlegen(wegwerf.HOST, wegwerf.PORT, name, testmandant=kennung)
        conn = wegwerf._admin(name)
        with conn.cursor() as cur:
            cur.execute("SELECT (SELECT count(*) FROM pacht.vertrag) > 0, "
                        "bool_and(nachname_oder_firma LIKE %s), "
                        "shobj_description((SELECT oid FROM pg_database WHERE datname = current_database()), "
                        "'pg_database') FROM pacht.partei;", (f"% [{kennung}]",))
            assert cur.fetchone() == (True, True, verwaltung.TESTMANDANT + kennung)
        conn.close()
        verwaltung.mandant_anlegen(kennung, "Pentest", wegwerf.HOST, wegwerf.PORT, name, connect_einschraenken=True)
        # eine echte Kommune (Datenbank ohne Kennzeichen) wird nicht gelöscht
        with pytest.raises(SystemExit, match="keine Testdatenbank"):
            verwaltung.mandant_entfernen("musterstadt", testdatenbank_loeschen=True)
        verwaltung.mandant_entfernen(kennung, testdatenbank_loeschen=True)
        assert "gelöscht" in capsys.readouterr().out
        conn = wegwerf._admin("postgres")
        with conn.cursor() as cur:
            cur.execute("SELECT EXISTS (SELECT 1 FROM pg_database WHERE datname = %s), "
                        "EXISTS (SELECT 1 FROM pg_roles WHERE rolname = %s);", (name, "pacht_app_" + kennung.replace("-", "_")))
            assert cur.fetchone() == (False, False)
        conn.close()
        conn = wegwerf._admin(wegwerf.STEUER_DB)
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM mandant WHERE kennung IN (%s, 'musterstadt');", (kennung,))
            assert cur.fetchone()[0] == 1  # Testmandant weg, Musterstadt da
        conn.close()
        with pytest.raises(SystemExit, match="gibt es nicht"):
            verwaltung.mandant_entfernen(kennung)
    finally:
        conn = wegwerf._admin("postgres")
        with conn.cursor() as cur:
            cur.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE);')
        conn.close()
        conn = wegwerf._admin(wegwerf.STEUER_DB)
        with conn.cursor() as cur:
            cur.execute("DELETE FROM mandant WHERE kennung = %s;", (kennung,))
        conn.close()
