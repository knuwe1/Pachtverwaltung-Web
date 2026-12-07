"""
Anmeldung über OpenID Connect (Konzept Kap. 4, #270).

Die API prüft das Zugriffstoken (JWT) des Anmeldedienstes: Signatur (Schlüssel des Bereichs), Ablauf, Aussteller und
Client. Der Aussteller muss der Anmeldebereich der Kommune sein, deren Daten abgefragt werden – ein Token einer
anderen Kommune gilt nicht. Keycloak ist mitgeliefert, aber austauschbar: genutzt wird nur Standard-OIDC
(Aussteller, JWKS, Claims sub, preferred_username, name, realm_access.roles). Die Kennung (preferred_username)
ist an die Konto-ID (sub) gebunden, siehe bindung.py (#37).
"""
from __future__ import annotations

import threading
import time

import jwt
from jwt import PyJWKClient

from .rechte import ROLLEN
from .transaktion import Benutzer


#: frühestens so oft (Sekunden) die Schlüssel eines Bereichs außer der Reihe neu holen – ein Token mit unbekannter
#: Schlüssel-ID löst sonst bei jeder Anfrage einen Abruf beim Anmeldedienst aus
JWKS_NEU_FRUEHESTENS_S = 30.0
#: Token-Arten, die als Zugriffstoken gelten (Keycloak: Claim typ; andere Anbieter lassen ihn weg)
ZUGRIFFSTOKEN = {"bearer"}


class AnmeldeFehler(Exception):
    """Token fehlt, ist ungültig, abgelaufen oder gehört nicht zu dieser Kommune; `grund` für die Kennzahlen (#46)."""

    def __init__(self, meldung: str, grund: str = "ungueltig"):
        super().__init__(meldung)
        self.grund = grund


class Anmeldung:
    def __init__(self, oeffentlich_url: str, intern_url: str | None = None,
                 clients: frozenset[str] = frozenset({"pachtverwaltung-web"}), schluessel=None):
        #: Basis-Adresse, wie sie Browser und Aussteller (iss) sehen, z. B. http://localhost:8090/auth
        self.oeffentlich_url = oeffentlich_url.rstrip("/")
        #: Adresse, unter der die API den Anmeldedienst selbst erreicht (Schlüssel holen)
        self.intern_url = (intern_url or oeffentlich_url).rstrip("/")
        self.clients = frozenset(clients)
        #: fester Prüfschlüssel statt JWKS (nur Tests)
        self._schluessel = schluessel
        self._jwks: dict[str, PyJWKClient] = {}
        self._neu_geholt: dict[str, float] = {}
        self._sperre = threading.Lock()

    def aussteller(self, bereich: str) -> str:
        return f"{self.oeffentlich_url}/realms/{bereich}"

    def _jwks_client(self, bereich: str) -> PyJWKClient:
        with self._sperre:
            if bereich not in self._jwks:
                self._jwks[bereich] = PyJWKClient(
                    f"{self.intern_url}/realms/{bereich}/protocol/openid-connect/certs", cache_keys=True, lifespan=300)
            return self._jwks[bereich]

    def _signaturschluessel(self, token: str, bereich: str):
        """Schlüssel zur Schlüssel-ID des Tokens; bei unbekannter ID höchstens alle JWKS_NEU_FRUEHESTENS_S neu holen."""
        kid = jwt.get_unverified_header(token).get("kid")
        client = self._jwks_client(bereich)
        for neu in (False, True):
            if neu:
                with self._sperre:
                    jetzt = time.monotonic()
                    if jetzt - self._neu_geholt.get(bereich, -JWKS_NEU_FRUEHESTENS_S) < JWKS_NEU_FRUEHESTENS_S:
                        break
                    self._neu_geholt[bereich] = jetzt
            for k in client.get_signing_keys(refresh=neu):
                if k.key_id == kid:
                    return k.key
        raise jwt.InvalidTokenError("Unbekannter Schlüssel")

    def pruefe(self, token: str, bereich: str) -> Benutzer:
        if not token:
            raise AnmeldeFehler("Anmeldung erforderlich.", "fehlt")
        try:
            schluessel = self._schluessel or self._signaturschluessel(token, bereich)
            claims = jwt.decode(token, schluessel, algorithms=["RS256"], issuer=self.aussteller(bereich),
                                options={"verify_aud": False, "require": ["exp", "iat", "iss", "sub"]}, leeway=30)
        except jwt.ExpiredSignatureError as exc:
            raise AnmeldeFehler("Die Anmeldung ist abgelaufen.", "abgelaufen") from exc
        except jwt.InvalidIssuerError as exc:
            raise AnmeldeFehler("Die Anmeldung gilt nicht für diese Kommune.", "aussteller") from exc
        except (jwt.PyJWTError, jwt.PyJWKClientError) as exc:
            raise AnmeldeFehler("Die Anmeldung ist ungültig.") from exc
        if claims.get("azp") not in self.clients:
            raise AnmeldeFehler("Die Anmeldung stammt nicht aus der Pachtverwaltung.", "client")
        if "typ" in claims and str(claims["typ"]).lower() not in ZUGRIFFSTOKEN:
            raise AnmeldeFehler("Die Anmeldung ist ungültig (kein Zugriffstoken).", "kein_zugriffstoken")
        rollen = frozenset(r for r in (claims.get("realm_access") or {}).get("roles", []) if r in ROLLEN)
        kennung = claims.get("preferred_username") or claims["sub"]
        return Benutzer(kennung=kennung, name=claims.get("name") or kennung, rollen=rollen, sub=str(claims["sub"]),
                        gueltig_bis=float(claims["exp"]))
