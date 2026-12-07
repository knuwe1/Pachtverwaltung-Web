-- Bindung der Kennung an das Konto (#37, Rest aus #13): Die Kennung einer Person (Benutzername, preferred_username)
-- bestimmt, wem Aufträge, Dateien, Außendienstaufträge und Gebiete gehören. Bei der ersten Anmeldung wird sie je
-- Anmeldebereich an die unveränderliche Konto-ID (sub) gebunden. Kommt derselbe Name später mit einer anderen ID –
-- Konto gelöscht und der Name neu vergeben –, weist die API die Anmeldung ab. Lösen nur der Betrieb
-- (python -m pachtserver.verwaltung bindung-loesen).
-- Im Schema pacht_protokoll: nur die technischen Benutzer der Web-Anwendung, nicht die QGIS-Arbeitsplätze.
CREATE TABLE IF NOT EXISTS pacht_protokoll.anmeldung_bindung (
    bereich             text NOT NULL,
    kennung             text NOT NULL,
    sub                 text NOT NULL,
    erste_anmeldung     timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (bereich, kennung)
);
COMMENT ON TABLE pacht_protokoll.anmeldung_bindung IS
    'Kennung (Benutzername) je Anmeldebereich an die Konto-ID (sub) gebunden – keine Übernahme fremder Besitzrechte (#37)';

REVOKE ALL ON pacht_protokoll.anmeldung_bindung FROM PUBLIC;
GRANT SELECT, INSERT ON pacht_protokoll.anmeldung_bindung TO pacht_protokoll;
