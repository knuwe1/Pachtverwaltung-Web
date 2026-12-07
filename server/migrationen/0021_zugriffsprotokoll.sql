-- Zugriffsprotokoll (Sicherheitsprüfung 12/2026, #44): wer hat welche Personendaten angesehen oder exportiert.
-- Getrennt von den fachlichen Vorgängen (pacht.vorgang_aktion) und nur anfügbar: Ändern und Löschen verweigert ein
-- Trigger; ältere Einträge entfernt allein zugriff_bereinigen() nach der Aufbewahrungsfrist der Kommune (Worker).
-- Schreiben und Lesen nur über die Rolle pacht_protokoll (technische Benutzer der Web-Anwendung) – nicht für
-- pacht_arbeitsplatz: QGIS-Arbeitsplätze sehen das Protokoll über die Beschäftigten nicht.
CREATE SCHEMA IF NOT EXISTS pacht_protokoll;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'pacht_protokoll') THEN
        CREATE ROLE pacht_protokoll NOLOGIN;
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS pacht_protokoll.zugriff (
    id                  bigserial PRIMARY KEY,
    zeit                timestamptz NOT NULL DEFAULT now(),
    kennung             text NOT NULL,
    rollen              text NOT NULL DEFAULT '',
    aktion              text NOT NULL CHECK (aktion IN ('export', 'auskunft', 'bankverbindung', 'lesen')),
    objekt_art          text NOT NULL DEFAULT '',
    objekt_schluessel   text NOT NULL DEFAULT '',
    beschreibung        text NOT NULL DEFAULT '',
    quelle              text NOT NULL DEFAULT 'Web',
    anfrage             text
);
CREATE INDEX IF NOT EXISTS zugriff_zeit ON pacht_protokoll.zugriff (zeit DESC);
CREATE INDEX IF NOT EXISTS zugriff_objekt ON pacht_protokoll.zugriff (objekt_art, objekt_schluessel);
COMMENT ON TABLE pacht_protokoll.zugriff IS
    'Zugriffe auf Personendaten (Exporte, Auskunft, Bankverbindung, auf Wunsch Lesezugriffe) – nur anfügbar (#44)';

CREATE OR REPLACE FUNCTION pacht_protokoll.zugriff_unveraenderlich() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' AND current_setting('pacht_protokoll.bereinigung', true) = 'an' THEN
        RETURN OLD;
    END IF;
    RAISE EXCEPTION 'Das Zugriffsprotokoll lässt sich nicht ändern oder löschen (%).', TG_OP
        USING ERRCODE = 'insufficient_privilege';
END $$;

DROP TRIGGER IF EXISTS zugriff_unveraenderlich ON pacht_protokoll.zugriff;
CREATE TRIGGER zugriff_unveraenderlich BEFORE UPDATE OR DELETE ON pacht_protokoll.zugriff
    FOR EACH ROW EXECUTE FUNCTION pacht_protokoll.zugriff_unveraenderlich();
DROP TRIGGER IF EXISTS zugriff_nicht_leeren ON pacht_protokoll.zugriff;
CREATE TRIGGER zugriff_nicht_leeren BEFORE TRUNCATE ON pacht_protokoll.zugriff
    FOR EACH STATEMENT EXECUTE FUNCTION pacht_protokoll.zugriff_unveraenderlich();

-- Einträge älter als die Aufbewahrungsfrist löschen (mindestens 30 Tage); liefert die Zahl der gelöschten Einträge
CREATE OR REPLACE FUNCTION pacht_protokoll.zugriff_bereinigen(tage integer) RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pacht_protokoll AS $$
DECLARE
    anzahl integer;
BEGIN
    PERFORM set_config('pacht_protokoll.bereinigung', 'an', true);
    DELETE FROM pacht_protokoll.zugriff WHERE zeit < now() - make_interval(days => greatest(coalesce(tage, 365), 30));
    GET DIAGNOSTICS anzahl = ROW_COUNT;
    PERFORM set_config('pacht_protokoll.bereinigung', '', true);
    RETURN anzahl;
END $$;

REVOKE ALL ON SCHEMA pacht_protokoll FROM PUBLIC;
REVOKE ALL ON pacht_protokoll.zugriff FROM PUBLIC;
REVOKE ALL ON FUNCTION pacht_protokoll.zugriff_bereinigen(integer) FROM PUBLIC;
GRANT USAGE ON SCHEMA pacht_protokoll TO pacht_protokoll;
GRANT SELECT, INSERT ON pacht_protokoll.zugriff TO pacht_protokoll;
GRANT USAGE ON SEQUENCE pacht_protokoll.zugriff_id_seq TO pacht_protokoll;
GRANT EXECUTE ON FUNCTION pacht_protokoll.zugriff_bereinigen(integer) TO pacht_protokoll;
