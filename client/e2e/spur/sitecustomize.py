"""Playwright-Spuren bei Fehlschlag (Web #1): wird über PYTHONPATH beim Start jedes Oberflächentests geladen.

Ist PACHT_E2E_SPUREN gesetzt (Verzeichnis), zeichnet jeder Browser-Kontext eine Spur auf (Bildschirmfotos, DOM-Stände,
Netzverkehr). Beim Schließen des Kontexts – auch über browser.close() oder das Ende von sync_playwright() – wird sie als
<test>-<n>.zip abgelegt. Endet der Test ohne Ausnahme, werden seine Spuren wieder gelöscht; es bleiben nur die von
fehlgeschlagenen Tests. Ansehen mit `npx playwright show-trace <datei>` oder https://trace.playwright.dev.
"""
import atexit
import os
import sys

ZIEL = os.environ.get("PACHT_E2E_SPUREN")

try:  # auch pip läuft mit diesem PYTHONPATH – vor der Installation gibt es Playwright noch nicht
    from playwright.sync_api._context_manager import PlaywrightContextManager
    from playwright.sync_api._generated import Browser, BrowserContext
except ImportError:
    ZIEL = None

if ZIEL:
    NAME = os.path.splitext(os.path.basename(sys.argv[0]))[0] or "test"
    _offen = []       # Kontexte mit laufender Spur
    _dateien = []     # gespeicherte Spuren dieses Tests
    _fehler = []

    def _sichern(k):
        if k not in _offen:
            return
        _offen.remove(k)
        pfad = os.path.join(ZIEL, f"{NAME}-{len(_dateien) + 1}.zip")
        try:
            k.tracing.stop(path=pfad)
            _dateien.append(pfad)
        except Exception:  # Kontext schon weg (Browser abgestürzt): keine Spur
            pass

    _neuer_kontext = Browser.new_context

    def new_context(self, *args, **kwargs):
        k = _neuer_kontext(self, *args, **kwargs)
        try:
            k.tracing.start(screenshots=True, snapshots=True, sources=False)
            _offen.append(k)
        except Exception as exc:  # eine Spur ist Beiwerk: der Test läuft auch ohne
            print(f"Spur nicht gestartet: {exc}", file=sys.stderr)
        return k

    def new_page(self, *args, **kwargs):  # wie Browser.new_page, aber über den Kontext mit Spur
        k = self.new_context(*args, **kwargs)
        seite = k.new_page()
        # page.close() schließt den Kontext mit, wie bei Browser.new_page
        seite._impl_obj._owned_context = k._impl_obj
        k._impl_obj._owner_page = seite._impl_obj
        return seite

    _kontext_schliessen = BrowserContext.close

    def kontext_schliessen(self, *args, **kwargs):
        _sichern(self)
        return _kontext_schliessen(self, *args, **kwargs)

    _browser_schliessen = Browser.close

    def browser_schliessen(self, *args, **kwargs):
        for k in [k for k in _offen if k.browser == self]:
            _sichern(k)
        return _browser_schliessen(self, *args, **kwargs)

    _ende = PlaywrightContextManager.__exit__

    def __exit__(self, *args):
        for k in list(_offen):
            _sichern(k)
        return _ende(self, *args)

    _haken = sys.excepthook

    def excepthook(*args):
        _fehler.append(True)
        _haken(*args)

    @atexit.register
    def _aufraeumen():
        if _fehler:
            for pfad in _dateien:
                print(f"Spur gespeichert: {os.path.basename(pfad)}", file=sys.stderr)
            return
        for pfad in _dateien:
            try:
                os.remove(pfad)
            except OSError:
                pass

    Browser.new_context = new_context
    Browser.new_page = new_page
    BrowserContext.close = kontext_schliessen
    Browser.close = browser_schliessen
    PlaywrightContextManager.__exit__ = __exit__
    sys.excepthook = excepthook
