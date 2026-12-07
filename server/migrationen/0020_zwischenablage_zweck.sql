-- Zwischenablage (pacht_job.datei): Zweck je Datei (Web #9). Der Vertragsscan liest, ordnet zu und verwirft nur
-- eigene Dateien mit Zweck „vertragsscan“ – nicht Sicherungen, Pächter-Pakete oder Importe anderer Benutzer.
ALTER TABLE pacht_job.datei ADD COLUMN IF NOT EXISTS zweck VARCHAR(40);

COMMENT ON COLUMN pacht_job.datei.zweck IS 'Wofür die Datei hochgeladen bzw. erzeugt wurde (z. B. vertragsscan); leer bei älteren Einträgen';
