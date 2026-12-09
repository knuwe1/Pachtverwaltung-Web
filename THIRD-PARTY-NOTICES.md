# Komponenten Dritter – Pachtverwaltung-Web

Wo die Lizenzhinweise der Komponenten Dritter stehen, die mit der Web-Anwendung weitergegeben werden. Lizenz und Urheber der Pachtverwaltung selbst: [LICENSE](LICENSE) und [NOTICE](NOTICE).

| Teil | Was weitergegeben wird | Lizenzhinweise |
| --- | --- | --- |
| Oberfläche (Image `client`) | JavaScript-Bundle mit npm-Paketen aus `client/package-lock.json` | `THIRD-PARTY-NOTICES.txt` neben `index.html`, im Browser unter `/THIRD-PARTY-NOTICES.txt` und in der Hilfe unter „Über die Pachtverwaltung“ → Lizenz |
| Server (Image `api`) | Python-Pakete aus `server/requirements.txt` | Lizenztexte in den `*.dist-info`-Ordnern der Pakete im Image (`site-packages`) |
| Kern `kern/` | Pachtverwaltung-Core, Apache-2.0, mit Leaflet 1.9.4 (BSD-2-Clause) | `kern/LICENSE`, `kern/NOTICE`, `kern/pachtkern/web/leaflet/LICENSE`; im Server-Image unter `/app/kern/` |
| Basis-Images | `node`, `nginx-unprivileged`, `python` (Dockerfiles), PostgreSQL/PostGIS und Keycloak (Compose, Helm) | eigene Lizenzhinweise in den jeweiligen Images |

## THIRD-PARTY-NOTICES.txt der Oberfläche

Das Vite-Plugin [client/lizenzhinweise.ts](client/lizenzhinweise.ts) erzeugt die Datei bei jedem Build. Es nimmt nur Pakete auf, von denen tatsächlich Code im Bundle steht, mit Version, Lizenz laut `package.json` und den Lizenztexten, die dem Paket beiliegen. Außerdem legt es `LICENSE.txt` und `NOTICE.txt` daneben.

Bringt ein Paket keinen Lizenztext mit, nimmt das Plugin einen ergänzten Text aus [client/lizenztexte/](client/lizenztexte/), mit Angabe der Quelle. Das betrifft heute die TipTap-Pakete (`@tiptap/*`, MIT): Ihr Lizenztext steht nur im Repository des Projekts. Fehlt beides, steht in der Datei `[UNKLAR: Lizenz manuell prüfen]`, und der Build gibt eine Warnung aus.

Stand Version 1.4.0: 63 Pakete, alle mit Lizenztext. Lizenzen: MIT, ISC, BSD-2-Clause, BSD-3-Clause, Apache-2.0, CC0-1.0, Unlicense.
