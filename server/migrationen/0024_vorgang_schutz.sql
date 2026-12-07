-- Vorgangsprotokoll gegen Abschalten und Fälschen sichern (Pachtverwaltung-Core #8, Kern 1.2): dieselben Funktionen wie
-- in kern/pachtkern/schema/init/22_vorgang.sql und 11_pachtflaeche_beenden.sql bzw. der Laufzeit-DDL des Kerns; die
-- Versionsmarken sind deren neuer Stand.
-- - Schalter pacht.vorgang / pacht.protokoll = 'aus' wirken nur für den Eigentümer und die Rolle pacht_bestand
-- - Einträge schreibt nur pacht.fn_vorgang_aktion (SECURITY DEFINER); der Trigger trg_vorgang_aktion_eintrag setzt
--   db_benutzer und Zeitpunkt
-- - Anker: pacht.fn_vorgang_anker_pruefen (Integritätsprüfung vergleicht mit der vorigen Prüfung)
-- Die Rechte (kein INSERT auf vorgang_aktion für Arbeitsplätze, Historie und Löschprotokoll nur anfügen, EXECUTE nicht
-- für PUBLIC) setzt 09_rechte_arbeitsplatz.sql, das nach jeder Migration läuft (migration._rechte_erneuern).

CREATE OR REPLACE FUNCTION pacht.fn_protokoll_pflege_erlaubt() RETURNS BOOLEAN LANGUAGE plpgsql STABLE AS $$
BEGIN
    IF pg_has_role(session_user, (SELECT nspowner FROM pg_namespace WHERE nspname = 'pacht'), 'MEMBER') THEN
        RETURN TRUE;
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'pacht_bestand') THEN
        RETURN pg_has_role(session_user, 'pacht_bestand', 'MEMBER');
    END IF;
    RETURN FALSE;
END $$;

CREATE OR REPLACE FUNCTION pacht.fn_protokoll_aus(p_schalter TEXT) RETURNS BOOLEAN LANGUAGE plpgsql STABLE AS $$
BEGIN
    IF COALESCE(current_setting(p_schalter, true), '') <> 'aus' THEN
        RETURN FALSE;
    END IF;
    RETURN pacht.fn_protokoll_pflege_erlaubt();
END $$;

CREATE OR REPLACE FUNCTION pacht.fn_vorgang_aktion_eintrag() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT pacht.fn_protokoll_pflege_erlaubt() THEN
        NEW.db_benutzer := session_user;
        NEW.zeitpunkt := clock_timestamp();
        NEW.kette := NULL;
        NEW.pruefsumme := NULL;
    END IF;
    RETURN NEW;
END $$;

DROP TRIGGER IF EXISTS trg_vorgang_aktion_eintrag ON pacht.vorgang_aktion;
CREATE TRIGGER trg_vorgang_aktion_eintrag BEFORE INSERT ON pacht.vorgang_aktion
    FOR EACH ROW EXECUTE FUNCTION pacht.fn_vorgang_aktion_eintrag();

CREATE OR REPLACE FUNCTION pacht.fn_vorgang_anker_pruefen(p_kette BIGINT, p_pruefsumme TEXT) RETURNS TEXT
LANGUAGE sql STABLE AS $$
    SELECT CASE
        WHEN p_kette IS NULL OR p_kette <= 0 THEN NULL
        WHEN NOT EXISTS (SELECT 1 FROM pacht.vorgang_aktion WHERE kette = p_kette)
            THEN 'Anker: Eintrag Nr. ' || p_kette || ' fehlt – Kette gekürzt oder neu aufgebaut'
        WHEN (SELECT pruefsumme FROM pacht.vorgang_aktion WHERE kette = p_kette) IS DISTINCT FROM p_pruefsumme
            THEN 'Anker: Prüfsumme von Eintrag Nr. ' || p_kette || ' weicht vom festgehaltenen Stand ab'
    END
$$;

CREATE OR REPLACE FUNCTION pacht.fn_vorgang_aktion(
    p_art TEXT, p_schluessel TEXT, p_bezeichnung TEXT, p_aktion TEXT, p_ebene TEXT, p_text TEXT,
    p_details JSONB DEFAULT NULL, p_grund TEXT DEFAULT NULL, p_zeitpunkt TIMESTAMPTZ DEFAULT NULL,
    p_akteur TEXT DEFAULT NULL, p_quelle TEXT DEFAULT NULL)
RETURNS BIGINT LANGUAGE plpgsql SECURITY DEFINER SET search_path = pacht, public AS $$
DECLARE
    v_vorgang INTEGER;
    v_akteur TEXT;
    v_id BIGINT;
BEGIN
    IF p_schluessel IS NULL OR btrim(p_schluessel) = '' THEN
        RETURN NULL;
    END IF;
    -- Einträge schreibt nur diese Funktion (Arbeitsplätze haben kein INSERT auf vorgang_aktion, Core #8); einen
    -- früheren Zeitpunkt dürfen nur Eigentümer und pacht_bestand angeben (Altbestand, Sicherung)
    IF NOT pacht.fn_protokoll_pflege_erlaubt() THEN
        p_zeitpunkt := NULL;
    END IF;
    v_vorgang := pacht.fn_vorgang(p_art, p_schluessel, p_bezeichnung, p_zeitpunkt);
    IF p_bezeichnung IS NOT NULL THEN
        UPDATE pacht.vorgang SET bezeichnung = p_bezeichnung
        WHERE id = v_vorgang AND bezeichnung IS DISTINCT FROM p_bezeichnung;
    END IF;
    v_akteur := COALESCE(NULLIF(p_akteur, ''), NULLIF(current_setting('pacht.bearbeiter', true), ''), session_user);
    INSERT INTO pacht.vorgang_aktion (vorgang_id, zeitpunkt, akteur, akteur_name, aktion, ebene, text, grund, details,
                                      quelle, geschaeftsvorfall)
    VALUES (v_vorgang, COALESCE(p_zeitpunkt, clock_timestamp()), v_akteur,
            (SELECT e.name || COALESCE(', ' || e.dienststelle, '') FROM pacht.ersteller e
             WHERE e.anmeldename IS NOT NULL AND lower(e.anmeldename) = lower(v_akteur) LIMIT 1),
            p_aktion, p_ebene, p_text,
            COALESCE(NULLIF(p_grund, ''), NULLIF(current_setting('pacht.aenderungsgrund', true), '')),
            p_details,
            COALESCE(NULLIF(p_quelle, ''), NULLIF(current_setting('pacht.quelle', true), ''),
                     CASE WHEN current_setting('application_name', true) ILIKE 'QGIS%'
                               OR current_setting('application_name', true) ILIKE '% external'
                          THEN 'QGIS (Kartenbearbeitung)' END,
                     NULLIF(current_setting('application_name', true), ''), 'Datenbank'),
            txid_current())
    RETURNING id INTO v_id;
    RETURN v_id;
END $$;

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
        v_tech := v_tech || jsonb_build_object('aenderung', v_diff);
    ELSE
        v_tech := v_tech || jsonb_build_object('zeile', v_zeile);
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
            v_text := pacht.fn_vorgang_aenderungstext('partei', v_diff);
            IF v_text IS NOT NULL THEN
                PERFORM pacht.fn_vorgang_aktion('PAECHTER', v_schluessel, v_bez, 'PAECHTER_GEAENDERT', 'BEARBEITUNG',
                    v_text, v_diff - 'aktualisiert_am');
            END IF;
        ELSE
            PERFORM pacht.fn_vorgang_aktion('PAECHTER', v_schluessel, v_bez, 'PAECHTER_GELOESCHT', 'FACHLICH',
                'Pächter ' || v_bez || ' gelöscht', jsonb_build_object('zeile', v_alt));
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
    IF pacht.fn_protokoll_aus('pacht.vorgang') OR v_gml IS NULL THEN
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

CREATE OR REPLACE FUNCTION pacht.fn_vorgang_historie() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    v_code TEXT := pacht.fn_vorgang_historie_code(NEW.ereignis_typ);
BEGIN
    IF pacht.fn_protokoll_aus('pacht.vorgang') THEN
        RETURN NULL;
    END IF;
    PERFORM pacht.fn_vorgang_aktion('VERTRAG', NEW.vertrag_id::text, pacht.fn_vorgang_vertrag_nr(NEW.vertrag_id),
        v_code, COALESCE((SELECT ebene FROM pacht.vorgang_aktionsart WHERE code = v_code), 'FACHLICH'),
        pacht.fn_vorgang_historie_text(NEW),
        jsonb_build_object('historie_id', NEW.id, 'ereignis_typ', NEW.ereignis_typ, 'pacht_flaeche_id', NEW.pacht_flaeche_id,
                           'differenz_m2', NEW.differenz_flaeche_m2),
        NEW.bemerkung, NULL, NULLIF(NEW.bearbeiter, ''));
    RETURN NULL;
END $$;

CREATE OR REPLACE FUNCTION pacht.fn_vorgang_kopie() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF pacht.fn_protokoll_aus('pacht.vorgang') THEN
        RETURN NULL;
    END IF;
    IF TG_OP = 'INSERT' THEN
        PERFORM pacht.fn_vorgang_aktion('VERTRAG', NEW.vertrag_id::text, pacht.fn_vorgang_vertrag_nr(NEW.vertrag_id),
            'VERTRAG_KOPIERT', 'FACHLICH', 'aus Vertrag ' || COALESCE(NEW.ursprung_nummer, '?') || ' entstanden ('
            || CASE NEW.art WHEN 'VERVIELFAELTIGUNG' THEN 'Vervielfältigung' ELSE 'Kopie' END || ', Flächen '
            || lower(COALESCE(NEW.flaechen, '–')) || ')', jsonb_build_object('ursprung_id', NEW.ursprung_id, 'art', NEW.art));
        IF NEW.ursprung_id IS NOT NULL THEN
            PERFORM pacht.fn_vorgang_aktion('VERTRAG', NEW.ursprung_id::text, pacht.fn_vorgang_vertrag_nr(NEW.ursprung_id),
                'VERTRAG_KOPIERT', 'FACHLICH', 'kopiert nach Vertrag ' || COALESCE(pacht.fn_vorgang_vertrag_nr(NEW.vertrag_id), '?')
                || ' (Flächen ' || lower(COALESCE(NEW.flaechen, '–')) || ')', jsonb_build_object('kopie_id', NEW.vertrag_id, 'art', NEW.art));
        END IF;
    ELSIF NEW.geprueft_am IS NOT NULL AND OLD.geprueft_am IS NULL THEN
        PERFORM pacht.fn_vorgang_aktion('VERTRAG', NEW.vertrag_id::text, pacht.fn_vorgang_vertrag_nr(NEW.vertrag_id),
            'KLON_GEPRUEFT', 'FACHLICH', 'Kopie geprüft – Kennzeichen „noch zu prüfen“ entfernt', NULL, NULL, NULL,
            NULLIF(NEW.geprueft_von, ''));
    END IF;
    RETURN NULL;
END $$;

CREATE OR REPLACE FUNCTION pacht.fn_vorgang_aufgabe() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    v_code TEXT;
BEGIN
    IF pacht.fn_protokoll_aus('pacht.vorgang') OR NEW.vertrag_id IS NULL THEN
        RETURN NULL;
    END IF;
    IF TG_OP = 'INSERT' THEN
        v_code := 'AUFGABE_ANGELEGT';
    ELSIF NEW.erledigt_am IS NOT NULL AND OLD.erledigt_am IS NULL THEN
        v_code := CASE WHEN NEW.status = 'VERWORFEN' THEN 'AUFGABE_VERWORFEN' ELSE 'AUFGABE_ERLEDIGT' END;
    ELSIF NEW.erledigt_am IS NULL AND OLD.erledigt_am IS NOT NULL THEN
        v_code := 'AUFGABE_WIEDER_OFFEN';
    ELSE
        RETURN NULL;
    END IF;
    PERFORM pacht.fn_vorgang_aktion('VERTRAG', NEW.vertrag_id::text, pacht.fn_vorgang_vertrag_nr(NEW.vertrag_id),
        v_code, 'FACHLICH', '„' || NEW.titel || '“' || CASE WHEN v_code = 'AUFGABE_ANGELEGT' AND NEW.faellig_am IS NOT NULL
                                                       THEN ', fällig am ' || to_char(NEW.faellig_am, 'DD.MM.YYYY') ELSE '' END,
        jsonb_build_object('aufgabe_id', NEW.id), CASE WHEN v_code IN ('AUFGABE_ERLEDIGT', 'AUFGABE_VERWORFEN')
                                                       THEN NEW.erledigt_notiz END,
        NULL, CASE WHEN v_code IN ('AUFGABE_ERLEDIGT', 'AUFGABE_VERWORFEN') THEN NULLIF(NEW.erledigt_von, '') END);
    RETURN NULL;
END $$;

CREATE OR REPLACE FUNCTION pacht.trg_fn_pacht_flaeche_loesch_protokoll()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
DECLARE
    v_alt NUMERIC(12, 2) := ROUND(ST_Area(OLD.geom)::numeric, 2);
BEGIN
    IF pacht.fn_protokoll_aus('pacht.protokoll')
       OR NOT EXISTS (SELECT 1 FROM pacht.vertrag WHERE id = OLD.vertrag_id) THEN
        RETURN OLD;
    END IF;
    INSERT INTO pacht.fortfuehrung_historie (
        vertrag_id, pacht_flaeche_id, ereignis_typ, alt_flurstuecke_text, neu_flurstuecke_text,
        differenz_flaeche_m2, bearbeiter, bemerkung, alt_geom, alt_flaeche_m2, neu_flaeche_m2, los_bezeichnung
    ) VALUES (
        OLD.vertrag_id, OLD.id, 'PACHTFLAECHE_GELOESCHT',
        'Fläche vorher: ' || v_alt || ' m²', 'Pachtfläche gelöscht',
        -v_alt,
        COALESCE(NULLIF(current_setting('pacht.bearbeiter', true), ''), session_user),
        COALESCE(NULLIF(current_setting('pacht.aenderungsgrund', true), ''), 'Pachtfläche gelöscht'),
        OLD.geom, v_alt, 0, OLD.los_bezeichnung
    );
    RETURN OLD;
END;
$$;

INSERT INTO pacht.einstellung (schluessel, wert) VALUES ('schema.vorgang', '7cef0c1de4c430a2'),
    ('schema.pachtflaeche_status', 'b76d7043cf42b039')
ON CONFLICT (schluessel) DO UPDATE SET wert = EXCLUDED.wert, aktualisiert_am = now();
