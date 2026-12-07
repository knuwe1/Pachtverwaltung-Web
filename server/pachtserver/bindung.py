"""
Bindung der Kennung an das Konto (#37, Rest aus #13).

Die Kennung einer Person ist ihr Benutzername (`preferred_username`). Er bestimmt, wem Aufträge, Dateien der
Zwischenablage, Außendienstaufträge und Gebiete gehören, und wer in den Vorgängen steht. Wird ein Konto gelöscht und
der Name später neu vergeben, übernähme die neue Person diese Besitzrechte. Deshalb bindet die erste Anmeldung die
Kennung je Anmeldebereich an die unveränderliche Konto-ID (`sub`, Tabelle `pacht_protokoll.anmeldung_bindung`).
Kommt der Name danach mit einer anderen ID, gilt die Anmeldung nicht.

Ist die Neuvergabe gewollt (dieselbe Person, Konto neu angelegt), löst der Betrieb die Bindung:
`python -m pachtserver.verwaltung bindung-loesen --kennung <kommune> --person <benutzername>`.
"""
from __future__ import annotations

import threading
import time

#: so lange (Sekunden) gilt eine bestätigte Bindung ohne neue Abfrage der Datenbank
GUELTIG_S = 60.0


class Bindungen:
    """Prüft Kennung ↔ sub je Kommune; bestätigte Paare bleiben GUELTIG_S im Speicher."""

    def __init__(self, gueltig_s: float = GUELTIG_S):
        self.gueltig_s = gueltig_s
        self._bestaetigt: dict[tuple[str, str, str], tuple[str, float]] = {}
        self._sperre = threading.Lock()

    def passt(self, pool, mandant: str, bereich: str, kennung: str, sub: str) -> bool:
        """True, wenn die Kennung zu diesem Konto gehört (bei der ersten Anmeldung: jetzt gebunden)."""
        schluessel = (mandant, bereich, kennung)
        jetzt = time.monotonic()
        with self._sperre:
            treffer = self._bestaetigt.get(schluessel)
        if treffer and treffer[0] == sub and jetzt - treffer[1] < self.gueltig_s:
            return True
        conn = pool.getconn()
        try:
            conn.autocommit = False
            with conn.cursor() as cur:
                cur.execute("""INSERT INTO pacht_protokoll.anmeldung_bindung (bereich, kennung, sub)
                               VALUES (%s, %s, %s) ON CONFLICT (bereich, kennung) DO NOTHING;""",
                            (bereich, kennung, sub))
                cur.execute("SELECT sub FROM pacht_protokoll.anmeldung_bindung WHERE bereich = %s AND kennung = %s;",
                            (bereich, kennung))
                gebunden = cur.fetchone()[0]
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            pool.putconn(conn)
        if gebunden != sub:
            return False
        with self._sperre:
            self._bestaetigt[schluessel] = (sub, jetzt)
        return True
