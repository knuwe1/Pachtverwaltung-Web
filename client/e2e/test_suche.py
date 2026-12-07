"""
Oberflächentest globale Suche (#287) gegen die Demo-Umgebung (make web-up), Playwright:
Strg+K, Treffer nach Gruppen, Pfeiltasten und Enter springen zum Objekt, Mausklick, Escape.
"""
import sys

from playwright.sync_api import expect, sync_playwright

BASIS = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8090"
BILD = sys.argv[2] if len(sys.argv) > 2 else ""

with sync_playwright() as pw:
    browser = pw.chromium.launch()
    seite = browser.new_page(viewport={"width": 1440, "height": 900}, locale="de-DE")
    seite.goto(f"{BASIS}/musterstadt")
    seite.wait_for_selector("#username", timeout=20000)
    seite.fill("#username", "m.muster")
    seite.fill("#password", "demo")
    seite.click("#kc-login")
    feld = seite.get_by_role("combobox", name="Globale Suche")

    def suchen(text):
        """Strg+K, dann tippen – erst wenn das Feld den Fokus hat und leer ist (nach einem Sprung, Web #1)"""
        seite.keyboard.press("Control+k")
        expect(feld).to_be_focused()
        expect(feld).to_have_value("")
        seite.keyboard.type(text)

    expect(feld).to_be_visible(timeout=20000)
    seite.locator("main").click()

    # Strg+K setzt den Fokus; Treffer in Gruppen; Enter öffnet den ersten (genaue Vertragsnummer)
    seite.keyboard.press("Control+k")
    expect(feld).to_be_focused()
    seite.keyboard.type("PV-2025-002")
    erster = seite.locator(".suche-eintrag").first
    expect(erster).to_contain_text("PV-2025-002", timeout=10000)
    expect(feld).to_have_attribute("aria-expanded", "true")
    seite.keyboard.press("Enter")
    expect(seite.locator(".detail h2")).to_have_text("PV-2025-002", timeout=10000)
    assert seite.url.endswith("/musterstadt/vertraege/PV-2025-002"), seite.url
    expect(feld).to_have_value("")

    # Name: Pächter und seine Verträge; Pfeiltasten bis zum Pächter
    suchen("brinkmann")
    gruppe = seite.locator("[role=group][aria-label='Pächter'] [role=option]")
    expect(gruppe).to_have_count(1, timeout=10000)
    if BILD:
        seite.screenshot(path=BILD)
    anzahl_vertraege = seite.locator("[role=group][aria-label='Verträge'] [role=option]").count()
    for _ in range(anzahl_vertraege):
        seite.keyboard.press("ArrowDown")
    expect(gruppe.first).to_have_attribute("aria-selected", "true")
    seite.keyboard.press("Enter")
    expect(seite.locator(".detail h2")).to_have_text("Ökohof Brinkmann, Katharina", timeout=10000)

    # Flurstück per Mausklick
    suchen("Flur 3 102")
    treffer = seite.locator("[role=group][aria-label='Flurstücke'] [role=option]")
    treffer.filter(has_text="Flurstück 102").first.click(timeout=10000)  # nicht ein Treffer zu „Flur 3 1“ (Web #1)
    expect(seite.locator(".detail h2")).to_have_text("Flurstück 102", timeout=10000)
    assert seite.url.endswith("/musterstadt/flurstuecke/DEALKS0000000102"), seite.url

    # nichts gefunden; Escape schließt
    suchen("xyzxyz")
    expect(seite.locator(".suche-treffer")).to_contain_text("Nichts gefunden", timeout=10000)
    seite.keyboard.press("Escape")
    expect(seite.locator(".suche-treffer")).to_have_count(0)
    browser.close()
print("Globale Suche im Browser: ok")
