"""Zugriffstokens für Tests – mit eigenem RSA-Schlüssel, ohne Anmeldedienst."""
import time

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

from pachtserver.anmeldung import Anmeldung

OIDC_URL = "http://anmeldung.test/auth"
SCHLUESSEL = rsa.generate_private_key(public_exponent=65537, key_size=2048)
FREMD = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def anmeldung() -> Anmeldung:
    return Anmeldung(OIDC_URL, schluessel=SCHLUESSEL.public_key())


def token(benutzer="m.muster", name="Maria Muster", rollen=("sachbearbeitung",), bereich="musterstadt",
          azp="pachtverwaltung-web", gueltig=3600, schluessel=SCHLUESSEL, kid=None, **extra) -> str:
    # eine Stunde: Module erzeugen ihre Token beim Sammeln, die Suite läuft länger als 5 Minuten
    jetzt = int(time.time())
    claims = {"iss": f"{OIDC_URL}/realms/{bereich}", "sub": f"id-{benutzer}", "azp": azp,
              "iat": jetzt, "exp": jetzt + gueltig, "preferred_username": benutzer, "name": name,
              "realm_access": {"roles": list(rollen) + ["offline_access"]}, **extra}
    return jwt.encode(claims, schluessel, algorithm="RS256", headers={"kid": kid} if kid else None)


def kopf(**kw) -> dict:
    return {"Authorization": f"Bearer {token(**kw)}"}
