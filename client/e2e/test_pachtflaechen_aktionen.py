"""
Oberflächentest Pachtflächen-Aktionen (#336) auf dem Wegwerf-Mandanten „e2e-schreiben“ (make web-e2e legt ihn an und
entfernt ihn wieder): Los 1b beenden (mit Datum und neuer Jahrespacht) und wieder aktivieren, Los 2a einem anderen
Vertrag zuordnen (Korrektur; eigener Zielvertrag), Vorschau „Verschmelzen“, kein Löschen für die Sachbearbeitung, axe-core. Am Ende wird
der Ausgangsstand wiederhergestellt.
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
LOS_1A = "Los 1a - Westacker (Flst. 101 ganz)"
LOS_1B = "Los 1b - Mittelacker Süd (Teilfläche Flst. 102)"
LOS_2A = "Los 2a - Uferwiese Nord (Teilfläche Flst. 102)"


def sql(text: str, *werte):
    conn = psycopg2.connect(**DB)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute("SELECT set_config('pacht.quelle', 'QGIS (Test)', false), set_config('pacht.aenderungsgrund', 'Test', false);")
        cur.execute(text, werte)
        erg = cur.fetchall() if cur.description else None
    conn.close()
    return erg


def anmelden(seite, benutzer, ziel):
    seite.goto(f"{BASIS}{ziel}")
    seite.wait_for_selector("#username", timeout=20000)
    seite.fill("#username", benutzer)
    seite.fill("#password", "demo")
    seite.click("#kc-login")


def axe(seite, name):
    seite.evaluate(AXE)  # über das Debug-Protokoll: nicht von der CSP blockiert (#15)
    v = seite.evaluate("async (r) => (await axe.run(document, r)).violations", REGELN)
    assert not v, f"{name}: " + "; ".join(f"{x['id']} ({len(x['nodes'])}×)" for x in v)


def ablauf(seite):
    anmelden(seite, "m.muster", f"/{M}/vertraege/PV-2024-001/pachtflaechen")
    leiste = seite.get_by_role("toolbar", name="Aktionen für die gewählten Lose")
    expect(leiste).to_be_visible(timeout=20000)
    expect(leiste.get_by_role("button", name="Endgültig löschen …")).to_have_count(0)  # nur Fachadministration
    expect(leiste.get_by_role("button", name="Beenden …")).to_be_disabled()
    axe(seite, "Reiter Pachtflächen")

    # Beenden
    seite.get_by_label(f"{LOS_1B} wählen").check()
    expect(leiste).to_contain_text("1 gewählt")
    leiste.get_by_role("button", name="Beenden …").click()
    expect(seite.get_by_role("heading", name="Pachtflächen beenden")).to_be_visible()
    assert "/pachtflaechen-aktion/beenden/2" in seite.url, seite.url
    expect(seite.get_by_role("table", name="Betroffene Lose")).to_contain_text("24.000 m²")
    expect(seite.locator(".felder")).to_contain_text("54.000 m² → 30.000 m²")
    seite.get_by_label("Beendet zum *").fill("2026-09-30")
    seite.get_by_label("Neue Jahrespacht (€)").fill("1.200,00")
    axe(seite, "Beenden")
    seite.get_by_role("button", name="Beenden", exact=True).click()
    expect(seite.get_by_role("alert")).to_contain_text("Grund")
    seite.get_by_label("Grund *").fill("Pächter hat gekündigt (E2E)")
    seite.get_by_role("button", name="Beenden", exact=True).click()
    expect(seite).to_have_url(f"{BASIS}/{M}/vertraege/PV-2024-001/pachtflaechen", timeout=10000)
    expect(seite.locator(".lose li.beendet")).to_contain_text("beendet 30.09.2026")
    assert float(sql("SELECT pachtzins_pauschal_eur FROM pacht.vertrag WHERE id = 1;")[0][0]) == 1200

    # Wieder aktivieren
    seite.get_by_label(f"{LOS_1B} wählen").check()
    leiste.get_by_role("button", name="Wieder aktivieren …").click()
    expect(seite.get_by_role("heading", name="Pachtflächen wieder aktivieren")).to_be_visible()
    seite.get_by_label("Grund *").fill("Kündigung zurückgenommen (E2E)")
    seite.get_by_role("button", name="Wieder aktivieren", exact=True).click()
    expect(seite).to_have_url(f"{BASIS}/{M}/vertraege/PV-2024-001/pachtflaechen", timeout=10000)
    expect(seite.locator(".lose li.beendet")).to_have_count(0)

    # Verschmelzen: Vorschau, dann abbrechen
    seite.get_by_label(f"{LOS_1A} wählen").check()
    seite.get_by_label(f"{LOS_1B} wählen").check()
    leiste.get_by_role("button", name="Verschmelzen …").click()
    expect(seite.get_by_role("heading", name="Pachtlose verschmelzen")).to_be_visible()
    expect(seite.get_by_text("Fläche danach: 54.000 m² auf 2 Flurstück(en).")).to_be_visible(timeout=10000)
    expect(seite.get_by_role("radio", name=LOS_1A, exact=False)).to_be_checked()
    axe(seite, "Verschmelzen")
    seite.get_by_role("button", name="Abbrechen", exact=True).click()
    expect(seite).to_have_url(f"{BASIS}/{M}/vertraege/PV-2024-001/pachtflaechen", timeout=10000)

    # Anderem Vertrag zuordnen (Korrektur)
    seite.goto(f"{BASIS}/{M}/vertraege/PV-2025-002/pachtflaechen")
    seite.get_by_role("button", name=f"{LOS_2A} einem anderen Vertrag zuordnen").click(timeout=20000)
    expect(seite.get_by_role("heading", name="Anderem Vertrag zuordnen")).to_be_visible()
    seite.get_by_label("Vertrag suchen").fill("PV-E2E-ZIEL")
    expect(seite.get_by_label("Neuer Vertrag *").locator("option", has_text="PV-E2E-ZIEL")).to_have_count(1, timeout=10000)
    seite.get_by_label("Neuer Vertrag *").select_option("PV-E2E-ZIEL")
    seite.get_by_label("Fehlzuordnung korrigieren", exact=False).check()
    expect(seite.get_by_label("Neue Jahrespacht PV-E2E-ZIEL (€)")).to_be_visible(timeout=10000)
    axe(seite, "Umhängen")
    seite.get_by_label("Grund *").fill("falsch erfasst (E2E)")
    seite.get_by_role("button", name="Zuordnen", exact=True).click()
    expect(seite).to_have_url(f"{BASIS}/{M}/vertraege/PV-2025-002/pachtflaechen", timeout=10000)
    expect(seite.get_by_text("Keine Pachtflächen.")).to_be_visible()
    assert sql("SELECT vertrag_id FROM pacht.pacht_flaeche WHERE id = 3;")[0][0] == ziel


# Ausgangszustand: Jahrespacht am Vertrag (keine Berechnung aus den Pachtlosen) – frühere Tests können das umstellen
vorher = sql("SELECT wert FROM pacht.einstellung WHERE schluessel = 'pachtzins.berechnung';")
sql("DELETE FROM pacht.einstellung WHERE schluessel = 'pachtzins.berechnung';")
# eigener Zielvertrag zum Umhängen – frühere Tests kopieren und verschmelzen die Demoverträge
ziel = sql("""INSERT INTO pacht.vertrag (vertragsnummer, paechter_id, vertragsart, status, pachtbeginn, pachtzins_pauschal_eur)
              SELECT 'PV-E2E-ZIEL', paechter_id, vertragsart, 'AKTIV', DATE '2026-01-01', 500 FROM pacht.vertrag
              WHERE vertragsnummer = 'PV-2025-002' RETURNING id;""")[0][0]
try:
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        ablauf(browser.new_context(viewport={"width": 1440, "height": 900}, locale="de-DE").new_page())
        browser.close()
finally:
    sql("UPDATE pacht.pacht_flaeche SET vertrag_id = 2 WHERE id = 3;")
    sql("DELETE FROM pacht.vertrag WHERE id = %s;", ziel)
    sql("UPDATE pacht.pacht_flaeche SET aktiv = TRUE, beendet_am = NULL WHERE id = 2;")
    sql("UPDATE pacht.vertrag SET pachtzins_pauschal_eur = 2112 WHERE id = 1;")
    if vorher:
        sql("INSERT INTO pacht.einstellung (schluessel, wert) VALUES ('pachtzins.berechnung', %s);", vorher[0][0])
assert sql("SELECT count(*) FROM pacht.fn_vorgang_pruefen();")[0][0] == 0
print("Pachtflächen-Aktionen im Browser: ok")
