#!/bin/sh
# Übung der Wiederherstellung (#47): die neueste (oder eine angegebene) Sicherung in eine leere, vom Netz getrennte
# Wegwerf-Datenbank einspielen und prüfen. Der laufende Betrieb bleibt unberührt.
#
#   ./wiederherstellung-ueben.sh                    neueste Sicherung
#   ./wiederherstellung-ueben.sh sicherung/2026-…   bestimmte Sicherung
#
# Geprüft: Prüfsummen, Einspielen ohne Fehler, je Mandant die Zahl der Verträge, Pächter, Pachtflächen, Dokumente und
# Vorgangseinträge sowie die Prüfkette der Vorgänge (fn_vorgang_pruefen ohne Befund), Bereiche des Anmeldedienstes.
# Ausgegeben werden nur Anzahlen. Ergebnis mit Datum festhalten (Nachweis der Übung, z. B. vierteljährlich).
set -eu
cd "$(dirname "$0")"
ordner=$(sed -n 's/^PACHT_SICHERUNG_ORDNER=//p' .env 2>/dev/null)
ordner=${ordner:-./sicherung}
quelle=${1:-$(find "$ordner" -mindepth 1 -maxdepth 1 -type d -name '20*' ! -name '*.unvollstaendig' | sort | tail -1)}
[ -n "$quelle" ] && [ -s "$quelle/PRUEFSUMMEN" ] || { echo "Keine vollständige Sicherung gefunden ($ordner)." >&2; exit 1; }
quelle=$(cd "$quelle" && pwd)
echo "Übung mit Sicherung $(basename "$quelle")"
if ! (cd "$quelle" && sha256sum -c --quiet PRUEFSUMMEN); then
  echo "Prüfsummen stimmen nicht – Sicherung beschädigt oder verändert." >&2
  exit 1
fi
echo "Prüfsummen in Ordnung."

image=$(sed -n 's/^  image: \(postgis\/postgis:[^ ]*\)$/\1/p' docker-compose.yml | head -1)
name=pacht-wiederherstellung-uebung-$$
POSTGRES_PASSWORD=$(openssl rand -hex 24)  # nur für diesen Wegwerf-Container, nur als Umgebungsvariable übergeben
export POSTGRES_PASSWORD
docker run -d --name "$name" --network none --tmpfs /var/lib/postgresql/data -v "$quelle:/sicherung:ro" \
  -e POSTGRES_USER=pacht_admin -e POSTGRES_PASSWORD "$image" >/dev/null
trap 'docker rm -f "$name" >/dev/null 2>&1 || true' EXIT
i=0
until docker exec "$name" pg_isready -h 127.0.0.1 -U pacht_admin -q 2>/dev/null; do
  i=$((i + 1)); [ $i -lt 60 ] || { echo "Wegwerf-Datenbank startet nicht." >&2; exit 1; }
  sleep 2
done
sql() { docker exec "$name" psql -U pacht_admin -d "$1" -v ON_ERROR_STOP=1 -At -c "$2"; }

# Rollen zuerst (Eigentümer und Rechte der Objekte); pacht_admin gibt es schon
docker exec "$name" psql -U pacht_admin -d postgres -q -f /sicherung/rollen.sql >/dev/null 2>&1 || true
# Einspielen wie im Ernstfall: pg_dump setzt einen leeren Suchpfad, Trigger mit Bedingungen auf Geometrien fänden die
# PostGIS-Operatoren dann nicht – deshalb über psql mit Suchpfad public (wie bei der Übernahme aus dem Plugin)
einspielen() {  # einspielen <datenbank> <datei> [weitere Optionen von pg_restore]
  sql postgres "CREATE DATABASE \"$1\";" >/dev/null
  d=$1; f=$2; shift 2
  docker exec "$name" sh -c "pg_restore -f - $* /sicherung/$f \
    | sed \"s/^SELECT pg_catalog.set_config('search_path', '', false);/SELECT pg_catalog.set_config('search_path', 'public', false);/\" \
    | psql -U pacht_admin -d $d -v ON_ERROR_STOP=1 -q" >/dev/null
}
einspielen pacht_steuerung steuerung.dump
fehler=0
while read -r kennung host port db; do
  einspielen "$db" "mandant_$kennung.dump" || { echo "Mandant $kennung: Einspielen fehlgeschlagen"; fehler=1; continue; }
  zahlen=$(sql "$db" "SELECT concat_ws(', ',
      'Verträge ' || (SELECT count(*) FROM pacht.vertrag),
      'Pächter ' || (SELECT count(*) FROM pacht.partei),
      'Pachtflächen ' || (SELECT count(*) FROM pacht.pacht_flaeche),
      'Dokumente ' || (SELECT count(*) FROM pacht.dokument),
      'Vorgänge ' || (SELECT count(*) FROM pacht.vorgang));")
  befund=$(sql "$db" "SELECT count(*) FROM pacht.fn_vorgang_pruefen();")
  echo "Mandant $kennung: $zahlen; Prüfkette: $befund Befund(e)"
  [ "$befund" = 0 ] || fehler=1
done < "$quelle/mandanten.txt"
einspielen keycloak keycloak.dump --no-owner --no-privileges
echo "Anmeldedienst: $(sql keycloak "SELECT count(*) FROM realm;") Bereich(e), $(sql keycloak "SELECT count(*) FROM user_entity;") Konten"

if [ "$fehler" = 0 ]; then
  echo "Übung erfolgreich ($(date '+%d.%m.%Y %H:%M')). Die Wegwerf-Datenbank wird entfernt."
else
  echo "Übung mit Fehlern – Sicherung prüfen!" >&2
  exit 1
fi
