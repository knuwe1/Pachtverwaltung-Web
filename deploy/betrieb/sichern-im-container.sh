#!/bin/sh
# Sicherung im Container „sicherung“ (#47), aufgerufen über ./sichern.sh: je Mandant pg_dump, dazu Steuerdatenbank,
# Rollen (mit Passwort-Hashes) und die Datenbank des Anmeldedienstes. Ein Ordner je Lauf, Prüfsummen, alte Läufe löschen.
set -eu
umask 077
ZEIT=$(date +%Y-%m-%d_%H%M%S)
ZIEL=/sicherung/$ZEIT
mkdir -p "$ZIEL.unvollstaendig"
cd "$ZIEL.unvollstaendig"
DB="sslmode=verify-full sslrootcert=/run/secrets/db_ca user=pacht_admin"
PGPASSWORD=$(cat /run/secrets/db_admin_passwort)
export PGPASSWORD

pg_dumpall -d "host=db dbname=postgres $DB" --roles-only -f rollen.sql
pg_dump -d "host=db dbname=pacht_steuerung $DB" -Fc -f steuerung.dump
psql -d "host=db dbname=pacht_steuerung $DB" -At -F ' ' \
  -c "SELECT kennung, db_host, db_port, db_name FROM mandant ORDER BY kennung;" > mandanten.txt
while read -r kennung host port name; do
  pg_dump -d "host=$host port=$port dbname=$name $DB" -Fc -f "mandant_$kennung.dump"
  echo "Mandant $kennung gesichert."
done < mandanten.txt

PGPASSWORD=$(cat /run/secrets/keycloak_db_passwort)
pg_dump -d "host=keycloak-db dbname=keycloak user=keycloak sslmode=disable" -Fc -f keycloak.dump
unset PGPASSWORD

sha256sum ./*.dump rollen.sql mandanten.txt > PRUEFSUMMEN
cd /sicherung
mv "$ZIEL.unvollstaendig" "$ZIEL"
echo "Sicherung vollständig: $ZEIT ($(du -sh "$ZIEL" | cut -f1))"

# Aufbewahrung: vollständige Läufe älter als PACHT_SICHERUNG_TAGE löschen, abgebrochene nach einem Tag
find /sicherung -mindepth 1 -maxdepth 1 -type d -name '20*' ! -name '*.unvollstaendig' \
  -mtime +"${PACHT_SICHERUNG_TAGE:-14}" -exec rm -rf {} +
find /sicherung -mindepth 1 -maxdepth 1 -type d -name '*.unvollstaendig' -mtime +1 -exec rm -rf {} +
