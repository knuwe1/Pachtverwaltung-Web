"""Personendaten im Vorgangsprotokoll (Pachtverwaltung-Core #11): Bankverbindung und Kontakt nur als „geändert“,
ältere Einträge bereinigt, gelöschte Pächter nach der Frist pseudonymisiert, Prüfkette gültig. Die Migrationen 0030 und
0031 übernehmen die Funktionen des Kerns unverändert."""
import re
from pathlib import Path

import psycopg2.extras
import pytest

from pachtkern import vorgang as kern_vorgang
from pachtserver import verwaltung

import wegwerf

MIGRATIONEN = [Path(__file__).resolve().parents[1] / "migrationen" / name
               for name in ("0030_vorgang_personendaten.sql", "0031_pseudonymisieren.sql")]


def test_migration_wie_im_kern():
    """Je Funktion gilt die letzte Migration, die sie festlegt; sie muss dem Kern gleichen, ebenso die letzte
    Versionsmarke. Ältere Migrationen bleiben unverändert (sie laufen nur einmal)."""
    letzte, marke = {}, None
    for datei in MIGRATIONEN:
        text = datei.read_text(encoding="utf-8")
        for name in re.findall(r"CREATE OR REPLACE FUNCTION pacht\.(\w+)\(", text):
            i = text.index(f"CREATE OR REPLACE FUNCTION pacht.{name}(")
            letzte[name] = text[i:text.index("$$;", text.index("$$", i) + 2) + 3]
        marke = re.search(r"'schema\.vorgang', '(\w+)'", text).group(1)
    assert len(letzte) == 13
    for name, block in letzte.items():
        assert block in kern_vorgang.SCHEMA_DDL, f"{name} weicht vom Kern ab"
    assert marke == kern_vorgang.SCHEMA_STAND


@pytest.mark.skipif(not wegwerf.VORHANDEN, reason="keine Eigentümer-Zugangsdaten (PACHT_ADMIN_*)")
def test_schutz_und_bereinigung(capsys):
    with wegwerf.wegwerf_mandant() as (kennung, _cfg):
        conn = wegwerf._admin(wegwerf._datenbank(kennung))
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("SELECT id FROM pacht.partei ORDER BY id LIMIT 1;")
            pid = cur.fetchone()["id"]
            cur.execute("UPDATE pacht.partei SET iban = 'DE02500105170137075030', telefon = '0170 1234567' "
                        "WHERE id = %s;", (pid,))
            cur.execute("SELECT text FROM pacht.vorgang_aktion WHERE aktion = 'PAECHTER_GEAENDERT' ORDER BY id DESC "
                        "LIMIT 1;")
            assert "IBAN:" in cur.fetchone()["text"]
            alt = "DE75512108001245126199"
            cur.execute("SELECT pacht.fn_vorgang_aktion('PAECHTER', %s, NULL, 'PAECHTER_GEAENDERT', 'BEARBEITUNG', "
                        "%s, %s::jsonb);", (str(pid), f"IBAN: {alt} → –", psycopg2.extras.Json({"iban": [alt, None]})))
            for wert in ("DE02500105170137075030", "0170 1234567"):
                cur.execute("SELECT count(*) AS n FROM pacht.vorgang_aktion WHERE strpos(text || COALESCE(details::text, "
                            "''), %s) > 0;", (wert,))
                assert cur.fetchone()["n"] == 0, wert
        conn.close()

        assert verwaltung.vorgaenge_bereinigen(kennung) >= 1
        assert "bereinigt" in capsys.readouterr().out
        conn = wegwerf._admin(wegwerf._datenbank(kennung))
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM pacht.vorgang_aktion WHERE strpos(text || COALESCE(details::text, ''), "
                        "%s) > 0;", (alt,))
            assert cur.fetchone()[0] == 0
            cur.execute("SELECT count(*) FROM pacht.fn_vorgang_pruefen();")
            assert cur.fetchone()[0] == 0
            cur.execute("SELECT count(*) FROM pacht.vorgang_aktion WHERE aktion = 'VORGANG_BEREINIGT' AND kette IS NOT NULL;")
            assert cur.fetchone()[0] == 1
        conn.close()
        assert verwaltung.vorgaenge_bereinigen(kennung) == 0
        with pytest.raises(SystemExit):
            verwaltung.vorgaenge_bereinigen("gibt-es-nicht")


@pytest.mark.skipif(not wegwerf.VORHANDEN, reason="keine Eigentümer-Zugangsdaten (PACHT_ADMIN_*)")
def test_pseudonymisieren(capsys):
    """Gelöschter Pächter, Löschung 11 Jahre her: Probelauf zählt, Lauf ersetzt Name und Anschrift, Kette gültig."""
    with wegwerf.wegwerf_mandant() as (kennung, _cfg):
        conn = wegwerf._admin(wegwerf._datenbank(kennung))
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("INSERT INTO pacht.partei (partei_nr, nachname_oder_firma, vorname, strasse_hausnr) VALUES "
                        "('P-WEG-1', 'Wegwerfhof', 'Wilma', 'Wegwerfweg 1') RETURNING id;")
            pid = cur.fetchone()["id"]
            cur.execute("SET pacht.aenderungsgrund = 'Test'; DELETE FROM pacht.partei WHERE id = %s;", (pid,))
            cur.execute("SET pacht.vorgang_pflege = 'an'; UPDATE pacht.vorgang_aktion a SET zeitpunkt = now() - "
                        "interval '11 years' FROM pacht.vorgang g WHERE g.id = a.vorgang_id AND g.objekt_art = "
                        "'PAECHTER' AND g.objekt_schluessel = %s AND a.aktion = 'PAECHTER_GELOESCHT' AND a.kette IS "
                        "NULL; RESET pacht.vorgang_pflege;", (str(pid),))
        conn.close()

        def treffer() -> int:
            c = wegwerf._admin(wegwerf._datenbank(kennung))
            with c.cursor() as cur:
                cur.execute("SELECT count(*) FROM pacht.vorgang_aktion WHERE strpos(COALESCE(text, '') || "
                            "COALESCE(details::text, ''), 'Wegwerf') > 0;")
                n = cur.fetchone()[0]
                cur.execute("SELECT count(*) FROM pacht.fn_vorgang_pruefen();")
                assert cur.fetchone()[0] == 0
            c.close()
            return n

        probe = verwaltung.pseudonymisieren(kennung, probelauf=True)
        assert probe[0].startswith("Probelauf – fällig nach 10 Jahren") and "P-WEG-1 (gelöscht)" in "\n".join(probe)
        assert treffer() >= 2
        assert verwaltung.pseudonymisieren(kennung, probelauf=True, frist=12)[0].endswith(": 0 Pächter")
        lauf = verwaltung.pseudonymisieren(kennung, probelauf=False, frist=10)
        assert lauf[0].startswith("Pseudonymisiert nach 10 Jahren") and "P-WEG-1 (gelöscht)" in lauf[1]
        assert treffer() == 0
        assert "P-WEG-1" in capsys.readouterr().out
        assert verwaltung.pseudonymisieren(kennung, probelauf=False)[0].endswith(": 0 Pächter")
