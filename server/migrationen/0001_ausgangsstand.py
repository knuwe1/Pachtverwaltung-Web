"""
Ausgangsstand (#271): das Schema, wie es das Plugin heute hat.

- Leere Datenbank: die Init-Skripte aus db/init – ohne die Demodaten (06_seed_demo_data.sql).
- Danach in jedem Fall die Laufzeit-DDL der Fachdienste über scripts/db_update.py, dieselbe Routine wie
  `make db-update`. Sie setzt auch die Versionsmarken, an denen das Plugin das Schema als aktuell erkennt.

Bestehende Datenbanken (aus db/init oder durch das Plugin gewachsen) werden dabei nur ergänzt; alle Schritte sind
wiederholbar. Diese Datei ist der einzige Python-Schritt – alle weiteren Migrationen sind reines SQL.
"""
import importlib.util

#: nur in Demo-Umgebungen gewollt
OHNE = {"06_seed_demo_data.sql"}


def ausfuehren(config, conn, repo):
    with conn.cursor() as cur:
        cur.execute("SELECT to_regclass('pacht.vertrag') IS NOT NULL;")
        vorhanden = cur.fetchone()[0]
        if not vorhanden:
            for skript in sorted((repo / "db" / "init").glob("*.sql")):
                if skript.name not in OHNE:
                    cur.execute(skript.read_text(encoding="utf-8"))
    conn.commit()  # die Laufzeit-DDL arbeitet über eigene Verbindungen und muss das Schema sehen

    spec = importlib.util.spec_from_file_location("db_update", repo / "scripts" / "db_update.py")
    db_update = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(db_update)
    cfg = db_update.DbConfig(host=config.host, port=config.port, database=config.database, user=config.user,
                             password=config.password)
    db_update.update(db_update.DatabaseManager(cfg), rechte=True)
