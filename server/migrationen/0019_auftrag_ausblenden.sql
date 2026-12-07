-- Hintergrundaufgaben (#415): Meldungen auf der Startseite lassen sich ausblenden, sobald sie gesehen sind. Nur der
-- Zeitpunkt wird festgehalten; der Auftrag und sein Ergebnis bleiben (z. B. für die Liste der Sicherungen).
-- Nur ergänzend; das Schema pacht_job gehört allein der Web-Anwendung.
ALTER TABLE pacht_job.auftrag ADD COLUMN IF NOT EXISTS ausgeblendet_am timestamptz;
COMMENT ON COLUMN pacht_job.auftrag.ausgeblendet_am IS 'Meldung auf der Startseite ausgeblendet (NULL: sichtbar)';
