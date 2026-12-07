-- Zwischenablage für Dateien von Hintergrundaufgaben (Phase 2.8, #309): Ein hochgeladener Vertragsscan wartet hier,
-- bis die Texterkennung (Worker) ihn gelesen und die Person das Ergebnis übernommen oder verworfen hat. Danach wird
-- die Zeile gelöscht; was liegen bleibt, räumt der Worker nach 7 Tagen auf. Der Text der Erkennung bleibt bis zur
-- Übernahme hier und wandert dann in die Volltextsuche (pacht.dokument_text).
CREATE TABLE IF NOT EXISTS pacht_job.datei (
    id                  SERIAL PRIMARY KEY,
    dateiname           VARCHAR(255) NOT NULL,
    inhalt              BYTEA NOT NULL,
    groesse             INTEGER NOT NULL,
    text                TEXT,
    ergebnis            JSONB,
    angelegt_kennung    VARCHAR(100) NOT NULL,
    angelegt_am         TIMESTAMPTZ NOT NULL DEFAULT now()
);
GRANT SELECT, INSERT, UPDATE, DELETE ON pacht_job.datei TO pacht_arbeitsplatz;
GRANT USAGE, SELECT ON SEQUENCE pacht_job.datei_id_seq TO pacht_arbeitsplatz;

COMMENT ON TABLE pacht_job.datei IS
'Zwischenablage hochgeladener Dateien für Hintergrundaufgaben (Vertragsscan); wird nach Übernahme bzw. 7 Tagen gelöscht.';
