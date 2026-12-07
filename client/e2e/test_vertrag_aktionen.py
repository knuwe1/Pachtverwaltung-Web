"""
Oberflächentest Verträge kopieren, vervielfältigen, zusammenführen (#306) auf dem Wegwerf-Mandanten „e2e-schreiben“:
Kopie mit Klon-Kennzeichen und „Prüfung abgeschlossen“, Vervielfältigung (3 Verträge), Zusammenführen durch die
Fachadministration mit vorgeschriebener Begründung; axe-core auf beiden Panels.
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


def sql(text, *werte):
    conn = psycopg2.connect(**DB)
    conn.autocommit = True
    with conn.cursor() as cur:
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
    anmelden(maria, "m.muster", f"/{M}/vertraege/PV-2024-001")

    # Kopie für denselben Pächter, ohne Pachtflächen
    maria.get_by_role("button", name="Kopieren").click(timeout=20000)
    assert maria.url.endswith(f"/{M}/vertraege/PV-2024-001/kopieren"), maria.url
    expect(maria.get_by_label("Vertragsnummer 1")).to_have_value("PV-2024-001-1", timeout=10000)
    expect(maria.get_by_label("Pächter 1")).to_have_value("1")
    expect(maria.get_by_role("radio", name="nicht übernehmen")).to_be_checked()
    axe(maria, "Kopieren")
    maria.get_by_role("button", name="Kopie anlegen").click()
    expect(maria.locator(".detail h2")).to_have_text("PV-2024-001-1", timeout=10000)
    expect(maria.locator(".detail-kopf")).to_contain_text("Klon – prüfen")
    expect(maria.locator(".hinweise")).to_contain_text("Kopie von PV-2024-001 – noch zu prüfen")
    maria.get_by_role("button", name="Prüfung abgeschlossen").click()
    expect(maria.locator(".detail h2")).to_have_text("PV-2024-001-1", timeout=10000)

    # Vervielfältigung: drei Verträge mit je eigenem Pächter
    maria.goto(f"{BASIS}/{M}/vertraege/PV-2023-003/kopieren")
    maria.get_by_role("radio", name="mehrere neue Verträge", exact=False).check(timeout=20000)
    maria.get_by_label("Anzahl neuer Verträge").fill("3")
    expect(maria.get_by_label("Vertragsnummer 3")).to_have_value("PV-2023-003-3", timeout=10000)
    for i, name in ((1, "Hof Schulze-Berge GbR, Heinrich (P-2026-001)"), (2, "Ökohof Brinkmann, Katharina (P-2026-002)"),
                    (3, "Westhoff Agrar KG, Markus (P-2026-003)")):
        maria.get_by_label(f"Pächter {i}").select_option(label=name)
    maria.get_by_role("button", name="3 Verträge anlegen").click()
    expect(maria.locator(".detail h2")).to_have_text("PV-2023-003-1", timeout=10000)
    expect(maria.locator(".detail-kopf")).to_contain_text("Klon – prüfen")
    assert sql("SELECT count(*) FROM pacht.vertrag WHERE vertragsnummer LIKE 'PV-2023-003-_';")[0][0] == 3

    # Zusammenführen (Fachadministration): Kopie zurück in den Ursprung
    expect(maria.get_by_role("button", name="Zusammenführen")).to_have_count(0)
    volker = browser.new_context(viewport={"width": 1440, "height": 900}, locale="de-DE").new_page()
    anmelden(volker, "v.verwaltung", f"/{M}/vertraege/PV-2024-001")
    volker.get_by_role("button", name="Zusammenführen").click(timeout=20000)
    volker.get_by_label("PV-2024-001-1 übernehmen").check(timeout=10000)
    knopf = volker.get_by_role("button", name="1 Vertrag/Verträge in PV-2024-001 zusammenführen")
    expect(knopf).to_be_enabled(timeout=10000)
    axe(volker, "Zusammenführen")
    knopf.click()
    feld = volker.get_by_label("Begründung (vorgeschrieben)")
    expect(feld).to_be_focused(timeout=10000)
    feld.fill("doppelt angelegt")
    knopf.click()
    expect(volker.locator(".detail h2")).to_have_text("PV-2024-001", timeout=10000)
    assert sql("SELECT count(*) FROM pacht.vertrag WHERE vertragsnummer = 'PV-2024-001-1';")[0][0] == 0
    assert sql("SELECT count(*) FROM pacht.fn_vorgang_pruefen();")[0][0] == 0
    browser.close()
print("Verträge kopieren, vervielfältigen und zusammenführen im Browser: ok")
