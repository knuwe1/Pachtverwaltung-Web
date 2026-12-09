<!-- corporate-design:kopf -->
<div align="center">

<img src=".github/assets/banner/banner-web.svg" width="100%" alt="Pachtverwaltung-Web">

<img src=".github/assets/badges/version-web.svg" alt="Version 1.4.0"> <img src=".github/assets/badges/postgis.svg" alt="PostgreSQL 16 / PostGIS 3.4">

</div>

<table align="center"><tr>
<td align="center" width="33%"><a href="https://github.com/knuwe1/Pachtverwaltung-Core"><img src=".github/assets/logos/core.svg" width="28" height="28" alt=""><br>Pachtverwaltung-Core</a><br><sub>&nbsp;</sub></td>
<td align="center" width="33%"><img src=".github/assets/logos/web.svg" width="28" height="28" alt=""><br><b>Pachtverwaltung-Web</b><br><sub>hier</sub></td>
<td align="center" width="33%"><a href="https://github.com/knuwe1/Pachtverwaltung-QGIS"><img src=".github/assets/logos/qgis.svg" width="28" height="28" alt=""><br>Pachtverwaltung-QGIS</a><br><sub>&nbsp;</sub></td>
</tr></table>
<!-- /corporate-design:kopf -->

# Pachtverwaltung-Web

Kommunale Pachtverwaltung als **Web-Anwendung** im Browser: ohne Installation am Arbeitsplatz, mit Anmeldung über den Anmeldedienst der Kommune, mehreren Kommunen je Server und einem Außendienst-Modus für Tablets. Die Fachdienste, das Datenbankschema und die Dokumentation kommen aus dem Repository **Pachtverwaltung-Core** (Git-Submodul `kern/`); das QGIS-Plugin liegt in **Pachtverwaltung-QGIS**.

**Dokumentation:** [kern/docs/README.md](https://github.com/knuwe1/Pachtverwaltung-Core/blob/main/docs/README.md) – Handbuch in Kapitel 3, Technik in Kapitel 4, Installation und Betrieb in Kapitel 7, Sicherheit in Kapitel 8. Änderungen je Version: [client/CHANGELOG.md](client/CHANGELOG.md).

```bash
git clone --recurse-submodules git@github.com:knuwe1/Pachtverwaltung-Web.git
make web-up      # Demo „Musterstadt“ unter http://localhost:8090/musterstadt (Demokonten: deploy/compose/keycloak/musterstadt-realm.json)
make web-test    # Server-Tests
make web-e2e     # Oberflächentests
```

Branches: `dev` (Entwicklung, Pull Requests), `test`, `main`. Keine echten Daten im Repository, nur der Demobestand „Musterstadt“.

## Lizenz

Copyright 2026 Knut Wehr und Jens Rieso. Lizenziert unter der [Apache License 2.0](LICENSE); Urheber, Ursprung und Komponenten Dritter stehen in [NOTICE](NOTICE). Der Kern `kern/` hat eine eigene LICENSE und NOTICE (ebenfalls Apache-2.0).

Wo die Lizenzhinweise der Komponenten Dritter stehen, zeigt [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md). Die Images enthalten `LICENSE` und `NOTICE`: die Oberfläche als `LICENSE.txt`, `NOTICE.txt` und `THIRD-PARTY-NOTICES.txt` neben `index.html` (verlinkt in „Über die Pachtverwaltung“), der Server unter `/app/`.
