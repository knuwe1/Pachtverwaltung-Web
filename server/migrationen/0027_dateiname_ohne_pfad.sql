-- Dateiname der Dokumente ohne Pfadanteil (Pachtverwaltung-Core #7): derselbe CHECK wie in
-- kern/pachtkern/schema/init/07_dokumente_stammdaten.sql bzw. der Laufzeit-DDL des Kerns; die Versionsmarke ist deren
-- neuer Stand. NOT VALID: gilt für neue und geänderte Dokumente, ältere Zeilen bleiben unberührt.

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'dokument_dateiname_ohne_pfad'
                   AND conrelid = 'pacht.dokument'::regclass) THEN
        ALTER TABLE pacht.dokument ADD CONSTRAINT dokument_dateiname_ohne_pfad
            CHECK (strpos(dateiname, '/') = 0 AND strpos(dateiname, chr(92)) = 0 AND dateiname NOT IN ('.', '..'))
            NOT VALID;
    END IF;
END $$;

INSERT INTO pacht.einstellung (schluessel, wert) VALUES ('schema.dokumente', '31c50d951faeaf87')
ON CONFLICT (schluessel) DO UPDATE SET wert = EXCLUDED.wert, aktualisiert_am = now();
