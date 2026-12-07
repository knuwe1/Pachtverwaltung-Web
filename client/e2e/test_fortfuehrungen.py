"""
Oberflächentest ALKIS-Fortführungen als Arbeitsliste (#370) auf dem Wegwerf-Mandanten „e2e-schreiben“. Läuft in
make web-e2e nach test_alkis_import.py, der die erfundene NAS-Fortführung einspielt (Flst. 102 geteilt: Lose 1b und 2a);
dazu kommt der im Demobestand schon offene Fall 103/1 (Los 3a).

Sachbearbeitung (m.muster): Hinweis auf der Startseite → Arbeitsliste → Detail mit Karte → Los 3a zurückstellen
(Vermerk Pflicht, Fehler am Feld) → Los 1b übernehmen → Revisionslog. Auskunft sieht die Liste ohne Auswahl.
axe-core ohne Befund; die Kette der Vorgänge bleibt intakt.
"""
import os
import re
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


def axe(seite, name):
    seite.evaluate(AXE)  # über das Debug-Protokoll: nicht von der CSP blockiert (#15)
    v = seite.evaluate("async (r) => (await axe.run(document, r)).violations", REGELN)
    assert not v, f"{name}: " + "; ".join(f"{x['id']} ({len(x['nodes'])}×: {[n['target'] for n in x['nodes'][:3]]})" for x in v)


def offen():
    """Offene Fälle der Demoverträge (frühere Tests der Kette legen weitere Verträge an)."""
    return sorted(r[0] for r in sql("SELECT DISTINCT vertragsnummer FROM pacht.v_alkis_fortfuehrung_konflikte "
                                    "WHERE vertragsnummer LIKE 'PV-%%';"))


def sachbearbeitung(seite):
    anmelden(seite, "m.muster", "")
    kasten = seite.locator("section[aria-labelledby=ff-kasten-titel]")
    expect(kasten).to_contain_text(re.compile(r"\d+ offene Fortführung\(en\)"), timeout=20000)
    kasten.get_by_role("button", name="Zur Arbeitsliste").click()
    expect(seite.get_by_role("heading", name="ALKIS-Fortführungen", exact=True)).to_be_visible()
    liste = seite.get_by_role("table", name="Offene Fortführungen")
    zeile1b = liste.get_by_role("row").filter(has_text="PV-2024-001")
    zeile3a = liste.get_by_role("row").filter(has_text="PV-2023-003")
    expect(zeile1b).to_contain_text("102/1")
    expect(zeile3a).to_contain_text("103/2")
    axe(seite, "Arbeitsliste")

    # Detail mit Karte
    zeile1b.get_by_role("link").click()
    detail = seite.locator("section[aria-labelledby=ff-titel]")
    expect(detail.get_by_role("table", name="Flurstücke der Fortführung")).to_contain_text("102")
    expect(detail.locator(".ol-viewport")).to_be_visible()
    assert "/flurstuecke/fortfuehrungen/" in seite.url
    axe(seite, "Detail")
    detail.get_by_role("button", name="Detail schließen").click()

    # Los 3a zurückstellen: Vermerk ist Pflicht
    zeile3a.get_by_role("checkbox").check()
    seite.get_by_role("button", name="Markierte zurückstellen …").click()
    seite.get_by_role("button", name="Zurückstellen", exact=True).click()
    expect(seite.locator(".fehleruebersicht")).to_contain_text("warum")
    expect(seite.locator("#feld-vermerk")).to_have_attribute("aria-invalid", "true")
    axe(seite, "Zurückstellen mit Fehler")
    seite.locator("#feld-vermerk").fill("Rückfrage beim Vermessungsamt")
    seite.locator("#feld-wiedervorlage").fill("2030-01-15")
    seite.get_by_role("button", name="Zurückstellen", exact=True).click()
    expect(seite.get_by_role("status").filter(has_text="1 Fortführung(en) zurückgestellt")).to_be_visible()
    seite.get_by_role("button", name="Zurückgestellt (1)").click()
    z = seite.get_by_role("table", name="Zurückgestellte Fortführungen")
    expect(z).to_contain_text("Rückfrage beim Vermessungsamt")
    expect(z).to_contain_text("15.01.2030")
    axe(seite, "Zurückgestellt")

    # Los 1b übernehmen
    seite.get_by_role("button", name=re.compile(r"^Offen \(")).click()
    zeile1b.get_by_role("checkbox").check()
    seite.get_by_role("button", name="Markierte übernehmen …").click()
    seite.locator("#feld-vermerk").fill("Teilung 102 laut Fortführungsnachweis")
    seite.get_by_role("button", name="Übernehmen", exact=True).click()
    expect(seite.get_by_role("status").filter(has_text="1 Fortführung(en) übernommen")).to_be_visible(timeout=20000)
    expect(zeile1b).to_have_count(0)
    expect(liste.get_by_role("row").filter(has_text="PV-2025-002")).to_have_count(1)
    seite.get_by_text("Revisionslog der Fortführungen").click()
    log = seite.get_by_role("table", name="Revisionslog der Fortführungen")
    expect(log).to_contain_text("Teilung 102 laut Fortführungsnachweis")
    expect(log).to_contain_text("102/1")
    axe(seite, "Nach der Übernahme")


def auskunft(seite):
    anmelden(seite, "a.auskunft", "flurstuecke/fortfuehrungen")
    seite.get_by_role("button", name="Zurückgestellt (1)").click(timeout=20000)
    z = seite.get_by_role("table", name="Zurückgestellte Fortführungen")
    expect(z).to_contain_text("103/1")
    expect(z.get_by_role("checkbox")).to_have_count(0)
    expect(seite.get_by_role("button", name="Markierte wieder öffnen")).to_have_count(0)


assert offen() == ["PV-2023-003", "PV-2024-001", "PV-2025-002"], f"Voraussetzung (test_alkis_import.py zuvor): {offen()}"
with sync_playwright() as pw:
    browser = pw.chromium.launch()
    sachbearbeitung(browser.new_context(viewport={"width": 1440, "height": 900}, locale="de-DE").new_page())
    auskunft(browser.new_context(viewport={"width": 1440, "height": 900}, locale="de-DE").new_page())
    browser.close()
assert offen() == ["PV-2023-003", "PV-2025-002"]
assert sql("SELECT vermerk FROM pacht.fortfuehrung_zurueckgestellt;") == [("Rückfrage beim Vermessungsamt",)]
assert sql("SELECT count(*) FROM pacht.fn_vorgang_pruefen();")[0][0] == 0
print("ALKIS-Fortführungen im Browser: ok")
