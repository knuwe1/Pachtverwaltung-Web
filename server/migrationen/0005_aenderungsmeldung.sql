-- Live-Aktualisierung (Phase 1.7, #289): Jede neue Zeile im Vorgangsjournal meldet das betroffene Objekt per NOTIFY
-- auf dem Kanal „pacht_aenderung“. Die API hört mit und leitet die Meldung per Server-Sent Events an die Oberflächen
-- weiter – Änderungen aus dem Plugin und aus dem Web erscheinen so ohne Neuladen.
-- - Ein Trigger je Anweisung (Übergangstabelle) fasst alle Einträge einer Anweisung zu einer Meldung zusammen.
-- - PostgreSQL stellt NOTIFY erst beim COMMIT zu, bei ROLLBACK nie; gleiche Meldungen einer Transaktion nur einmal.
-- - Nutzlast höchstens rund 7.000 Zeichen (Grenze 8.000): bei sehr vielen Objekten nur {"viele": true}.
-- - Die Prüfsummenkette ist nicht betroffen (der Trigger liest nur).
CREATE OR REPLACE FUNCTION pacht.fn_vorgang_aktion_melden()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    v_text text;
BEGIN
    SELECT json_build_object(
               'objekte', COALESCE(json_agg(DISTINCT jsonb_build_object(
                   'art', g.objekt_art, 'schluessel', g.objekt_schluessel, 'bezeichnung', g.bezeichnung)), '[]'::json),
               'akteur', max(COALESCE(n.akteur_name, n.akteur)),
               'quelle', max(n.quelle),
               'ebenen', json_agg(DISTINCT n.ebene))::text
      INTO v_text
      FROM neu n JOIN pacht.vorgang g ON g.id = n.vorgang_id;
    IF v_text IS NULL THEN
        RETURN NULL;
    END IF;
    IF length(v_text) > 7000 THEN
        v_text := json_build_object('viele', true, 'objekte', '[]'::json)::text;
    END IF;
    PERFORM pg_notify('pacht_aenderung', v_text);
    RETURN NULL;
END;
$$;

DROP TRIGGER IF EXISTS trg_vorgang_aktion_melden ON pacht.vorgang_aktion;
CREATE TRIGGER trg_vorgang_aktion_melden AFTER INSERT ON pacht.vorgang_aktion
    REFERENCING NEW TABLE AS neu
    FOR EACH STATEMENT EXECUTE FUNCTION pacht.fn_vorgang_aktion_melden();
