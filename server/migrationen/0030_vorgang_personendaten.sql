-- Personendaten im Vorgangsprotokoll (Pachtverwaltung-Core #11, Stufe 1): Bankverbindung und Kontaktdaten der
-- Pächter stehen in neuen Einträgen nur als „geändert“ bzw. „erfasst“; ältere Einträge bereinigt
-- pacht.fn_vorgang_personendaten_bereinigen() (python -m pachtserver.verwaltung vorgaenge-bereinigen), ohne die
-- Prüfkette zu brechen. Dieselben Funktionen wie in der Laufzeit-DDL des Kerns (pachtkern/vorgang.py, ein Test hält
-- sie gleich); die Versionsmarke ist deren neuer Stand.

INSERT INTO pacht.vorgang_aktionsart (code, bezeichnung, ebene, begruendung, sortierung) VALUES
    ('VORGANG_BEREINIGT', 'Personendaten im Protokoll bereinigt', 'TECHNISCH', 'KEINE', 103)
ON CONFLICT (code) DO NOTHING;

ALTER TABLE pacht.vorgang_aktion ADD COLUMN IF NOT EXISTS bereinigt_pruefsumme CHAR(64);

CREATE OR REPLACE FUNCTION pacht.fn_vorgang_geschuetzt(p_tabelle TEXT) RETURNS TEXT[] LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE WHEN p_tabelle = 'partei' THEN ARRAY['iban', 'sepa_mandat_ref', 'kassenzeichen_hkr', 'telefon', 'email']
                ELSE ARRAY[]::TEXT[] END
$$;

CREATE OR REPLACE FUNCTION pacht.fn_vorgang_zeile_schuetzen(p_tabelle TEXT, p JSONB) RETURNS JSONB
LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE WHEN p IS NULL OR jsonb_typeof(p) <> 'object' THEN p
                ELSE p || COALESCE((SELECT jsonb_object_agg(k, '(erfasst)'::text)
                                    FROM unnest(pacht.fn_vorgang_geschuetzt(p_tabelle)) k
                                    WHERE NULLIF(p ->> k, '') IS NOT NULL), '{}'::jsonb) END
$$;

CREATE OR REPLACE FUNCTION pacht.fn_vorgang_diff_schuetzen(p_tabelle TEXT, p_diff JSONB) RETURNS JSONB
LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE WHEN p_diff IS NULL OR jsonb_typeof(p_diff) <> 'object' THEN p_diff
                ELSE p_diff || COALESCE((
                    SELECT jsonb_object_agg(k, jsonb_build_array(
                        CASE WHEN NULLIF(p_diff -> k ->> 0, '') IS NULL THEN p_diff -> k -> 0
                             ELSE to_jsonb('(alter Wert)'::text) END,
                        CASE WHEN NULLIF(p_diff -> k ->> 1, '') IS NULL THEN p_diff -> k -> 1
                             ELSE to_jsonb('(neuer Wert)'::text) END))
                    FROM unnest(pacht.fn_vorgang_geschuetzt(p_tabelle)) k
                    WHERE jsonb_typeof(p_diff -> k) = 'array'), '{}'::jsonb) END
$$;

CREATE OR REPLACE FUNCTION pacht.fn_vorgang_erfassen() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    v_alt JSONB := CASE WHEN TG_OP IN ('UPDATE', 'DELETE') THEN pacht.fn_vorgang_zeile(to_jsonb(OLD)) END;
    v_neu JSONB := CASE WHEN TG_OP IN ('INSERT', 'UPDATE') THEN pacht.fn_vorgang_zeile(to_jsonb(NEW)) END;
    v_zeile JSONB := COALESCE(v_neu, v_alt);
    v_diff JSONB;
    v_text TEXT;
    v_art TEXT;
    v_schluessel TEXT;
    v_bez TEXT;
    v_tech JSONB;
BEGIN
    IF pacht.fn_protokoll_aus('pacht.vorgang') THEN
        RETURN NULL;
    END IF;
    IF TG_OP = 'UPDATE' THEN
        v_diff := pacht.fn_vorgang_diff(v_alt, v_neu);
        IF TG_TABLE_NAME IN ('pacht_flaeche', 'pacht_flurstueck_ref', 'teilflaeche')
           AND (to_jsonb(OLD) -> 'geom') IS DISTINCT FROM (to_jsonb(NEW) -> 'geom') THEN
            v_diff := v_diff || '{"geom": ["(Geometrie)", "(geändert)"]}'::jsonb;
        END IF;
        IF v_diff = '{}'::jsonb OR v_diff - 'aktualisiert_am' = '{}'::jsonb THEN
            RETURN NULL;  -- nichts Wesentliches geändert
        END IF;
    END IF;

    -- Objekt des technischen Eintrags
    IF TG_TABLE_NAME = 'vertrag' THEN
        v_art := 'VERTRAG'; v_schluessel := v_zeile ->> 'id'; v_bez := v_zeile ->> 'vertragsnummer';
    ELSIF TG_TABLE_NAME = 'partei' THEN
        v_art := 'PAECHTER'; v_schluessel := v_zeile ->> 'id';
        v_bez := (v_zeile ->> 'nachname_oder_firma') || COALESCE(', ' || (v_zeile ->> 'vorname'), '');
    ELSIF TG_TABLE_NAME IN ('pacht_flaeche', 'dokument') THEN
        v_art := 'VERTRAG'; v_schluessel := v_zeile ->> 'vertrag_id';
        v_bez := pacht.fn_vorgang_vertrag_nr((v_zeile ->> 'vertrag_id')::int);
    ELSE  -- pacht_flurstueck_ref, teilflaeche
        v_art := 'FLURSTUECK'; v_schluessel := btrim(v_zeile ->> 'alkis_gml_id');
        v_bez := COALESCE(v_zeile ->> 'flurstueckskennzeichen',
                          (SELECT flurstueckskennzeichen FROM public.v_alkis_flurstuecke_aktuell
                           WHERE gml_id = v_zeile ->> 'alkis_gml_id' LIMIT 1));
    END IF;
    v_tech := jsonb_build_object('tabelle', TG_TABLE_NAME, 'operation', TG_OP, 'id', v_zeile -> 'id');
    IF TG_OP = 'UPDATE' THEN
        v_tech := v_tech || jsonb_build_object('aenderung', pacht.fn_vorgang_diff_schuetzen(TG_TABLE_NAME, v_diff));
    ELSE
        v_tech := v_tech || jsonb_build_object('zeile', pacht.fn_vorgang_zeile_schuetzen(TG_TABLE_NAME, v_zeile));
    END IF;
    PERFORM pacht.fn_vorgang_aktion(v_art, v_schluessel, v_bez, 'DB_' || TG_OP, 'TECHNISCH',
                                    TG_TABLE_NAME || ': ' || TG_OP
                                    || CASE WHEN TG_OP = 'UPDATE'
                                            THEN ' (' || (SELECT string_agg(k, ', ' ORDER BY k)
                                                         FROM jsonb_object_keys(v_diff) k) || ')' ELSE '' END,
                                    v_tech);

    -- fachlich bzw. Bearbeitung
    IF TG_TABLE_NAME = 'vertrag' THEN
        IF TG_OP = 'INSERT' THEN
            PERFORM pacht.fn_vorgang_aktion('VERTRAG', v_schluessel, v_bez, 'VERTRAG_ANGELEGT', 'FACHLICH',
                'Vertrag ' || v_bez || ' angelegt – Pächter ' || COALESCE(pacht.fn_vorgang_partei_name(NEW.paechter_id), '?')
                || ', Status ' || COALESCE(NEW.status, '–') || COALESCE(', Pachtbeginn ' || to_char(NEW.pachtbeginn, 'DD.MM.YYYY'), ''),
                jsonb_build_object('paechter_id', NEW.paechter_id, 'status', NEW.status));
            PERFORM pacht.fn_vorgang_aktion('PAECHTER', NEW.paechter_id::text, pacht.fn_vorgang_partei_name(NEW.paechter_id),
                'PAECHTER_VERTRAG', 'FACHLICH', 'Vertrag ' || v_bez || ' angelegt',
                jsonb_build_object('vertrag_id', NEW.id, 'vertragsnummer', v_bez));
        ELSIF TG_OP = 'UPDATE' THEN
            IF NEW.status IS DISTINCT FROM OLD.status THEN
                PERFORM pacht.fn_vorgang_aktion('VERTRAG', v_schluessel, v_bez, 'VERTRAG_STATUS', 'FACHLICH',
                    'Status: ' || COALESCE(OLD.status, '–') || ' → ' || COALESCE(NEW.status, '–'),
                    jsonb_build_object('alt', OLD.status, 'neu', NEW.status));
            END IF;
            IF NEW.paechter_id IS DISTINCT FROM OLD.paechter_id THEN
                v_text := COALESCE(pacht.fn_vorgang_partei_name(OLD.paechter_id), '?') || ' → '
                          || COALESCE(pacht.fn_vorgang_partei_name(NEW.paechter_id), '?');
                PERFORM pacht.fn_vorgang_aktion('VERTRAG', v_schluessel, v_bez, 'PAECHTERWECHSEL', 'FACHLICH',
                    'Pächter: ' || v_text, jsonb_build_object('alt', OLD.paechter_id, 'neu', NEW.paechter_id));
                PERFORM pacht.fn_vorgang_aktion('PAECHTER', OLD.paechter_id::text, pacht.fn_vorgang_partei_name(OLD.paechter_id),
                    'PAECHTER_VERTRAG', 'FACHLICH', 'Vertrag ' || v_bez || ' abgegeben an '
                    || COALESCE(pacht.fn_vorgang_partei_name(NEW.paechter_id), '?'),
                    jsonb_build_object('vertrag_id', NEW.id, 'vertragsnummer', v_bez, 'nach', NEW.paechter_id));
                PERFORM pacht.fn_vorgang_aktion('PAECHTER', NEW.paechter_id::text, pacht.fn_vorgang_partei_name(NEW.paechter_id),
                    'PAECHTER_VERTRAG', 'FACHLICH', 'Vertrag ' || v_bez || ' übernommen von '
                    || COALESCE(pacht.fn_vorgang_partei_name(OLD.paechter_id), '?'),
                    jsonb_build_object('vertrag_id', NEW.id, 'vertragsnummer', v_bez, 'von', OLD.paechter_id));
            END IF;
            v_text := pacht.fn_vorgang_aenderungstext('vertrag', v_diff);
            IF v_text IS NOT NULL THEN
                PERFORM pacht.fn_vorgang_aktion('VERTRAG', v_schluessel, v_bez, 'VERTRAG_GEAENDERT', 'BEARBEITUNG',
                    v_text, v_diff - 'aktualisiert_am');
            END IF;
        ELSE
            PERFORM pacht.fn_vorgang_aktion('VERTRAG', v_schluessel, v_bez, 'VERTRAG_GELOESCHT', 'FACHLICH',
                'Vertrag ' || v_bez || ' gelöscht', jsonb_build_object('zeile', v_alt));
            PERFORM pacht.fn_vorgang_aktion('PAECHTER', OLD.paechter_id::text, pacht.fn_vorgang_partei_name(OLD.paechter_id),
                'PAECHTER_VERTRAG', 'FACHLICH', 'Vertrag ' || v_bez || ' gelöscht',
                jsonb_build_object('vertrag_id', OLD.id, 'vertragsnummer', v_bez));
            UPDATE pacht.vorgang SET abgeschlossen_am = clock_timestamp(),
                abschlussgrund = 'Vertrag gelöscht' || COALESCE(': ' || NULLIF(current_setting('pacht.aenderungsgrund', true), ''), '')
            WHERE objekt_art = 'VERTRAG' AND objekt_schluessel = v_schluessel AND abgeschlossen_am IS NULL;
        END IF;
    ELSIF TG_TABLE_NAME = 'partei' THEN
        IF TG_OP = 'INSERT' THEN
            PERFORM pacht.fn_vorgang_aktion('PAECHTER', v_schluessel, v_bez, 'PAECHTER_ANGELEGT', 'FACHLICH',
                'Pächter ' || v_bez || COALESCE(' (' || NEW.partei_nr || ')', '') || ' angelegt', NULL);
        ELSIF TG_OP = 'UPDATE' THEN
            IF NEW.aktiv IS DISTINCT FROM OLD.aktiv THEN
                PERFORM pacht.fn_vorgang_aktion('PAECHTER', v_schluessel, v_bez, 'PAECHTER_AKTIV', 'FACHLICH',
                    CASE WHEN NEW.aktiv THEN 'Pächter aktiviert' ELSE 'Pächter deaktiviert' END, NULL);
            END IF;
            v_diff := pacht.fn_vorgang_diff_schuetzen('partei', v_diff);  -- Core #11: ohne Bankdaten und Kontakt
            v_text := pacht.fn_vorgang_aenderungstext('partei', v_diff);
            IF v_text IS NOT NULL THEN
                PERFORM pacht.fn_vorgang_aktion('PAECHTER', v_schluessel, v_bez, 'PAECHTER_GEAENDERT', 'BEARBEITUNG',
                    v_text, v_diff - 'aktualisiert_am');
            END IF;
        ELSE
            PERFORM pacht.fn_vorgang_aktion('PAECHTER', v_schluessel, v_bez, 'PAECHTER_GELOESCHT', 'FACHLICH',
                'Pächter ' || v_bez || ' gelöscht', jsonb_build_object('zeile', pacht.fn_vorgang_zeile_schuetzen('partei', v_alt)));
            UPDATE pacht.vorgang SET abgeschlossen_am = clock_timestamp(), abschlussgrund = 'Pächter gelöscht'
            WHERE objekt_art = 'PAECHTER' AND objekt_schluessel = v_schluessel AND abgeschlossen_am IS NULL;
        END IF;
    ELSIF TG_TABLE_NAME = 'pacht_flaeche' THEN
        IF TG_OP = 'INSERT' THEN
            PERFORM pacht.fn_vorgang_aktion('VERTRAG', v_schluessel, v_bez, 'PACHTFLAECHE_ANGELEGT', 'FACHLICH',
                'Pachtfläche ' || COALESCE(NEW.los_bezeichnung, '#' || NEW.id) || ' angelegt ('
                || COALESCE(NEW.nutzungsart_code, '–') || ', ' || COALESCE(round(NEW.flaeche_gis_m2)::text, '?') || ' m²)',
                jsonb_build_object('pacht_flaeche_id', NEW.id, 'los', NEW.los_bezeichnung));
        ELSIF TG_OP = 'UPDATE' THEN
            -- Beenden, Vertragswechsel und Zuschnitt stehen über die Historie im Vorgang
            v_text := pacht.fn_vorgang_aenderungstext('pacht_flaeche', v_diff);
            IF v_text IS NOT NULL THEN
                PERFORM pacht.fn_vorgang_aktion('VERTRAG', v_schluessel, v_bez, 'PACHTFLAECHE_GEAENDERT', 'BEARBEITUNG',
                    'Pachtfläche ' || COALESCE(NEW.los_bezeichnung, '#' || NEW.id) || ': ' || v_text,
                    (v_diff - 'aktualisiert_am' - 'geom') || jsonb_build_object('pacht_flaeche_id', NEW.id));
            END IF;
        END IF;
    ELSIF TG_TABLE_NAME = 'dokument' THEN
        IF TG_OP = 'INSERT' THEN
            PERFORM pacht.fn_vorgang_aktion('VERTRAG', v_schluessel, v_bez, 'DOKUMENT_ABGELEGT', 'FACHLICH',
                NEW.dokument_art_code || ': ' || NEW.titel || COALESCE(' (Version ' || NEW.version || ')', ''),
                jsonb_build_object('dokument_id', NEW.id, 'dateiname', NEW.dateiname));
        ELSIF TG_OP = 'UPDATE' THEN
            IF NEW.vertrag_id IS DISTINCT FROM OLD.vertrag_id THEN
                PERFORM pacht.fn_vorgang_aktion('VERTRAG', OLD.vertrag_id::text, pacht.fn_vorgang_vertrag_nr(OLD.vertrag_id),
                    'DOKUMENT_UMGEHAENGT', 'FACHLICH', '„' || NEW.titel || '“ an Vertrag '
                    || COALESCE(pacht.fn_vorgang_vertrag_nr(NEW.vertrag_id), '?') || ' abgegeben',
                    jsonb_build_object('dokument_id', NEW.id, 'nach', NEW.vertrag_id));
                PERFORM pacht.fn_vorgang_aktion('VERTRAG', v_schluessel, v_bez, 'DOKUMENT_UMGEHAENGT', 'FACHLICH',
                    '„' || NEW.titel || '“ von Vertrag ' || COALESCE(pacht.fn_vorgang_vertrag_nr(OLD.vertrag_id), '?')
                    || ' übernommen', jsonb_build_object('dokument_id', NEW.id, 'von', OLD.vertrag_id));
            END IF;
            v_text := pacht.fn_vorgang_aenderungstext('dokument', v_diff);
            IF v_text IS NOT NULL THEN
                PERFORM pacht.fn_vorgang_aktion('VERTRAG', v_schluessel, v_bez, 'DOKUMENT_GEAENDERT', 'BEARBEITUNG',
                    '„' || NEW.titel || '“: ' || v_text, (v_diff - 'metadaten') || jsonb_build_object('dokument_id', NEW.id));
            END IF;
        ELSE
            PERFORM pacht.fn_vorgang_aktion('VERTRAG', v_schluessel, v_bez, 'DOKUMENT_ENTFERNT', 'FACHLICH',
                OLD.dokument_art_code || ': ' || OLD.titel || COALESCE(' (Version ' || OLD.version || ')', ''),
                jsonb_build_object('dokument_id', OLD.id, 'dateiname', OLD.dateiname));
        END IF;
    END IF;
    RETURN NULL;
END $$;

CREATE OR REPLACE FUNCTION pacht.fn_vorgang_bereinigt_summe(p_ids BIGINT[]) RETURNS TEXT LANGUAGE sql STABLE AS $$
    SELECT encode(sha256(convert_to(COALESCE(string_agg(a.id::text || ':' || COALESCE(a.bereinigt_pruefsumme, ''), ','
                                                        ORDER BY a.id), ''), 'UTF8')), 'hex')
    FROM pacht.vorgang_aktion a WHERE a.id = ANY(p_ids)
$$;

CREATE OR REPLACE FUNCTION pacht.fn_vorgang_pruefen() RETURNS TABLE (kette BIGINT, aktion_id BIGINT, befund TEXT)
LANGUAGE plpgsql STABLE AS $$
DECLARE
    r pacht.vorgang_aktion%ROWTYPE;
    v_soll BIGINT := 0;
    v_vorher TEXT;
BEGIN
    FOR r IN SELECT * FROM pacht.vorgang_aktion a WHERE a.kette IS NOT NULL ORDER BY a.kette LOOP
        v_soll := v_soll + 1;
        IF r.kette <> v_soll THEN
            kette := r.kette; aktion_id := r.id;
            befund := 'Lücke: ' || (r.kette - v_soll) || ' Eintrag/Einträge vor Nr. ' || r.kette || ' fehlen';
            RETURN NEXT;
            v_soll := r.kette;
        END IF;
        IF r.bereinigt_pruefsumme IS NOT NULL THEN
            -- bereinigt (Core #11): der Inhalt passt zur Prüfsumme der Bereinigung, die Kette läuft mit der
            -- ursprünglichen Prüfsumme weiter; der Vermerk VORGANG_BEREINIGT sichert die Bereinigung selbst
            IF r.bereinigt_pruefsumme IS DISTINCT FROM pacht.fn_vorgang_pruefsumme(r, r.pruefsumme) THEN
                kette := r.kette; aktion_id := r.id;
                befund := 'Prüfsumme des bereinigten Eintrags stimmt nicht – Eintrag verändert';
                RETURN NEXT;
            END IF;
        ELSIF r.pruefsumme IS DISTINCT FROM pacht.fn_vorgang_pruefsumme(r, v_vorher) THEN
            kette := r.kette; aktion_id := r.id;
            befund := 'Prüfsumme stimmt nicht – Eintrag verändert oder Vorgänger entfernt';
            RETURN NEXT;
        END IF;
        v_vorher := r.pruefsumme;
    END LOOP;
    FOR r IN SELECT * FROM pacht.vorgang_aktion a WHERE a.aktion = 'VORGANG_BEREINIGT' AND a.kette IS NOT NULL
             ORDER BY a.kette LOOP
        IF r.details ->> 'pruefsumme' IS DISTINCT FROM pacht.fn_vorgang_bereinigt_summe(
               ARRAY(SELECT x::bigint FROM jsonb_array_elements_text(r.details -> 'aktionen') x)) THEN
            kette := r.kette; aktion_id := r.id;
            befund := 'Bereinigte Einträge passen nicht zum Vermerk der Bereinigung – Einträge verändert';
            RETURN NEXT;
        END IF;
    END LOOP;
    FOR r IN SELECT * FROM pacht.vorgang_aktion a WHERE a.bereinigt_pruefsumme IS NOT NULL
             AND NOT EXISTS (SELECT 1 FROM pacht.vorgang_aktion v WHERE v.aktion = 'VORGANG_BEREINIGT'
                             AND v.kette IS NOT NULL AND v.details -> 'aktionen' @> to_jsonb(a.id))
             ORDER BY a.kette LOOP
        kette := r.kette; aktion_id := r.id;
        befund := 'Eintrag als bereinigt gekennzeichnet, aber ohne Vermerk der Bereinigung';
        RETURN NEXT;
    END LOOP;
END $$;

CREATE OR REPLACE FUNCTION pacht.fn_vorgang_personendaten_bereinigen() RETURNS INTEGER
LANGUAGE plpgsql SET search_path = pacht, public AS $$
DECLARE
    r pacht.vorgang_aktion%ROWTYPE;
    v_details JSONB;
    v_text TEXT;
    v_ids BIGINT[] := ARRAY[]::BIGINT[];
    v_vorgang RECORD;
    n INTEGER := 0;
BEGIN
    IF NOT pg_has_role(session_user, (SELECT nspowner FROM pg_namespace WHERE nspname = 'pacht'), 'MEMBER') THEN
        RAISE EXCEPTION 'Bereinigen darf nur der Eigentümer des Schemas pacht.' USING ERRCODE = 'insufficient_privilege';
    END IF;
    PERFORM pg_advisory_xact_lock(hashtext('pacht.vorgang_versiegeln'));
    PERFORM pacht.fn_vorgang_versiegeln();
    IF EXISTS (SELECT 1 FROM pacht.fn_vorgang_pruefen()) THEN
        RAISE EXCEPTION 'Die Prüfkette der Vorgänge meldet Befunde – vor dem Bereinigen klären (fn_vorgang_pruefen).';
    END IF;
    PERFORM set_config('pacht.vorgang_pflege', 'an', true);
    FOR r IN SELECT * FROM pacht.vorgang_aktion a
             WHERE a.kette IS NOT NULL AND a.bereinigt_pruefsumme IS NULL
               AND (a.details ->> 'tabelle' = 'partei' OR a.aktion IN ('PAECHTER_GEAENDERT', 'PAECHTER_GELOESCHT'))
             ORDER BY a.id FOR UPDATE LOOP
        v_details := r.details;
        v_text := r.text;
        IF r.details ->> 'tabelle' = 'partei' THEN
            IF r.details ? 'aenderung' THEN
                v_details := jsonb_set(v_details, '{aenderung}',
                                       pacht.fn_vorgang_diff_schuetzen('partei', r.details -> 'aenderung'));
            END IF;
            IF r.details ? 'zeile' THEN
                v_details := jsonb_set(v_details, '{zeile}', pacht.fn_vorgang_zeile_schuetzen('partei', r.details -> 'zeile'));
            END IF;
        ELSIF r.aktion = 'PAECHTER_GEAENDERT' THEN
            v_details := pacht.fn_vorgang_diff_schuetzen('partei', r.details);
            IF v_details IS DISTINCT FROM r.details THEN
                v_text := COALESCE(pacht.fn_vorgang_aenderungstext('partei', v_details), r.text);
            END IF;
        ELSIF r.details ? 'zeile' THEN  -- PAECHTER_GELOESCHT
            v_details := jsonb_set(v_details, '{zeile}', pacht.fn_vorgang_zeile_schuetzen('partei', r.details -> 'zeile'));
        END IF;
        IF v_details IS NOT DISTINCT FROM r.details AND v_text IS NOT DISTINCT FROM r.text THEN
            CONTINUE;
        END IF;
        r.details := v_details;
        r.text := v_text;
        UPDATE pacht.vorgang_aktion SET details = v_details, text = v_text,
               bereinigt_pruefsumme = pacht.fn_vorgang_pruefsumme(r, r.pruefsumme)
        WHERE id = r.id;
        v_ids := v_ids || r.id;
        n := n + 1;
    END LOOP;
    PERFORM set_config('pacht.vorgang_pflege', '', true);
    FOR v_vorgang IN SELECT g.id, g.objekt_art, g.objekt_schluessel, array_agg(a.id ORDER BY a.id) AS ids
                     FROM pacht.vorgang_aktion a JOIN pacht.vorgang g ON g.id = a.vorgang_id
                     WHERE a.id = ANY(v_ids)
                     GROUP BY g.id, g.objekt_art, g.objekt_schluessel ORDER BY g.id LOOP
        PERFORM pacht.fn_vorgang_aktion(v_vorgang.objekt_art, v_vorgang.objekt_schluessel, NULL, 'VORGANG_BEREINIGT',
            'TECHNISCH', cardinality(v_vorgang.ids) || ' Einträge ohne Bankverbindung und Kontaktdaten (Datenschutz)',
            jsonb_build_object('aktionen', to_jsonb(v_vorgang.ids),
                               'pruefsumme', pacht.fn_vorgang_bereinigt_summe(v_vorgang.ids)),
            NULL, NULL, NULL, 'Bereinigung');
    END LOOP;
    PERFORM pacht.fn_vorgang_versiegeln();
    RETURN n;
END $$;
REVOKE EXECUTE ON FUNCTION pacht.fn_vorgang_personendaten_bereinigen() FROM PUBLIC;

INSERT INTO pacht.einstellung (schluessel, wert) VALUES ('schema.vorgang', '8bf733c8cc2c2031')
ON CONFLICT (schluessel) DO UPDATE SET wert = EXCLUDED.wert, aktualisiert_am = now();
