-- Vorgänge (#313): pacht.fn_vorgang_wert wandelt nur noch echte Kalenderdaten um. Vorher ließ eine Telefonnummer wie
-- „0521-55-66“ (Muster JJJJ-MM-TT) jede Änderung im Web und im Plugin scheitern – gefunden im Lasttest der Abnahme.
-- Dieselbe Funktion steht in db/init/22_vorgang.sql und in der Laufzeit-DDL des Plugins (core/vorgang.py); die
-- Versionsmarke ist deren neuer Stand, damit das Plugin kein Datenbank-Update verlangt.
-- Wert für lesbare Texte: Datum TT.MM.JJJJ, ja/nein, leer = „–“. Nur echte Kalenderdaten werden umgewandelt –
-- eine Telefonnummer wie „0521-55-66“ bleibt Text (sonst scheiterte die ganze Änderung, #313).
CREATE OR REPLACE FUNCTION pacht.fn_vorgang_wert(p JSONB) RETURNS TEXT LANGUAGE plpgsql IMMUTABLE AS $$
DECLARE
    t TEXT;
BEGIN
    IF p IS NULL OR jsonb_typeof(p) = 'null' THEN
        RETURN '–';
    END IF;
    IF jsonb_typeof(p) = 'boolean' THEN
        RETURN CASE WHEN p::text = 'true' THEN 'ja' ELSE 'nein' END;
    END IF;
    t := p #>> '{}';
    IF jsonb_typeof(p) = 'string' AND t = '' THEN
        RETURN '–';
    END IF;
    IF jsonb_typeof(p) = 'string' AND t ~ '^\d{4}-\d{2}-\d{2}$' THEN
        BEGIN
            RETURN to_char(t::date, 'DD.MM.YYYY');
        EXCEPTION WHEN datetime_field_overflow OR invalid_datetime_format THEN
            RETURN t;
        END;
    END IF;
    RETURN left(t, 200);
END $$;

INSERT INTO pacht.einstellung (schluessel, wert) VALUES ('schema.vorgang', 'a89f04efd4a48168')
ON CONFLICT (schluessel) DO UPDATE SET wert = EXCLUDED.wert, aktualisiert_am = now();
