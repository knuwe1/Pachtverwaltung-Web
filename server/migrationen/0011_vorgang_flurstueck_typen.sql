-- Vorgänge (#336): pacht.fn_vorgang_flurstueck liest die Angaben eines Loses mit festen Typen (text). Vorher scheiterte
-- eine Transaktion, in der der Trigger für ein bestehendes und für ein gelöschtes Los lief (z. B. Lose verschmelzen),
-- am zwischengespeicherten Plan: „type of parameter … does not match that when preparing the plan“ – im Web und im
-- Plugin. Dieselbe Funktion steht in db/init/22_vorgang.sql und in der Laufzeit-DDL des Plugins (core/vorgang.py);
-- die Versionsmarke ist deren neuer Stand, damit das Plugin kein Datenbank-Update verlangt.
CREATE OR REPLACE FUNCTION pacht.fn_vorgang_flurstueck() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    v_ref JSONB := to_jsonb(COALESCE(NEW, OLD));
    v_gml TEXT := btrim(v_ref ->> 'alkis_gml_id');
    v_pf INTEGER := (v_ref ->> 'pacht_flaeche_id')::int;
    v_aktiv BOOLEAN;
    v_letzt TEXT;
    v_letzt_details JSONB;
    v_info RECORD;
BEGIN
    IF COALESCE(current_setting('pacht.vorgang', true), '') = 'aus' OR v_gml IS NULL THEN
        RETURN NULL;
    END IF;
    SELECT EXISTS (SELECT 1 FROM pacht.pacht_flurstueck_ref r JOIN pacht.pacht_flaeche pf ON pf.id = r.pacht_flaeche_id
                   WHERE btrim(r.alkis_gml_id) = v_gml AND r.pacht_flaeche_id = v_pf
                     AND r.status_zuordnung = 'AKTIV' AND pf.aktiv) INTO v_aktiv;
    SELECT a.aktion, a.details INTO v_letzt, v_letzt_details FROM pacht.vorgang_aktion a JOIN pacht.vorgang g ON g.id = a.vorgang_id
    WHERE g.objekt_art = 'FLURSTUECK' AND g.objekt_schluessel = v_gml
      AND a.aktion IN ('FLURSTUECK_VERPACHTET', 'FLURSTUECK_PACHT_BEENDET')
      AND (a.details ->> 'pacht_flaeche_id')::int = v_pf
    ORDER BY a.id DESC LIMIT 1;
    IF v_aktiv = (v_letzt = 'FLURSTUECK_VERPACHTET') AND v_letzt IS NOT NULL THEN
        RETURN NULL;  -- Stand bereits festgehalten
    END IF;
    IF NOT v_aktiv AND v_letzt IS NULL THEN
        RETURN NULL;
    END IF;
    -- dieselben Typen wie im zweiten Zweig (text): sonst scheitert der zwischengespeicherte Plan, wenn in einer
    -- Transaktion beide Zweige laufen (z. B. Lose verschmelzen: eines bleibt, eines ist gelöscht; #336)
    SELECT pf.los_bezeichnung::text AS los_bezeichnung, v.id AS vertrag_id, v.vertragsnummer::text AS vertragsnummer,
           pacht.fn_vorgang_partei_name(v.paechter_id)::text AS paechter,
           (SELECT r.flaeche_schnitt_gis_m2 FROM pacht.pacht_flurstueck_ref r
            WHERE btrim(r.alkis_gml_id) = v_gml AND r.pacht_flaeche_id = v_pf ORDER BY r.id DESC LIMIT 1)::numeric AS m2,
           (SELECT r.status_zuordnung FROM pacht.pacht_flurstueck_ref r
            WHERE btrim(r.alkis_gml_id) = v_gml AND r.pacht_flaeche_id = v_pf ORDER BY r.id DESC LIMIT 1)::text AS status
    INTO v_info
    FROM pacht.pacht_flaeche pf LEFT JOIN pacht.vertrag v ON v.id = pf.vertrag_id WHERE pf.id = v_pf;
    IF v_info.vertragsnummer IS NULL THEN  -- Pachtlos bzw. Vertrag gelöscht: Angaben aus dem letzten Eintrag
        SELECT v_letzt_details ->> 'los' AS los_bezeichnung, (v_letzt_details ->> 'vertrag_id')::int AS vertrag_id,
               v_letzt_details ->> 'vertragsnummer' AS vertragsnummer, v_letzt_details ->> 'paechter' AS paechter,
               NULL::numeric AS m2, NULL::text AS status
        INTO v_info;
    END IF;
    PERFORM pacht.fn_vorgang_aktion('FLURSTUECK', v_gml, v_ref ->> 'flurstueckskennzeichen',
        CASE WHEN v_aktiv THEN 'FLURSTUECK_VERPACHTET' ELSE 'FLURSTUECK_PACHT_BEENDET' END, 'FACHLICH',
        CASE WHEN v_aktiv THEN 'verpachtet: ' ELSE 'nicht mehr verpachtet: ' END
        || COALESCE(v_info.los_bezeichnung, 'Pachtlos #' || v_pf) || ' – Vertrag ' || COALESCE(v_info.vertragsnummer, '?')
        || COALESCE(' (' || v_info.paechter || ')', '')
        || CASE WHEN v_aktiv AND v_info.m2 IS NOT NULL THEN ', ' || round(v_info.m2) || ' m²' ELSE '' END
        || CASE WHEN NOT v_aktiv AND v_info.status = 'HISTORISCH_FORTGEFUEHRT' THEN ' (ALKIS-Fortführung)' ELSE '' END,
        jsonb_build_object('pacht_flaeche_id', v_pf, 'vertrag_id', v_info.vertrag_id,
                           'vertragsnummer', v_info.vertragsnummer, 'los', v_info.los_bezeichnung,
                           'paechter', v_info.paechter));
    RETURN NULL;
END $$;

INSERT INTO pacht.einstellung (schluessel, wert) VALUES ('schema.vorgang', '0ab95aa3c5bc8e72')
ON CONFLICT (schluessel) DO UPDATE SET wert = EXCLUDED.wert, aktualisiert_am = now();
