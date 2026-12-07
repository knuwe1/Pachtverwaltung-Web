#!/usr/bin/env bash
# Zugangsdaten der Demo-Umgebung (#7): keine Standardpasswörter, sondern Zufallswerte je Rechner.
#
#   zugangsdaten.sh anlegen      deploy/compose/.env anlegen bzw. fehlende Werte ergänzen (nur für den eigenen Benutzer
#                                lesbar, nicht versioniert); Compose liest die Datei selbst, das Makefile bindet sie ein
#   zugangsdaten.sh abgleichen   Passwort des Eigentümers pacht_admin in der laufenden Demo-Datenbank auf den Wert aus
#                                .env setzen – für Volumes, die noch mit dem alten Standardpasswort angelegt wurden
#
# Die technischen Benutzer (App, je Kommune, Auswertung, Bestand) setzt der Dienst „einrichtung“ bei jedem Start selbst, Keycloak
# übernimmt sein Admin-Passwort beim Neuerstellen des Containers. Passwörter gehen nur über Umgebungsvariablen an
# Programme, nie als Befehlsargument (Prozessliste).
set -euo pipefail

HIER="$(cd "$(dirname "$0")" && pwd)"
DATEI="$HIER/.env"
SCHLUESSEL=(PACHT_DEMO_DB_PASSWORT PACHT_DEMO_APP_PASSWORT PACHT_DEMO_AUSWERTUNG_PASSWORT PACHT_DEMO_BESTAND_PASSWORT
            PACHT_DEMO_KEYCLOAK_PASSWORT PACHT_DEMO_MANDANTEN_SCHLUESSEL)

zufall() {  # 32 Zeichen A–Z, a–z, 0–9 (auch in Makefile, DSN und Shell ohne Maskierung verwendbar)
  LC_ALL=C tr -dc 'A-Za-z0-9' </dev/urandom | head -c 32
}

anlegen() {
  umask 077
  [ -f "$DATEI" ] || printf '# Zugangsdaten der Demo-Umgebung (zugangsdaten.sh) – nicht weitergeben, nicht einchecken\n' >"$DATEI"
  local neu=0
  for k in "${SCHLUESSEL[@]}"; do
    if ! grep -q "^${k}=" "$DATEI"; then
      printf '%s=%s\n' "$k" "$(zufall)" >>"$DATEI"
      neu=1
    fi
  done
  chmod 600 "$DATEI"
  [ "$neu" = 0 ] || echo "Zugangsdaten der Demo in $DATEI angelegt (nur für Ihren Benutzer lesbar)."
}

abgleichen() {
  [ -f "$DATEI" ] || { echo "FEHLER: $DATEI fehlt – zuerst: $0 anlegen" >&2; exit 1; }
  local pw
  pw="$(grep '^PACHT_DEMO_DB_PASSWORT=' "$DATEI" | cut -d= -f2-)"
  # Anmeldung über den Socket im Container (trust), daher ohne altes Passwort; Wert über \getenv statt Argument
  printf '%s\n' '\getenv pw PACHT_NEU' "ALTER ROLE pacht_admin PASSWORD :'pw';" \
    | PACHT_NEU="$pw" docker compose -f "$HIER/docker-compose.yml" exec -T -e PACHT_NEU db \
        psql -U pacht_admin -d postgres -v ON_ERROR_STOP=1 -q
}

case "${1:-}" in
  anlegen) anlegen ;;
  abgleichen) abgleichen ;;
  *) echo "Aufruf: $0 anlegen|abgleichen" >&2; exit 2 ;;
esac
