"""
Verwaltungsbefehle für den Betrieb (#269). Laufen mit Eigentümer-Zugangsdaten, nicht in der API.

    python -m pachtserver.verwaltung steuerung-einrichten
    python -m pachtserver.verwaltung app-benutzer-einrichten
    python -m pachtserver.verwaltung datenbank-anlegen --db-host db --db-name pacht_kommune   # neue Kommune, leer
    python -m pachtserver.verwaltung mandant-anlegen --kennung musterstadt --name Musterstadt \\
        --db-host db --db-name kommunal_pacht [--connect-einschraenken]
    python -m pachtserver.verwaltung einrichten-demo      # alles für die Demo-Umgebung (Compose)
    python -m pachtserver.verwaltung datenbank-anlegen --db-host db --db-name pacht_pt_a --testmandant pt-a
    python -m pachtserver.verwaltung mandant-entfernen --kennung pt-a --testdatenbank-loeschen   # nur Testmandanten
    python -m pachtserver.verwaltung vorgaenge-bereinigen --kennung musterstadt   # Bankdaten aus alten Vorgängen
    python -m pachtserver.verwaltung pseudonymisieren --kennung musterstadt --probelauf   # fällige gelöschte Pächter
    python -m pachtserver.verwaltung pseudonymisieren --kennung musterstadt [--frist 12]  # … pseudonymisieren
    python -m pachtserver.verwaltung bindung-loesen --kennung musterstadt --person m.muster   # Konto neu angelegt

Umgebung: PACHT_ADMIN_USER / PACHT_ADMIN_PASSWORT (Eigentümer), PACHT_STEUER_HOST / _PORT / _DB (Steuerdatenbank),
PACHT_APP_DB_USER / PACHT_APP_DB_PASSWORT (technischer Benutzer der API: Steuerdatenbank lesen; Mandanten ohne eigenen
Benutzer), PACHT_MANDANTEN_SCHLUESSEL (eigener Benutzer je Mandant, #43),
PACHT_AUSWERTUNG_DB_USER / PACHT_AUSWERTUNG_DB_PASSWORT (nur lesend, für eigene SQL-Auswertungen; optional).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys

import psycopg2
from psycopg2 import sql

from .config import wert as _wert
from .config import GeheimnisFehlt
from .mandanten import (KENNUNG, STEUER_INDEX, STEUER_SCHEMA, eigener_benutzer, mandanten_passwort,
                        tls_vorgabe)


def _env(name: str, standard: str | None = None) -> str:
    w = _wert(name, standard)
    if w is None or w == "":
        sys.exit(f"Umgebungsvariable {name} (oder {name}_FILE) fehlt.")
    return w


def _admin(host: str, port: int, dbname: str):
    conn = psycopg2.connect(host=host, port=port, dbname=dbname, user=_env("PACHT_ADMIN_USER"),
                            password=_env("PACHT_ADMIN_PASSWORT"), connect_timeout=10, **tls_vorgabe())
    conn.autocommit = True
    return conn


def _steuer_ort() -> tuple[str, int, str]:
    return _env("PACHT_STEUER_HOST"), int(_env("PACHT_STEUER_PORT", "5432")), _env("PACHT_STEUER_DB", "pacht_steuerung")


def steuerung_einrichten() -> None:
    host, port, db = _steuer_ort()
    conn = _admin(host, port, "postgres")  # ohne „with conn“: das öffnete eine Transaktion
    with conn.cursor() as cur:
        cur.execute("SELECT 1 FROM pg_database WHERE datname = %s;", (db,))
        if not cur.fetchone():
            cur.execute(sql.SQL("CREATE DATABASE {};").format(sql.Identifier(db)))
            print(f"Steuerdatenbank {db} angelegt.")
    conn.close()
    conn = _admin(host, port, db)
    with conn.cursor() as cur:
        cur.execute(STEUER_SCHEMA)
        cur.execute("""SELECT coalesce(anmeldebereich, kennung), string_agg(kennung, ', ' ORDER BY kennung) FROM mandant
                       WHERE NOT coalesce((einstellungen->>'anmeldebereich_mitnutzen')::boolean, false)
                       GROUP BY 1 HAVING count(*) > 1;""")
        doppelt = cur.fetchall()
        if doppelt:
            for bereich, kennungen in doppelt:
                print(f"WARNUNG: Anmeldebereich {bereich} wird von mehreren Mandanten genutzt ({kennungen}). Angemeldet "
                      f"werden kann nur noch Mandant {bereich}; den anderen einen eigenen Bereich geben "
                      "(mandant-anlegen --anmeldebereich …).", file=sys.stderr)
        else:
            cur.execute(STEUER_INDEX)
    conn.close()
    print(f"Schema der Steuerdatenbank {db} aktuell.")


def app_benutzer_einrichten() -> None:
    """Technischer Benutzer der API: Login-Rolle (clusterweit), lesend auf der Steuerdatenbank."""
    host, port, db = _steuer_ort()
    user, passwort = _env("PACHT_APP_DB_USER"), _env("PACHT_APP_DB_PASSWORT")
    conn = _admin(host, port, db)
    with conn.cursor() as cur:
        cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s;", (user,))
        befehl = "ALTER ROLE {} LOGIN PASSWORD %s;" if cur.fetchone() else "CREATE ROLE {} LOGIN PASSWORD %s;"
        cur.execute(sql.SQL(befehl).format(sql.Identifier(user)), (passwort,))
        cur.execute(sql.SQL("GRANT SELECT ON mandant TO {};").format(sql.Identifier(user)))
        # Prüfspur-Anker (Web #18): nur lesen und anfügen
        cur.execute(sql.SQL("GRANT SELECT, INSERT ON pruefspur_anker TO {};").format(sql.Identifier(user)))
        cur.execute(sql.SQL("GRANT USAGE ON SEQUENCE pruefspur_anker_id_seq TO {};").format(sql.Identifier(user)))
        # nur lesender Benutzer für eigene SQL-Auswertungen (Konzept Kap. 4): Lesetransaktionen, Zeitlimit
        lesend, lese_pw = _wert("PACHT_AUSWERTUNG_DB_USER"), _wert("PACHT_AUSWERTUNG_DB_PASSWORT")
        if lesend and lese_pw:
            cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s;", (lesend,))
            befehl = "ALTER ROLE {} LOGIN PASSWORD %s;" if cur.fetchone() else "CREATE ROLE {} LOGIN PASSWORD %s;"
            cur.execute(sql.SQL(befehl).format(sql.Identifier(lesend)), (lese_pw,))
            cur.execute(sql.SQL("ALTER ROLE {} SET default_transaction_read_only = on;").format(sql.Identifier(lesend)))
            cur.execute(sql.SQL("ALTER ROLE {} SET statement_timeout = '30s';").format(sql.Identifier(lesend)))
            print(f"Lesender Benutzer {lesend} eingerichtet.")
        # Benutzer für Bestandsaufgaben des Workers (#367): Sicherung wiederherstellen, ersetzende Importe
        bestand, bestand_pw = _wert("PACHT_BESTAND_DB_USER"), _wert("PACHT_BESTAND_DB_PASSWORT")
        if bestand and bestand_pw:
            cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s;", (bestand,))
            befehl = "ALTER ROLE {} LOGIN PASSWORD %s;" if cur.fetchone() else "CREATE ROLE {} LOGIN PASSWORD %s;"
            cur.execute(sql.SQL(befehl).format(sql.Identifier(bestand)), (bestand_pw,))
            print(f"Benutzer für Bestandsaufgaben {bestand} eingerichtet.")
    conn.close()
    print(f"Technischer Benutzer {user} eingerichtet.")


#: Kommentar der Datenbank eines Testmandanten (#51); nur solche Datenbanken löscht `mandant-entfernen`
TESTMANDANT = "Pachtverwaltung Testmandant "


def datenbank_anlegen(db_host: str, db_port: int, db_name: str, testmandant: str | None = None) -> None:
    """Leere Datenbank für eine neue Kommune (#47): anlegen und das Basisschema einspielen – ohne Demodaten. Für den
    Wechsel aus dem Plugin stattdessen dessen Datenbank kopieren (Admin-Handbuch „Übernahme aus dem Plugin“).

    Mit `testmandant` (Kennung, z. B. für den Penetrationstest, #51): mit den erfundenen Demodaten Musterstadt, die
    Namen der Pächter mit der Kennung markiert (so fällt auf, wenn Daten eines anderen Mandanten erscheinen), und die
    Datenbank als Testdatenbank gekennzeichnet."""
    from pachtkern import schema as kernschema

    if testmandant is not None and not KENNUNG.match(testmandant):
        sys.exit("Kennung des Testmandanten: nur Kleinbuchstaben, Ziffern und Bindestrich, 2–41 Zeichen.")

    if not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", db_name):
        sys.exit("Datenbankname: Kleinbuchstaben, Ziffern und Unterstrich, höchstens 63 Zeichen.")
    conn = _admin(db_host, db_port, "postgres")
    with conn.cursor() as cur:
        cur.execute("SELECT 1 FROM pg_database WHERE datname = %s;", (db_name,))
        if not cur.fetchone():
            cur.execute(sql.SQL("CREATE DATABASE {};").format(sql.Identifier(db_name)))
            print(f"Datenbank {db_name} angelegt.")
    conn.close()
    conn = _admin(db_host, db_port, db_name)
    with conn.cursor() as cur:
        cur.execute("SELECT to_regclass('pacht.vertrag') IS NOT NULL;")
        if cur.fetchone()[0]:
            print(f"{db_name}: Schema pacht schon vorhanden – nichts eingespielt.")
        else:
            for skript in kernschema.init_skripte(mit_demodaten=testmandant is not None):
                cur.execute(skript.read_text(encoding="utf-8"))
            if testmandant:
                cur.execute("UPDATE pacht.partei SET nachname_oder_firma = left(nachname_oder_firma, 240) || ' ['"
                            " || %s || ']';", (testmandant,))
                cur.execute(sql.SQL("COMMENT ON DATABASE {} IS {};").format(
                    sql.Identifier(db_name), sql.Literal(TESTMANDANT + testmandant)))
            print(f"{db_name}: Basisschema eingespielt ({'Demodaten Musterstadt, Testmandant ' + testmandant if testmandant else 'ohne Demodaten'}). "
                  "Weiter mit mandant-anlegen und migration hochziehen.")
    conn.close()


def mandant_entfernen(kennung: str, testdatenbank_loeschen: bool = False) -> None:
    """Mandant austragen (#51). Mit `testdatenbank_loeschen` auch seine Datenbank und den technischen Benutzer
    pacht_app_<kennung> löschen – nur, wenn die Datenbank als Testmandant derselben Kennung angelegt wurde
    (`datenbank-anlegen --testmandant`). Echte Kommunen werden so nur ausgetragen, ihre Daten bleiben."""
    if not KENNUNG.match(kennung):
        sys.exit("Kennung: nur Kleinbuchstaben, Ziffern und Bindestrich, 2–41 Zeichen.")
    host, port, db = _steuer_ort()
    conn = _admin(host, port, db)
    with conn.cursor() as cur:
        cur.execute("SELECT db_host, db_port, db_name FROM mandant WHERE kennung = %s;", (kennung,))
        r = cur.fetchone()
    conn.close()
    if not r:
        sys.exit(f"Mandant {kennung} gibt es nicht.")
    db_host, db_port, db_name = r
    if testdatenbank_loeschen:
        conn = _admin(db_host, db_port, "postgres")
        with conn.cursor() as cur:
            cur.execute("SELECT shobj_description(oid, 'pg_database') FROM pg_database WHERE datname = %s;", (db_name,))
            z = cur.fetchone()
            if z and z[0] != TESTMANDANT + kennung:
                sys.exit(f"{db_name} ist keine Testdatenbank des Mandanten {kennung} – nichts gelöscht.")
        conn.close()
    conn = _admin(host, port, db)
    with conn.cursor() as cur:
        cur.execute("DELETE FROM mandant WHERE kennung = %s;", (kennung,))
    conn.close()
    print(f"Mandant {kennung} ausgetragen.")
    if not testdatenbank_loeschen:
        return
    conn = _admin(db_host, db_port, "postgres")
    with conn.cursor() as cur:
        cur.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s AND pid <> pg_backend_pid();",
                    (db_name,))
        cur.execute(sql.SQL("DROP DATABASE IF EXISTS {};").format(sql.Identifier(db_name)))
        benutzer = eigener_benutzer(kennung)
        cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s;", (benutzer,))
        if cur.fetchone():
            cur.execute(sql.SQL("DROP ROLE {};").format(sql.Identifier(benutzer)))
    conn.close()
    print(f"{db_name} und Benutzer {eigener_benutzer(kennung)} gelöscht.")


def _mandant_ort(kennung: str) -> tuple[str, int, str]:
    host, port, db = _steuer_ort()
    conn = _admin(host, port, db)
    with conn.cursor() as cur:
        cur.execute("SELECT db_host, db_port, db_name FROM mandant WHERE kennung = %s;", (kennung,))
        r = cur.fetchone()
    conn.close()
    if not r:
        sys.exit(f"Mandant {kennung} gibt es nicht.")
    return r


def vorgaenge_bereinigen(kennung: str) -> int:
    """Bankverbindung und Kontaktdaten der Pächter aus älteren Vorgangseinträgen der Kommune entfernen (Core #11,
    pacht.fn_vorgang_personendaten_bereinigen). Die Prüfkette bleibt gültig; wiederholbar. Gibt die Zahl der
    bereinigten Einträge zurück."""
    conn = _admin(*_mandant_ort(kennung))
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT pacht.fn_vorgang_personendaten_bereinigen();")
            n = cur.fetchone()[0]
    finally:
        conn.close()
    print(f"{kennung}: {n} Vorgangseinträge ohne Bankverbindung und Kontaktdaten bereinigt.")
    return n


def pseudonymisieren(kennung: str, probelauf: bool, frist: int | None = None) -> list[str]:
    """Name und Anschrift gelöschter Pächter der Kommune nach Ablauf der Frist pseudonymisieren (Core #11,
    pacht.fn_paechter_pseudonymisieren); mit `frist` vorher die Frist in Jahren ändern. Die Prüfkette bleibt gültig.
    Gibt die Zeilen des Berichts zurück."""
    from pachtkern import vorgang

    conn = _admin(*_mandant_ort(kennung))
    try:
        with conn.cursor() as cur:
            if frist is not None:
                vorgang.pseudonym_frist_setzen(cur, frist)
            jahre = vorgang.pseudonym_frist(cur)
            bericht = vorgang.pseudonymisieren_bericht(vorgang.pseudonymisieren(cur, probelauf=probelauf),
                                                       probelauf, jahre)
    finally:
        conn.close()
    print(f"{kennung}: " + "\n".join(bericht))
    return bericht


def bindung_loesen(kennung: str, person: str) -> int:
    """Bindung des Benutzernamens `person` an seine Konto-ID in der Kommune `kennung` lösen (#37) – wenn dieselbe Person
    ein neues Konto mit demselben Namen bekommen hat. Die nächste Anmeldung bindet den Namen neu. Gibt die Zahl der
    gelösten Bindungen zurück."""
    conn = _admin(*_mandant_ort(kennung))
    with conn.cursor() as cur:
        cur.execute("DELETE FROM pacht_protokoll.anmeldung_bindung WHERE kennung = %s RETURNING bereich, sub;",
                    (person,))
        geloest = cur.fetchall()
    conn.close()
    if not geloest:
        print(f"{person} ist in {kennung} an kein Konto gebunden.")
    for bereich, sub in geloest:
        print(f"Bindung {person} → {sub} (Anmeldebereich {bereich}) gelöst; die nächste Anmeldung bindet neu.")
    return len(geloest)


def _login_setzen(cur, benutzer: str, passwort: str) -> None:
    cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s;", (benutzer,))
    befehl = "ALTER ROLE {} LOGIN PASSWORD %s;" if cur.fetchone() else "CREATE ROLE {} LOGIN PASSWORD %s;"
    cur.execute(sql.SQL(befehl).format(sql.Identifier(benutzer)), (passwort,))


def mandant_anlegen(kennung: str, name: str, db_host: str, db_port: int, db_name: str,
                    anmeldebereich: str | None = None, connect_einschraenken: bool = False) -> None:
    """Mandant eintragen und seine Datenbank berechtigen. Mit PACHT_MANDANTEN_SCHLUESSEL (oder einer Passwortdatei)
    bekommt die Kommune einen eigenen technischen Benutzer pacht_app_<kennung> (#43), sonst gilt der gemeinsame.
    `connect_einschraenken`: CONNECT auf die Datenbank nur noch für ausdrücklich berechtigte Rollen (nicht PUBLIC)."""
    if not KENNUNG.match(kennung):
        sys.exit("Kennung: nur Kleinbuchstaben, Ziffern und Bindestrich, 2–41 Zeichen.")
    gemeinsam = _env("PACHT_APP_DB_USER")
    eigen = eigener_benutzer(kennung)
    try:
        passwort = mandanten_passwort(kennung, eigen)
    except GeheimnisFehlt:
        passwort = None
        print(f"WARNUNG: kein PACHT_MANDANTEN_SCHLUESSEL – Mandant {kennung} nutzt den gemeinsamen Datenbank-Benutzer "
              f"{gemeinsam} (eine Kommune je Benutzer: Sicherheit #43).", file=sys.stderr)
    user = eigen if passwort else gemeinsam
    if passwort:  # Login-Rolle clusterweit; Verbindung nur zu dieser Datenbank (CONNECT unten)
        conn = _admin(db_host, db_port, "postgres")
        with conn.cursor() as cur:
            _login_setzen(cur, eigen, passwort)
        conn.close()
    # Mandanten-Datenbank prüfen und den technischen Benutzer berechtigen
    conn = _admin(db_host, db_port, db_name)
    with conn.cursor() as cur:
        cur.execute("SELECT to_regclass('pacht.vertrag') IS NOT NULL, "
                    "EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'pacht_arbeitsplatz');")
        schema_ok, rolle_ok = cur.fetchone()
        if not (schema_ok and rolle_ok):
            sys.exit(f"{db_name}: Schema pacht oder Rolle pacht_arbeitsplatz fehlt (Basisschema aus pachtkern.schema einspielen).")
        cur.execute(sql.SQL("GRANT pacht_arbeitsplatz TO {};").format(sql.Identifier(user)))
        # geschützte Einstellungen und Kataloge (Core #9); fehlt die Rolle noch, vergibt sie die nächste Migration
        cur.execute("SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'pacht_verwaltung');")
        if cur.fetchone()[0]:
            cur.execute(sql.SQL("GRANT pacht_verwaltung TO {};").format(sql.Identifier(user)))
        cur.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {};").format(sql.Identifier(db_name), sql.Identifier(user)))
        # Zugriffsprotokoll (#44): Rolle anlegen, falls die Migration 0021 noch nicht lief (sie vergibt die Rechte)
        cur.execute("DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'pacht_protokoll') THEN "
                    "CREATE ROLE pacht_protokoll NOLOGIN; END IF; END $$;")
        cur.execute(sql.SQL("GRANT pacht_protokoll TO {};").format(sql.Identifier(user)))
        # Rolle für eigene Auswertungen: nur lesen auf Fachdaten und ALKIS
        cur.execute("SELECT 1 FROM pg_roles WHERE rolname = 'pacht_auswertung';")
        if not cur.fetchone():
            cur.execute("CREATE ROLE pacht_auswertung NOLOGIN;")
        cur.execute("GRANT USAGE ON SCHEMA pacht, public TO pacht_auswertung; "
                    "GRANT SELECT ON ALL TABLES IN SCHEMA pacht, public TO pacht_auswertung;")
        from .migration import AUSWERTUNG_SPALTEN, BESTAND_RECHTE, BENUTZER_ROLLEN
        cur.execute(AUSWERTUNG_SPALTEN)
        cur.execute(BESTAND_RECHTE)
        for variable, rolle in BENUTZER_ROLLEN[1:]:  # der App-Benutzer ist oben schon berechtigt
            login = os.environ.get(variable, "")
            if login:
                cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s;", (login,))
                if cur.fetchone():
                    cur.execute(sql.SQL("GRANT {} TO {};").format(sql.Identifier(rolle), sql.Identifier(login)))
                    cur.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {};").format(
                        sql.Identifier(db_name), sql.Identifier(login)))
        if connect_einschraenken:
            cur.execute(sql.SQL("REVOKE CONNECT ON DATABASE {} FROM PUBLIC;").format(sql.Identifier(db_name)))
            print(f"{db_name}: CONNECT nur noch für berechtigte Rollen. QGIS-Arbeitsplätze einzeln freigeben: "
                  f"GRANT CONNECT ON DATABASE \"{db_name}\" TO <anmeldename>;")
        else:
            cur.execute("SELECT has_database_privilege('public', current_database(), 'CONNECT');")
            if cur.fetchone()[0] and passwort:
                print(f"WARNUNG: {db_name} erlaubt CONNECT für alle Rollen (PUBLIC) – die Benutzer anderer Kommunen "
                      "auf demselben Server könnten sich verbinden. Einschränken: mandant-anlegen … "
                      "--connect-einschraenken (QGIS-Arbeitsplätze danach einzeln freigeben).", file=sys.stderr)
    conn.close()
    host, port, db = _steuer_ort()
    conn = _admin(host, port, db)
    with conn.cursor() as cur:
        cur.execute("SELECT kennung FROM mandant WHERE kennung <> %s AND coalesce(anmeldebereich, kennung) = %s "
                    "AND NOT coalesce((einstellungen->>'anmeldebereich_mitnutzen')::boolean, false);",
                    (kennung, anmeldebereich or kennung))
        andere = [r[0] for r in cur.fetchall()]
        if andere and (anmeldebereich or kennung) == kennung:  # der Bereich heißt wie die Kommune: er gehört ihr
            print(f"WARNUNG: Mandant {', '.join(andere)} nutzt den Anmeldebereich {kennung} mit und ist gesperrt, bis "
                  "er einen eigenen Bereich hat.", file=sys.stderr)
        elif andere:
            sys.exit(f"Anmeldebereich {anmeldebereich or kennung} gehört schon zu Mandant {', '.join(andere)} – "
                     "jede Kommune braucht einen eigenen Bereich (--anmeldebereich).")
        cur.execute("""
            INSERT INTO mandant (kennung, name, db_host, db_port, db_name, anmeldebereich, db_user)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (kennung) DO UPDATE SET name = EXCLUDED.name, db_host = EXCLUDED.db_host,
                db_port = EXCLUDED.db_port, db_name = EXCLUDED.db_name, anmeldebereich = EXCLUDED.anmeldebereich,
                db_user = EXCLUDED.db_user, aktiv = true;""",
                    (kennung, name, db_host, db_port, db_name, anmeldebereich, user if passwort else None))
    conn.close()
    print(f"Mandant {kennung} ({name}) → {db_name}@{db_host}:{db_port} als {user}")


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="pachtserver.verwaltung", description=__doc__.split("\n\n")[0])
    unter = p.add_subparsers(dest="befehl", required=True)
    unter.add_parser("steuerung-einrichten")
    unter.add_parser("app-benutzer-einrichten")
    m = unter.add_parser("mandant-anlegen")
    m.add_argument("--kennung", required=True)
    m.add_argument("--name", required=True)
    m.add_argument("--db-host", required=True)
    m.add_argument("--db-port", type=int, default=5432)
    m.add_argument("--db-name", required=True)
    m.add_argument("--anmeldebereich")
    m.add_argument("--connect-einschraenken", action="store_true",
                   help="CONNECT auf die Datenbank nicht mehr für PUBLIC (QGIS-Arbeitsplätze danach einzeln freigeben)")
    d = unter.add_parser("datenbank-anlegen", help="leere Datenbank mit Basisschema für eine neue Kommune")
    d.add_argument("--db-host", required=True)
    d.add_argument("--db-port", type=int, default=5432)
    d.add_argument("--db-name", required=True)
    d.add_argument("--testmandant", metavar="KENNUNG",
                   help="Testmandant (z. B. Penetrationstest): mit erfundenen Demodaten, als Testdatenbank gekennzeichnet")
    e = unter.add_parser("mandant-entfernen", help="Mandant austragen; Testmandanten auf Wunsch samt Datenbank löschen")
    e.add_argument("--kennung", required=True)
    e.add_argument("--testdatenbank-loeschen", action="store_true",
                   help="auch Datenbank und technischen Benutzer löschen (nur Testmandanten)")
    vb = unter.add_parser("vorgaenge-bereinigen",
                          help="Bankverbindung und Kontaktdaten aus älteren Vorgangseinträgen entfernen (Core #11)")
    vb.add_argument("--kennung", required=True, help="Kennung der Kommune")
    ps = unter.add_parser("pseudonymisieren",
                          help="Name und Anschrift gelöschter Pächter nach Ablauf der Frist pseudonymisieren (Core #11)")
    ps.add_argument("--kennung", required=True, help="Kennung der Kommune")
    ps.add_argument("--probelauf", action="store_true", help="nur auflisten, nichts ändern")
    ps.add_argument("--frist", type=int, metavar="JAHRE", help="Frist in Jahren ab der Löschung vorher ändern (Vorgabe 10)")
    b = unter.add_parser("bindung-loesen", help="Benutzernamen von seiner Konto-ID lösen (Konto neu angelegt)")
    b.add_argument("--kennung", required=True, help="Kennung der Kommune")
    b.add_argument("--person", required=True, help="Benutzername im Anmeldedienst")
    unter.add_parser("einrichten-demo", help="Steuerdatenbank, technischer Benutzer und Mandant Musterstadt")
    a = p.parse_args(argv)
    if a.befehl == "steuerung-einrichten":
        steuerung_einrichten()
    elif a.befehl == "app-benutzer-einrichten":
        app_benutzer_einrichten()
    elif a.befehl == "datenbank-anlegen":
        datenbank_anlegen(a.db_host, a.db_port, a.db_name, a.testmandant)
    elif a.befehl == "mandant-entfernen":
        mandant_entfernen(a.kennung, a.testdatenbank_loeschen)
    elif a.befehl == "vorgaenge-bereinigen":
        vorgaenge_bereinigen(a.kennung)
    elif a.befehl == "pseudonymisieren":
        pseudonymisieren(a.kennung, a.probelauf, a.frist)
    elif a.befehl == "bindung-loesen":
        bindung_loesen(a.kennung, a.person)
    elif a.befehl == "mandant-anlegen":
        mandant_anlegen(a.kennung, a.name, a.db_host, a.db_port, a.db_name, a.anmeldebereich, a.connect_einschraenken)
    else:
        steuerung_einrichten()
        app_benutzer_einrichten()
        mandant_anlegen("musterstadt", "Musterstadt", _env("PACHT_STEUER_HOST"),
                        int(_env("PACHT_STEUER_PORT", "5432")), "kommunal_pacht", anmeldebereich="musterstadt",
                        connect_einschraenken=True)
        demo_smtp("musterstadt")


def demo_smtp(kennung: str) -> None:
    """Demo: E-Mail-Versand des Pächter-Pakets (#371) an den Test-Mailserver (PACHT_DEMO_SMTP_HOST, z. B. Mailpit im
    Compose) – nimmt alle Nachrichten an, stellt keine zu. Ohne die Variable bleibt der Versand aus."""
    host = os.environ.get("PACHT_DEMO_SMTP_HOST", "")
    if not host:
        return
    smtp = {"host": host, "port": int(os.environ.get("PACHT_DEMO_SMTP_PORT", "1025")),
            "absender": "pachtverwaltung@musterstadt.invalid", "absender_name": "Gemeinde Musterstadt"}
    s_host, s_port, s_db = _steuer_ort()
    conn = _admin(s_host, s_port, s_db)
    with conn.cursor() as cur:
        cur.execute("UPDATE mandant SET einstellungen = einstellungen || jsonb_build_object('smtp', %s::jsonb) "
                    "WHERE kennung = %s;", (json.dumps(smtp), kennung))
    conn.close()


if __name__ == "__main__":
    main()
