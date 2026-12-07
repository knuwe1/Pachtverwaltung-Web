-- Außendienst (Phase 5, #399): Erfassungen vom Gerät und ihre Fotos. Draußen wird erfasst, nicht der Bestand geändert:
-- Feststellungen (Text, Kategorie, Bezug, Punkt), Flächenvorschläge, abgehakte Einträge von Aufgaben, Notizen. Das
-- Gerät speichert sie verschlüsselt; beim Abgleich (#400) kommen sie hierher und das Büro übernimmt sie. Fotos werden
-- Dokumente am Außendienst-Auftrag. `kennung` ist die Kennung vom Gerät (UUID), damit ein wiederholter Abgleich nichts
-- doppelt anlegt. Nur ergänzend; das Plugin kennt die Tabellen nicht.
CREATE TABLE IF NOT EXISTS pacht.aussendienst_erfassung (
    id               SERIAL PRIMARY KEY,
    kennung          UUID NOT NULL UNIQUE,
    auftrag_id       INTEGER NOT NULL REFERENCES pacht.aussendienst_auftrag (id) ON DELETE CASCADE,
    paket_id         INTEGER REFERENCES pacht.aussendienst_paket (id) ON DELETE SET NULL,
    art              TEXT NOT NULL CHECK (art IN ('feststellung', 'flaeche', 'aufgabe_objekt', 'aufgabe', 'notiz')),
    kategorie        TEXT NOT NULL DEFAULT '',
    text             TEXT NOT NULL DEFAULT '',
    vertrag_id       INTEGER,
    pacht_flaeche_id INTEGER,
    alkis_gml_id     TEXT,
    aufgabe_id       INTEGER,
    aufgabe_objekt_id INTEGER,
    erledigt         BOOLEAN,
    geom             geometry(Geometry, 25832),
    genauigkeit_m    NUMERIC,
    erfasst_am       TIMESTAMPTZ NOT NULL,
    erfasst_kennung  TEXT NOT NULL,
    erfasst_name     TEXT NOT NULL,
    geraet           TEXT NOT NULL DEFAULT '',
    status           TEXT NOT NULL DEFAULT 'neu' CHECK (status IN ('neu', 'uebernommen', 'verworfen')),
    erledigt_am      TIMESTAMPTZ,
    erledigt_von     TEXT,
    ergebnis         TEXT,
    eingegangen_am   TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS aussendienst_erfassung_auftrag ON pacht.aussendienst_erfassung (auftrag_id, status);
CREATE INDEX IF NOT EXISTS aussendienst_erfassung_geom ON pacht.aussendienst_erfassung USING gist (geom);
COMMENT ON TABLE pacht.aussendienst_erfassung IS 'Erfassungen aus dem Außendienst, bis das Büro sie übernimmt (#399, #400)';
COMMENT ON COLUMN pacht.aussendienst_erfassung.erfasst_am IS 'Zeit auf dem Gerät; Vorgänge entstehen beim Abgleich mit Serverzeit';

CREATE TABLE IF NOT EXISTS pacht.aussendienst_foto (
    id            SERIAL PRIMARY KEY,
    kennung       UUID NOT NULL UNIQUE,
    erfassung_id  INTEGER NOT NULL REFERENCES pacht.aussendienst_erfassung (id) ON DELETE CASCADE,
    auftrag_id    INTEGER NOT NULL REFERENCES pacht.aussendienst_auftrag (id) ON DELETE CASCADE,
    dateiname     TEXT NOT NULL,
    mime_type     TEXT NOT NULL DEFAULT 'image/jpeg',
    inhalt        BYTEA NOT NULL,
    groesse_bytes BIGINT NOT NULL DEFAULT 0,
    aufgenommen_am TIMESTAMPTZ,
    geom          geometry(Point, 25832),
    angelegt_am   TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS aussendienst_foto_erfassung ON pacht.aussendienst_foto (erfassung_id);
COMMENT ON TABLE pacht.aussendienst_foto IS 'Fotos des Außendienstes – Dokumente am Außendienst-Auftrag (#399)';

GRANT SELECT, INSERT, UPDATE, DELETE ON pacht.aussendienst_erfassung, pacht.aussendienst_foto TO pacht_arbeitsplatz;
GRANT USAGE, SELECT ON SEQUENCE pacht.aussendienst_erfassung_id_seq, pacht.aussendienst_foto_id_seq TO pacht_arbeitsplatz;
