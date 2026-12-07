"""
Oberflächentest Pächter und Flurstücke (#286) gegen die Demo-Umgebung (make web-up), Playwright:
Pächter suchen und öffnen, Bankverbindung je Rolle, Sprung zum Vertrag; Flurstück suchen, Detail mit Losen,
Klick in die Karte wählt ein Flurstück.
"""
import sys

from playwright.sync_api import expect, sync_playwright

BASIS = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8090"
BILD = sys.argv[2] if len(sys.argv) > 2 else ""


def anmelden(seite, benutzer, ziel):
    seite.goto(f"{BASIS}{ziel}")
    seite.wait_for_selector("#username", timeout=20000)
    seite.fill("#username", benutzer)
    seite.fill("#password", "demo")
    seite.click("#kc-login")


with sync_playwright() as pw:
    browser = pw.chromium.launch()
    seite = browser.new_page(viewport={"width": 1440, "height": 900}, locale="de-DE")
    anmelden(seite, "m.muster", "/musterstadt/paechter")
    expect(seite.locator("h1")).to_have_text("Pächter", timeout=20000)
    seite.fill("input[aria-label='Pächter durchsuchen']", "brinkmann")
    zeile = seite.locator(".tabelle tbody tr", has_text="Ökohof Brinkmann")
    expect(zeile).to_have_count(1, timeout=10000)
    expect(seite.locator(".tabelle tbody tr")).to_have_count(1)
    zeile.click()
    expect(seite.locator(".detail h2")).to_have_text("Ökohof Brinkmann, Katharina", timeout=10000)
    assert "/musterstadt/paechter/" in seite.url, seite.url
    expect(seite.locator(".detail dd", has_text="DE44500105175407324931")).to_have_count(1)
    expect(seite.locator(".detail table[aria-label='Fläche nach Nutzungsart'] tbody tr").first).to_be_visible()
    seite.locator(".detail table[aria-label='Verträge des Pächters'] tbody tr").first.click()
    expect(seite.locator(".detail h2")).to_have_text("PV-2025-002", timeout=10000)
    assert seite.url.endswith("/musterstadt/vertraege/PV-2025-002"), seite.url
    seite.go_back()
    expect(seite.locator(".detail h2")).to_have_text("Ökohof Brinkmann, Katharina", timeout=10000)

    # Flurstücke: Suche mit genau einem Treffer öffnet das Flurstück, Lose verweisen auf die Verträge
    seite.click("nav.bereiche >> text=Flurstücke & Karte")
    seite.fill("input[aria-label='Flurstück suchen']", "102")
    seite.keyboard.press("Enter")
    expect(seite.locator(".detail h2")).to_have_text("Flurstück 102", timeout=10000)
    assert seite.url.endswith("/musterstadt/flurstuecke/DEALKS0000000102"), seite.url
    lose = seite.locator(".detail table[aria-label='Lose auf dem Flurstück'] tbody tr")
    expect(lose).to_have_count(2)
    expect(seite.locator(".detail table[aria-label='Gliederung des Flurstücks']")).to_be_visible()
    seite.wait_for_timeout(2500)  # Zoom auf das Flurstück und Kacheln abwarten
    if BILD:
        seite.screenshot(path=BILD)
    # mehrere Teile mit „;“, eines davon nicht vorhanden
    seite.fill("input[aria-label='Flurstück suchen']", "101; 104; 9999")
    seite.keyboard.press("Enter")
    expect(seite.locator(".tabelle[aria-label='Treffer'] tbody tr")).to_have_count(2, timeout=10000)
    expect(seite.locator("text=Nicht gefunden: 9999")).to_be_visible()
    # Klick in die Kartenmitte wählt das dort liegende Flurstück (Karte steht auf 102)
    flaeche = seite.locator(".karte-flaeche")
    box = flaeche.bounding_box()
    seite.click("button[aria-label='Detail schließen']")
    seite.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    expect(seite.locator(".detail h2")).to_have_text("Flurstück 102", timeout=10000)
    lose.first.click()
    assert "/musterstadt/vertraege/PV-" in seite.url, seite.url

    # Auskunft sieht keine Bankverbindung
    kontext = browser.new_context(viewport={"width": 1440, "height": 900}, locale="de-DE")
    seite2 = kontext.new_page()
    anmelden(seite2, "a.auskunft", "/musterstadt/paechter")
    seite2.locator(".tabelle tbody tr", has_text="Brinkmann").click()
    expect(seite2.locator(".detail dd", has_text="für Ihre Rolle nicht sichtbar")).to_have_count(1, timeout=10000)
    expect(seite2.locator(".detail", has_text="DE44")).to_have_count(0)
    browser.close()
print("Pächter und Flurstücke im Browser: ok")
