#!/bin/sh
# Geheimnisse und Zertifikate für den Betrieb (#47).
#
#   ./geheimnisse.sh anlegen          Passwörter, Schlüssel und die TLS-Zertifikate der Datenbank (eigene CA) in geheim/
#                                     anlegen – vorhandene Dateien bleiben unverändert
#   ./geheimnisse.sh selbstsigniert   vorläufiges Zertifikat für nginx in zertifikate/ (bis das echte vorliegt)
#   ./geheimnisse.sh pruefen          fehlende Dateien und Rechte melden
#
# geheim/ ist nur für den eigenen Benutzer zugänglich (0700). Die Dateien darin sind lesbar (0644), weil Docker sie
# einzeln in die Container einhängt und die Dienste dort unter eigenen Benutzerkennungen laufen; Ausnahme: Schlüssel
# der CA (0600, wird nicht eingehängt). zertifikate/ hängt als Verzeichnis in nginx (damit ein erneuertes Zertifikat
# ankommt): 0750, Dateien 0640, nginx liest über die Gruppe PACHT_DATEI_GID (in .env). Passwörter werden nie ausgegeben.
set -eu
cd "$(dirname "$0")"
GEHEIM=geheim
ZERT=zertifikate

zufall() { openssl rand -hex 32; }

datei() {  # datei <name> <inhalt-befehl>
  if [ ! -s "$GEHEIM/$1" ]; then
    "$2" > "$GEHEIM/$1.neu"
    chmod 644 "$GEHEIM/$1.neu"
    mv "$GEHEIM/$1.neu" "$GEHEIM/$1"
    echo "angelegt: $GEHEIM/$1"
  fi
}

anlegen() {
  command -v openssl >/dev/null || { echo "openssl fehlt" >&2; exit 1; }
  umask 077
  mkdir -p "$GEHEIM" "$ZERT"
  chmod 700 "$GEHEIM"
  chmod 750 "$ZERT"
  if ! grep -q '^PACHT_DATEI_GID=' .env 2>/dev/null; then
    echo "PACHT_DATEI_GID=$(id -g)" >> .env
    echo "PACHT_DATEI_GID=$(id -g) in .env eingetragen (Gruppe, über die nginx die Zertifikate liest)"
  fi
  for name in db_admin_passwort app_db_passwort mandanten_schluessel auswertung_db_passwort bestand_db_passwort \
              keycloak_db_passwort keycloak_admin_passwort kennzahlen_token; do
    datei "$name" zufall
  done
  # eigene CA für die Datenbank: API, Worker und Einrichtung prüfen das Zertifikat (sslmode verify-full)
  if [ ! -s "$GEHEIM/db_ca.pem" ]; then
    openssl req -x509 -new -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days 3650 \
      -subj "/CN=Pachtverwaltung Datenbank-CA" -keyout "$GEHEIM/db_ca_schluessel.pem" -out "$GEHEIM/db_ca.pem" 2>/dev/null
    chmod 600 "$GEHEIM/db_ca_schluessel.pem"
    chmod 644 "$GEHEIM/db_ca.pem"
    rm -f "$GEHEIM/db_tls_zertifikat.pem"
    echo "angelegt: $GEHEIM/db_ca.pem (10 Jahre)"
  fi
  if [ ! -s "$GEHEIM/db_tls_zertifikat.pem" ]; then
    openssl req -new -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -subj "/CN=db" \
      -keyout "$GEHEIM/db_tls_schluessel.pem" -out "$GEHEIM/db_tls.csr" 2>/dev/null
    printf 'subjectAltName=DNS:db,DNS:localhost\nextendedKeyUsage=serverAuth\n' > "$GEHEIM/db_tls.ext"
    openssl x509 -req -in "$GEHEIM/db_tls.csr" -CA "$GEHEIM/db_ca.pem" -CAkey "$GEHEIM/db_ca_schluessel.pem" \
      -CAcreateserial -days 825 -extfile "$GEHEIM/db_tls.ext" -out "$GEHEIM/db_tls_zertifikat.pem" 2>/dev/null
    rm -f "$GEHEIM/db_tls.csr" "$GEHEIM/db_tls.ext" "$GEHEIM/db_ca.srl"
    chmod 644 "$GEHEIM/db_tls_zertifikat.pem"
    chmod 600 "$GEHEIM/db_tls_schluessel.pem"  # kopiert der Start der Datenbank als root
    echo "angelegt: $GEHEIM/db_tls_zertifikat.pem (825 Tage; erneuern: Datei löschen, anlegen, db neu starten)"
  fi
  echo "Geheimnisse vollständig. Sicherung von $GEHEIM/ an getrennter, geschützter Stelle aufbewahren."
}

selbstsigniert() {
  : "${PACHT_DOMAIN:=$(sed -n 's/^PACHT_DOMAIN=//p' .env 2>/dev/null)}"
  [ -n "$PACHT_DOMAIN" ] || { echo "PACHT_DOMAIN in .env eintragen" >&2; exit 1; }
  umask 027
  mkdir -p "$ZERT"
  chmod 750 "$ZERT"
  openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days 30 -subj "/CN=$PACHT_DOMAIN" \
    -addext "subjectAltName=DNS:$PACHT_DOMAIN" -keyout "$ZERT/schluessel.pem" -out "$ZERT/zertifikat.pem" 2>/dev/null
  chmod 640 "$ZERT/zertifikat.pem" "$ZERT/schluessel.pem"  # nginx liest über die Gruppe (PACHT_DATEI_GID)
  echo "Vorläufiges Zertifikat für $PACHT_DOMAIN (30 Tage) in $ZERT/ – Browser warnen davor; durch das echte ersetzen."
}

pruefen() {
  fehlt=0
  for name in db_admin_passwort app_db_passwort mandanten_schluessel auswertung_db_passwort bestand_db_passwort \
              keycloak_db_passwort keycloak_admin_passwort kennzahlen_token db_ca.pem db_tls_zertifikat.pem \
              db_tls_schluessel.pem; do
    [ -s "$GEHEIM/$name" ] || { echo "fehlt: $GEHEIM/$name"; fehlt=1; }
  done
  for name in zertifikat.pem schluessel.pem; do
    [ -s "$ZERT/$name" ] || { echo "fehlt: $ZERT/$name (eigenes Zertifikat, ACME oder ./geheimnisse.sh selbstsigniert)"; fehlt=1; }
  done
  [ -d "$GEHEIM" ] && [ "$(stat -c %a "$GEHEIM")" != 700 ] && { echo "Rechte von $GEHEIM/: erwartet 700"; fehlt=1; }
  [ -d "$ZERT" ] && [ "$(stat -c %a "$ZERT")" != 750 ] && { echo "Rechte von $ZERT/: erwartet 750"; fehlt=1; }
  gid=$(sed -n 's/^PACHT_DATEI_GID=//p' .env 2>/dev/null)
  [ -n "$gid" ] || { echo "PACHT_DATEI_GID fehlt in .env (./geheimnisse.sh anlegen)"; fehlt=1; }
  for name in zertifikat.pem schluessel.pem; do
    f="$ZERT/$name"
    [ -s "$f" ] && [ -n "$gid" ] && { [ "$(stat -c %g "$f")" = "$gid" ] && [ "$(stat -c %a "$f")" = 640 ]; } \
      || { [ -s "$f" ] && echo "$f: erwartet Gruppe $gid und Rechte 640 (chgrp $gid $f; chmod 640 $f)" && fehlt=1; }
  done
  if [ -s "$ZERT/zertifikat.pem" ]; then
    openssl x509 -in "$ZERT/zertifikat.pem" -noout -checkend 1209600 >/dev/null \
      || echo "WARNUNG: Zertifikat in $ZERT/ läuft in weniger als 14 Tagen ab"
  fi
  [ "$fehlt" = 0 ] && echo "Geheimnisse und Zertifikate vollständig."
  return "$fehlt"
}

case "${1:-}" in
  anlegen) anlegen ;;
  selbstsigniert) selbstsigniert ;;
  pruefen) pruefen ;;
  *) echo "Aufruf: $0 anlegen | selbstsigniert | pruefen" >&2; exit 2 ;;
esac
