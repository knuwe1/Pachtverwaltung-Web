-- ALKIS-Fortführungen als Arbeitsliste (Phase 4.4, #370): offene Fortführungen (pacht.v_alkis_fortfuehrung_konflikte)
-- lassen sich je Pachtfläche mit Vermerk zurückstellen. „Offen“ = keine Zeile; „erledigt“ = übernommen
-- (pacht.fn_resolve_alkis_fortfuehrung, Eintrag in pacht.fortfuehrung_historie) – dann gibt es keinen Konflikt mehr
-- und die Zeile wird entfernt. Nur ergänzend; das Plugin kennt die Tabelle nicht und braucht sie nicht.
CREATE TABLE IF NOT EXISTS pacht.fortfuehrung_zurueckgestellt (
    pacht_flaeche_id INTEGER PRIMARY KEY REFERENCES pacht.pacht_flaeche (id) ON DELETE CASCADE,
    vermerk          TEXT NOT NULL,
    wiedervorlage    DATE,
    akteur           TEXT NOT NULL,
    angelegt_am      TIMESTAMPTZ NOT NULL DEFAULT now()
);
COMMENT ON TABLE pacht.fortfuehrung_zurueckgestellt IS
    'Zurückgestellte ALKIS-Fortführungen je Pachtfläche mit Vermerk und Wiedervorlage (Web-Anwendung, #370)';
GRANT SELECT, INSERT, UPDATE, DELETE ON pacht.fortfuehrung_zurueckgestellt TO pacht_arbeitsplatz;
