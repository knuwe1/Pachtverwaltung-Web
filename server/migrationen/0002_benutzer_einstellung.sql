-- Persönliche Einstellungen der Web-Anwendung (Konzept Kap. 5, #271): Spalten, Ansichten, zuletzt geöffnet …
-- je Person und Schlüssel ein Wert. Heute liegen solche Einstellungen im QGIS-Profil je Rechner.
-- Neue Tabelle – das Plugin bemerkt sie nicht (nur erweitern, Parallelbetrieb).
CREATE TABLE IF NOT EXISTS pacht.benutzer_einstellung (
    benutzer        text NOT NULL,
    schluessel      text NOT NULL,
    wert            jsonb NOT NULL,
    geaendert_am    timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (benutzer, schluessel)
);
COMMENT ON TABLE pacht.benutzer_einstellung IS
    'Persönliche Einstellungen der Web-Anwendung je Anmeldekennung (Schlüssel z. B. „vertraege.spalten“)';
