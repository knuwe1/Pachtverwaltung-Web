-- Eigene SQL-Auswertungen absichern (Pachtverwaltung-Core #6): dieselben Funktionen und derselbe Trigger wie in
-- kern/pachtkern/schema/init/18_statistik.sql bzw. der Laufzeit-DDL des Kerns; die Versionsmarke ist deren neuer Stand.
-- - pacht.fn_abfrage_pruefen: genau eine Abfrage, entschieden vom Parser der Datenbank
-- - trg_statistik_auswertung_schutz: SQL-Auswertungen nur Verwaltung (pacht_verwaltung), Eigentümer, pacht_bestand
-- Rechte (EXECUTE für pacht_lesen, pacht_auswertung) setzt 09_rechte_arbeitsplatz.sql bzw. migration._rechte_erneuern.

-- Eine einzelne Abfrage? Entscheidet der Parser der Datenbank, nicht ein Muster im Client (Core #6): EXECUTE in
-- PL/pgSQL nimmt nur eine Anweisung an, EXPLAIN plant sie, ohne sie auszuführen.
CREATE OR REPLACE FUNCTION pacht.fn_abfrage_pruefen(p_sql TEXT) RETURNS VOID LANGUAGE plpgsql AS $$
BEGIN
    EXECUTE 'EXPLAIN ' || p_sql;
EXCEPTION
    WHEN syntax_error OR feature_not_supported THEN
        RAISE EXCEPTION 'Die Abfrage ist keine einzelne gültige SELECT-Abfrage: %', SQLERRM
            USING ERRCODE = 'syntax_error';
END
$$;

-- SQL-Auswertungen anlegen, ändern und löschen nur Verwaltung (Rolle pacht_verwaltung), Eigentümer und pacht_bestand
CREATE OR REPLACE FUNCTION pacht.fn_statistik_auswertung_schutz() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    v_sql BOOLEAN;
    v_erlaubt BOOLEAN;
BEGIN
    v_sql := (TG_OP <> 'DELETE' AND NEW.art = 'SQL') OR (TG_OP <> 'INSERT' AND OLD.art = 'SQL');
    IF NOT v_sql THEN
        RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
    END IF;
    IF to_regprocedure('pacht.fn_rolle_erlaubt(text)') IS NOT NULL THEN
        v_erlaubt := pacht.fn_rolle_erlaubt('verwaltung');
    ELSE
        v_erlaubt := pg_has_role(session_user, (SELECT nspowner FROM pg_namespace WHERE nspname = 'pacht'), 'MEMBER');
    END IF;
    IF NOT v_erlaubt THEN
        RAISE EXCEPTION 'SQL-Auswertungen pflegt nur die Verwaltung (Datenbankrolle pacht_verwaltung).'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
END
$$;

DROP TRIGGER IF EXISTS trg_statistik_auswertung_schutz ON pacht.statistik_auswertung;
CREATE TRIGGER trg_statistik_auswertung_schutz BEFORE INSERT OR UPDATE OR DELETE ON pacht.statistik_auswertung
    FOR EACH ROW EXECUTE FUNCTION pacht.fn_statistik_auswertung_schutz();

INSERT INTO pacht.einstellung (schluessel, wert) VALUES ('schema.statistik', '2177c9c0f29ffa29')
ON CONFLICT (schluessel) DO UPDATE SET wert = EXCLUDED.wert, aktualisiert_am = now();
