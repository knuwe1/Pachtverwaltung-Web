-- Geschäftsvorfall über mehrere Transaktionen (Konzept Kap. 6, Prüfauftrag #274).
-- Bisher bündelt pacht.vorgang_aktion.geschaeftsvorfall die Einträge einer Transaktion (txid_current()). Assistenten
-- der Web-Anwendung bestehen aus mehreren Anfragen; sie setzen pacht.geschaeftsvorfall auf eine eigene, NEGATIVE
-- Kennung aus der Sequenz – so kann sie nie mit einer Transaktionsnummer zusammenfallen. Der Wert wird beim Anlegen
-- gespeichert; die Prüfsumme rechnet mit dem gespeicherten Wert, die Kette bleibt also unverändert gültig.
-- Das Plugin setzt die Variable nie und verhält sich wie bisher.
CREATE SEQUENCE IF NOT EXISTS pacht.geschaeftsvorfall_web_seq;
GRANT USAGE ON SEQUENCE pacht.geschaeftsvorfall_web_seq TO pacht_arbeitsplatz;

CREATE OR REPLACE FUNCTION pacht.fn_vorgang_aktion_geschaeftsvorfall()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    v_text text := NULLIF(current_setting('pacht.geschaeftsvorfall', true), '');
BEGIN
    IF v_text ~ '^-[0-9]+$' THEN
        NEW.geschaeftsvorfall := v_text::bigint;
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_vorgang_aktion_geschaeftsvorfall ON pacht.vorgang_aktion;
CREATE TRIGGER trg_vorgang_aktion_geschaeftsvorfall BEFORE INSERT ON pacht.vorgang_aktion
    FOR EACH ROW EXECUTE FUNCTION pacht.fn_vorgang_aktion_geschaeftsvorfall();
