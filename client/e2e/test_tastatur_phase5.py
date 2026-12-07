"""
Tastaturtest der Seiten aus Phase 5 (Abnahme #401) auf dem Wegwerf-Mandanten „e2e-schreiben“, wie
test_tastatur_phase4.py: jede Seite nur mit der Tab-Taste – jedes sichtbare Bedienelement im Inhaltsbereich erreichbar,
Fokus sichtbar, keine Tastaturfalle, Umschalt+Tab führt zurück.

- f.feld (Außendienst): In der Nähe, Aufträge und Pakete (mit neuem Auftrag), das geöffnete Paket (Liste, Vertrag,
  Feststellung, Flächenvorschlag mit „Ohne Maus zeichnen“). Kommune „mit Geräteverwaltung“ (ohne PIN).
- v.verwaltung (Fachadministration): Verwaltung → Außendienst, Eingang mit einer Erfassung.
Gespeichert wird nur eine Notiz im eigenen Auftrag; alles wird am Ende entfernt.
"""
import os
import sys

import psycopg2
from playwright.sync_api import expect, sync_playwright

BASIS = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8090"
M = "e2e-schreiben"
DB = dict(host="localhost", port=int(os.environ.get("PACHT_DEMO_DB_PORT", "55436")), dbname="pacht_wegwerf_e2e_schreiben",
          user="pacht_admin", password=os.environ.get("PACHT_DEMO_DB_PASSWORT", "pacht_geheim"))
TITEL = "Tastatur (Abnahme E2E)"

BEOBACHTEN = """() => {
  window.__fokus = [];
  document.querySelectorAll('[data-tastatur]').forEach((el) => delete el.dataset.tastatur);
  if (window.__beobachtet) return;
  window.__beobachtet = true;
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
      && el.checkVisibility({ visibilityProperty: true }) && !el.dataset.tastatur
      && !(el.type === 'radio' && !el.checked && document.querySelector(
        `input[type=radio][name="${el.name}"][data-tastatur]`)))
    .map((el) => (el.getAttribute('aria-label') || el.textContent || el.name || el.tagName).trim().slice(0, 50));
}"""


def sql(text: str, *werte):
    conn = psycopg2.connect(**DB)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute(text, werte)
        erg = cur.fetchall() if cur.description else None
    conn.close()
    return erg


def anmelden(seite, benutzer, ziel):
    seite.goto(f"{BASIS}/{M}/{ziel}")
    seite.wait_for_selector("#username", timeout=20000)
    seite.fill("#username", benutzer)
    seite.fill("#password", "demo")
    seite.click("#kc-login")


def durchlaufen(seite, titel, pfad=None):
    """mit Tab durch den Inhaltsbereich; ohne Pfad auf der Seite, wie sie gerade ist (Paket im Speicher)"""
    if pfad is not None:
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
        assert gleich < 5, f"{titel}: Fokus bleibt hängen bei {jetzt}"
        vorher = jetzt
        if not seite.evaluate("() => !!document.activeElement.closest('main')") and \
                seite.evaluate("() => document.querySelector('main [data-tastatur]') !== null"):
            break
    fokus = seite.evaluate("() => window.__fokus")
    unsichtbar = [f["name"] for f in fokus if not f["sichtbar"]]
    ohne = [f["name"] for f in fokus if f["sichtbar"] and not f["markiert"]]
    fehlt = seite.evaluate(NICHT_ERREICHT)
    assert not unsichtbar, f"{titel}: Fokus auf unsichtbarem Element: {unsichtbar}"
    assert not ohne, f"{titel}: Fokus nicht sichtbar bei {ohne}"
    assert not fehlt, f"{titel}: mit Tab nicht erreichbar: {fehlt}"
    for _ in range(5):
        seite.keyboard.press("Shift+Tab")
        if seite.evaluate("() => !!document.activeElement.closest('main')"):
            break
    assert seite.evaluate("() => !!document.activeElement.closest('main')"), f"{titel}: Umschalt+Tab führt nicht zurück"
    print(f"  {titel}: {len(fokus)} Fokusschritte, alles erreichbar")


def aussendienst(browser):
    k = browser.new_context(viewport={"width": 1440, "height": 900}, locale="de-DE")
    seite = k.new_page()
    anmelden(seite, "f.feld", "aussendienst")
    durchlaufen(seite, "In der Nähe", "aussendienst")
    durchlaufen(seite, "Aufträge und Pakete", "aussendienst/auftraege")
    seite.get_by_role("button", name="Neuer Auftrag …").click()
    durchlaufen(seite, "Neuer Außendienst-Auftrag")
    seite.get_by_label("Titel *").fill(TITEL)
    seite.get_by_label("Vertragsnummern").fill("PV-2024-001")
    seite.get_by_label("Hintergrund ohne Netz").select_option(label="ohne Hintergrundkarte")
    seite.get_by_role("button", name="Auftrag anlegen").click()
    karte = seite.locator(".auftrag-karten > li").filter(has_text=TITEL)
    karte.get_by_role("button", name="Paket packen").click()
    expect(karte).to_contain_text("Paket bereit", timeout=60000)
    karte.get_by_role("button", name="Auf dieses Gerät laden …").click()
    durchlaufen(seite, "Aufträge und Pakete")
    seite.get_by_role("button", name="Laden", exact=True).click()
    expect(seite.get_by_text(f"„{TITEL}“ ist auf diesem Gerät")).to_be_visible(timeout=60000)
    seite.get_by_role("button", name=f"Paket {TITEL} öffnen").click()
    durchlaufen(seite, TITEL)

    seite.get_by_role("button", name="PV-2024-001", exact=True).click()
    durchlaufen(seite, "Vertrag PV-2024-001")
    seite.locator(".detail").get_by_role("button", name="Notiz …").click()
    seite.get_by_label("Notiz zum Vertrag *").fill("Tastaturtest (E2E)")
    seite.get_by_role("button", name="Notiz speichern").click()
    expect(seite.get_by_text("Notiz auf dem Gerät gespeichert.")).to_be_visible()
    seite.locator(".detail").get_by_role("button", name="Zur Liste").click()

    seite.get_by_role("button", name="Feststellung …").click()
    durchlaufen(seite, "Feststellung erfassen")
    seite.locator("form.erfassen").get_by_role("button", name="Abbrechen").click()
    seite.get_by_role("button", name="Fläche vorschlagen …").click()
    seite.get_by_text("Ohne Maus zeichnen").click()
    durchlaufen(seite, "Fläche vorschlagen")
    seite.locator("form.erfassen").get_by_role("button", name="Abbrechen").click()

    seite.get_by_role("button", name="Jetzt übertragen").click()
    expect(seite.get_by_text("1 Erfassung(en) übertragen")).to_be_visible(timeout=20000)
    seite.get_by_role("button", name="Paket schließen").click()
    k.close()


def buero(browser):
    k = browser.new_context(viewport={"width": 1440, "height": 900}, locale="de-DE")
    seite = k.new_page()
    anmelden(seite, "v.verwaltung", "verwaltung/aussendienst")
    durchlaufen(seite, "Außendienst", "verwaltung/aussendienst")
    durchlaufen(seite, "Eingang aus dem Außendienst", "aussendienst/eingang")
    [(eid,)] = sql("""SELECT e.id FROM pacht.aussendienst_erfassung e JOIN pacht.aussendienst_auftrag a
                      ON a.id = e.auftrag_id WHERE a.titel = %s;""", TITEL)
    durchlaufen(seite, "Notiz", f"aussendienst/eingang/{eid}")
    k.close()


sql("INSERT INTO pacht.einstellung (schluessel, wert) VALUES ('aussendienst.sicherheit', 'mdm') "
    "ON CONFLICT (schluessel) DO UPDATE SET wert = 'mdm';")
try:
    with sync_playwright() as pw:
        b = pw.chromium.launch()
        aussendienst(b)
        buero(b)
        b.close()
finally:
    sql("DELETE FROM pacht.einstellung WHERE schluessel = 'aussendienst.sicherheit';")
    sql("DELETE FROM pacht.aussendienst_auftrag WHERE titel = %s;", TITEL)
print("Tastatur auf den Seiten der Phase 5: ok")
