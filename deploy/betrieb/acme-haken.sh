#!/bin/sh
# Nach Ausstellung oder Erneuerung durch certbot (#47): Zertifikat und Schlüssel dorthin kopieren, wo nginx sie liest.
# nginx lädt sie spätestens nach 6 Stunden neu (sofort: docker compose exec web nginx -s reload).
set -eu
umask 027
cp -L "$RENEWED_LINEAGE/fullchain.pem" /tls/zertifikat.pem.neu
cp -L "$RENEWED_LINEAGE/privkey.pem" /tls/schluessel.pem.neu
# lesbar für nginx über die Gruppe der Installation (group_add), nicht für andere Benutzer des Rechners
chown "0:$PACHT_DATEI_GID" /tls/zertifikat.pem.neu /tls/schluessel.pem.neu
chmod 640 /tls/zertifikat.pem.neu /tls/schluessel.pem.neu
mv /tls/zertifikat.pem.neu /tls/zertifikat.pem
mv /tls/schluessel.pem.neu /tls/schluessel.pem
echo "Zertifikat für $RENEWED_DOMAINS übernommen."
