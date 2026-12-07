-- Hintergrundaufgaben der Web-Anwendung (Konzept Kap. 10, #272): Warteschlange je Kommune in ihrer eigenen
-- Datenbank – Aufträge und Ergebnisse bleiben bei den Daten der Kommune. Eigenes Schema, vom Plugin unbemerkt.
CREATE SCHEMA IF NOT EXISTS pacht_job;

CREATE TABLE IF NOT EXISTS pacht_job.auftrag (
    id                  bigserial PRIMARY KEY,
    art                 text NOT NULL,
    parameter           jsonb NOT NULL DEFAULT '{}'::jsonb,
    status              text NOT NULL DEFAULT 'wartend'
                        CHECK (status IN ('wartend', 'laeuft', 'fertig', 'fehler', 'abgebrochen')),
    fortschritt_i       integer NOT NULL DEFAULT 0,
    fortschritt_n       integer NOT NULL DEFAULT 0,
    fortschritt_text    text NOT NULL DEFAULT '',
    ergebnis            jsonb,
    fehler              text,
    abbrechen           boolean NOT NULL DEFAULT false,
    -- wer den Auftrag erteilt hat: Kennung und Akteur wie in den Vorgängen, Rollen für die Ausführung
    angelegt_kennung    text NOT NULL,
    angelegt_akteur     text NOT NULL,
    angelegt_rollen     text[] NOT NULL DEFAULT '{}',
    angelegt_am         timestamptz NOT NULL DEFAULT now(),
    begonnen_am         timestamptz,
    beendet_am          timestamptz,
    worker              text,
    herzschlag          timestamptz
);
CREATE INDEX IF NOT EXISTS idx_auftrag_wartend ON pacht_job.auftrag (id) WHERE status = 'wartend';
CREATE INDEX IF NOT EXISTS idx_auftrag_kennung ON pacht_job.auftrag (angelegt_kennung, id DESC);
COMMENT ON TABLE pacht_job.auftrag IS 'Hintergrundaufgaben der Web-Anwendung (Warteschlange, Fortschritt, Ergebnis)';

GRANT USAGE ON SCHEMA pacht_job TO pacht_arbeitsplatz;
GRANT SELECT, INSERT, UPDATE ON pacht_job.auftrag TO pacht_arbeitsplatz;
GRANT USAGE, SELECT ON SEQUENCE pacht_job.auftrag_id_seq TO pacht_arbeitsplatz;
