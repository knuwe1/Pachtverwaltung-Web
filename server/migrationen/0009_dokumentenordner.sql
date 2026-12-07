-- Dokumentenordner im Web (Phase 2.8, #309): Ein hochgeladener Ordner (einzelne Dateien oder ZIP) liegt als „Stapel“
-- in der Zwischenablage, bis die Hintergrundaufgaben „Dokumentenordner prüfen“ und „… ausführen“ ihn verarbeitet
-- haben. Abgelegte Dateien werden gelöscht, liegengebliebene räumt der Worker nach 7 Tagen auf.
ALTER TABLE pacht_job.datei ADD COLUMN IF NOT EXISTS stapel VARCHAR(40);
ALTER TABLE pacht_job.datei ADD COLUMN IF NOT EXISTS relativ VARCHAR(1000);
ALTER TABLE pacht_job.datei ADD COLUMN IF NOT EXISTS geaendert_am TIMESTAMPTZ;
CREATE INDEX IF NOT EXISTS datei_stapel_idx ON pacht_job.datei (stapel) WHERE stapel IS NOT NULL;

COMMENT ON COLUMN pacht_job.datei.stapel IS 'Kennung eines hochgeladenen Dokumentenordners (mehrere Dateien), sonst leer';
COMMENT ON COLUMN pacht_job.datei.relativ IS 'Pfad der Datei im hochgeladenen Ordner (Unterordner/Name.pdf)';
COMMENT ON COLUMN pacht_job.datei.geaendert_am IS 'Änderungsdatum der Datei beim Hochladen (Dokumentdatum, wenn keines erkannt wird)';
