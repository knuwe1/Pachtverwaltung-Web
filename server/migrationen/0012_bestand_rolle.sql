-- Wiederherstellung einer Sicherung im Web (#367): Rolle pacht_bestand für Bestandsaufgaben des Workers – Tabellen
-- leeren und die Vorgänge aus der Sicherung schreiben, ohne Schemarechte. Nur der Worker meldet sich damit an
-- (PACHT_BESTAND_DB_USER), nur für Aufträge mit dem Recht „bestand_verwalten“; die API kennt den Zugang nicht.
-- Die Rechte auf die Tabellen vergibt migration._rechte_erneuern (bei jeder Migration, auch für neue Tabellen).
-- Dieselbe Schutzfunktion steht in db/init/22_vorgang.sql und in der Laufzeit-DDL des Plugins (core/vorgang.py); die
-- Versionsmarke ist deren neuer Stand.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'pacht_bestand') THEN
        CREATE ROLE pacht_bestand NOLOGIN;
    END IF;
END $$;
COMMENT ON ROLE pacht_bestand IS
    'Kommunale Pachtverwaltung: Bestandsaufgaben der Web-Anwendung (Sicherung wiederherstellen, Importe ersetzen).';

-- Nur anfügen: Ändern und Löschen von Aktionen bzw. Vorgängen nur im Pflegemodus des Tabelleneigentümers bzw. der
-- Rolle pacht_bestand (Wiederherstellung einer Sicherung durch die Web-Anwendung, ohne Schemarechte, #367)
CREATE OR REPLACE FUNCTION pacht.fn_vorgang_schutz() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF COALESCE(current_setting('pacht.vorgang_pflege', true), '') = 'an' THEN
        IF pg_has_role(current_user, (SELECT relowner FROM pg_class WHERE oid = TG_RELID), 'MEMBER') THEN
            RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
        END IF;
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'pacht_bestand') THEN
            IF pg_has_role(current_user, 'pacht_bestand', 'MEMBER') THEN
                RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
            END IF;
        END IF;
    END IF;
    IF TG_TABLE_NAME = 'vorgang' AND TG_OP = 'UPDATE' THEN  -- (PL/pgSQL wertet UND nicht verkürzt aus)
        IF NEW.id = OLD.id AND NEW.objekt_art = OLD.objekt_art AND NEW.objekt_schluessel = OLD.objekt_schluessel
           AND (NEW.vorgangsnummer IS NOT DISTINCT FROM OLD.vorgangsnummer OR OLD.vorgangsnummer IS NULL)
           AND NEW.eroeffnet_am = OLD.eroeffnet_am THEN
            RETURN NEW;  -- Nummer (einmalig), Bezeichnung und Abschluss dürfen sich ändern
        END IF;
    END IF;
    RAISE EXCEPTION 'Vorgänge sind revisionssicher: % auf %.% ist nicht erlaubt', TG_OP, TG_TABLE_SCHEMA, TG_TABLE_NAME;
END $$;

INSERT INTO pacht.einstellung (schluessel, wert) VALUES ('schema.vorgang', '08eb94d98edb90fd')
ON CONFLICT (schluessel) DO UPDATE SET wert = EXCLUDED.wert, aktualisiert_am = now();
