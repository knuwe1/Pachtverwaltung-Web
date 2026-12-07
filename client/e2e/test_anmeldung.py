"""
Oberflächentest der Anmeldung (#270) gegen die laufende Demo-Umgebung (make web-up), Playwright im Container:
    make web-e2e
Deep-Link → Anmeldeseite der Kommune → zurück an dieselbe Stelle → Name und Rolle → Abmelden.
"""
import sys

from playwright.sync_api import sync_playwright

BASIS = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8090"

with sync_playwright() as pw:
    browser = pw.chromium.launch()
    seite = browser.new_page(viewport={"width": 1280, "height": 720}, locale="de-DE")
    seite.goto(f"{BASIS}/musterstadt/aufgaben")
    seite.wait_for_selector("#username", timeout=20000)
    assert "/auth/realms/musterstadt/" in seite.url, seite.url
    seite.fill("#username", "m.muster")
    seite.fill("#password", "demo")
    seite.click("#kc-login")
    seite.wait_for_selector("text=Abmelden", timeout=20000)
    assert seite.url == f"{BASIS}/musterstadt/aufgaben", seite.url
    assert seite.inner_text(".benutzer") == "Maria Muster"
    seite.click("text=Start")
    zustand = seite.inner_text("dl")
    assert "Sachbearbeitung" in zustand and "bereit" in zustand, zustand
    seite.click("text=Abmelden")
    seite.wait_for_selector("#username", timeout=20000)
    browser.close()
print("Anmeldung im Browser: ok")
