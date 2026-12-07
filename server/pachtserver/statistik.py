"""
Statistik (Phase 1.6, #288; Phase 4.8, #374): Kennzahlen mit Vergleich zum letzten Stichtag und die Auswertungen des
Plugins (StatistikService) – eingebaute, Baukasten- und SQL-Auswertungen.

Phase 4.8:
- **Eigene Auswertungen pflegen** (Recht `eigene_auswertungen`): Baukasten (Kriterien wie bei den Aufgaben, Gruppe,
  Wert) und SQL (`statistik_eigene.sql_pruefen`, ausgeführt nur über den Auswertungsbenutzer), Vorschau ohne Speichern.
  Gespeichert in pacht.statistik_auswertung wie im Plugin.
- **Export** je Auswertung als CSV und XLSX (openpyxl statt GDAL), Tabelle wie `statistik_export.tabelle`.
- **Stichtage**: Kennzahlen speichern und löschen; der Worker sichert sie einmal im Monat (wie das Plugin beim Start).

Sicherheit: Eingebaute und Baukasten-Auswertungen erzeugt der Code (Werte als Parameter); sie laufen in der
Transaktion der Anfrage, mit Zeitlimit. **Frei geschriebenes SQL** eigener Auswertungen läuft dagegen nie mit dem
technischen Benutzer, sondern über eine eigene Verbindung des nur lesenden Auswertungsbenutzers (Rolle
pacht_auswertung, #270) in einer schreibgeschützten Transaktion. Fehlt dieser Benutzer, wird es nicht ausgeführt.
"""
from __future__ import annotations

from dataclasses import asdict
from datetime import date, datetime
from decimal import Decimal
from typing import Any

import psycopg2
from psycopg2.extras import RealDictCursor

from pachtkern import statistik as st
from pachtkern import statistik_eigene as se

from pachtkern import aufgaben_abfrage as aa
from pachtkern import statistik_export as sx

from . import listen, schreiben

ZEITLIMIT_MS = 30000
ZEILEN_MAX = 5000


class WebStatistik(st.StatistikService):
    """StatistikService mit Lesen in der Anfrage-Transaktion bzw. über den Auswertungsbenutzer."""

    def __init__(self, db, auswertung_verbinden=None, darf_sql: bool = False):
        super().__init__(db)
        self._verbinden = auswertung_verbinden
        self._extern = False
        self._darf_sql = darf_sql
        self._schema_ok = True  # Tabellen aus pachtkern/schema/init/18_statistik.sql – im Web keine Schemaänderung zur Laufzeit

    def ensure_schema(self, erzwingen: bool = False) -> None:
        return None

    def darf_sql(self) -> bool:
        """Im Web entscheidet das Recht `eigene_auswertungen` (nicht das Schemarecht der Datenbankrolle)."""
        return self._darf_sql

    def _lesen(self, sql: str, werte=None) -> list[dict[str, Any]]:
        if self._extern:
            if self._verbinden is None:
                raise listen.HTTPException(503, "Eigene SQL-Auswertungen sind nicht eingerichtet "
                                                "(PACHT_AUSWERTUNG_DB_USER).")
            conn = self._verbinden()
            try:
                conn.set_session(readonly=True)
                with conn.cursor(cursor_factory=RealDictCursor) as cur:
                    cur.execute("SET LOCAL statement_timeout = %s;", (ZEITLIMIT_MS,))
                    # genau eine Abfrage – entscheidet die Datenbank (Core #6); der Benutzer liest ohnehin nur
                    st.fremdes_sql_vorbereiten(cur, sql, rolle=None)
                    cur.execute(sql, werte)
                    self._spaltennamen = [d[0] for d in cur.description or []]
                    return [dict(r) for r in cur.fetchmany(ZEILEN_MAX)]
            finally:
                conn.rollback()
                conn.close()
        with self.db.get_cursor() as cur:
            cur.execute("SET LOCAL statement_timeout = %s;", (ZEITLIMIT_MS,))
            cur.execute(sql, werte)
            self._spaltennamen = [d[0] for d in cur.description or []]
            return [dict(r) for r in cur.fetchmany(ZEILEN_MAX)]

    def ausfuehren(self, a):
        self._extern = bool(a.eigene and (a.daten or {}).get("art") == se.SQL)
        try:
            return super().ausfuehren(a)
        finally:
            self._extern = False


def _json(w):
    if isinstance(w, Decimal):
        return float(w)
    if isinstance(w, (date, datetime)):
        return w.isoformat()
    return w


def kennzahlen(db) -> dict[str, Any]:
    svc = WebStatistik(db)
    werte = svc.kennzahlen()
    vergleich = svc.vergleich()
    for k in werte:
        k["wert"] = _json(k["wert"])
        k["aenderung"] = st.aenderung_text(k, vergleich[1].get(k["code"])) if vergleich else ""
    return {"kennzahlen": werte, "vergleich_stichtag": vergleich[0].isoformat() if vergleich else None}


def katalog(db) -> list[dict[str, Any]]:
    try:
        eigene = WebStatistik(db).eigene()
    except Exception:  # noqa: BLE001 – Tabelle der eigenen Auswertungen fehlt
        eigene = []
    return [{"gruppe": g, "auswertungen": [{"code": a.code, "titel": a.titel, "beschreibung": a.beschreibung,
                                             "sql": bool(a.eigene and (a.daten or {}).get("art") == se.SQL)}
                                            for a in liste]}
            for g, liste in st.nach_gruppen(st.AUSWERTUNGEN + eigene)]


def ausfuehren(db, code: str, auswertung_verbinden=None, datenbankmeldung: bool = False) -> dict[str, Any]:
    """`datenbankmeldung`: Fehlertext der Datenbank zeigen (nur mit dem Recht für eigene Auswertungen, Web #18)."""
    svc = WebStatistik(db, auswertung_verbinden)
    return aufbereiten(_rechnen(svc, _auswertung(svc, code), datenbankmeldung))


def _auswertung(svc: WebStatistik, code: str) -> st.Auswertung:
    if code.startswith(se.CODE_PRAEFIX):
        a = next((x for x in svc.eigene() if x.code == code), None)
    else:
        a = next((x for x in st.AUSWERTUNGEN if x.code == code), None)
    if a is None:
        raise listen.HTTPException(404, "Auswertung nicht gefunden.")
    return a


def _rechnen(svc: WebStatistik, a: st.Auswertung, datenbankmeldung: bool = True) -> st.Ergebnis:
    try:
        return svc.ausfuehren(a)
    except psycopg2.Error as exc:
        if not datenbankmeldung:  # Datenbankmeldungen nur für die, die eigene SQL-Auswertungen schreiben (Web #18)
            raise listen.HTTPException(422, str(schreiben.technischer_fehler(
                f"Die Auswertung „{a.titel}“ ist fehlgeschlagen", exc))) from exc
        meldung = (getattr(exc, "pgerror", None) or str(exc)).strip().splitlines()[0]
        raise listen.HTTPException(422, f"Die Auswertung „{a.titel}“ ist fehlgeschlagen: {meldung}") from exc
    except ValueError as exc:
        raise listen.HTTPException(422, str(exc)) from exc


def aufbereiten(erg: st.Ergebnis) -> dict[str, Any]:
    a = erg.auswertung
    labels, reihen = erg.diagramm_daten()
    summen = erg.summen()
    return {"code": a.code, "titel": erg.auswertung.titel, "beschreibung": erg.auswertung.beschreibung,
            "spalten": [asdict(s) for s in erg.auswertung.spalten],
            "zeilen": [{k: _json(v) for k, v in z.items()} for z in erg.zeilen],
            "begrenzt": len(erg.zeilen) >= ZEILEN_MAX,
            "summen": summen, "stand": erg.stand.isoformat(timespec="seconds"),
            "diagramm": {"art": erg.auswertung.diagramm, "labels": labels,
                         "reihen": [{"titel": t, "werte": w} for t, w in reihen]} if labels else None}


# --------------------------------------------------------------------------------------------------------------
# Eigene Auswertungen pflegen (#374)
# --------------------------------------------------------------------------------------------------------------
DIAGRAMME = [(st.OHNE, "kein Diagramm"), (st.BALKEN, "Balken"), (st.BALKEN_QUER, "Balken quer"),
             (st.KREIS, "Kreis"), (st.LINIE, "Linie")]
FELDER_EIGENE = ("titel", "beschreibung", "art", "definition", "sql_text", "diagramm")


def baukasten_vorgaben(db) -> dict[str, Any]:
    """Objektarten, Kriterien (wie bei den Aufgaben), Felder für „gruppieren nach“ und „Wert“, Diagrammarten."""
    from . import aufgaben

    v = aufgaben.vorgaben(db)
    return {
        "objektarten": v["objektarten"], "kriterien": v["kriterien"], "ohne_wert": v["ohne_wert"],
        "gruppen": {o: [{"code": f.code, "titel": se._titel(f)} for f in se.gruppenfelder(o)] for o in aa.FELDER},
        "werte": {o: [{"code": c, "titel": t} for c, t in se.wertfelder(o)] for o in aa.FELDER},
        "diagramme": [{"code": c, "titel": t} for c, t in DIAGRAMME],
    }


def eigene_liste(db) -> list[dict[str, Any]]:
    svc = WebStatistik(db)
    namen = aa.namen_aus_db(db)
    liste = []
    for z in svc.eigene_liste():
        try:
            kurz = se.beschreibung(z.get("definition") or {}, namen) if z["art"] == se.BAUKASTEN else "SQL-Abfrage"
        except Exception:  # noqa: BLE001 – z. B. Feld des Baukastens gibt es nicht mehr
            kurz = "Definition fehlerhaft"
        liste.append({**{k: _json(v) for k, v in z.items()}, "code": f"{se.CODE_PRAEFIX}{z['id']}", "kurz": kurz})
    return liste


def _daten(daten: dict) -> dict[str, Any]:
    if not isinstance(daten, dict):
        raise schreiben.Unzulaessig("Die Angaben zur Auswertung fehlen.")
    fremd = sorted(set(daten) - set(FELDER_EIGENE) - {"id"})
    if fremd:
        raise schreiben.Unzulaessig(f"Unbekannte Felder: {', '.join(fremd)}.")
    d = {k: daten.get(k) for k in FELDER_EIGENE}
    d["art"] = d.get("art") or se.BAUKASTEN
    if d["art"] not in (se.BAUKASTEN, se.SQL):
        raise schreiben.Unzulaessig("Unbekannte Art der Auswertung.")
    if d.get("diagramm") not in [c for c, _t in DIAGRAMME] + [None]:
        raise schreiben.Unzulaessig("Unbekannte Diagrammart.")
    if d["art"] == se.BAUKASTEN and not isinstance(d.get("definition"), dict):
        raise schreiben.Unzulaessig("Bitte die Kriterien festlegen.")
    if len(str(d.get("titel") or "")) > 150:
        raise schreiben.Unzulaessig("Der Titel ist zu lang (höchstens 150 Zeichen).")
    return d


def vorschau(db, daten: dict, auswertung_verbinden=None) -> dict[str, Any]:
    """Auswertung aus der (ungespeicherten) Definition ausführen."""
    d = _daten(daten)
    svc = WebStatistik(db, auswertung_verbinden, darf_sql=True)
    try:
        a = svc.eigene_auswertung({**d, "titel": (d.get("titel") or "").strip() or "Neue Auswertung"})
    except (ValueError, KeyError) as exc:
        raise schreiben.Unzulaessig(str(exc)) from exc
    return aufbereiten(_rechnen(svc, a))


def eigene_speichern(db, auswertung_id: int | None, daten: dict, auswertung_verbinden=None) -> dict[str, Any]:
    d = _daten(daten)
    svc = WebStatistik(db, auswertung_verbinden, darf_sql=True)
    if auswertung_id is not None:
        with db.get_cursor() as cur:
            cur.execute("SELECT 1 FROM pacht.statistik_auswertung WHERE id = %s;", (int(auswertung_id),))
            if not cur.fetchone():
                raise listen.HTTPException(404, "Auswertung nicht gefunden.")
    try:
        neu = svc.eigene_speichern({**d, "id": auswertung_id}, db.benutzer.akteur)
    except psycopg2.Error as exc:
        meldung = (getattr(exc, "pgerror", None) or str(exc)).strip().splitlines()[0]
        raise schreiben.Unzulaessig(f"Die Auswertung lässt sich nicht ausführen: {meldung}") from exc
    except (ValueError, KeyError) as exc:
        raise schreiben.Unzulaessig(str(exc)) from exc
    return {"id": neu, "code": f"{se.CODE_PRAEFIX}{neu}"}


def eigene_loeschen(db, auswertung_id: int) -> dict[str, Any]:
    with db.get_cursor() as cur:
        cur.execute("DELETE FROM pacht.statistik_auswertung WHERE id = %s RETURNING titel;", (int(auswertung_id),))
        r = cur.fetchone()
    if not r:
        raise listen.HTTPException(404, "Auswertung nicht gefunden.")
    return {"geloescht": r["titel"]}


# --------------------------------------------------------------------------------------------------------------
# Export (#374)
# --------------------------------------------------------------------------------------------------------------
def _dateiname(erg: st.Ergebnis, endung: str) -> str:
    return f"{sx.dateiname(erg)}.{endung}"


def export_csv(erg: st.Ergebnis) -> bytes:
    from pachtkern import csv_sicher
    import io

    kopf, zeilen = sx.tabelle(erg)
    puffer = io.StringIO()
    w = csv_sicher.writer(puffer, delimiter=";")
    w.writerow(kopf)
    for z in zeilen:
        w.writerow([str(v).replace(".", ",") if isinstance(v, float) else ("" if v is None else v) for v in z])
    return puffer.getvalue().encode("utf-8-sig")


#: Zahlenformate der Spaltentypen in Excel
XLSX_FORMAT = {st.ZAHL: "#,##0.##", st.HA: "#,##0.0000", st.EURO: "#,##0.00", st.EURO_HA: "#,##0.00",
               st.PROZENT: "0.0"}


def export_xlsx(erg: st.Ergebnis) -> bytes:
    """Wie der GDAL-Export des Plugins: Zahlen bleiben Zahlen, Einheit im Spaltentitel, Summenzeile fett."""
    import io

    from openpyxl import Workbook
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter

    a = erg.auswertung
    kopf, zeilen = sx.tabelle(erg)
    wb = Workbook()
    ws = wb.active
    ws.title = "".join(c for c in a.titel if c not in "[]:*?/\\")[:31] or "Auswertung"
    ws.append(kopf)
    for zelle in ws[1]:
        zelle.font = Font(bold=True)
    for z in zeilen:
        ws.append(z)
    if erg.summen():
        for zelle in ws[ws.max_row]:
            zelle.font = Font(bold=True)
    for i, sp in enumerate(a.spalten, start=1):
        fmt = XLSX_FORMAT.get(sp.typ)
        werte = [c for (c,) in ws.iter_rows(min_row=2, min_col=i, max_col=i)]
        if fmt:
            for c in werte:
                c.number_format = fmt
        breite = max([len(kopf[i - 1])] + [len(str(c.value if c.value is not None else "")) for c in werte])
        ws.column_dimensions[get_column_letter(i)].width = min(60, breite + 2)
    ws.freeze_panes = "A2"
    wb.properties.title = a.titel
    puffer = io.BytesIO()
    wb.save(puffer)
    return puffer.getvalue()


def export(db, code: str, format_: str, auswertung_verbinden=None) -> tuple[bytes, str, str]:
    svc = WebStatistik(db, auswertung_verbinden)
    erg = _rechnen(svc, _auswertung(svc, code))
    if format_ == "csv":
        return export_csv(erg), _dateiname(erg, "csv"), "text/csv; charset=utf-8"
    if format_ == "xlsx":
        return (export_xlsx(erg), _dateiname(erg, "xlsx"),
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    raise schreiben.Unzulaessig("Bitte CSV oder XLSX wählen.")


# --------------------------------------------------------------------------------------------------------------
# Stichtage (#374)
# --------------------------------------------------------------------------------------------------------------
def stichtage(db) -> list[dict[str, Any]]:
    with db.get_cursor() as cur:
        cur.execute("SELECT stichtag, count(*) AS werte, max(erstellt_von) AS von, max(erstellt_am) AS am "
                    "FROM pacht.statistik_stichtag GROUP BY stichtag ORDER BY stichtag DESC;")
        return [{k: _json(v) for k, v in r.items()} for r in cur.fetchall()]


def stichtag_speichern(db, tag: date | None = None) -> dict[str, Any]:
    if tag and tag > date.today():
        raise schreiben.Unzulaessig("Ein Stichtag kann nicht in der Zukunft liegen.")
    tag = tag or date.today()
    n = WebStatistik(db).stichtag_speichern(tag, db.benutzer.akteur)
    return {"stichtag": tag.isoformat(), "werte": n}


def stichtag_loeschen(db, tag: date) -> dict[str, Any]:
    with db.get_cursor() as cur:
        cur.execute("DELETE FROM pacht.statistik_stichtag WHERE stichtag = %s;", (tag,))
        if not cur.rowcount:
            raise listen.HTTPException(404, "Diesen Stichtag gibt es nicht.")
    return {"geloescht": tag.isoformat()}


class _Verbindung:
    """Minimaler DatabaseManager über eine Worker-Verbindung (autocommit) für den StatistikService."""

    def __init__(self, conn):
        self.conn = conn

    def get_cursor(self, commit: bool = False):
        return self.conn.cursor(cursor_factory=RealDictCursor)


def monatlich_sichern(conn, heute: date | None = None) -> bool:
    """Worker: einmal im Monat die Kennzahlen als Stichtag speichern (wie das Plugin beim Start). True = gespeichert."""
    svc = WebStatistik(_Verbindung(conn))
    svc._lesen = lambda sql, werte=None: _worker_lesen(conn, sql, werte)  # ohne „SET LOCAL“ außerhalb einer Transaktion
    return svc.monatlich_sichern(heute, "Web-Hintergrund")


def _worker_lesen(conn, sql: str, werte=None) -> list[dict[str, Any]]:
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(sql, werte)
        return [dict(r) for r in cur.fetchall()]
