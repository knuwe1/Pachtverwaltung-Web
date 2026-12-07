"""
Oberflächentest Schreiben (#302) auf dem Wegwerf-Mandanten „e2e-schreiben“ (make web-e2e legt ihn an und entfernt
ihn wieder): Pächter bearbeiten, Hinweis „wird gerade bearbeitet“ bei anderen, Konflikt mit einer Änderung aus
QGIS, Bedienung nur mit der Tastatur, Entwurf nach Neuladen, vorgeschriebene Begründung, axe-core auf Formular
und Konfliktansicht.
"""
import os
import sys
import urllib.request

import psycopg2
from playwright.sync_api import expect, sync_playwright

BASIS = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8090"
M = "e2e-schreiben"
DB = dict(host="localhost", port=int(os.environ.get("PACHT_DEMO_DB_PORT", "55436")), dbname="pacht_wegwerf_e2e_schreiben",
          user="pacht_admin", password=os.environ.get("PACHT_DEMO_DB_PASSWORT", "pacht_geheim"))
AXE = urllib.request.urlopen("https://cdn.jsdelivr.net/npm/axe-core@4.10.2/axe.min.js", timeout=30).read().decode()
REGELN = {"runOnly": {"type": "tag", "values": ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]}}


def sql(text: str, *werte):
    conn = psycopg2.connect(**DB)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute("SELECT set_config('pacht.quelle', 'QGIS (Test)', false);")
        cur.execute(text, werte)
        erg = cur.fetchall() if cur.description else None
    conn.close()
    return erg


def axe(seite, name):
    seite.evaluate(AXE)  # über das Debug-Protokoll: nicht von der CSP blockiert (#15)
    v = seite.evaluate("async (r) => (await axe.run(document, r)).violations", REGELN)
    assert not v, f"{name}: " + "; ".join(f"{x['id']} ({len(x['nodes'])}×)" for x in v)


def anmelden(seite, benutzer, ziel):
    seite.goto(f"{BASIS}{ziel}")
    seite.wait_for_selector("#username", timeout=20000)
    seite.fill("#username", benutzer)
    seite.fill("#password", "demo")
    seite.click("#kc-login")


with sync_playwright() as pw:
    browser = pw.chromium.launch()
    maria = browser.new_context(viewport={"width": 1440, "height": 900}, locale="de-DE").new_page()
    anmelden(maria, "m.muster", f"/{M}/paechter/1")
    expect(maria.locator(".detail h2")).to_have_text("Hof Schulze-Berge GbR, Heinrich", timeout=20000)

    # Zweite Person sieht dasselbe Detail
    anton = browser.new_context(viewport={"width": 1440, "height": 900}, locale="de-DE").new_page()
    anmelden(anton, "a.auskunft", f"/{M}/paechter/1")
    expect(anton.locator(".detail h2")).to_have_text("Hof Schulze-Berge GbR, Heinrich", timeout=20000)
    expect(anton.get_by_role("button", name="Bearbeiten")).to_have_count(0)  # Auskunft darf nicht bearbeiten
    anton.wait_for_timeout(1500)  # Ereignisstrom offen

    # Bearbeiten: eigene Adresse, Hinweis bei Anton
    maria.get_by_role("button", name="Bearbeiten").click()
    assert maria.url.endswith(f"/{M}/paechter/1/bearbeiten"), maria.url
    telefon = maria.get_by_label("Telefon")
    expect(telefon).to_have_value("0251-123456")
    expect(anton.locator(".bearbeiter-hinweis")).to_contain_text("Maria Muster bearbeitet gerade diesen Pächter.",
                                                               timeout=10000)
    axe(maria, "Formular")

    # Konflikt: während Maria tippt, ändert jemand in QGIS dieselbe Angabe
    telefon.fill("0251-999")
    sql("UPDATE pacht.partei SET telefon = '0251-QGIS' WHERE id = 1;")
    maria.get_by_role("button", name="Speichern (1)").click()
    konflikt = maria.get_by_role("alertdialog", name="Inzwischen geändert")
    expect(konflikt).to_be_visible(timeout=10000)
    expect(konflikt.locator("tbody tr")).to_have_count(1)
    expect(konflikt).to_contain_text("0251-999")
    expect(konflikt).to_contain_text("0251-QGIS")
    axe(maria, "Konfliktansicht")
    konflikt.get_by_role("button", name="Übernehmen und speichern").click()  # „Ihre Änderung“ ist vorgewählt
    expect(maria.locator(".detail dd", has_text="0251-999")).to_have_count(1, timeout=10000)
    assert maria.url.endswith(f"/{M}/paechter/1"), maria.url
    assert sql("SELECT telefon FROM pacht.partei WHERE id = 1;")[0][0] == "0251-999"
    # Anton sieht die Änderung live, der Bearbeitungshinweis verschwindet
    expect(anton.locator(".detail dd", has_text="0251-999")).to_have_count(1, timeout=10000)
    expect(anton.locator(".bearbeiter-hinweis")).to_have_count(0, timeout=10000)

    # Nur mit der Tastatur (BITV 2.1.1): Bearbeiten mit Enter, Fokus im ersten Feld, mit Tab zum Feld, Enter speichert
    maria.get_by_role("button", name="Bearbeiten").focus()
    maria.keyboard.press("Enter")
    expect(maria.locator(".bearbeitung .formular").locator("input, select, textarea").first).to_be_focused(timeout=10000)
    for _ in range(20):
        if maria.evaluate("document.activeElement?.labels?.[0]?.textContent?.trim()") == "Telefon":
            break
        maria.keyboard.press("Tab")
    expect(maria.get_by_label("Telefon")).to_be_focused()
    maria.keyboard.press("Control+a")
    maria.keyboard.type("0251-777")
    maria.keyboard.press("Enter")
    expect(maria.locator(".detail dd", has_text="0251-777")).to_have_count(1, timeout=10000)
    assert sql("SELECT telefon FROM pacht.partei WHERE id = 1;")[0][0] == "0251-777"

    # Entwurf: tippen, Seite neu laden, wiederherstellen, abbrechen
    maria.get_by_role("button", name="Bearbeiten").click()
    maria.get_by_label("Ort").fill("Entwurfsdorf")
    maria.wait_for_timeout(1500)  # Entwurf wird kurz nach dem Tippen gespeichert
    maria.reload()
    expect(maria.locator(".hinweise.entwurf")).to_be_visible(timeout=20000)
    maria.get_by_role("button", name="Wiederherstellen").click()
    expect(maria.get_by_label("Ort")).to_have_value("Entwurfsdorf")
    # geändert: Abbrechen fragt nach (#359) – Verwerfen bestätigen
    rueckfragen = []
    maria.once("dialog", lambda d: (rueckfragen.append(d.message), d.accept()))
    maria.get_by_role("button", name="Abbrechen", exact=True).click()
    assert rueckfragen and "noch nicht gespeichert" in rueckfragen[0], rueckfragen
    maria.get_by_role("button", name="Bearbeiten").click()
    expect(maria.get_by_label("Ort")).to_have_value("Musterstadt")
    maria.wait_for_timeout(800)
    expect(maria.locator(".hinweise.entwurf")).to_have_count(0)
    # Kontexthilfe im Formular zeigt den Abschnitt „Bearbeiten“
    maria.keyboard.press("F1")
    expect(maria.locator(".kontexthilfe h2")).to_have_text("Hilfe: Bearbeiten")
    maria.keyboard.press("Escape")
    expect(maria.locator(".kontexthilfe")).to_have_count(0)

    # Begründung vorgeschrieben (Aktionskatalog)
    sql("UPDATE pacht.vorgang_aktionsart SET begruendung = 'PFLICHT' WHERE code = 'PAECHTER_GEAENDERT';")
    maria.get_by_label("Ort").fill("Neustadt")
    maria.get_by_role("button", name="Speichern (1)").click()
    feld = maria.get_by_label("Begründung (vorgeschrieben)")
    expect(feld).to_be_focused(timeout=10000)
    expect(maria.locator(".begruendung .hinweis")).to_contain_text("Pächterangaben geändert")
    feld.fill("Schreiben des Pächters vom 20.11. – „Umzug“")
    maria.get_by_role("button", name="Speichern (1)").click()
    expect(maria.locator(".detail dd", has_text="Neustadt")).to_have_count(1, timeout=10000)
    grund = sql("""SELECT a.grund FROM pacht.vorgang_aktion a JOIN pacht.vorgang v ON v.id = a.vorgang_id
                   WHERE v.objekt_art = 'PAECHTER' AND v.objekt_schluessel = '1' ORDER BY a.id DESC LIMIT 1;""")[0][0]
    assert grund == "Schreiben des Pächters vom 20.11. – „Umzug“", grund
    assert sql("SELECT count(*) FROM pacht.fn_vorgang_pruefen();")[0][0] == 0
    browser.close()
print("Schreiben im Browser: ok")
