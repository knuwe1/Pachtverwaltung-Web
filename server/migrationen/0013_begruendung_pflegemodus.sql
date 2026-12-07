-- Wiederherstellung einer Sicherung (#367): Die Vorgänge kommen 1:1 aus der Sicherung zurück. Darunter können ältere
-- Einträge aus der Web-Anwendung ohne Grund sein, deren Aktion erst später im Aktionskatalog begründungspflichtig
-- wurde. Die Begründungspflicht (0006) gilt für neue Einträge, nicht für die zurückgeschriebene Geschichte – sonst
-- ließe sich eine korrekte Sicherung nicht einspielen.
-- Ausnahme deshalb nur im Pflegemodus der Vorgänge und nur für den Eigentümer bzw. die Rolle pacht_bestand – dieselbe
-- Bedingung wie in pacht.fn_vorgang_schutz.
CREATE OR REPLACE FUNCTION pacht.fn_vorgang_aktion_begruendung()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    v_bezeichnung text;
BEGIN
    IF COALESCE(current_setting('pacht.vorgang_pflege', true), '') = 'an' THEN
        IF pg_has_role(current_user, (SELECT relowner FROM pg_class WHERE oid = TG_RELID), 'MEMBER') THEN
            RETURN NEW;
        END IF;
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'pacht_bestand') THEN
            IF pg_has_role(current_user, 'pacht_bestand', 'MEMBER') THEN
                RETURN NEW;
            END IF;
        END IF;
    END IF;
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
