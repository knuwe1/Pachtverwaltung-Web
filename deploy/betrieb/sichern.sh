#!/bin/sh
# Sicherung aller Datenbanken des Betriebs (#47) – täglich per cron, z. B.
#   15 2 * * *  /srv/pachtverwaltung/deploy/betrieb/sichern.sh >> /var/log/pacht-sicherung.log 2>&1
# Ziel: PACHT_SICHERUNG_ORDNER aus .env (Standard ./sicherung), am besten ein anderer Datenträger oder eingehängter
# Speicher, der zusätzlich außer Haus gesichert wird. Die Sicherung enthält Personendaten und Passwort-Hashes.
set -eu
cd "$(dirname "$0")"
ordner=$(sed -n 's/^PACHT_SICHERUNG_ORDNER=//p' .env 2>/dev/null)
ordner=${ordner:-./sicherung}
mkdir -p "$ordner"
chmod 700 "$ordner"
PACHT_SICHERUNG_UID=$(id -u) PACHT_SICHERUNG_GID=$(id -g) \
  docker compose --profile werkzeuge run --rm --no-deps sicherung
