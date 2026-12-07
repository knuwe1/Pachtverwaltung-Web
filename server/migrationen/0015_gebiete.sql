-- Gebiete für die räumliche Abfrage (Phase 4.7, #373): aus Datei (GeoJSON, GeoPackage, Shape), WFS oder gezeichnet.
-- Ein Gebiet besteht aus Teilen mit Namen (z. B. die einzelnen Wasserschutzgebiete) – das Ergebnis nennt je Pachtlos
-- die betroffenen Teile. „gespeichert“ = von der Fachadministration für alle gespeichert (auch für Ansichten);
-- sonst nur für die laufende Abfrage der Person (wird nach einem Tag entfernt). Nur ergänzend; das Plugin kennt die
-- Tabellen nicht und braucht sie nicht.
CREATE TABLE IF NOT EXISTS pacht.gebiet (
    id               SERIAL PRIMARY KEY,
    name             TEXT NOT NULL,
    beschreibung     TEXT NOT NULL DEFAULT '',
    quelle           TEXT NOT NULL DEFAULT '',
    gespeichert      BOOLEAN NOT NULL DEFAULT false,
    angelegt_kennung TEXT NOT NULL,
    akteur           TEXT NOT NULL,
    angelegt_am      TIMESTAMPTZ NOT NULL DEFAULT now(),
    geaendert_am     TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS gebiet_name_gespeichert ON pacht.gebiet (lower(name)) WHERE gespeichert;
COMMENT ON TABLE pacht.gebiet IS 'Gebiete der räumlichen Abfrage; gespeichert = für alle (Web-Anwendung, #373)';

CREATE TABLE IF NOT EXISTS pacht.gebiet_teil (
    id        SERIAL PRIMARY KEY,
    gebiet_id INTEGER NOT NULL REFERENCES pacht.gebiet (id) ON DELETE CASCADE,
    nr        INTEGER NOT NULL,
    name      TEXT NOT NULL,
    geom      geometry(Geometry, 25832) NOT NULL
);
CREATE INDEX IF NOT EXISTS gebiet_teil_gebiet ON pacht.gebiet_teil (gebiet_id);
CREATE INDEX IF NOT EXISTS gebiet_teil_geom ON pacht.gebiet_teil USING gist (geom);
COMMENT ON TABLE pacht.gebiet_teil IS 'Teile (Objekte) eines Gebiets in EPSG:25832, Polygone, Linien oder Punkte (#373)';

GRANT SELECT, INSERT, UPDATE, DELETE ON pacht.gebiet, pacht.gebiet_teil TO pacht_arbeitsplatz;
GRANT USAGE, SELECT ON SEQUENCE pacht.gebiet_id_seq, pacht.gebiet_teil_id_seq TO pacht_arbeitsplatz;
