-- Prüfung hochgeladener Dateien (Sicherheitsprüfung 12/2026, #45): ein Virenfund steht im Zugriffsprotokoll.
ALTER TABLE pacht_protokoll.zugriff DROP CONSTRAINT IF EXISTS zugriff_aktion_check;
ALTER TABLE pacht_protokoll.zugriff ADD CONSTRAINT zugriff_aktion_check
    CHECK (aktion IN ('export', 'auskunft', 'bankverbindung', 'lesen', 'virenfund'));
