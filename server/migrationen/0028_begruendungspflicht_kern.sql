-- Begründungspflicht wie im Kern (Pachtverwaltung-QGIS #463, Kern: pachtkern/schema/init/22_vorgang.sql): dieselbe
-- Funktion wie dort bzw. in der Laufzeit-DDL des Kerns; die Versionsmarke ist deren neuer Stand.
-- Bisher (0006, 0013) galt die Pflicht nur für Quellen „Web …“. Jetzt gilt sie für Aktionen aus den Anwendungen:
-- Quellen „Web …“ und Verbindungen des Plugins (application_name „Kommunale Pachtverwaltung“). Ausgenommen sind
-- Geometrie- und Systemaktionen (Zuschnitt, ALKIS-Fortführung, Altbestand, technische Einträge), Importe (Quelle mit
-- „Import“), Kartenbearbeitung in QGIS und Skripte mit eigener Verbindung sowie – wie bisher – der Pflegemodus für
-- Eigentümer und pacht_bestand.

CREATE OR REPLACE FUNCTION pacht.fn_vorgang_aktion_begruendung()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    v_bezeichnung TEXT;
    v_quelle TEXT := COALESCE(NEW.quelle, '');
BEGIN
    IF NULLIF(btrim(COALESCE(NEW.grund, '')), '') IS NOT NULL
       OR NEW.ebene = 'TECHNISCH'
       OR NEW.aktion IN ('PACHTFLAECHE_GEOMETRIE', 'KATASTER_FORTFUEHRUNG', 'ALTBESTAND')
       OR v_quelle = 'Altbestand' OR v_quelle ILIKE '%Import%'
       OR NOT (v_quelle LIKE 'Web%'
               OR COALESCE(current_setting('application_name', true), '') = 'Kommunale Pachtverwaltung') THEN
        RETURN NEW;
    END IF;
    IF COALESCE(current_setting('pacht.vorgang_pflege', true), '') = 'an' AND pacht.fn_protokoll_pflege_erlaubt() THEN
        RETURN NEW;
    END IF;
    SELECT bezeichnung INTO v_bezeichnung FROM pacht.vorgang_aktionsart
    WHERE code = NEW.aktion AND begruendung = 'PFLICHT';
    IF FOUND THEN
        RAISE EXCEPTION 'Für „%“ ist eine Begründung vorgeschrieben.', v_bezeichnung
            USING ERRCODE = 'PB001', DETAIL = NEW.aktion, HINT = v_bezeichnung;
    END IF;
    RETURN NEW;
END $$;

DROP TRIGGER IF EXISTS trg_vorgang_aktion_begruendung ON pacht.vorgang_aktion;
CREATE TRIGGER trg_vorgang_aktion_begruendung BEFORE INSERT ON pacht.vorgang_aktion
    FOR EACH ROW EXECUTE FUNCTION pacht.fn_vorgang_aktion_begruendung();

INSERT INTO pacht.einstellung (schluessel, wert) VALUES ('schema.vorgang', 'f3fd6a8b2850c36e')
ON CONFLICT (schluessel) DO UPDATE SET wert = EXCLUDED.wert, aktualisiert_am = now();
