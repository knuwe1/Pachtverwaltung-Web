-- Pseudonymisieren gelöschter Pächter (Pachtverwaltung-Core #11): Name und Anschrift nach einer Frist
-- (Einstellung datenschutz.pseudonymisieren_jahre, Vorgabe 10 Jahre ab der Löschung) in Vorgängen, Aufgabennotizen und
-- Löschprotokoll durch „<Partei-Nr.> (gelöscht)“ ersetzen: pacht.fn_paechter_pseudonymisieren()
-- (python -m pachtserver.verwaltung pseudonymisieren). fn_vorgang_pruefen rechnet ältere Vermerke einer Bereinigung mit
-- den dort festgehaltenen früheren Prüfsummen nach. Dieselben Funktionen wie in der Laufzeit-DDL des Kerns
-- (pachtkern/vorgang.py, ein Test hält sie gleich); die Versionsmarke ist deren neuer Stand. Die Frist ist eine
-- geschützte Einstellung (09_rechte_arbeitsplatz.sql des Kerns, nach jeder Migration eingespielt).


CREATE OR REPLACE FUNCTION pacht.fn_vorgang_bereinigt_summe_bis(p_ids BIGINT[], p_kette BIGINT) RETURNS TEXT
LANGUAGE sql STABLE AS $$
    SELECT encode(sha256(convert_to(COALESCE(string_agg(a.id::text || ':' || COALESCE(
        (SELECT v.details -> 'vorher' ->> a.id::text FROM pacht.vorgang_aktion v
         WHERE v.aktion = 'VORGANG_BEREINIGT' AND v.kette > p_kette AND v.details -> 'vorher' ? a.id::text
         ORDER BY v.kette LIMIT 1),
        a.bereinigt_pruefsumme, ''), ',' ORDER BY a.id), ''), 'UTF8')), 'hex')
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
        IF r.details ->> 'pruefsumme' IS DISTINCT FROM pacht.fn_vorgang_bereinigt_summe_bis(
               ARRAY(SELECT x::bigint FROM jsonb_array_elements_text(r.details -> 'aktionen') x), r.kette) THEN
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

CREATE OR REPLACE FUNCTION pacht.fn_vorgang_pseudonym_felder() RETURNS TEXT[] LANGUAGE sql IMMUTABLE AS $$
    SELECT ARRAY['anrede', 'nachname_oder_firma', 'vorname', 'betriebsnummer_lw', 'strasse_hausnr', 'plz', 'ort',
                 'bemerkung']
$$;

CREATE OR REPLACE FUNCTION pacht.fn_vorgang_zeile_pseudonym(p JSONB) RETURNS JSONB LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE WHEN jsonb_typeof(p) = 'object' THEN p || COALESCE((
        SELECT jsonb_object_agg(k, to_jsonb('(pseudonymisiert)'::text))
        FROM unnest(pacht.fn_vorgang_pseudonym_felder()) k WHERE NULLIF(p ->> k, '') IS NOT NULL), '{}'::jsonb)
        ELSE p END
$$;

CREATE OR REPLACE FUNCTION pacht.fn_vorgang_diff_pseudonym(p JSONB) RETURNS JSONB LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE WHEN jsonb_typeof(p) = 'object' THEN p || COALESCE((
        SELECT jsonb_object_agg(k, jsonb_build_array(
            CASE WHEN NULLIF(p -> k ->> 0, '') IS NULL THEN p -> k -> 0 ELSE to_jsonb('(pseudonymisiert)'::text) END,
            CASE WHEN NULLIF(p -> k ->> 1, '') IS NULL THEN p -> k -> 1 ELSE to_jsonb('(pseudonymisiert)'::text) END))
        FROM unnest(pacht.fn_vorgang_pseudonym_felder()) k WHERE jsonb_typeof(p -> k) = 'array'), '{}'::jsonb)
        ELSE p END
$$;

CREATE OR REPLACE FUNCTION pacht.fn_vorgang_namen_ersetzen(p_text TEXT, p_namen TEXT[], p_nr TEXT, p_pseudonym TEXT)
RETURNS TEXT LANGUAGE plpgsql IMMUTABLE AS $$
DECLARE
    v_name TEXT;
BEGIN
    IF p_text IS NULL THEN
        RETURN NULL;
    END IF;
    FOREACH v_name IN ARRAY COALESCE(p_namen, ARRAY[]::TEXT[]) LOOP
        p_text := replace(p_text, v_name || ' (' || p_nr || ')', p_pseudonym);
        p_text := replace(p_text, v_name, p_pseudonym);
    END LOOP;
    RETURN p_text;
END $$;

CREATE OR REPLACE FUNCTION pacht.fn_paechter_pseudonymisieren(p_probelauf BOOLEAN DEFAULT TRUE,
                                                              p_jahre INTEGER DEFAULT NULL)
RETURNS TABLE (partei_id INTEGER, pseudonym TEXT, geloescht_am TIMESTAMPTZ, eintraege INTEGER, notizen INTEGER,
               loeschungen INTEGER)
LANGUAGE plpgsql SET search_path = pacht, public AS $$
#variable_conflict use_column
DECLARE
    v_jahre INTEGER;
    g RECORD;
    r pacht.vorgang_aktion%ROWTYPE;
    v_nr TEXT;
    v_namen TEXT[];
    v_name TEXT;
    v_text TEXT;
    v_grund TEXT;
    v_details JSONB;
    v_ids BIGINT[];
    v_vorher JSONB;
    v_vorgang RECORD;
    v_n INTEGER;
BEGIN
    IF NOT pg_has_role(session_user, (SELECT nspowner FROM pg_namespace WHERE nspname = 'pacht'), 'MEMBER') THEN
        RAISE EXCEPTION 'Pseudonymisieren darf nur der Eigentümer des Schemas pacht.' USING ERRCODE = 'insufficient_privilege';
    END IF;
    v_jahre := COALESCE(p_jahre, (SELECT NULLIF(btrim(e.wert), '')::integer FROM pacht.einstellung e
                                  WHERE e.schluessel = 'datenschutz.pseudonymisieren_jahre'), 10);
    IF v_jahre < 1 THEN
        RAISE EXCEPTION 'Die Frist zum Pseudonymisieren muss mindestens ein Jahr betragen.';
    END IF;
    IF NOT p_probelauf THEN
        PERFORM pg_advisory_xact_lock(hashtext('pacht.vorgang_versiegeln'));
        PERFORM pacht.fn_vorgang_versiegeln();
        IF EXISTS (SELECT 1 FROM pacht.fn_vorgang_pruefen()) THEN
            RAISE EXCEPTION 'Die Prüfkette der Vorgänge meldet Befunde – vor dem Pseudonymisieren klären (fn_vorgang_pruefen).';
        END IF;
    END IF;
    FOR g IN
        SELECT v.id AS vorgang_id, v.objekt_schluessel AS schluessel, v.bezeichnung, l.zeitpunkt, l.zeile
        FROM pacht.vorgang v
        CROSS JOIN LATERAL (SELECT a.zeitpunkt, a.details -> 'zeile' AS zeile FROM pacht.vorgang_aktion a
                            WHERE a.vorgang_id = v.id AND a.aktion = 'PAECHTER_GELOESCHT'
                            ORDER BY a.id DESC LIMIT 1) l
        WHERE v.objekt_art = 'PAECHTER' AND v.objekt_schluessel ~ '^[0-9]+$'
          AND l.zeitpunkt < now() - make_interval(years => v_jahre)
          AND NOT EXISTS (SELECT 1 FROM pacht.partei p WHERE p.id = v.objekt_schluessel::integer)
          AND NOT EXISTS (SELECT 1 FROM pacht.vorgang_aktion b WHERE b.vorgang_id = v.id
                          AND b.aktion = 'VORGANG_BEREINIGT' AND b.details ->> 'anlass' = 'pseudonymisierung')
        ORDER BY v.id
    LOOP
        partei_id := g.schluessel::integer;
        v_nr := COALESCE(NULLIF(g.zeile ->> 'partei_nr', ''), 'P' || g.schluessel);
        pseudonym := v_nr || ' (gelöscht)';
        geloescht_am := g.zeitpunkt;
        -- jeder Name, unter dem der Pächter im Vorgang stand (auch vor einer Namensänderung), mindestens 3 Zeichen
        WITH q AS (
            SELECT a.details -> 'zeile' AS z,
                   CASE WHEN a.aktion = 'PAECHTER_GEAENDERT' THEN a.details ELSE a.details -> 'aenderung' END AS d
            FROM pacht.vorgang_aktion a WHERE a.vorgang_id = g.vorgang_id),
        nn AS (SELECT z ->> 'nachname_oder_firma' AS w FROM q WHERE jsonb_typeof(z) = 'object'
               UNION SELECT d -> 'nachname_oder_firma' ->> i FROM q, generate_series(0, 1) i
                     WHERE jsonb_typeof(d -> 'nachname_oder_firma') = 'array'),
        vn AS (SELECT NULLIF(z ->> 'vorname', '') AS w FROM q WHERE jsonb_typeof(z) = 'object'
               UNION SELECT NULLIF(d -> 'vorname' ->> i, '') FROM q, generate_series(0, 1) i
                     WHERE jsonb_typeof(d -> 'vorname') = 'array'),
        namen AS (SELECT nn.w || COALESCE(', ' || vn.w, '') AS name FROM nn CROSS JOIN vn
                  WHERE NULLIF(nn.w, '') IS NOT NULL
                  UNION SELECT g.bezeichnung)
        SELECT array_agg(name ORDER BY length(name) DESC, name) INTO v_namen FROM namen
        WHERE length(name) >= 3 AND name NOT LIKE '(%)' AND name <> pseudonym;
        v_ids := ARRAY[]::BIGINT[];
        v_n := 0;
        FOR r IN SELECT a.* FROM pacht.vorgang_aktion a
                 WHERE a.aktion <> 'VORGANG_BEREINIGT'
                   AND (a.vorgang_id = g.vorgang_id
                        OR EXISTS (SELECT 1 FROM unnest(ARRAY['paechter_id', 'alt', 'neu', 'von', 'nach']) k
                                   WHERE a.details -> k = to_jsonb(g.schluessel::integer)))
                 ORDER BY a.id FOR UPDATE LOOP
            v_details := r.details;
            v_text := r.text;
            IF r.vorgang_id = g.vorgang_id THEN
                IF jsonb_typeof(v_details) = 'object' AND v_details ? 'zeile' THEN
                    v_details := jsonb_set(v_details, '{zeile}', pacht.fn_vorgang_zeile_pseudonym(v_details -> 'zeile'));
                END IF;
                IF jsonb_typeof(v_details) = 'object' AND v_details ? 'aenderung' THEN
                    v_details := jsonb_set(v_details, '{aenderung}',
                                           pacht.fn_vorgang_diff_pseudonym(v_details -> 'aenderung'));
                END IF;
                IF r.aktion = 'PAECHTER_GEAENDERT' THEN
                    v_details := pacht.fn_vorgang_diff_pseudonym(v_details);
                    IF v_details IS DISTINCT FROM r.details THEN
                        v_text := COALESCE(pacht.fn_vorgang_aenderungstext('partei', v_details), v_text);
                    END IF;
                END IF;
            END IF;
            v_text := pacht.fn_vorgang_namen_ersetzen(v_text, v_namen, v_nr, pseudonym);
            v_grund := pacht.fn_vorgang_namen_ersetzen(r.grund, v_namen, v_nr, pseudonym);
            IF v_details IS NOT DISTINCT FROM r.details AND v_text IS NOT DISTINCT FROM r.text
               AND v_grund IS NOT DISTINCT FROM r.grund THEN
                CONTINUE;
            END IF;
            v_n := v_n + 1;
            IF p_probelauf THEN
                CONTINUE;
            END IF;
            IF r.bereinigt_pruefsumme IS NOT NULL THEN
                v_vorher := COALESCE(v_vorher, '{}'::jsonb) || jsonb_build_object(r.id::text, r.bereinigt_pruefsumme);
            END IF;
            r.details := v_details;
            r.text := v_text;
            r.grund := v_grund;
            PERFORM set_config('pacht.vorgang_pflege', 'an', true);
            UPDATE pacht.vorgang_aktion SET details = v_details, text = v_text, grund = v_grund,
                   bereinigt_pruefsumme = pacht.fn_vorgang_pruefsumme(r, r.pruefsumme)
            WHERE id = r.id;
            PERFORM set_config('pacht.vorgang_pflege', '', true);
            v_ids := v_ids || r.id;
        END LOOP;
        eintraege := v_n;

        -- Aufgabennotizen „Pächter <Name> (<Nr.>) gelöscht …“ (pachtkern/paechter_entfernen.py)
        notizen := 0;
        IF to_regclass('pacht.aufgabe_notiz') IS NOT NULL THEN
            FOREACH v_name IN ARRAY COALESCE(v_namen, ARRAY[]::TEXT[]) LOOP
                IF p_probelauf THEN
                    notizen := notizen + (SELECT count(*) FROM pacht.aufgabe_notiz n
                                          WHERE strpos(n.text, 'Pächter ' || v_name || ' (' || v_nr || ')') > 0);
                ELSE
                    UPDATE pacht.aufgabe_notiz n SET text = replace(n.text, 'Pächter ' || v_name || ' (' || v_nr || ')',
                                                                    'Pächter ' || v_nr)
                    WHERE strpos(n.text, 'Pächter ' || v_name || ' (' || v_nr || ')') > 0;
                    GET DIAGNOSTICS v_n = ROW_COUNT;
                    notizen := notizen + v_n;
                END IF;
            END LOOP;
        END IF;

        -- Löschprotokoll der Verträge (Spalte paechter; die Pächter-ID steht in daten)
        loeschungen := 0;
        IF to_regclass('pacht.vertrag_loeschung') IS NOT NULL THEN
            IF p_probelauf THEN
                loeschungen := (SELECT count(*) FROM pacht.vertrag_loeschung l
                                WHERE l.daten ->> 'paechter_id' = g.schluessel AND l.paechter IS DISTINCT FROM pseudonym);
            ELSE
                UPDATE pacht.vertrag_loeschung l SET paechter = pseudonym
                WHERE l.daten ->> 'paechter_id' = g.schluessel AND l.paechter IS DISTINCT FROM pseudonym;
                GET DIAGNOSTICS loeschungen = ROW_COUNT;
            END IF;
        END IF;

        IF NOT p_probelauf THEN
            UPDATE pacht.vorgang SET bezeichnung = pseudonym,
                   abschlussgrund = pacht.fn_vorgang_namen_ersetzen(abschlussgrund, v_namen, v_nr, pseudonym)
            WHERE id = g.vorgang_id;
            -- je betroffenem Vorgang ein Vermerk; der Vorgang des Pächters bekommt ihn immer (erledigt-Kennzeichen)
            FOR v_vorgang IN
                SELECT o.id, o.objekt_art, o.objekt_schluessel,
                       COALESCE(array_agg(a.id ORDER BY a.id) FILTER (WHERE a.id IS NOT NULL), ARRAY[]::BIGINT[]) AS ids
                FROM pacht.vorgang o LEFT JOIN pacht.vorgang_aktion a ON a.vorgang_id = o.id AND a.id = ANY(v_ids)
                WHERE o.id = g.vorgang_id OR a.id IS NOT NULL
                GROUP BY o.id, o.objekt_art, o.objekt_schluessel ORDER BY o.id LOOP
                PERFORM pacht.fn_vorgang_aktion(v_vorgang.objekt_art, v_vorgang.objekt_schluessel, NULL,
                    'VORGANG_BEREINIGT', 'TECHNISCH',
                    cardinality(v_vorgang.ids) || ' Einträge pseudonymisiert: Pächter ' || pseudonym || ', '
                    || v_jahre || ' Jahre nach der Löschung (Datenschutz)',
                    jsonb_strip_nulls(jsonb_build_object(
                        'anlass', 'pseudonymisierung', 'partei_id', partei_id, 'jahre', v_jahre,
                        'aktionen', to_jsonb(v_vorgang.ids),
                        'pruefsumme', pacht.fn_vorgang_bereinigt_summe(v_vorgang.ids),
                        'vorher', (SELECT jsonb_object_agg(k, w) FROM jsonb_each_text(v_vorher) AS e(k, w)
                                   WHERE k::bigint = ANY(v_vorgang.ids)))),
                    NULL, NULL, NULL, 'Pseudonymisierung');
            END LOOP;
            v_vorher := NULL;
        END IF;
        RETURN NEXT;
    END LOOP;
    IF NOT p_probelauf THEN
        PERFORM pacht.fn_vorgang_versiegeln();
    END IF;
END $$;

REVOKE EXECUTE ON FUNCTION pacht.fn_paechter_pseudonymisieren(BOOLEAN, INTEGER) FROM PUBLIC;

INSERT INTO pacht.einstellung (schluessel, wert) VALUES ('schema.vorgang', '798fce4c324ca79a')
ON CONFLICT (schluessel) DO UPDATE SET wert = EXCLUDED.wert, aktualisiert_am = now();
