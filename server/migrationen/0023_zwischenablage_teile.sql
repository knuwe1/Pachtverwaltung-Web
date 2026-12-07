-- Große Dateien in der Zwischenablage (Sicherung, NAS-Import, Lagepläne als ZIP): in Teilen statt als ein Wert.
-- psycopg2 schickt bytea als Hex-Text; ab 256 MB wird der Text länger als 512 MB und PostgreSQL bricht mit
-- „invalid memory alloc request size 1073741824“ ab (ein Wert höchstens 1 GB, beim Lesen gilt dasselbe).
-- Neue große Dateien stehen deshalb in pacht_job.datei_teil (je Teil 16 MB); pacht_job.datei.inhalt ist dann leer.
ALTER TABLE pacht_job.datei ALTER COLUMN inhalt DROP NOT NULL;

CREATE TABLE IF NOT EXISTS pacht_job.datei_teil (
    datei_id    INTEGER NOT NULL REFERENCES pacht_job.datei (id) ON DELETE CASCADE,
    nr          INTEGER NOT NULL,
    inhalt      BYTEA NOT NULL,
    PRIMARY KEY (datei_id, nr)
);
GRANT SELECT, INSERT, DELETE ON pacht_job.datei_teil TO pacht_arbeitsplatz;

COMMENT ON TABLE pacht_job.datei_teil IS
'Inhalt großer Dateien der Zwischenablage in Teilen von 16 MB; wird mit der Zeile in pacht_job.datei gelöscht.';
