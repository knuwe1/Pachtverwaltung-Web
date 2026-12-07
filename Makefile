.PHONY: demo-db web-up web-down web-test web-e2e web-e2e-schleife web-lasttest web-lock web-pilot web-pilot-entfernen web-pilot-abnahme4 web-pilot-abnahme5 web-messung5 lageplan-pilot-vergleich

CONTAINER_ENGINE ?= $(shell command -v docker 2>/dev/null || command -v podman 2>/dev/null || echo docker)

# Zugangsdaten der Demo (#7): Zufallswerte in deploy/compose/.env, beim ersten Aufruf von make angelegt (nur für den
# eigenen Benutzer lesbar, nicht versioniert). An Befehle gehen sie nur als Umgebungsvariablen – als Argument stünden
# sie in der Prozessliste.
DEMO_ENV := deploy/compose/.env
-include $(DEMO_ENV)
$(DEMO_ENV):
	deploy/compose/zugangsdaten.sh anlegen
export PACHT_DEMO_DB_PASSWORT PACHT_DEMO_BESTAND_PASSWORT
export PACHT_ADMIN_PASSWORT = $(PACHT_DEMO_DB_PASSWORT)
export PACHT_BESTAND_DB_PASSWORT = $(PACHT_DEMO_BESTAND_PASSWORT)

# Lagepläne der Pilotkopie: Referenz mit QGIS aus dem Plugin-Repository (PACHT_PLUGIN_REPO, Vorgabe ../Pachtverwaltung-QGIS bzw. ../PachtvertragApp),
# danach Vergleich mit dem Renderer der Web-Anwendung
lageplan-pilot-vergleich:
	POSTGRES_HOST=localhost POSTGRES_PORT=$${PACHT_DEMO_DB_PORT:-55436} POSTGRES_DB=pacht_pilot POSTGRES_USER=pacht_admin \
		POSTGRES_PASSWORD="$$PACHT_DEMO_DB_PASSWORT" AUSGABE="$(AUSGABE)" \
		python3 scripts/lageplan_pilot_vergleich.py referenz
	$(WEB_COMPOSE) run --rm --user $$(id -u):$$(id -g) -v $(CURDIR)/scripts:/app/scripts:ro -v $(CURDIR)/server/pachtserver:/app/server/pachtserver:ro \
		-v "$(AUSGABE)":"$(AUSGABE)" -e AUSGABE="$(AUSGABE)" \
		-e PACHT_ADMIN_USER=pacht_admin -e PACHT_ADMIN_PASSWORT -e PACHT_STEUER_HOST=db -e PACHT_UMGEBUNG=test \
		api python /app/scripts/lageplan_pilot_vergleich.py vergleich

# Web-Anwendung (Dokumentation: kern/docs/README.md): eigene Demo-Datenbank, Port 8090
WEB_COMPOSE = $(CONTAINER_ENGINE) compose -f deploy/compose/docker-compose.yml
NODE_IMAGE = node:22-alpine@sha256:1314fb30ec37592d5845e5a160d522c0e680972aa534549940b8d73bde88481a
UV_LOCK = uv pip compile pyproject.toml --universal --python-version 3.12 --generate-hashes -q

# Lock-Dateien mit Prüfsummen (#14) – nach jeder Änderung an server/pyproject.toml oder client/package.json.
# Python mit uv (https://docs.astral.sh/uv/), Node im Container. Danach: make web-up bzw. CI.
web-lock:
	cd server && $(UV_LOCK) -o requirements.txt && $(UV_LOCK) --extra test -o requirements-test.txt
	$(CONTAINER_ENGINE) run --rm --user $$(id -u):$$(id -g) -e npm_config_cache=/tmp/npm -v $(CURDIR)/client:/w -w /w $(NODE_IMAGE) \
		npm install --package-lock-only --no-audit --no-fund
# Demo-Datenbank starten und das Passwort des Eigentümers auf den Wert aus .env setzen (ältere Volumes)
demo-db: $(DEMO_ENV)
	deploy/compose/zugangsdaten.sh anlegen  # fehlende Werte ergänzen (neue Schlüssel in bestehenden .env)
	$(WEB_COMPOSE) up -d --wait db
	deploy/compose/zugangsdaten.sh abgleichen
web-up: demo-db
	$(WEB_COMPOSE) up -d --build
	@echo "Web-Anwendung: http://localhost:8090 – nur von diesem Rechner aus (PACHT_DEMO_ADRESSE), Zugangsdaten in $(DEMO_ENV)"
# Kopie der Arbeitsdatenbank des Plugins als Mandant „pilot“ (Quelle wird nur gelesen, #300)
web-pilot:
	deploy/compose/pilot_kopie.sh
web-pilot-entfernen:
	deploy/compose/pilot_kopie.sh entfernen
# Abnahme Phase 4 (#375): Phase-4-Funktionen auf der Pilotkopie, in einer verworfenen Transaktion, nur Kennzahlen
web-pilot-abnahme4:
	$(WEB_COMPOSE) run --rm --no-deps -v $(CURDIR)/scripts:/app/scripts:ro -v $(CURDIR)/server/pachtserver:/app/server/pachtserver:ro \
		-e PACHT_ADMIN_USER=pacht_admin -e PACHT_ADMIN_PASSWORT -e PACHT_STEUER_HOST=db -e PACHT_UMGEBUNG=test \
		api python /app/scripts/abnahme_phase4_pilot.py
# Abnahme Phase 5 (#401): Außendienst-Pakete und Abgleich auf der Pilotkopie messen (verworfene Transaktion, nur Kennzahlen)
web-pilot-abnahme5:
	$(WEB_COMPOSE) run --rm --no-deps -v $(CURDIR)/scripts:/app/scripts:ro -v $(CURDIR)/server/pachtserver:/app/server/pachtserver:ro \
		-e PACHT_ADMIN_USER=pacht_admin -e PACHT_ADMIN_PASSWORT -e PACHT_STEUER_HOST=db -e PACHT_UMGEBUNG=test \
		api python /app/scripts/abnahme_phase5_pilot.py
# Abnahme Phase 5 (#401): Speicher auf dem Gerät, Laden und Übertragen im Browser messen (Demodaten, Netz zu basemap.de)
web-messung5:
	$(WEB_COMPOSE) run --rm --no-deps einrichtung python tests/wegwerf.py anlegen e2e-schreiben
	$(CONTAINER_ENGINE) run --rm --network host -e PACHT_DEMO_DB_PASSWORT -v $(CURDIR)/client/e2e:/e2e:ro mcr.microsoft.com/playwright/python:v1.47.0-jammy \
		sh -c "pip install -q playwright==1.47.0 psycopg2-binary && python /e2e/messung_phase5.py"; \
	status=$$?; $(WEB_COMPOSE) run --rm --no-deps einrichtung python tests/wegwerf.py entfernen e2e-schreiben; exit $$status
web-down:
	$(WEB_COMPOSE) down
web-test: demo-db
	$(WEB_COMPOSE) build api einrichtung worker
	$(WEB_COMPOSE) up -d db einrichtung
	$(WEB_COMPOSE) up -d keycloak
	$(WEB_COMPOSE) stop worker  # Testaufträge führen die Tests selbst aus
	$(WEB_COMPOSE) run --rm -v $(CURDIR)/deploy:/app/deploy:ro -v $(CURDIR)/kern/docs:/app/kern/docs:ro \
		-e PACHT_ADMIN_USER=pacht_admin -e PACHT_ADMIN_PASSWORT -e PACHT_STEUER_HOST=db -e PACHT_UMGEBUNG=test \
		-e PACHT_BESTAND_DB_USER=pacht_bestand_login -e PACHT_BESTAND_DB_PASSWORT \
		api pytest -q; status=$$?; $(WEB_COMPOSE) start worker >/dev/null 2>&1; exit $$status
# Oberflächentests (Playwright, axe-core) in dieser Reihenfolge – spätere bauen auf dem Stand früherer auf
E2E_TESTS = test_anmeldung test_auftraege test_vertraege test_karte test_paechter_flurstuecke test_suche test_auskunft \
	test_live test_barrierefreiheit test_schreiben test_paechter_pflege test_doubletten test_vertrag_pflege \
	test_vertrag_aktionen test_aufgaben_pflege test_dokumente_pflege test_vertragsscan test_dokumentenordner \
	test_dokumentpruefung test_vertragstext test_verwaltung_vertragstext test_stammdaten test_stammdaten_dokumente \
	test_vorgangsauszug test_kartenbearbeitung test_pachtflaeche_anlegen test_pachtflaeche_bearbeiten \
	test_pachtflaechen_aktionen test_flurstueck_aufteilen test_gliederung_pruefen test_lageplan \
	test_lageplan_einstellungen test_kartenkopie test_serien_lageplaene test_gemeinsame_grenze test_zustaende \
	test_feldfehler test_tastatur_phase3 test_oberflaeche test_sicherung test_excel_import test_alkis_import \
	test_fortfuehrungen test_paechter_paket test_ansichten test_raeumliche_abfrage test_statistik test_tastatur_phase4 \
	test_zeichnen_ohne_zeiger test_gebiet_anzeige test_gebiet_aufteilen test_aussendienst test_aussendienst_paket \
	test_aussendienst_abgleich test_abnahme_phase5 test_tastatur_phase5
# Spuren fehlgeschlagener Tests (Web #1): client/e2e-spuren/[<Durchlauf>/]<test>-<n>.zip, ansehen mit
# `npx playwright show-trace <datei>` oder https://trace.playwright.dev (client/e2e/spur/sitecustomize.py)
E2E_SPUREN = $(CURDIR)/client/e2e-spuren
# $(1): Tests, $(2): Unterverzeichnis der Spuren
E2E_LAUF = mkdir -p $(E2E_SPUREN)$(2) && $(CONTAINER_ENGINE) run --rm --network host -e PACHT_DEMO_DB_PASSWORT \
	-e PACHT_E2E_SPUREN=/spuren -e PYTHONPATH=/e2e/spur -v $(CURDIR)/client/e2e:/e2e:ro -v $(CURDIR)/server/tests/daten:/daten:ro \
	-v $(E2E_SPUREN)$(2):/spuren mcr.microsoft.com/playwright/python:v1.47.0-jammy \
	sh -c "pip install -q playwright==1.47.0 psycopg2-binary || exit 1; s=0; for t in $(1); do echo \"== \$$t\"; \
	python /e2e/\$$t.py || { s=1; break; }; done; chown -R $(shell id -u):$(shell id -g) /spuren; exit \$$s"
WEGWERF_E2E = $(WEB_COMPOSE) run --rm --no-deps einrichtung python tests/wegwerf.py
web-e2e:
	$(WEGWERF_E2E) anlegen e2e-schreiben
	$(call E2E_LAUF,$(E2E_TESTS)); status=$$?; $(WEGWERF_E2E) entfernen e2e-schreiben; exit $$status
# Wackler aufspüren (Web #1): N Durchläufe, jeder auf einem frischen Wegwerf-Mandanten, z. B.
#   make web-e2e-schleife N=10 E2E_TESTS="test_vertrag_aktionen test_suche test_abnahme_phase5"
N ?= 10
web-e2e-schleife:
	@gruen=0; for i in $$(seq 1 $(N)); do echo "== Durchlauf $$i von $(N)"; \
	  $(WEGWERF_E2E) anlegen e2e-schreiben >/dev/null 2>&1; \
	  if $(call E2E_LAUF,$(E2E_TESTS),/$$i); then gruen=$$((gruen + 1)); fi; \
	  $(WEGWERF_E2E) entfernen e2e-schreiben >/dev/null 2>&1; \
	done; echo "$$gruen von $(N) Durchläufen grün"; test $$gruen -eq $(N)
web-lasttest: demo-db
	$(WEB_COMPOSE) build api
	$(WEB_COMPOSE) up -d db einrichtung
	$(WEB_COMPOSE) run --rm -v $(CURDIR)/server/lasttest:/app/server/lasttest:ro -v $(CURDIR)/scripts:/app/scripts:ro \
		-e PACHT_ADMIN_USER=pacht_admin -e PACHT_ADMIN_PASSWORT -e PACHT_STEUER_HOST=db -e PACHT_UMGEBUNG=test \
		-e PACHT_BESTAND_DB_USER=pacht_bestand_login -e PACHT_BESTAND_DB_PASSWORT \
		api python lasttest/lasttest.py $(ARGS)
	$(CONTAINER_ENGINE) stats --no-stream --format "table {{.Name}}\t{{.MemUsage}}\t{{.CPUPerc}}" $$($(WEB_COMPOSE) ps -q)
