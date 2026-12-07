"""
Kennzahlen für Prometheus (Sicherheitsprüfung 12/2026, #46) unter `/metrics` der API.

- **Nur intern**: nginx reicht `/metrics` nicht weiter (nur `/api/` und `/auth/`); Prometheus fragt die API direkt
  im internen Netz ab. Optional zusätzlich `PACHT_KENNZAHLEN_TOKEN` bzw. `…_FILE` (dann `Authorization: Bearer …` nötig).
- **Keine personenbezogenen Labels**: Routen als Vorlage (`/api/m/{mandant}/paechter/{partei_id}`), Status, Art von
  Aufträgen und Gründen – keine Kennungen von Personen, keine Objekt-IDs. Die Kennung der Kommune steht nur an den
  Kennzahlen je Mandant (Pool, Aufträge).
- **Mehrere Prozesse** (uvicorn `--workers`): Mit `PROMETHEUS_MULTIPROC_DIR` (setzt der Start der API im Image, wird
  beim Start geleert) zählen alle Prozesse zusammen; ohne die Variable (Tests, Worker) zählt jeder Prozess für sich.
- Aufträge (Warteschlange, Laufzeiten) liest die Abfrage selbst aus den Mandanten-Datenbanken – der Worker braucht
  dafür keinen eigenen Endpunkt.
"""
from __future__ import annotations

import hmac
import logging
import os
import re

if os.environ.get("PROMETHEUS_MULTIPROC_DIR"):  # muss vor dem Import von prometheus_client existieren
    os.makedirs(os.environ["PROMETHEUS_MULTIPROC_DIR"], exist_ok=True)

from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, Counter, Gauge, Histogram, generate_latest  # noqa: E402
from prometheus_client.core import GaugeMetricFamily  # noqa: E402
from prometheus_client import disable_created_metrics  # noqa: E402

disable_created_metrics()  # keine *_created-Reihen je Label-Kombination

log = logging.getLogger("pachtserver.kennzahlen")

ANFRAGEN = Counter("pacht_http_anfragen", "Anfragen an die API je Routen-Vorlage, Methode und Status",
                   ["methode", "route", "status"])
DAUER = Histogram("pacht_http_dauer_sekunden", "Bearbeitungsdauer der Anfragen je Routen-Vorlage",
                  ["methode", "route"], buckets=(0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60))
ANMELDUNG_FEHLER = Counter("pacht_anmeldung_fehler", "Abgelehnte Anmeldungen (Zugriffstoken) je Grund", ["grund"])
POOL_BELEGT = Gauge("pacht_db_pool_belegt", "Belegte Datenbankverbindungen je Kommune", ["mandant"],
                    multiprocess_mode="livesum")
POOL_GROESSE = Gauge("pacht_db_pool_groesse", "Höchstzahl der Datenbankverbindungen je Kommune (alle Prozesse)",
                     ["mandant"], multiprocess_mode="livesum")
POOL_AUSGELASTET = Counter("pacht_db_pool_ausgelastet", "Anfragen, die keine Datenbankverbindung bekamen (503)",
                           ["mandant"])

#: Routen ohne eigene Zeile im Zugriffsprotokoll und ohne Kennzahl der Dauer (Prüfungen, die Abfrage selbst)
OHNE_DAUER = frozenset({"/api/gesundheit", "/api/bereit", "/metrics"})


def anfrage(methode: str, route: str, status: int, dauer_s: float) -> None:
    ANFRAGEN.labels(methode, route, str(status)).inc()
    if route not in OHNE_DAUER:
        DAUER.labels(methode, route).observe(dauer_s)


def zugelassen(kopf_authorization: str | None) -> bool:
    """Ist die Abfrage erlaubt? Ohne PACHT_KENNZAHLEN_TOKEN immer (der Schutz ist das interne Netz)."""
    from .config import wert

    token = wert("PACHT_KENNZAHLEN_TOKEN") or ""
    if not token:
        return True
    return hmac.compare_digest((kopf_authorization or "").encode(), f"Bearer {token}".encode())


class Auftraege:
    """Warteschlange und Laufzeiten der Hintergrundaufträge je Kommune – gelesen bei jeder Abfrage."""

    def __init__(self, verzeichnis):
        self.verzeichnis = verzeichnis

    def describe(self):
        return []

    def collect(self):
        anzahl = GaugeMetricFamily("pacht_auftraege", "Aufträge in der Warteschlange je Kommune und Status",
                                   labels=["mandant", "status"])
        wartezeit = GaugeMetricFamily("pacht_auftrag_wartezeit_max_sekunden",
                                      "Wie lange der älteste wartende Auftrag schon wartet", labels=["mandant"])
        beendet = GaugeMetricFamily("pacht_auftraege_beendet_letzte_stunde",
                                    "In der letzten Stunde beendete Aufträge je Art und Status",
                                    labels=["mandant", "art", "status"])
        laufzeit = GaugeMetricFamily("pacht_auftrag_laufzeit_max_sekunden",
                                     "Längste Laufzeit der in der letzten Stunde beendeten Aufträge je Art",
                                     labels=["mandant", "art"])
        erreichbar = GaugeMetricFamily("pacht_mandant_erreichbar",
                                       "Datenbank der Kommune bei der letzten Abfrage erreichbar (1) oder nicht (0)",
                                       labels=["mandant"])
        if self.verzeichnis is not None:
            try:
                mandanten = list(self.verzeichnis.alle().values())
            except Exception as exc:  # noqa: BLE001 – Steuerdatenbank weg: dann eben keine Auftragszahlen
                log.warning("Kennzahlen: Steuerdatenbank nicht erreichbar", extra={"fehler": type(exc).__name__})
                mandanten = []
            for m in mandanten:
                try:
                    zeilen = self._lesen(m)
                except Exception as exc:  # noqa: BLE001
                    log.warning("Kennzahlen: Kommune nicht erreichbar",
                                extra={"mandant": m.kennung, "fehler": type(exc).__name__})
                    erreichbar.add_metric([m.kennung], 0)
                    continue
                erreichbar.add_metric([m.kennung], 1)
                offen, aelteste, stunde = zeilen
                for status in ("wartend", "laeuft"):
                    anzahl.add_metric([m.kennung, status], offen.get(status, 0))
                wartezeit.add_metric([m.kennung], aelteste)
                for art, status, n, max_s in stunde:
                    beendet.add_metric([m.kennung, art, status], n)
                    if status == "fertig":
                        laufzeit.add_metric([m.kennung, art], max_s)
        yield from (anzahl, wartezeit, beendet, laufzeit, erreichbar)

    def _lesen(self, m):
        pool = self.verzeichnis.pool(m)
        conn = pool.getconn()
        try:
            with conn.cursor() as cur:
                cur.execute("SET LOCAL statement_timeout = '3s';")
                cur.execute("SELECT status, count(*) FROM pacht_job.auftrag WHERE status IN ('wartend', 'laeuft') "
                            "GROUP BY status;")
                offen = dict(cur.fetchall())
                cur.execute("SELECT coalesce(extract(epoch FROM now() - min(angelegt_am)), 0) FROM pacht_job.auftrag "
                            "WHERE status = 'wartend';")
                aelteste = float(cur.fetchone()[0])
                cur.execute("""SELECT art, status, count(*),
                                      coalesce(max(extract(epoch FROM beendet_am - coalesce(begonnen_am, beendet_am))), 0)
                               FROM pacht_job.auftrag WHERE beendet_am > now() - interval '1 hour'
                               GROUP BY art, status;""")
                stunde = [(a, s, int(n), float(d)) for a, s, n, d in cur.fetchall()]
            conn.rollback()
            return offen, aelteste, stunde
        except Exception:
            conn.rollback()
            raise
        finally:
            pool.putconn(conn)


def _beendete_prozesse_entfernen(verzeichnis: str) -> None:
    """Belegungswerte (livesum) beendeter Prozesse verwerfen. Unter gunicorn ruft das ein Hook auf; uvicorn hat keinen –
    ohne das bliebe nach dem Neustart eines abgestürzten Prozesses dessen Belegung stehen. Zähler bleiben erhalten."""
    from prometheus_client import multiprocess

    for name in os.listdir(verzeichnis):
        treffer = re.fullmatch(r"gauge_live\w*?_(\d+)\.db", name)
        if not treffer:
            continue
        pid = int(treffer.group(1))
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            multiprocess.mark_process_dead(pid, verzeichnis)
        except PermissionError:  # Prozess lebt (unter anderem Benutzer)
            pass


def ausgabe(verzeichnis) -> tuple[bytes, str]:
    """Text für Prometheus: Zähler aller Prozesse (bzw. dieses Prozesses) und die Aufträge der Kommunen."""
    if os.environ.get("PROMETHEUS_MULTIPROC_DIR"):
        from prometheus_client import multiprocess

        _beendete_prozesse_entfernen(os.environ["PROMETHEUS_MULTIPROC_DIR"])
        registry = CollectorRegistry()
        multiprocess.MultiProcessCollector(registry)
    else:
        from prometheus_client import REGISTRY as registry  # noqa: N811
    auftraege = Auftraege(verzeichnis)
    registry.register(auftraege)
    try:
        return generate_latest(registry), CONTENT_TYPE_LATEST
    finally:
        registry.unregister(auftraege)
