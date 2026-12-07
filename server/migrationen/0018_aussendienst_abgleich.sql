-- Außendienst (Phase 5, #400): Abgleich und Übernahme. Zur Erfassung kommen die Zahl der Fotos, die das Gerät noch
-- schickt (Eingang zeigt unvollständige), und beim Flächenvorschlag der Umriss des Loses zum Stand des Pakets – für
-- den Vergleich „Paketstand – heute – Vorschlag“. Aktionen der Vorgangsakte für den Außendienst (falls die Vorgänge
-- eingerichtet sind). Nur ergänzend; das Plugin kennt die Spalten nicht.
ALTER TABLE pacht.aussendienst_erfassung ADD COLUMN IF NOT EXISTS fotos_erwartet INTEGER NOT NULL DEFAULT 0;
ALTER TABLE pacht.aussendienst_erfassung ADD COLUMN IF NOT EXISTS geom_paket geometry(Geometry, 25832);
ALTER TABLE pacht.aussendienst_erfassung ADD COLUMN IF NOT EXISTS hinweis TEXT;
COMMENT ON COLUMN pacht.aussendienst_erfassung.geom_paket IS 'Umriss des Loses zum Stand des Pakets (Flächenvorschlag)';
COMMENT ON COLUMN pacht.aussendienst_erfassung.hinweis IS 'Konflikt beim Abgleich (z. B. Aufgabeneintrag inzwischen geändert)';

DO $$
BEGIN
    IF to_regclass('pacht.vorgang_aktionsart') IS NOT NULL THEN
        INSERT INTO pacht.vorgang_aktionsart (code, bezeichnung, ebene, begruendung, sortierung) VALUES
            ('AUSSENDIENST_ERFASST', 'Im Außendienst erfasst', 'FACHLICH', 'OPTIONAL', 74),
            ('AUSSENDIENST_UEBERNOMMEN', 'Erfassung aus dem Außendienst übernommen', 'FACHLICH', 'OPTIONAL', 75),
            ('AUSSENDIENST_VERWORFEN', 'Erfassung aus dem Außendienst verworfen', 'FACHLICH', 'OPTIONAL', 76),
            ('AUSSENDIENST_VERMERK', 'Vermerk aus dem Außendienst', 'FACHLICH', 'OPTIONAL', 77)
        ON CONFLICT (code) DO NOTHING;
    END IF;
END $$;
