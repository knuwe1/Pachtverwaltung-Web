"""
Oberflächentest Bereich „Verträge“ (#284) gegen die laufende Demo-Umgebung (make web-up), Playwright:
Liste, Suche, Sortierung, Detail mit Reitern (Maus und Pfeiltasten), Deep-Link, Zurück, Spaltenwahl bleibt erhalten.
"""
import sys

from playwright.sync_api import expect, sync_playwright

BASIS = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8090"
BILD = sys.argv[2] if len(sys.argv) > 2 else ""

with sync_playwright() as pw:
    browser = pw.chromium.launch()
    seite = browser.new_page(viewport={"width": 1440, "height": 900}, locale="de-DE")
    seite.goto(f"{BASIS}/musterstadt/vertraege")
    seite.wait_for_selector("#username", timeout=20000)
    seite.fill("#username", "m.muster")
    seite.fill("#password", "demo")
    seite.click("#kc-login")

    zeilen = seite.locator(".liste tbody tr")
    expect(zeilen.first).to_be_visible(timeout=20000)
    alle = zeilen.count()
    assert alle >= 3, alle
    # Suche (mit Tipp-Pause) und zurück
    seite.fill("input[aria-label='Verträge durchsuchen']", "PV-2024-001")
    expect(zeilen).to_have_count(1, timeout=10000)
    seite.fill("input[aria-label='Verträge durchsuchen']", "")
    expect(zeilen).to_have_count(alle, timeout=10000)
    # Sortierung nach Vertragsnummer absteigend
    seite.click("th >> text=Vertrag")
    seite.click("th >> text=Vertrag")
    expect(seite.locator("th[aria-sort='descending']")).to_have_count(1)
    expect(zeilen.first).to_contain_text("PV-2025-002")  # neu geladen
    nummern = [t.split()[0] for t in zeilen.all_inner_texts()]
    assert nummern == sorted(nummern, reverse=True), nummern

    # Vertrag öffnen → Adresse folgt, Detail zeigt Übersicht
    seite.click(".liste tbody tr >> text=PV-2024-001")
    expect(seite.locator(".detail h2")).to_have_text("PV-2024-001")
    assert seite.url.endswith("/musterstadt/vertraege/PV-2024-001"), seite.url
    expect(seite.locator(".felder")).to_contain_text("Laufzeit")
    # Reiter mit der Maus …
    seite.click("role=tab[name='Pachtflächen']")
    expect(seite.locator(".lose")).to_contain_text("Los 1a")
    assert seite.url.endswith("/PV-2024-001/pachtflaechen"), seite.url
    # … und mit Pfeiltasten (Fokus auf dem Reiter)
    seite.keyboard.press("ArrowRight")
    expect(seite.locator("role=tab[name='Dokumente']")).to_have_attribute("aria-selected", "true")
    seite.keyboard.press("ArrowRight")
    expect(seite.locator("role=tab[name='Vertragstext']")).to_have_attribute("aria-selected", "true")
    seite.keyboard.press("ArrowRight")
    expect(seite.locator("role=tab[name='Lageplan']")).to_have_attribute("aria-selected", "true")
    seite.keyboard.press("ArrowRight")
    seite.keyboard.press("ArrowRight")
    expect(seite.locator("role=tab[name='Vorgang']")).to_have_attribute("aria-selected", "true")
    expect(seite.locator(".reiter-inhalt")).to_contain_text("VG-", timeout=10000)
    # Zurück im Browser → vorheriger Reiter (Aufgaben), Adresse passt
    seite.go_back()
    expect(seite.locator("role=tab[name='Aufgaben']")).to_have_attribute("aria-selected", "true")
    assert seite.url.endswith("/PV-2024-001/aufgaben"), seite.url
    if BILD:
        seite.click("role=tab[name='Pachtflächen']")
        expect(seite.locator(".lose")).to_be_visible()
        seite.screenshot(path=BILD)

    # Deep-Link direkt aufrufen
    seite.goto(f"{BASIS}/musterstadt/vertraege/PV-2025-002/aufgaben")
    expect(seite.locator(".detail h2")).to_have_text("PV-2025-002", timeout=20000)
    expect(seite.locator("role=tab[name='Aufgaben']")).to_have_attribute("aria-selected", "true")

    # Spaltenwahl: „Pächter“ aus- und nach dem Neuladen weiterhin ausgeblendet; danach zurücksetzen
    seite.click("text=Spalten")
    seite.uncheck(".spaltenwahl >> text=Pächter")
    expect(seite.locator("th >> text=Pächter")).to_have_count(0)
    seite.reload()
    expect(zeilen.first).to_be_visible(timeout=20000)
    expect(seite.locator("th >> text=Pächter")).to_have_count(0)
    seite.click("text=Spalten")
    seite.check(".spaltenwahl >> text=Pächter")
    expect(seite.locator("th >> text=Pächter")).to_have_count(1)
    browser.close()
print("Verträge im Browser: ok")
