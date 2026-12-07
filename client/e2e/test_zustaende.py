"""
Oberflächentest einheitliche Lade-, Fehler- und Leer-Zustände (#356) auf dem Wegwerf-Mandanten „e2e-schreiben“.
Ladefehler und eine Pächterliste über zwei Seiten werden im Browser simuliert (Playwright fängt die API-Antworten ab);
die Datenbank bleibt unberührt.

- Ladefehler zeigen eine rote Meldung (role="alert") statt endlos „lädt …“: neue Aufgabe, neuer Vertrag, Textbausteine
- „lädt …“ wird als Status angesagt (role="status")
- leere Stammdaten-Liste (Ersteller) mit Hinweis statt nur der Spaltenköpfe
- Vertrag bearbeiten: der Pächter steht auch dann in der Auswahl, wenn er erst auf der zweiten Seite kommt
"""
import os
import sys
import urllib.request
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

import psycopg2
from playwright.sync_api import expect, sync_playwright

BASIS = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8090"
M = "e2e-schreiben"
DB = dict(host="localhost", port=int(os.environ.get("PACHT_DEMO_DB_PORT", "55436")), dbname="pacht_wegwerf_e2e_schreiben",
          user="pacht_admin", password=os.environ.get("PACHT_DEMO_DB_PASSWORT", "pacht_geheim"))
AXE = urllib.request.urlopen("https://cdn.jsdelivr.net/npm/axe-core@4.10.2/axe.min.js", timeout=30).read().decode()
REGELN = {"runOnly": {"type": "tag", "values": ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]}}
FEHLER = '{"detail": "Simulierter Ladefehler (Test)"}'


def sql(text, *werte):
    conn = psycopg2.connect(**DB)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute(text, werte)
        erg = cur.fetchall() if cur.description else None
    conn.close()
    return erg


def axe(seite, wo):
    seite.evaluate(AXE)  # über das Debug-Protokoll: nicht von der CSP blockiert (#15)
    v = seite.evaluate("async (r) => (await axe.run(document, r)).violations", REGELN)
    assert not v, wo + ": " + "; ".join(f"{x['id']} ({len(x['nodes'])}×: {x['nodes'][0]['target']})" for x in v)


def anmelden(seite, benutzer, ziel):
    seite.goto(f"{BASIS}/{M}{ziel}")
    seite.wait_for_selector("#username", timeout=20000)
    seite.fill("#username", benutzer)
    seite.fill("#password", "demo")
    seite.click("#kc-login")


def fehlschlagen(seite, muster):
    seite.route(muster, lambda r: r.fulfill(status=500, content_type="application/json", body=FEHLER))


def sachbearbeitung(seite):
    anmelden(seite, "m.muster", "/aufgaben")
    expect(seite.get_by_role("button", name="Neue Aufgabe")).to_be_visible(timeout=20000)

    # Ladefehler: neue Aufgabe
    fehlschlagen(seite, "**/aufgabe-vorgaben")
    seite.get_by_role("button", name="Neue Aufgabe").click()
    expect(seite.get_by_role("alert")).to_contain_text("Simulierter Ladefehler", timeout=10000)
    expect(seite.get_by_role("status").filter(has_text="lädt …")).to_have_count(0)
    seite.unroute("**/aufgabe-vorgaben")

    # Ladefehler: neuer Vertrag (Vorgaben)
    fehlschlagen(seite, "**/vertrag-neu")
    seite.goto(f"{BASIS}/{M}/vertraege/neu")
    expect(seite.get_by_role("alert")).to_contain_text("Simulierter Ladefehler", timeout=20000)
    seite.unroute("**/vertrag-neu")

    # „lädt …“ wird als Status angesagt: Antwort künstlich verzögern
    seite.route("**/aufgabe-vorgaben", lambda r: (seite.wait_for_timeout(1500), r.continue_()))
    seite.goto(f"{BASIS}/{M}/aufgaben/neu")
    expect(seite.get_by_role("status").filter(has_text="lädt …")).to_be_visible(timeout=20000)
    seite.unroute("**/aufgabe-vorgaben")

    # Vertrag bearbeiten: Pächterliste über zwei Seiten – der Pächter des Vertrags steht erst auf Seite 2
    [(pid, name)] = sql("""SELECT p.id, p.nachname_oder_firma FROM pacht.vertrag v JOIN pacht.partei p ON p.id = v.paechter_id
                           WHERE v.vertragsnummer = 'PV-2024-001';""")

    def zwei_seiten(route):
        teile = urlsplit(route.request.url)
        q = parse_qs(teile.query)
        if q.get("seite", ["1"])[0] == "1":
            route.fulfill(status=200, content_type="application/json", body='{"eintraege": [], "gesamt": 0, '
                          '"seite": 1, "groesse": 500, "seiten": 2, "ungefiltert": 0, "sortierung": ""}')
        else:  # „Seite 2“ = die echte erste Seite
            q["seite"] = ["1"]
            route.continue_(url=urlunsplit(teile._replace(query=urlencode(q, doseq=True))))
    seite.route("**/paechter?*", zwei_seiten)
    seite.goto(f"{BASIS}/{M}/vertraege/PV-2024-001/bearbeiten")
    auswahl = seite.locator("#feld-paechter_id")
    expect(auswahl).to_have_value(str(pid), timeout=20000)
    expect(auswahl.locator("option:checked")).to_contain_text(name)
    seite.unroute("**/paechter?*")


def verwaltung(seite):
    anmelden(seite, "v.verwaltung", "/verwaltung/textbausteine")
    # erst nach abgeschlossener Anmeldung neu laden – sonst trifft das Neuladen die Rückleitung der Anmeldung
    expect(seite.get_by_role("heading", name="Textbausteine")).to_be_visible(timeout=20000)
    seite.wait_for_url(f"{BASIS}/{M}/verwaltung/textbausteine", timeout=20000)
    # Ladefehler: Textbausteine
    fehlschlagen(seite, "**/vertragsbausteine?*")
    seite.reload()
    expect(seite.get_by_role("alert")).to_contain_text("Simulierter Ladefehler", timeout=20000)
    seite.unroute("**/vertragsbausteine?*")
    axe(seite, "Ladefehler Textbausteine")

    # Ersteller: ohne Einträge ein Hinweis statt nur der Spaltenköpfe
    seite.goto(f"{BASIS}/{M}/verwaltung/ersteller")
    expect(seite.get_by_role("heading", name="Ersteller", exact=True)).to_be_visible(timeout=20000)
    if sql("SELECT count(*) FROM pacht.ersteller WHERE aktiv;")[0][0] == 0:
        expect(seite.get_by_text("Noch keine Ersteller", exact=False)).to_be_visible(timeout=10000)
    axe(seite, "Ersteller")


with sync_playwright() as pw:
    browser = pw.chromium.launch()
    sachbearbeitung(browser.new_context(viewport={"width": 1440, "height": 900}, locale="de-DE").new_page())
    verwaltung(browser.new_context(viewport={"width": 1440, "height": 900}, locale="de-DE").new_page())
    browser.close()
print("Lade-, Fehler- und Leer-Zustände im Browser: ok")
