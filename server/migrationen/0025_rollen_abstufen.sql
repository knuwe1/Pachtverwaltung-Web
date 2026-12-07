-- Abgestufte Datenbankrollen (Pachtverwaltung-Core #9): pacht_lesen < pacht_arbeitsplatz < pacht_verwaltung,
-- geschützte Einstellungen (Trigger trg_einstellung_schutz) und die Kataloge Aktionsarten und Ersteller nur für die
-- Verwaltung. Rollen, Trigger und Rechte legt 09_rechte_arbeitsplatz.sql an, das nach jeder Migration läuft
-- (migration._rechte_erneuern); der technische Benutzer der Web-Anwendung erhält dort pacht_verwaltung.
-- Hier nur der neue Stand der Laufzeit-DDL „Vorgänge“ (Rechteblock in 22_vorgang.sql: Aktionsarten nicht mehr für
-- pacht_arbeitsplatz schreibbar), damit das Plugin im Parallelbetrieb kein Datenbank-Update verlangt.

INSERT INTO pacht.einstellung (schluessel, wert) VALUES ('schema.vorgang', 'dcea9ac49e573077')
ON CONFLICT (schluessel) DO UPDATE SET wert = EXCLUDED.wert, aktualisiert_am = now();
