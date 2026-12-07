"""
Tastaturtest der Assistenten aus Phase 3 (Abnahme #343) auf dem Wegwerf-Mandanten „e2e-schreiben“ (make web-e2e legt
ihn an und entfernt ihn wieder): Jeder Assistent wird nur mit der Tab-Taste durchlaufen. Geprüft wird, dass jedes
sichtbare Bedienelement im Inhaltsbereich erreichbar ist, dass der Fokus sichtbar ist (Umriss oder Schatten), dass er
nicht hängen bleibt (keine Tastaturfalle) und dass Umschalt+Tab zurückführt. Es wird nichts gespeichert.
"""
import sys

from playwright.sync_api import expect, sync_playwright

BASIS = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8090"
M = "e2e-schreiben"
V = "vertraege/PV-2024-001"
SEITEN = [  # (Adresse, Überschrift)
    (f"{V}/pachtflaeche-neu", "Pachtfläche anlegen"),
    (f"{V}/pachtflaeche/2", "Pachtfläche bearbeiten"),
    (f"{V}/pachtflaeche/2/grenze", "Gemeinsame Grenze verschieben"),
    (f"{V}/pachtflaeche/2/vertrag", "Anderem Vertrag zuordnen"),
    (f"{V}/pachtflaechen-aktion/beenden/2", "Pachtflächen beenden"),
    (f"{V}/pachtflaechen-aktion/verschmelzen/1,2", "Pachtlose verschmelzen"),
    (f"{V}/lageplan", "Lageplan"),
    ("vertraege/serien-lageplaene", "Serien-Lagepläne"),
    ("flurstuecke/kartenkopie", "Kartenkopie"),
    ("flurstuecke/pruefen", "Gliederung prüfen"),
    ("flurstuecke/aufteilen/DEALKS0000000104", "Flurstück 104 aufteilen"),
    ("flurstuecke/messen", "Fläche messen und prüfen"),
]

BEOBACHTEN = """() => {
  window.__fokus = [];
  document.addEventListener('focusin', (e) => {
    const el = e.target;
    if (el.tabIndex < 0) return;  // nur programmatisch fokussierbar (Inhaltsbereich, Überschrift), kein Tab-Ziel
    el.dataset.tastatur = '1';
    const s = getComputedStyle(el);
    const r = el.getBoundingClientRect();
    window.__fokus.push({
      name: (el.getAttribute('aria-label') || el.textContent || el.getAttribute('name') || el.tagName).trim().slice(0, 50),
      sichtbar: r.width > 0 && r.height > 0,
      markiert: (s.outlineStyle !== 'none' && parseFloat(s.outlineWidth) > 0) || s.boxShadow !== 'none',
    });
  });
}"""

NICHT_ERREICHT = """() => {
  const sel = 'a[href], button, input, select, textarea, [tabindex]:not([tabindex="-1"]), summary';
  return [...document.querySelectorAll('main ' + sel.split(', ').join(', main '))]
    .filter((el) => !el.disabled && el.tabIndex >= 0 && !el.closest('[inert], [hidden]')
      && el.checkVisibility({ visibilityProperty: true }) && !el.dataset.tastatur  // auch zugeklappte <details>
      && !(el.type === 'radio' && !el.checked && document.querySelector(
        `input[type=radio][name="${el.name}"][data-tastatur]`)))
    .map((el) => (el.getAttribute('aria-label') || el.textContent || el.name || el.tagName).trim().slice(0, 50));
}"""


def anmelden(seite, ziel):
    seite.goto(f"{BASIS}/{M}/{ziel}")
    seite.wait_for_selector("#username", timeout=20000)
    seite.fill("#username", "m.muster")
    seite.fill("#password", "demo")
    seite.click("#kc-login")


def durchlaufen(seite, pfad, titel):
    seite.goto(f"{BASIS}/{M}/{pfad}")
    expect(seite.get_by_role("heading", name=titel, exact=False).first).to_be_visible(timeout=20000)
    seite.wait_for_timeout(1500)  # Live-Verbindung (SSE) bleibt offen, daher kein „networkidle“
    seite.evaluate(BEOBACHTEN)
    seite.locator("main").focus()
    vorher, gleich = None, 0
    for _ in range(250):
        seite.keyboard.press("Tab")
        jetzt = seite.evaluate("() => document.activeElement && document.activeElement.outerHTML.slice(0, 200)")
        gleich = gleich + 1 if jetzt == vorher else 0
        assert gleich < 5, f"{titel}: Fokus bleibt hängen bei {jetzt}"  # Datumsfeld: Tag, Monat, Jahr
        vorher = jetzt
        if not seite.evaluate("() => !!document.activeElement.closest('main')") and \
                seite.evaluate("() => document.querySelector('main [data-tastatur]') !== null"):
            break  # aus dem Inhaltsbereich hinaus: Durchlauf fertig
    fokus = seite.evaluate("() => window.__fokus")
    unsichtbar = [f["name"] for f in fokus if not f["sichtbar"]]
    ohne = [f["name"] for f in fokus if f["sichtbar"] and not f["markiert"]]
    fehlt = seite.evaluate(NICHT_ERREICHT)
    assert not unsichtbar, f"{titel}: Fokus auf unsichtbarem Element: {unsichtbar}"
    assert not ohne, f"{titel}: Fokus nicht sichtbar bei {ohne}"
    assert not fehlt, f"{titel}: mit Tab nicht erreichbar: {fehlt}"
    # zurück mit Umschalt+Tab in den Inhaltsbereich
    for _ in range(5):
        seite.keyboard.press("Shift+Tab")
        if seite.evaluate("() => !!document.activeElement.closest('main')"):
            break
    assert seite.evaluate("() => !!document.activeElement.closest('main')"), f"{titel}: Umschalt+Tab führt nicht zurück"
    print(f"  {titel}: {len(fokus)} Fokusschritte, alles erreichbar")


with sync_playwright() as pw:
    browser = pw.chromium.launch()
    seite = browser.new_context(viewport={"width": 1440, "height": 900}, locale="de-DE").new_page()
    anmelden(seite, SEITEN[0][0])
    expect(seite.get_by_role("heading", name=SEITEN[0][1])).to_be_visible(timeout=20000)
    for pfad, titel in SEITEN:
        durchlaufen(seite, pfad, titel)
    browser.close()
print("Tastatur in den Assistenten der Phase 3: ok")
