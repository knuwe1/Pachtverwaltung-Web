#!/usr/bin/env bash
# Kopie der Arbeitsdatenbank des Plugins als Mandant der Web-Demo (#300) – Übernahme aus dem Plugin in der Demo
# (Kapitel 7.4 der Dokumentation, kern/docs/07-betrieb.md), z. B. für die fachliche Abnahme mit echten Daten.
#
#   make web-pilot             Kopie anlegen bzw. auffrischen (ersetzt eine vorhandene Kopie)
#   make web-pilot-entfernen   Kopie und Mandant löschen
#
# Die Quelle wird nur gelesen (pg_dump). Web-Migrationen laufen ausschließlich auf der Kopie in der Demo-Datenbank.
# Die Kopie bleibt im Docker-Volume der Demo; nichts davon gelangt ins Repository.
#
# Einstellbar über Umgebungsvariablen:
#   PACHT_QUELLE_CONTAINER (pacht_postgis), PACHT_QUELLE_DB (kommunal_pacht)
#   PACHT_PILOT_KENNUNG (pilot), PACHT_PILOT_NAME („Pilot (Kopie aus QGIS)“), PACHT_PILOT_DB (pacht_pilot)
#   PACHT_PILOT_ANMELDEBEREICH (pilot – eigener Bereich mit denselben Konten wie die Demo; ein Bereich gehört genau
#   einer Kommune, sonst gälte eine Anmeldung in der Demo auch für die echten Daten, Sicherheit #13)
set -euo pipefail

COMPOSE=(docker compose -f "$(dirname "$0")/docker-compose.yml")
QUELLE="${PACHT_QUELLE_CONTAINER:-pacht_postgis}"
QUELLE_DB="${PACHT_QUELLE_DB:-kommunal_pacht}"
KENNUNG="${PACHT_PILOT_KENNUNG:-pilot}"
NAME="${PACHT_PILOT_NAME:-Pilot (Kopie aus QGIS)}"
ZIEL_DB="${PACHT_PILOT_DB:-pacht_pilot}"
BEREICH="${PACHT_PILOT_ANMELDEBEREICH:-pilot}"

fehler() { echo "FEHLER: $*" >&2; exit 1; }
kc() {  # Verwaltungsbefehl im Anmeldedienst der Demo
  "${COMPOSE[@]}" exec -T keycloak sh -c '/opt/keycloak/bin/kcadm.sh config credentials --server http://localhost:8080/auth \
    --realm master --user admin --password "$KC_BOOTSTRAP_ADMIN_PASSWORD" >/dev/null && /opt/keycloak/bin/kcadm.sh "$@"' kc "$@"
}
ziel_psql() { "${COMPOSE[@]}" exec -T db psql -U pacht_admin -v ON_ERROR_STOP=1 -qtA "$@"; }
quelle_psql() { docker exec "$QUELLE" sh -c 'psql -U "$POSTGRES_USER" -v ON_ERROR_STOP=1 -qtA "$@"' psql "$@"; }

[[ "$ZIEL_DB" =~ ^[a-z][a-z0-9_]{2,40}$ ]] || fehler "Ungültiger Name der Kopie: $ZIEL_DB"
[[ "$BEREICH" =~ ^[a-z][a-z0-9-]{1,40}$ ]] || fehler "Ungültiger Anmeldebereich: $BEREICH"
[ "$BEREICH" != musterstadt ] || fehler "Der Bereich musterstadt gehört der Demo – die Kopie braucht einen eigenen."
case "$ZIEL_DB" in kommunal_pacht|pacht_steuerung|postgres|template*) fehler "$ZIEL_DB ist kein zulässiges Ziel." ;; esac

ZIEL_CONTAINER="$("${COMPOSE[@]}" ps -q db)"
[ -n "$ZIEL_CONTAINER" ] || fehler "Demo-Datenbank läuft nicht – zuerst make web-up."

if [ "${1:-}" = "entfernen" ]; then
  ziel_psql -d pacht_steuerung -c "DELETE FROM mandant WHERE kennung = '$KENNUNG';"
  ziel_psql -d postgres -c "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '$ZIEL_DB';" >/dev/null
  ziel_psql -d postgres -c "DROP DATABASE IF EXISTS $ZIEL_DB;"
  kc delete "realms/$BEREICH" 2>/dev/null || true
  echo "Mandant $KENNUNG, Datenbank $ZIEL_DB und Anmeldebereich $BEREICH entfernt."
  exit 0
fi

# Schutz (#7): echte Daten nur in einer Demo, die ausschließlich von diesem Rechner aus erreichbar ist und eigene
# Zugangsdaten hat – die Demokonten im Anmeldebereich haben bekannte Passwörter.
[ -f "$(dirname "$0")/.env" ] || fehler "Die Demo hat keine eigenen Zugangsdaten (deploy/compose/.env) – zuerst make web-up."
nur_lokal() {  # veröffentlichter Port des Dienstes nur an 127.0.0.1?
  local adressen
  adressen="$("${COMPOSE[@]}" port "$1" "$2" 2>/dev/null || true)"
  [ -n "$adressen" ] && ! grep -qv '^127\.0\.0\.1:' <<<"$adressen"
}
for dienst in "db 5432" "web 8080"; do
  # shellcheck disable=SC2086
  nur_lokal $dienst || fehler "Dienst ${dienst%% *} der Demo ist aus dem Netz erreichbar (PACHT_DEMO_ADRESSE) – mit echten Daten nicht zulässig. Demo ohne PACHT_DEMO_ADRESSE neu starten (make web-up)."
done

# Schutz: Quelle und Ziel dürfen nicht derselbe Container sein, die Quelle darf keine Web-Migrationen haben
QUELLE_ID="$(docker inspect -f '{{.Id}}' "$QUELLE" 2>/dev/null)" || fehler "Quell-Container $QUELLE läuft nicht (make up)."
[[ "$QUELLE_ID" == "$ZIEL_CONTAINER"* ]] && fehler "Quelle und Ziel sind derselbe Container."
[ "$(quelle_psql -d "$QUELLE_DB" -c "SELECT to_regclass('pacht_migration.angewendet') IS NULL;")" = "t" ] \
  || fehler "Die Quelle $QUELLE_DB hat Web-Migrationen – das ist keine Arbeitsdatenbank des Plugins."

ZAHLEN="SELECT (SELECT count(*) FROM public.ax_flurstueck), (SELECT count(*) FROM pacht.vertrag), \
(SELECT count(*) FROM pacht.partei), (SELECT count(*) FROM pacht.pacht_flaeche), (SELECT count(*) FROM pacht.dokument), \
(SELECT count(*) FROM pacht.vorgang_aktion), (SELECT count(*) FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid \
JOIN pg_namespace n ON n.oid = c.relnamespace WHERE NOT t.tgisinternal AND n.nspname = 'pacht');"
VORHER="$(quelle_psql -d "$QUELLE_DB" -c "$ZAHLEN")"
echo "Quelle $QUELLE/$QUELLE_DB: $VORHER (Flurstücke|Verträge|Pächter|Pachtflächen|Dokumente|Vorgangseinträge|Trigger)"

echo "1/4 Kopie anlegen ($ZIEL_DB) …"
ziel_psql -d postgres -c "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '$ZIEL_DB';" >/dev/null
ziel_psql -d postgres -c "DROP DATABASE IF EXISTS $ZIEL_DB;"
ziel_psql -d postgres -c "CREATE DATABASE $ZIEL_DB;"
# pg_dump setzt einen leeren Suchpfad; Trigger mit WHEN auf Geometrie („IS DISTINCT FROM“) finden den
# PostGIS-Operator dann nicht. Deshalb die Definitionen mit Suchpfad public einspielen.
docker exec "$QUELLE" sh -c 'pg_dump -U "$POSTGRES_USER" -d "$1" -Fc --no-owner --no-privileges' sh "$QUELLE_DB" \
  | "${COMPOSE[@]}" exec -T db sh -c "pg_restore -f - --no-owner --no-privileges \
      | sed \"s/^SELECT pg_catalog.set_config('search_path', '', false);/SELECT pg_catalog.set_config('search_path', 'public', false);/\" \
      | psql -q -U pacht_admin -d $ZIEL_DB -v ON_ERROR_STOP=1" >/dev/null

NACHHER="$(ziel_psql -d "$ZIEL_DB" -c "$ZAHLEN")"
[ "$VORHER" = "$NACHHER" ] || fehler "Kopie weicht ab: Quelle $VORHER, Kopie $NACHHER"
[ "$(ziel_psql -d "$ZIEL_DB" -c "SELECT count(*) FROM pacht.fn_vorgang_pruefen();")" = "0" ] \
  || echo "Hinweis: Die Prüfkette der Vorgänge meldet Befunde – bitte auch im Original prüfen."
echo "    Kopie vollständig: $NACHHER"

echo "2/4 Anmeldebereich $BEREICH und Mandant $KENNUNG anlegen …"
if ! kc get "realms/$BEREICH" >/dev/null 2>&1; then
  # Kopie des Demo-Bereichs: dieselben Konten und Rollen, aber nur für diese Kommune gültig
  sed -e "s/\"realm\": \"musterstadt\"/\"realm\": \"$BEREICH\"/" \
      -e "s/\"displayName\": \"Pachtverwaltung Musterstadt\"/\"displayName\": \"Pachtverwaltung $NAME\"/" \
      "$(dirname "$0")/keycloak/musterstadt-realm.json" | kc create realms -f - >/dev/null \
    || fehler "Anmeldebereich $BEREICH konnte nicht angelegt werden (läuft keycloak? make web-up)."
fi
"${COMPOSE[@]}" run --rm --no-deps einrichtung python -m pachtserver.verwaltung mandant-anlegen \
  --kennung "$KENNUNG" --name "$NAME" --db-host db --db-name "$ZIEL_DB" --anmeldebereich "$BEREICH" 2>&1 | grep -v Container
# Die Kopie bekommt keine automatischen Stichtage der Statistik (#374): Kennzahlen bleiben wie in der Quelle
ziel_psql -d pacht_steuerung -c "UPDATE mandant SET einstellungen = einstellungen || '{\"statistik_stichtag_monatlich\": false}'::jsonb WHERE kennung = '$KENNUNG';"

echo "3/4 Web-Migrationen (nur Demo-Datenbank) …"
"${COMPOSE[@]}" run --rm --no-deps einrichtung python -m pachtserver.migration hochziehen 2>&1 | grep -v Container

# Verbindungen der API zur ersetzten Kopie sind ungültig → API und Worker neu starten
"${COMPOSE[@]}" restart api worker >/dev/null 2>&1 || true

echo "4/4 Quelle unverändert?"
[ "$(quelle_psql -d "$QUELLE_DB" -c "SELECT to_regclass('pacht_migration.angewendet') IS NULL;")" = "t" ] \
  || fehler "Die Quelle hat jetzt Web-Migrationen – bitte melden!"
[ "$(quelle_psql -d "$QUELLE_DB" -c "$ZAHLEN")" = "$VORHER" ] || echo "Hinweis: In der Quelle wurde inzwischen gearbeitet."
echo "    ja"
echo
echo "Fertig: http://localhost:8090/$KENNUNG (eigener Anmeldebereich $BEREICH, Konten wie in der Demo, z. B. m.muster / demo –"
echo "nur von diesem Rechner)."
echo "Plugin mit der Kopie verbinden (Live-Test): localhost, Port 55436, Datenbank $ZIEL_DB, Benutzer pacht_admin,"
echo "Passwort PACHT_DEMO_DB_PASSWORT aus deploy/compose/.env."
echo "Echte Daten: Kopie nach der Abnahme entfernen (make web-pilot-entfernen)."
