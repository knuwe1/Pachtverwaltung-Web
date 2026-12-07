"""Warten, bis ein Ausdruck in der Seite wahr ist – Ersatz für page.wait_for_function.

wait_for_function wertet den Ausdruck beim wiederholten Abfragen per eval in der Seite aus; das blockiert die CSP der
Anwendung (script-src 'self', Sicherheit #15). page.evaluate läuft über das Debug-Protokoll und ist davon nicht betroffen.
"""
import time


def warten(seite, ausdruck: str, arg=None, timeout: float = 30000, takt_ms: int = 100):
    """Ruft `ausdruck` (Funktion als Text, z. B. "() => …") wiederholt auf, bis das Ergebnis wahr ist; gibt es zurück."""
    from playwright.sync_api import Error

    ende = time.monotonic() + timeout / 1000
    fehler = None
    while True:
        try:  # wie wait_for_function: Fehler beim Auswerten (Karte noch nicht da, Navigation) zählen als „noch nicht“
            wert = seite.evaluate(ausdruck, arg) if arg is not None else seite.evaluate(ausdruck)
        except Error as exc:
            wert, fehler = None, exc
        if wert:
            return wert
        if time.monotonic() > ende:
            raise AssertionError(f"Zeitüberschreitung beim Warten auf: {ausdruck[:120]}" + (f" ({fehler})" if fehler else ""))
        seite.wait_for_timeout(takt_ms)
