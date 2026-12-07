-- Begründungspflicht auf dem Server (Konzept Kap. 6, Phase 2.1, #302).
-- Bisher fragt nur der Dialog im Plugin nach der Begründung. Jetzt lehnt die Datenbank Einträge im Vorgangsjournal
-- ab, deren Aktion laut Katalog (pacht.vorgang_aktionsart.begruendung = 'PFLICHT') eine Begründung verlangt, wenn
-- keine angegeben ist. Im Parallelbetrieb gilt das nur für Quellen der Web-Anwendung („Web …“); das Plugin fragt
-- weiter selbst. Nach der Ablösung (Phase 6) wird die Bedingung auf alle Quellen erweitert.
-- Die API erkennt den Fehlercode PB001 und fragt in der Oberfläche nach der Begründung.
CREATE OR REPLACE FUNCTION pacht.fn_vorgang_aktion_begruendung()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    v_bezeichnung text;
BEGIN
    IF COALESCE(NEW.quelle, '') LIKE 'Web%' AND NULLIF(btrim(COALESCE(NEW.grund, '')), '') IS NULL THEN
        SELECT bezeichnung INTO v_bezeichnung FROM pacht.vorgang_aktionsart
         WHERE code = NEW.aktion AND begruendung = 'PFLICHT';
        IF FOUND THEN
            RAISE EXCEPTION 'Für „%“ ist eine Begründung vorgeschrieben.', v_bezeichnung
                USING ERRCODE = 'PB001', DETAIL = NEW.aktion, HINT = v_bezeichnung;
        END IF;
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_vorgang_aktion_begruendung ON pacht.vorgang_aktion;
CREATE TRIGGER trg_vorgang_aktion_begruendung BEFORE INSERT ON pacht.vorgang_aktion
    FOR EACH ROW EXECUTE FUNCTION pacht.fn_vorgang_aktion_begruendung();
