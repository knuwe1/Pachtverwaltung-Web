"""
Oberflächentest Außendienst auf dem Tablet (#397), nur lesend auf dem Demobestand „musterstadt“:

- Tablet hochkant (820 × 1180, Touch): Bereich „Außendienst“ in der Navigation (Recht *aussendienst*), Karte und
  Liste umschaltbar; „Mein Standort“ mit vorgegebenem GPS-Punkt auf Los 1a → Genauigkeit, Liste „Verträge in der
  Nähe“ mit PV-2024-001 „hier“; Umkreis ändern; Vertrag öffnen. Trefferflächen mindestens 44 px. axe-core ohne Befund.
- Standort nicht freigegeben → verständliche Meldung.
- Breites Fenster: Liste und Karte nebeneinander, kein Umschalter; Auskunft (ohne Recht) sieht den Bereich nicht.
- Installierbare App: Manifest mit Symbolen, Service Worker registriert.
"""
import json
import sys
import urllib.request

from playwright.sync_api import expect, sync_playwright

from warten import warten

BASIS = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8090"
M = "musterstadt"
LOS_1A = {"latitude": 51.93829076145667, "longitude": 7.619502054929221, "accuracy": 12}  # 405100 / 5755075
AXE = urllib.request.urlopen("https://cdn.jsdelivr.net/npm/axe-core@4.10.2/axe.min.js", timeout=30).read().decode()
REGELN = {"runOnly": {"type": "tag", "values": ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]}}
TABLET = dict(viewport={"width": 820, "height": 1180}, has_touch=True, locale="de-DE")


def anmelden(seite, benutzer, ziel):
    seite.goto(f"{BASIS}/{M}/{ziel}")
    seite.wait_for_selector("#username", timeout=20000)
    seite.fill("#username", benutzer)
    seite.fill("#password", "demo")
    seite.click("#kc-login")


def axe(seite, name):
    seite.evaluate(AXE)  # über das Debug-Protokoll: nicht von der CSP blockiert (#15)
    v = seite.evaluate("async (r) => (await axe.run(document, r)).violations", REGELN)
    assert not v, f"{name}: " + "; ".join(f"{x['id']} ({len(x['nodes'])}×: {[n['target'] for n in x['nodes'][:3]]})" for x in v)


def zu_klein(seite, bereich):
    """sichtbare Knöpfe, Links und Auswahlfelder unter 44 px Höhe (Tablet, WCAG 2.5.5 als Ziel)"""
    return seite.evaluate("""(sel) => [...document.querySelectorAll(sel + ' button, ' + sel + ' select, ' + sel + ' a')]
        .filter((e) => e.offsetParent !== null && e.getBoundingClientRect().height < 44 && !e.closest('.ol-attribution'))
        .map((e) => (e.textContent || e.getAttribute('aria-label') || e.tagName).trim().slice(0, 40))""", bereich)


def tablet(browser):
    k = browser.new_context(**TABLET, permissions=["geolocation"], geolocation=LOS_1A)
    seite = k.new_page()
    anmelden(seite, "m.muster", "aussendienst")
    expect(seite.get_by_role("heading", name="Außendienst", exact=True)).to_be_visible(timeout=20000)
    expect(seite.get_by_role("link", name="Außendienst")).to_have_attribute("aria-current", "page")
    assert seite.evaluate("matchMedia('(pointer: coarse)').matches"), "Touch-Emulation ohne pointer: coarse"
    ansicht = seite.get_by_role("group", name="Ansicht")
    karte_knopf = ansicht.get_by_role("button", name="Karte")
    expect(karte_knopf).to_have_attribute("aria-pressed", "true")
    expect(seite.locator(".aussendienst-liste")).to_be_hidden()

    seite.get_by_role("button", name="Mein Standort").click(timeout=20000)
    expect(seite.get_by_text("Standort auf ±12 m genau")).to_be_visible(timeout=15000)
    expect(seite.get_by_role("button", name="Mein Standort")).to_have_attribute("aria-pressed", "true")
    expect(seite.get_by_role("button", name="Zum Standort")).to_be_enabled()
    # die Karte zentriert auf den Standort (mit kurzer Animation)
    # Abfrage per evaluate statt wait_for_function: dessen Auswertung als Zeichenkette blockiert die CSP (#15)
    for _ in range(50):
        c = seite.evaluate("() => window.__pachtKarte.getView().getCenter()")
        if abs(c[0] - 405100) < 2 and abs(c[1] - 5755075) < 2:
            break
        seite.wait_for_timeout(100)
    else:
        raise AssertionError(f"Karte nicht auf den Standort zentriert: {c}")
    assert not zu_klein(seite, ".aussendienst"), zu_klein(seite, ".aussendienst")
    axe(seite, "Außendienst, Karte")

    ansicht.get_by_role("button", name="Liste", exact=False).click()
    liste = seite.locator(".aussendienst-liste")
    expect(liste).to_be_visible()
    expect(seite.locator(".aussendienst-karte")).to_be_hidden()
    expect(liste).to_contain_text("um Ihrem Standort", timeout=15000)
    erster = liste.locator(".naehe-liste > li").first
    expect(erster).to_contain_text("PV-2024-001")
    expect(erster.locator(".naehe-entfernung")).to_have_text("hier")
    expect(liste).not_to_contain_text("PV-2023-003")
    liste.get_by_label("Umkreis").select_option(label="500 m")
    expect(liste).to_contain_text("PV-2023-003", timeout=15000)
    assert not zu_klein(seite, ".aussendienst"), zu_klein(seite, ".aussendienst")
    axe(seite, "Außendienst, Liste")
    # zurück zur Karte: die Karte hat wieder ihre Größe
    karte_knopf.click()
    warten(seite, "() => window.__pachtKarte.getSize()[0] > 300")
    ansicht.get_by_role("button", name="Liste", exact=False).click()
    erster.get_by_role("link", name="PV-2024-001").click()
    expect(seite).to_have_url(f"{BASIS}/{M}/vertraege/PV-2024-001", timeout=10000)

    # installierbare App: Manifest, Symbole, Service Worker
    manifest = seite.evaluate("() => fetch(document.querySelector('link[rel=manifest]').href).then((r) => r.json())")
    assert manifest["name"] == "Pachtverwaltung" and manifest["display"] == "standalone", manifest
    for symbol in manifest["icons"]:
        assert seite.evaluate("(s) => fetch(s).then((r) => r.ok && r.headers.get('content-type'))", symbol["src"]) == "image/png"
    warten(seite, "() => navigator.serviceWorker.getRegistration().then((r) => Boolean(r && r.active))",
                            timeout=15000)
    k.close()


def ohne_freigabe(browser):
    k = browser.new_context(**TABLET)
    seite = k.new_page()
    anmelden(seite, "m.muster", "aussendienst")
    seite.get_by_role("button", name="Mein Standort").click(timeout=20000)
    expect(seite.get_by_text("Der Standort ist nicht freigegeben")).to_be_visible(timeout=15000)
    # ohne Standort gilt die Kartenmitte
    seite.get_by_role("group", name="Ansicht").get_by_role("button", name="Liste", exact=False).click()
    expect(seite.locator(".aussendienst-liste")).to_contain_text("um der Kartenmitte", timeout=15000)
    k.close()


def breit(browser):
    k = browser.new_context(viewport={"width": 1440, "height": 900}, locale="de-DE")
    seite = k.new_page()
    anmelden(seite, "m.muster", "aussendienst")
    expect(seite.get_by_role("heading", name="Verträge in der Nähe")).to_be_visible(timeout=20000)
    expect(seite.locator(".aussendienst-karte")).to_be_visible()
    expect(seite.get_by_role("group", name="Ansicht")).to_be_hidden()
    axe(seite, "Außendienst, breit")
    k.close()
    k = browser.new_context(viewport={"width": 1440, "height": 900}, locale="de-DE")
    seite = k.new_page()
    anmelden(seite, "a.auskunft", "")
    expect(seite.get_by_role("link", name="Verträge")).to_be_visible(timeout=20000)
    expect(seite.get_by_role("link", name="Außendienst")).to_have_count(0)
    k.close()


with sync_playwright() as pw:
    b = pw.chromium.launch()
    tablet(b)
    ohne_freigabe(b)
    breit(b)
    b.close()
print("Außendienst auf dem Tablet: ok")
