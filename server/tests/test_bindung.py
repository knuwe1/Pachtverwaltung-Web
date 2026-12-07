"""Kennung an die Konto-ID gebunden (#37, Rest aus #13): ein neu vergebener Benutzername übernimmt keine Besitzrechte."""
import dataclasses

import pytest
from fastapi.testclient import TestClient

from pachtserver import verwaltung
from pachtserver.config import Einstellungen
from pachtserver.main import create_app

import tokens
import wegwerf

pytestmark = pytest.mark.skipif(not wegwerf.VORHANDEN, reason="keine Eigentümer-Zugangsdaten (PACHT_ADMIN_*)")


def _ich(c, m, sub, benutzer="m.muster"):
    return c.get(f"{m}/ich", headers=tokens.kopf(benutzer=benutzer, sub=sub))


def test_kennung_bleibt_beim_ersten_konto(capsys):
    with wegwerf.wegwerf_mandant() as (kennung, _cfg):
        e = dataclasses.replace(Einstellungen.aus_umgebung(), umgebung="test")
        m = f"/api/m/{kennung}"
        with TestClient(create_app(e, anmeldung=tokens.anmeldung(), kennung_binden=True)) as c:
            assert _ich(c, m, "konto-1").status_code == 200  # erste Anmeldung bindet m.muster an konto-1
            assert _ich(c, m, "konto-1").status_code == 200
            r = _ich(c, m, "konto-2")  # Konto gelöscht, Name neu vergeben
            assert r.status_code == 401 and "anderen Konto" in r.json()["detail"]
            assert _ich(c, m, "konto-9", benutzer="a.auskunft").status_code == 200  # andere Namen unberührt

            assert verwaltung.bindung_loesen(kennung, "m.muster") == 1
            assert "gelöst" in capsys.readouterr().out
            assert verwaltung.bindung_loesen(kennung, "m.muster") == 0
            # nach dem Lösen bindet die nächste Anmeldung neu – auch wenn die alte Bindung noch im Speicher ist
            assert _ich(c, m, "konto-2").status_code == 200
            assert _ich(c, m, "konto-1").status_code == 401

        # Datenbank: die Anwendung darf binden und lesen, aber nicht umbinden oder lösen
        conn = wegwerf._admin(wegwerf._datenbank(kennung))
        with conn.cursor() as cur:
            cur.execute("SELECT has_table_privilege('pacht_protokoll', 'pacht_protokoll.anmeldung_bindung', p) "
                        "FROM unnest(ARRAY['SELECT', 'INSERT', 'UPDATE', 'DELETE']) p;")
            assert [r[0] for r in cur.fetchall()] == [True, True, False, False]
            cur.execute("SELECT has_table_privilege('pacht_arbeitsplatz', 'pacht_protokoll.anmeldung_bindung', "
                        "'SELECT');")
            assert cur.fetchone()[0] is False
        conn.close()

        with pytest.raises(SystemExit):
            verwaltung.bindung_loesen("gibt-es-nicht", "m.muster")


def test_ohne_schalter_keine_bindung_ausser_im_betrieb():
    with wegwerf.wegwerf_mandant() as (kennung, _cfg):
        e = dataclasses.replace(Einstellungen.aus_umgebung(), umgebung="test")
        m = f"/api/m/{kennung}"
        with TestClient(create_app(e, anmeldung=tokens.anmeldung())) as c:
            assert _ich(c, m, "konto-1").status_code == 200
            assert _ich(c, m, "konto-2").status_code == 200
