#!/bin/sh
# Anmeldebereich (Realm) für eine Kommune erzeugen (#47): Rollen und Client der Web-Anwendung wie in der Demo, aber
# ohne Demokonten und ohne den Test-Client mit Passwort-Anmeldung, nur HTTPS, Passwortregeln, Sperre nach Fehlversuchen.
# Seit #49 außerdem: Zwei-Faktor-Anmeldung (TOTP) für neue Konten Pflicht, Anmelde- und Verwaltungsereignisse 90 Tage,
# Sitzung endet nach 30 Minuten ohne Aktivität bzw. nach 10 Stunden.
#
#   ./realm.sh <kennung> "<Name der Kommune>"   →  keycloak/<kennung>-realm.json
#   PACHT_MFA=freiwillig ./realm.sh …            →  Zwei-Faktor-Anmeldung nicht verlangen (nur nach Abwägung)
#
# Einspielen: Verwaltungsoberfläche https://<PACHT_DOMAIN>/auth/admin/ → „Create realm“ → Datei auswählen. Danach die
# Konten anlegen und Rollen zuweisen; die Kennung ist zugleich der Anmeldebereich beim Anlegen des Mandanten.
set -eu
cd "$(dirname "$0")"
kennung=${1:-}
anzeige=${2:-}
echo "$kennung" | grep -Eq '^[a-z0-9][a-z0-9-]{1,40}$' || { echo "Aufruf: $0 <kennung> \"<Name>\" (Kennung: a-z, 0-9, -)" >&2; exit 2; }
[ -n "$anzeige" ] || { echo "Name der Kommune fehlt" >&2; exit 2; }
domain=${PACHT_DOMAIN:-$(sed -n 's/^PACHT_DOMAIN=//p' .env 2>/dev/null)}
[ -n "$domain" ] || { echo "PACHT_DOMAIN in .env eintragen" >&2; exit 1; }
mkdir -p keycloak
mfa=${PACHT_MFA:-pflicht}
case "$mfa" in pflicht|freiwillig) ;; *) echo "PACHT_MFA: pflicht oder freiwillig" >&2; exit 2 ;; esac
python3 - "$kennung" "$anzeige" "$domain" ../compose/keycloak/musterstadt-realm.json "keycloak/$kennung-realm.json" "$mfa" <<'PY'
import json
import sys

kennung, anzeige, domain, vorlage, ziel, mfa = sys.argv[1:]
r = json.load(open(vorlage, encoding="utf-8"))
r.pop("users", None)  # Demokonten mit bekannten Passwörtern
r["clients"] = [c for c in r["clients"] if c["clientId"] == "pachtverwaltung-web"]  # ohne Test-Client (Passwort-Grant)
web = r["clients"][0]
web["redirectUris"] = [f"https://{domain}/*"]
web["webOrigins"] = [f"https://{domain}"]
web["attributes"]["post.logout.redirect.uris"] = f"https://{domain}/*"
# nur die Rollen der Anwendung ins Zugriffstoken, nicht alle des Bereichs (fullScopeAllowed ist veraltet und zu weit)
web["fullScopeAllowed"] = False
r["scopeMappings"] = [{"client": "pachtverwaltung-web", "roles": [x["name"] for x in r["roles"]["realm"]]}]
r.update(realm=kennung, displayName=f"Pachtverwaltung {anzeige}", sslRequired="all",
         passwordPolicy="length(12) and maxLength(128) and notUsername and notEmail and passwordHistory(5)",
         # Sitzung: 30 Minuten ohne Aktivität, höchstens 10 Stunden (ein Arbeitstag)
         ssoSessionIdleTimeout=1800, ssoSessionMaxLifespan=36000,
         # Anmeldeereignisse (auch Fehlversuche) und Änderungen durch die Verwaltung, 90 Tage; ohne Details der
         # Änderungen (enthielten Namen und E-Mail-Adressen der Konten)
         eventsEnabled=True, eventsExpiration=90 * 24 * 3600, adminEventsEnabled=True, adminEventsDetailsEnabled=False)
# Required Actions: Ein Import ersetzt die ganze Liste – deshalb vollständig (Stand Keycloak 26.8), TOTP für neue
# Konten als Standard. Spätere Keycloak-Versionen ergänzen neue Einträge bei der Aktualisierung selbst.
r["requiredActions"] = [
    {"alias": a, "name": a, "providerId": a, "enabled": an, "defaultAction": a == "CONFIGURE_TOTP" and mfa == "pflicht",
     "priority": p, "config": {}}
    for a, an, p in (("TERMS_AND_CONDITIONS", False, 20), ("UPDATE_PROFILE", True, 40), ("VERIFY_EMAIL", True, 50),
                     ("CONFIGURE_TOTP", True, 54), ("UPDATE_PASSWORD", True, 57), ("delete_account", False, 60),
                     ("UPDATE_EMAIL", False, 70), ("webauthn-register", True, 80),
                     ("webauthn-register-passwordless", True, 90), ("VERIFY_PROFILE", True, 100),
                     ("delete_credential", True, 110), ("idp_link", True, 120),
                     ("CONFIGURE_RECOVERY_AUTHN_CODES", True, 130), ("update_user_locale", True, 1000))]
with open(ziel, "w", encoding="utf-8") as f:
    json.dump(r, f, ensure_ascii=False, indent=2)
print(f"{ziel} erzeugt (Bereich {kennung}, Adresse https://{domain}, Zwei-Faktor-Anmeldung {mfa}).")
PY
