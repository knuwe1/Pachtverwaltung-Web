-- Außendienst (Phase 5, #398): Außendienst-Aufträge und ihre Pakete für die Arbeit ohne Netz.
-- Ein Auftrag (Titel, Termin, zuständige Person) wählt ein Gebiet, Verträge oder eine Aufgabenliste; der Server packt
-- daraus ein Paket (Sachdaten, Flächen, Kartenkacheln, Dokumente), das ein Tablet einmal herunterlädt. Das Paket liegt
-- bis dahin in Blöcken auf dem Server und wird nach dem Herunterladen, beim Widerruf oder beim Ablauf gelöscht.
-- Erfassungen (#399) und Fotos hängen später am Auftrag. Nur ergänzend; das Plugin kennt die Tabellen nicht.
CREATE TABLE IF NOT EXISTS pacht.aussendienst_auftrag (
    id                 SERIAL PRIMARY KEY,
    titel              TEXT NOT NULL,
    termin             DATE,
    zustaendig_kennung TEXT NOT NULL,
    zustaendig_name    TEXT NOT NULL,
    art                TEXT NOT NULL CHECK (art IN ('gebiet', 'vertraege', 'aufgabe')),
    auswahl            JSONB NOT NULL DEFAULT '{}'::jsonb,
    hintergrund        TEXT NOT NULL DEFAULT '',
    weitere_dokumente  BOOLEAN NOT NULL DEFAULT false,
    status             TEXT NOT NULL DEFAULT 'offen' CHECK (status IN ('offen', 'erledigt')),
    angelegt_kennung   TEXT NOT NULL,
    akteur             TEXT NOT NULL,
    angelegt_am        TIMESTAMPTZ NOT NULL DEFAULT now(),
    geaendert_am       TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS aussendienst_auftrag_zustaendig ON pacht.aussendienst_auftrag (zustaendig_kennung, status);
COMMENT ON TABLE pacht.aussendienst_auftrag IS 'Außendienst-Aufträge: Auswahl für ein Paket ohne Netz (Web-Anwendung, #398)';

CREATE TABLE IF NOT EXISTS pacht.aussendienst_paket (
    id                SERIAL PRIMARY KEY,
    auftrag_id        INTEGER NOT NULL REFERENCES pacht.aussendienst_auftrag (id) ON DELETE CASCADE,
    job_id            INTEGER,
    status            TEXT NOT NULL DEFAULT 'packt'
                      CHECK (status IN ('packt', 'fertig', 'auf_geraet', 'widerrufen', 'fehler')),
    stand             TIMESTAMPTZ,
    gueltig_bis       TIMESTAMPTZ NOT NULL,
    groesse           BIGINT NOT NULL DEFAULT 0,
    inhalt            JSONB NOT NULL DEFAULT '{}'::jsonb,
    geraet            TEXT NOT NULL DEFAULT '',
    heruntergeladen_am TIMESTAMPTZ,
    widerrufen_am     TIMESTAMPTZ,
    widerrufen_von    TEXT,
    angelegt_kennung  TEXT NOT NULL,
    angelegt_am       TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS aussendienst_paket_auftrag ON pacht.aussendienst_paket (auftrag_id);
COMMENT ON TABLE pacht.aussendienst_paket IS 'Pakete der Außendienst-Aufträge: Stand, Ablauf, Widerruf (#398)';
COMMENT ON COLUMN pacht.aussendienst_paket.inhalt IS 'Kennzahlen des Pakets (Verträge, Kacheln, Dokumente, Fläche)';

CREATE TABLE IF NOT EXISTS pacht.aussendienst_paket_block (
    paket_id INTEGER NOT NULL REFERENCES pacht.aussendienst_paket (id) ON DELETE CASCADE,
    nr       INTEGER NOT NULL,
    inhalt   BYTEA NOT NULL,
    PRIMARY KEY (paket_id, nr)
);
COMMENT ON TABLE pacht.aussendienst_paket_block IS 'Inhalt eines Pakets in Blöcken bis zum Herunterladen (#398)';

GRANT SELECT, INSERT, UPDATE, DELETE ON pacht.aussendienst_auftrag, pacht.aussendienst_paket,
    pacht.aussendienst_paket_block TO pacht_arbeitsplatz;
GRANT USAGE, SELECT ON SEQUENCE pacht.aussendienst_auftrag_id_seq, pacht.aussendienst_paket_id_seq TO pacht_arbeitsplatz;
