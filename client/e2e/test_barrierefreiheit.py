"""
Barrierefreiheit (#290) gegen die Demo-Umgebung (make web-up): axe-core (WCAG 2.1 A und AA) auf allen Bereichen,
Reitern und offenen Zuständen (Suche, Kontexthilfe, Vorgangsakte), dazu Tastaturbedienung („Zum Inhalt springen“,
Strg+K, F1, Reiter mit Pfeiltasten) und die Ladezeit jeder Ansicht im Browser.
"""
import json
import sys
import time
import urllib.request

from playwright.sync_api import expect, sync_playwright

BASIS = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8090"
AXE_URL = "https://cdn.jsdelivr.net/npm/axe-core@4.10.2/axe.min.js"
AXE = urllib.request.urlopen(AXE_URL, timeout=30).read().decode("utf-8")
REGELN = {"runOnly": {"type": "tag", "values": ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]}}
befunde: list[str] = []
zeiten: list[tuple[str, float]] = []
geprueft: list[str] = []


def pruefen(seite, name: str) -> None:
    seite.wait_for_timeout(600)  # Live-Bereiche und Kacheln zur Ruhe kommen lassen
    if not seite.evaluate("typeof window.axe !== 'undefined'"):
        seite.evaluate(AXE)  # über das Debug-Protokoll: nicht von der CSP blockiert (#15)
    erg = seite.evaluate("async (r) => await axe.run(document, r)", REGELN)
    geprueft.append(name)
    for v in erg["violations"]:
        ziele = "; ".join(" ".join(n["target"]) for n in v["nodes"][:4])
        befunde.append(f"{name}: [{v['impact']}] {v['id']} – {v['help']} ({len(v['nodes'])}×: {ziele})")


def oeffne(seite, pfad: str, fertig: str, name: str) -> None:
    t = time.perf_counter()
    seite.goto(f"{BASIS}{pfad}")
    expect(seite.locator(fertig).first).to_be_visible(timeout=20000)
    zeiten.append((name, (time.perf_counter() - t) * 1000))
    pruefen(seite, name)


def anmelden(seite, benutzer: str, ziel: str) -> None:
    seite.goto(f"{BASIS}{ziel}")
    seite.wait_for_selector("#username", timeout=20000)
    seite.fill("#username", benutzer)
    seite.fill("#password", "demo")
    seite.click("#kc-login")


with sync_playwright() as pw:
    browser = pw.chromium.launch()
    seite = browser.new_page(viewport={"width": 1440, "height": 900}, locale="de-DE")
    anmelden(seite, "m.muster", "/musterstadt")
    expect(seite.locator("main h1")).to_have_text("Start", timeout=20000)

    # Tastatur: erstes Tab → „Zum Inhalt springen“, Enter → Fokus im Inhalt
    seite.keyboard.press("Tab")
    sprung = seite.locator(".zum-inhalt")
    expect(sprung).to_be_focused()
    expect(sprung).to_be_visible()
    seite.keyboard.press("Enter")
    expect(seite.locator("main#inhalt")).to_be_focused()
    pruefen(seite, "Start")

    oeffne(seite, "/musterstadt/vertraege", ".tabelle tbody tr", "Vertragsliste")
    oeffne(seite, "/musterstadt/vertraege/PV-2024-001", ".detail h2", "Vertrag Übersicht")
    seite.locator("role=tab[name='Übersicht']").focus()
    for reiter in ("Pachtflächen", "Dokumente", "Vertragstext", "Lageplan", "Aufgaben", "Vorgang"):  # Reiter mit Pfeiltasten
        seite.keyboard.press("ArrowRight")
        expect(seite.locator(f"role=tab[name='{reiter}']")).to_be_focused()
        expect(seite.locator(f"role=tab[name='{reiter}']")).to_have_attribute("aria-selected", "true")
        pruefen(seite, f"Vertrag {reiter}")
    oeffne(seite, "/musterstadt/paechter/1", ".detail h2", "Pächter Detail")
    seite.locator(".akte summary").click()
    expect(seite.locator(".akte .aktionen li").first).to_be_visible(timeout=10000)
    pruefen(seite, "Pächter Vorgang")
    oeffne(seite, "/musterstadt/flurstuecke/DEALKS0000000102", ".detail h2", "Flurstück Detail")
    oeffne(seite, "/musterstadt/aufgaben", "main h1", "Aufgaben")
    oeffne(seite, "/musterstadt/auswertungen", ".kachel", "Kennzahlen")
    oeffne(seite, "/musterstadt/auswertungen/auswertung/flaeche_nutzungsart", ".balken li", "Auswertung")
    oeffne(seite, "/musterstadt/hilfe", ".hilfe-text h2", "Hilfe")
    seite.fill("input[aria-label='Im Handbuch suchen']", "Flurstück")
    expect(seite.locator(".hilfe-treffer li").first).to_be_visible()
    pruefen(seite, "Hilfe Suche")
    # Über die Pachtverwaltung und Was ist neu (#409)
    seite.fill("input[aria-label='Im Handbuch suchen']", "")
    seite.get_by_role("button", name="Über die Pachtverwaltung").click()
    expect(seite.locator(".hilfe-text h2")).to_have_text("Über die Pachtverwaltung")
    angaben = seite.get_by_label("Systemangaben")
    expect(angaben).to_contain_text("Kommune: Musterstadt (musterstadt)", timeout=10000)
    expect(angaben).to_contain_text("PostgreSQL / PostGIS: ")
    expect(angaben).not_to_contain_text("unbekannt")
    expect(seite.locator(".ueber")).to_contain_text("© basemap.de / BKG")
    pruefen(seite, "Über die Pachtverwaltung")
    seite.get_by_role("button", name="Was ist neu …").click()
    expect(seite.locator(".hilfe-text h2")).to_have_text("Was ist neu")
    expect(seite.locator(".neuigkeiten h3").first).to_be_visible()
    # externe Verweise im Changelog (falls vorhanden) öffnen ohne Zugriff auf diese Seite
    for verweis in seite.locator(".neuigkeiten a[target=_blank]").all():
        expect(verweis).to_have_attribute("rel", "noopener noreferrer")
    pruefen(seite, "Was ist neu")

    # Globale Suche offen (Strg+K) und Kontexthilfe (F1)
    oeffne(seite, "/musterstadt/vertraege", ".tabelle tbody tr", "Vertragsliste erneut")
    seite.keyboard.press("Control+k")
    seite.keyboard.type("PV-2024")
    expect(seite.locator(".suche-eintrag").first).to_be_visible(timeout=10000)
    pruefen(seite, "Suche offen")
    seite.keyboard.press("Escape")
    seite.keyboard.press("F1")
    hilfe = seite.locator(".kontexthilfe")
    expect(hilfe).to_be_visible()
    expect(hilfe.locator("h2")).to_have_text("Hilfe: Verträge")
    expect(hilfe).to_be_focused()
    pruefen(seite, "Kontexthilfe")
    seite.keyboard.press("Escape")
    expect(hilfe).to_have_count(0)

    # Journal (Prüfung)
    k2 = browser.new_context(viewport={"width": 1440, "height": 900}, locale="de-DE")
    rita = k2.new_page()
    anmelden(rita, "r.revision", "/musterstadt/auswertungen/journal")
    expect(rita.locator("table[aria-label='Journal'] tbody tr").first).to_be_visible(timeout=20000)
    pruefen(rita, "Vorgangsjournal")
    rita.click("role=tab[name='Zugriffsprotokoll']")
    expect(rita.locator("table[aria-label='Zugriffe'] tbody tr").first).to_be_visible(timeout=20000)
    pruefen(rita, "Zugriffsprotokoll")

    # Vergrößerung 200 % (WCAG 1.4.4/1.4.10): keine waagerechte Bildlaufleiste der Seite bei 720 px Breite
    klein = browser.new_page(viewport={"width": 720, "height": 900}, locale="de-DE", device_scale_factor=2)
    anmelden(klein, "m.muster", "/musterstadt/vertraege")
    expect(klein.locator(".tabelle tbody tr").first).to_be_visible(timeout=20000)
    breite = klein.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
    if breite > 2:
        befunde.append(f"Vergrößerung: Seite ist bei 720 px {breite} px breiter als das Fenster")
    browser.close()

print("Ladezeit im Browser (Demo, ohne Last):")
for name, ms in zeiten:
    print(f"  {name:<24} {ms:6.0f} ms")
if befunde:
    print("\n".join(["Befunde:"] + befunde))
    sys.exit(1)
print(f"Barrierefreiheit im Browser: ok ({len(geprueft)} Ansichten ohne Befund nach WCAG 2.1 AA, axe-core 4.10.2)")
