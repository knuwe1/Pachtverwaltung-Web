"""
Oberflächentest Karte (#285) gegen die Demo-Umgebung (make web-up), Playwright:
Kacheln mit Anmeldung geladen, Vertrag wählen → Karte zoomt darauf; Klick in die Karte öffnet den Vertrag.
"""
import sys

from playwright.sync_api import expect, sync_playwright

BASIS = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8090"
BILD = sys.argv[2] if len(sys.argv) > 2 else ""

with sync_playwright() as pw:
    browser = pw.chromium.launch()
    seite = browser.new_page(viewport={"width": 1440, "height": 900}, locale="de-DE")
    kacheln = []
    seite.on("response", lambda r: "/kacheln/" in r.url and kacheln.append((r.status, r.headers.get("content-type"))))
    # CSP der Anwendung (#15): nichts darf blockiert werden (Anmeldeseiten von Keycloak haben eine eigene CSP)
    csp = []
    seite.on("console", lambda m: "Content Security Policy" in m.text and "/auth/" not in seite.url
             and csp.append(m.text))
    seite.goto(f"{BASIS}/musterstadt/vertraege/PV-2025-002")
    seite.wait_for_selector("#username", timeout=20000)
    seite.fill("#username", "m.muster")
    seite.fill("#password", "demo")
    seite.click("#kc-login")
    expect(seite.locator(".detail h2")).to_have_text("PV-2025-002", timeout=20000)
    seite.wait_for_timeout(1000)  # persönliche Einstellung „Karte“ geladen
    if seite.locator("text=Karte zeigen").count():  # Rest eines abgebrochenen Laufs
        with seite.expect_response(lambda r: "/einstellungen/vertraege.karte" in r.url and r.request.method == "PUT"):
            seite.click("text=Karte zeigen")
    karte = seite.locator(".karte-flaeche canvas").first
    expect(karte).to_be_visible(timeout=20000)
    seite.wait_for_timeout(2500)  # Zoom auf den Vertrag und Kacheln abwarten
    assert any(s == 200 and t == "application/vnd.mapbox-vector-tile" for s, t in kacheln), kacheln[:5]
    assert all(s == 200 for s, _ in kacheln), kacheln
    if BILD:
        seite.screenshot(path=BILD)
    # Detail schließen – die Karte bleibt auf dem Vertrag; Klick in die Mitte öffnet ihn wieder
    seite.click("button[aria-label='Detail schließen']")
    expect(seite.locator(".detail")).to_have_count(0)
    flaeche = seite.locator(".karte-flaeche")
    box = flaeche.bounding_box()
    seite.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    expect(seite.locator(".detail h2")).to_have_text("PV-2025-002", timeout=10000)
    assert seite.url.endswith("/musterstadt/vertraege/PV-2025-002"), seite.url
    # Karte ausblenden bleibt erhalten
    with seite.expect_response(lambda r: "/einstellungen/vertraege.karte" in r.url and r.request.method == "PUT"):
        seite.click("text=Karte ausblenden")
    expect(seite.locator(".karte")).to_have_count(0)
    seite.reload()
    expect(seite.locator(".detail h2")).to_have_text("PV-2025-002", timeout=20000)
    expect(seite.locator(".karte")).to_have_count(0)
    # auf das Speichern warten – sonst bricht das Schließen des Browsers es ab und die Karte bleibt ausgeblendet
    with seite.expect_response(lambda r: "/einstellungen/vertraege.karte" in r.url and r.request.method == "PUT"):
        seite.click("text=Karte zeigen")
    expect(seite.locator(".karte")).to_have_count(1)
    assert not csp, csp
    browser.close()
print(f"Karte im Browser: ok ({len(kacheln)} Kacheln geladen)")
