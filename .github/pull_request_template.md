## Inhalt

<!-- Was ändert sich und warum? Bezug: Closes #… bzw. Refs #… -->

## Tests

<!-- Was wurde wie geprüft? -->

## Definition of Done

- [ ] Tests laufen ohne Fehler (`python3 -m unittest discover -s tests`); neue Funktionen haben eigene Tests
- [ ] Datenbankänderungen stehen in Init-Skript **und** Laufzeit-DDL
- [ ] Dokumentation angepasst: Bedienungsanleitung, betroffene Seiten unter `docs/` (inkl. Status), README bei Installationsänderungen
- [ ] Bei Oberflächenänderungen: Screenshots neu erzeugt (`make handbuch`)
- [ ] Keine echten personenbezogenen Daten oder Katasterdaten enthalten
- [ ] Bei sicherheitsrelevanten Änderungen und vor jeder Veröffentlichung: `docs/sicherheit/asvs-stufe2.md` und `docs/sicherheit/grundschutz.md` geprüft
