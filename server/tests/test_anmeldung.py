"""Anmeldung und Rechte (#270) – ohne Datenbank und ohne Anmeldedienst."""
import json
import re
import time
from pathlib import Path

import jwt
import pytest

from pachtserver import anmeldung as anmeldung_modul
from pachtserver import rechte
from pachtserver.anmeldung import AnmeldeFehler, Anmeldung
from pachtserver.mandanten import Mandant, Mandantenverzeichnis

from tokens import FREMD, OIDC_URL, SCHLUESSEL, anmeldung, token

REPO = Path(__file__).resolve().parents[2]


def test_gueltiges_token():
    b = anmeldung().pruefe(token(rollen=("sachbearbeitung",)), "musterstadt")
    assert (b.kennung, b.name, b.rollen) == ("m.muster", "Maria Muster", frozenset({"sachbearbeitung"}))
    assert b.akteur == "Maria Muster (m.muster)"


@pytest.mark.parametrize("tok, meldung", [
    ("", "erforderlich"),
    ("kein.jwt.token", "ungültig"),
    (token(bereich="nachbarort"), "nicht für diese Kommune"),
    (token(gueltig=-120), "abgelaufen"),
    (token(schluessel=FREMD), "ungültig"),
    (token(azp="anderes-programm"), "nicht aus der Pachtverwaltung"),
    (token(typ="ID"), "kein Zugriffstoken"),
    (token(typ="Refresh"), "kein Zugriffstoken"),
])
def test_ungueltige_tokens(tok, meldung):
    with pytest.raises(AnmeldeFehler, match=meldung):
        anmeldung().pruefe(tok, "musterstadt")


def test_zugriffstoken_mit_und_ohne_typ():
    """Keycloak setzt typ=Bearer, andere Anbieter lassen den Claim weg – beides gilt."""
    for tok in (token(typ="Bearer"), token()):
        assert anmeldung().pruefe(tok, "musterstadt").kennung == "m.muster"


class _Schluesselquelle:
    """Ersatz für den JWKS-Abruf: zählt erzwungene Neuabrufe."""

    def __init__(self):
        self.neu = 0

    def get_signing_keys(self, refresh=False):
        self.neu += refresh
        return [jwt.PyJWK.from_dict({**json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(SCHLUESSEL.public_key())),
                                     "kid": "k1", "alg": "RS256"})]


def test_unbekannte_schluessel_id_wird_gedrosselt():
    a = Anmeldung(OIDC_URL)
    quelle = _Schluesselquelle()
    a._jwks["musterstadt"] = quelle
    assert a.pruefe(token(kid="k1"), "musterstadt").kennung == "m.muster"
    assert quelle.neu == 0
    for _ in range(5):
        with pytest.raises(AnmeldeFehler, match="ungültig"):
            a.pruefe(token(kid="unbekannt"), "musterstadt")
    assert quelle.neu == 1  # nur ein Neuabruf, nicht einer je Anfrage
    a._neu_geholt["musterstadt"] -= anmeldung_modul.JWKS_NEU_FRUEHESTENS_S + 1  # Sperrfrist abgelaufen
    with pytest.raises(AnmeldeFehler):
        a.pruefe(token(kid="unbekannt"), "musterstadt")
    assert quelle.neu == 2


def test_anmeldebereich_muss_eindeutig_sein():
    v = Mandantenverzeichnis("", "", "")
    a = Mandant("aort", "A-Ort", "h", 5432, "a")
    b = Mandant("bort", "B-Ort", "h", 5432, "b", anmeldebereich="cort")
    c = Mandant("cort", "C-Ort", "h", 5432, "c")
    d = Mandant("dort", "D-Ort", "h", 5432, "d", anmeldebereich="land")
    e = Mandant("eort", "E-Ort", "h", 5432, "e", anmeldebereich="land")
    f = Mandant("fort", "F-Ort", "h", 5432, "f", anmeldebereich="eigen")
    v._cache = (time.monotonic(), {m.kennung: m for m in (a, b, c, d, e, f)})
    assert v.bereich_eindeutig(a) and v.bereich_eindeutig(f)
    assert v.bereich_eindeutig(c)  # der Bereich heißt wie die Kommune – sie behält ihn
    assert not v.bereich_eindeutig(b)  # fremder Bereich: gesperrt
    assert not v.bereich_eindeutig(d) and not v.bereich_eindeutig(e)  # gemeinsamer Bereich: beide gesperrt
    t = Mandant("test-1", "Test", "h", 5432, "t", anmeldebereich="cort", einstellungen={"anmeldebereich_mitnutzen": True})
    v._cache = (time.monotonic(), {m.kennung: m for m in (b, c, t)})
    assert v.bereich_eindeutig(t, mitnutzen_erlaubt=True)  # Wegwerf-Mandant der Tests
    assert not v.bereich_eindeutig(t)  # im Betrieb nicht


def test_fremde_rollen_werden_ignoriert():
    b = anmeldung().pruefe(token(rollen=("admin", "auskunft")), "musterstadt")
    assert b.rollen == frozenset({"auskunft"})


def test_rechtematrix():
    for recht, (text, rollen) in rechte.RECHTE.items():
        assert text and rollen, recht
        assert rollen <= set(rechte.ROLLEN), recht
    # jede Rolle darf lesen; Auskunft sieht keine Bankverbindung und exportiert keine Personendaten
    assert all(rechte.hat_recht({r}, "lesen") for r in rechte.ROLLEN)
    assert not rechte.hat_recht({"auskunft"}, "bankverbindung_sehen")
    assert not rechte.hat_recht({"auskunft"}, "personendaten_exportieren")
    assert not rechte.hat_recht({"pruefung"}, "bearbeiten")
    assert rechte.rechte_von(set()) == frozenset()
    with pytest.raises(KeyError):
        rechte.hat_recht({"auskunft"}, "gibt_es_nicht")


def test_rollen_im_demo_bereich():
    realm = json.loads((REPO / "deploy/compose/keycloak/musterstadt-realm.json").read_text())
    assert {r["name"] for r in realm["roles"]["realm"]} == set(rechte.ROLLEN)
    for u in realm["users"]:
        assert set(u["realmRoles"]) <= set(rechte.ROLLEN), u["username"]
    # die Kennung kommt aus dem Benutzernamen: Personen dürfen ihn nicht selbst ändern (Sicherheit #13)
    assert realm["editUsernameAllowed"] is False


def test_matrix_in_der_doku():
    """Die Rechtematrix der Dokumentation (Kapitel 8, kern/docs/08-sicherheit.md) entspricht rechte.RECHTE."""
    kapitel = (REPO / "kern/docs/08-sicherheit.md").read_text(encoding="utf-8")
    text = re.search(r"^### Rechtematrix$.*?(?=^#{2,3} |\Z)", kapitel, re.M | re.S).group(0)
    for recht, (_, rollen) in rechte.RECHTE.items():
        zeile = re.search(rf"^\| `{recht}` \|(.*)$", text, re.M)
        assert zeile, f"Recht {recht} fehlt in der Doku"
        zellen = [z.strip() for z in zeile.group(1).split("|")][1:1 + len(rechte.ROLLEN)]
        markiert = {r for r, z in zip(rechte.ROLLEN, zellen) if z == "✓"}
        assert markiert == set(rollen), recht
