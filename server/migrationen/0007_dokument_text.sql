-- Volltextsuche in Dokumenten (Phase 2.7, #308): Text je Dokument – aus der Textebene von PDFs, später aus der
-- Texterkennung von Scans (#309). Abgeleitete Daten: Sie lassen sich jederzeit neu erzeugen (Hintergrundaufgabe
-- „Dokumente für die Suche erschließen“) und gehören deshalb nicht in die GeoPackage-Sicherung des Plugins.
-- Wird ein Dokument gelöscht (auch im Plugin), entfällt sein Text mit.
CREATE TABLE IF NOT EXISTS pacht.dokument_text (
    dokument_id     INTEGER PRIMARY KEY REFERENCES pacht.dokument(id) ON DELETE CASCADE,
    text            TEXT NOT NULL,
    quelle          VARCHAR(20) NOT NULL CHECK (quelle IN ('TEXTEBENE', 'TEXTERKENNUNG')),
    seiten          INTEGER,
    erkannt_am      TIMESTAMPTZ NOT NULL DEFAULT now(),
    suchvektor      TSVECTOR GENERATED ALWAYS AS (to_tsvector('german', text)) STORED
);
CREATE INDEX IF NOT EXISTS idx_dokument_text_suche ON pacht.dokument_text USING GIN (suchvektor);

COMMENT ON TABLE pacht.dokument_text IS
'Erkannter Text der Dokumente für die Volltextsuche (Web-Anwendung, #308); abgeleitet, jederzeit neu erzeugbar.';
