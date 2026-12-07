"""
Oberflächentest Außendienst-Paket (#398) auf dem Wegwerf-Mandanten „e2e-schreiben“ (Worker läuft mit):

1. f.feld (Rolle Außendienst): Auftrag anlegen (PV-2024-001, ohne Hintergrundkarte), Umfang prüfen, Paket packen,
   auf dieses Gerät laden mit PIN (Wiederholung falsch → Meldung am Feld). Im Büro steht „auf einem Gerät“.
2. Ohne Netz neu laden: Start aus der App-Hülle, nur die Pakete; falsche PIN → Fehlversuch, richtige PIN → Paket mit
   Liste, Karte und Vertragsdetail (Pächter, Pachtflächen). axe-core ohne Befund.
   Erfassen (#399): Feststellung mit Foto (verkleinert, ohne EXIF) und Kartenmitte, Flächenvorschlag gezeichnet,
   Notiz am Vertrag, Aufgabeneintrag abgehakt mit Notiz; nach dem Neuladen noch da (verschlüsselt, Zähler).
   Ablauf mit offenen Erfassungen: Paket nicht mehr ansehbar, Erfassungen bleiben.
3. Wieder online: fünfmal falsche PIN → das Paket wird gelöscht (mit den Erfassungen).
4. v.verwaltung stellt die Kommune auf „mit Geräteverwaltung“ (Verwaltung → Außendienst): Paket ohne PIN laden und
   öffnen; im Büro widerrufen → das Gerät löscht es beim nächsten Kontakt. Danach zurück auf PIN.
"""
import os
import re
import struct
import sys
import urllib.request
import zlib

import psycopg2
from playwright.sync_api import expect, sync_playwright

BASIS = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8090"
M = "e2e-schreiben"
PIN = "482916375021"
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


def png(breite, hoehe):
    """einfarbiges PNG ohne Bibliotheken – als „Foto“ für den Test"""
    def block(art, daten):
        return struct.pack(">I", len(daten)) + art + daten + struct.pack(">I", zlib.crc32(art + daten) & 0xFFFFFFFF)
    zeilen = b"".join(b"\x00" + b"\x30\x80\x40" * breite for _ in range(hoehe))
    return (b"\x89PNG\r\n\x1a\n" + block(b"IHDR", struct.pack(">IIBBBBB", breite, hoehe, 8, 2, 0, 0, 0))
            + block(b"IDAT", zlib.compress(zeilen)) + block(b"IEND", b""))


def pixel(seite, x, y):
    px = seite.evaluate("([x, y]) => window.__pachtKarte.getPixelFromCoordinate([x, y])", [x, y])
    box = seite.locator(".karte-flaeche").bounding_box()
    return box["x"] + px[0], box["y"] + px[1]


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


def auftrag_anlegen(seite, titel):
    seite.get_by_role("button", name="Neuer Auftrag …").click()
    seite.get_by_label("Titel *").fill(titel)
    seite.get_by_label("Vertragsnummern").fill("PV-2024-001")
    seite.get_by_label("Hintergrund ohne Netz").select_option(label="ohne Hintergrundkarte")
    seite.get_by_role("button", name="Umfang prüfen").click()
    expect(seite.locator(".umfang")).to_contain_text("1 Vertrag/Verträge", timeout=10000)
    seite.get_by_role("button", name="Auftrag anlegen").click()
    expect(seite.get_by_text(f"Auftrag „{titel}“ angelegt.")).to_be_visible(timeout=10000)
    karte = seite.locator(".auftrag-karten > li").filter(has_text=titel)
    karte.get_by_role("button", name="Paket packen").click()
    expect(karte).to_contain_text("Paket bereit", timeout=60000)
    return karte


def pin_paket(browser):
    k = browser.new_context(viewport={"width": 1280, "height": 1000}, locale="de-DE")
    seite = k.new_page()
    anmelden(seite, "f.feld", "aussendienst/auftraege")
    expect(seite.get_by_role("heading", name="Aufträge und Pakete")).to_be_visible(timeout=20000)
    expect(seite.get_by_role("link", name="Aufträge und Pakete")).to_have_attribute("aria-current", "page")
    karte = auftrag_anlegen(seite, "Begehung Westacker (E2E)")
    axe(seite, "Aufträge und Pakete")

    karte.get_by_role("button", name="Auf dieses Gerät laden …").click()
    seite.get_by_label("PIN *", exact=True).fill("482916")  # zu kurz: Standard sind 12 Ziffern (#16)
    seite.get_by_label("PIN wiederholen *").fill("482916")
    seite.get_by_role("button", name="Laden", exact=True).click()
    expect(seite.get_by_role("alert")).to_contain_text("mindestens 12 Ziffern")
    seite.get_by_label("PIN *", exact=True).fill(PIN)
    seite.get_by_label("PIN wiederholen *").fill("482916375022")
    seite.get_by_role("button", name="Laden", exact=True).click()
    expect(seite.get_by_role("alert")).to_contain_text("stimmen nicht überein")
    expect(seite.get_by_label("PIN wiederholen *")).to_have_attribute("aria-invalid", "true")
    seite.get_by_label("PIN wiederholen *").fill(PIN)
    seite.get_by_role("button", name="Laden", exact=True).click()
    expect(seite.get_by_text("„Begehung Westacker (E2E)“ ist auf diesem Gerät")).to_be_visible(timeout=60000)
    expect(karte).to_contain_text("Paket auf einem Gerät", timeout=10000)
    geraet = seite.locator(".geraet-pakete")
    expect(geraet).to_contain_text("Begehung Westacker (E2E)")
    assert sql("SELECT count(*) FROM pacht.aussendienst_paket_block;")[0][0] == 0  # Server hat seine Kopie gelöscht

    # ohne Netz: Start aus der Hülle, nur die Pakete
    k.set_offline(True)
    seite.reload()
    expect(seite.get_by_role("heading", name="Pachtverwaltung ohne Netz")).to_be_visible(timeout=20000)
    seite.get_by_role("button", name="Paket Begehung Westacker (E2E) öffnen").click()
    seite.get_by_label("PIN des Pakets").fill("111222")
    seite.get_by_role("button", name="Öffnen").click()
    expect(seite.get_by_role("alert")).to_contain_text("Noch 4 Versuch(e)", timeout=15000)
    seite.get_by_label("PIN des Pakets").fill(PIN)
    seite.get_by_role("button", name="Öffnen").click()
    expect(seite.get_by_role("heading", name="Begehung Westacker (E2E)")).to_be_visible(timeout=20000)
    expect(seite.locator(".ohne-netz-hinweis")).to_contain_text("Ohne Netz")
    expect(seite.locator(".aussendienst-karte canvas").first).to_be_visible(timeout=15000)
    seite.get_by_role("button", name="PV-2024-001").click()
    detail = seite.locator(".detail")
    expect(detail.get_by_role("heading", name="Vertrag PV-2024-001")).to_be_focused()
    expect(detail).to_contain_text("Pachtflächen")
    expect(detail).to_contain_text("Los 1a")
    expect(detail).not_to_contain_text("IBAN")
    axe(seite, "Paket ohne Netz")

    # Erfassen ohne Netz (#399)
    detail.get_by_role("button", name="Notiz …").click()
    seite.get_by_label("Notiz zum Vertrag *").fill("Pächter vor Ort angetroffen (E2E)")
    seite.get_by_role("button", name="Notiz speichern").click()
    expect(seite.get_by_text("Notiz auf dem Gerät gespeichert.")).to_be_visible()
    abhaken = detail.get_by_role("checkbox", name="Zaun am Westrand (E2E)")
    abhaken.check()
    detail.get_by_label("Notiz zu Zaun am Westrand (E2E)").fill("Zaun steht, zwei Pfähle locker")
    detail.get_by_label("Notiz zu Zaun am Westrand (E2E)").blur()
    axe(seite, "Vertrag mit Aufgaben und Erfassungen")
    detail.get_by_role("button", name="Zur Liste").click()

    seite.get_by_role("button", name="Feststellung …").click()
    form = seite.locator("form.erfassen")
    expect(form.get_by_role("heading", name="Feststellung erfassen")).to_be_focused()
    form.get_by_role("button", name="Auf dem Gerät speichern").click()
    expect(form.get_by_role("alert")).to_contain_text("Bitte beschreiben")
    form.get_by_label("Kategorie").select_option("Schaden")
    form.get_by_label("Was wurde festgestellt? *").fill("Wildschaden am Südrand, etwa 200 m² (E2E)")
    form.get_by_label("Vertrag").select_option(label="PV-2024-001")
    form.get_by_label(re.compile("Kartenmitte")).check()
    with open("/tmp/foto.png", "wb") as f:
        f.write(png(3000, 2000))
    form.locator("input[type=file]").set_input_files("/tmp/foto.png")
    expect(form.get_by_role("img", name="Foto 1")).to_be_visible(timeout=15000)
    breite = seite.evaluate("() => document.querySelector('.foto-liste img').naturalWidth")
    assert breite == 2048, breite  # verkleinert auf die längste Kante der Kommune
    axe(seite, "Feststellung erfassen")
    form.get_by_role("button", name="Auf dem Gerät speichern").click()
    expect(seite.get_by_text("Feststellung auf dem Gerät gespeichert.")).to_be_visible(timeout=10000)

    seite.get_by_role("button", name="Fläche vorschlagen …").click()
    seite.evaluate("() => window.__pachtKarte.getView().fit([404980, 5754980, 405220, 5755170])")
    seite.wait_for_timeout(800)
    for x, y in ((405040, 5755040), (405160, 5755040), (405160, 5755110)):
        seite.mouse.click(*pixel(seite, x, y))
        seite.wait_for_timeout(250)
    seite.mouse.dblclick(*pixel(seite, 405040, 5755110))
    expect(seite.get_by_text(re.compile(r"Gezeichnet: [\d.]+ m²"))).to_be_visible(timeout=10000)
    seite.get_by_label("Bemerkung").fill("tatsächlich bewirtschaftet (E2E)")
    seite.get_by_role("button", name="Auf dem Gerät speichern").click()
    expect(seite.get_by_text("Flächenvorschlag auf dem Gerät gespeichert.")).to_be_visible(timeout=10000)
    expect(seite.get_by_text("4 Erfassung(en) noch nicht übertragen")).to_be_visible()
    liste = seite.locator(".erfassungen-liste")
    expect(liste).to_contain_text("Feststellung (Schaden)")
    expect(liste).to_contain_text("1 Foto(s)")
    expect(liste).to_contain_text("Flächenvorschlag")

    # nach dem Neuladen (ohne Netz) noch da; die Daten liegen verschlüsselt (kein Klartext in der IndexedDB)
    seite.reload()
    seite.get_by_role("button", name="Paket Begehung Westacker (E2E) öffnen").click(timeout=20000)
    seite.get_by_label("PIN des Pakets").fill(PIN)
    seite.get_by_role("button", name="Öffnen").click()
    expect(seite.get_by_text("4 Erfassung(en) noch nicht übertragen")).to_be_visible(timeout=20000)
    klartext = seite.evaluate("""() => new Promise((ok) => { const r = indexedDB.open('pacht-aussendienst');
        r.onsuccess = () => { const t = r.result.transaction('erfassungen').objectStore('erfassungen').getAll();
          t.onsuccess = () => ok(JSON.stringify(t.result.map((x) => Array.from(new Uint8Array(x.daten)).slice(0, 400)))); }; })""")
    assert "Wildschaden" not in klartext and "Wildschaden".encode().hex() not in klartext
    seite.get_by_role("button", name="Paket schließen").click()

    # Ablauf mit offenen Erfassungen: ansehen geht nicht mehr, die Erfassungen bleiben
    seite.evaluate("""() => new Promise((ok) => { const r = indexedDB.open('pacht-aussendienst');
        r.onsuccess = () => { const s = r.result.transaction('pakete', 'readwrite').objectStore('pakete'); const g = s.getAll();
          g.onsuccess = () => { for (const p of g.result) { p.gueltig_bis = new Date(Date.now() - 86400000).toISOString(); s.put(p); } ok(true); }; }; })""")
    seite.get_by_role("button", name="Paket Begehung Westacker (E2E) öffnen").click()
    seite.get_by_label("PIN des Pakets").fill(PIN)
    seite.get_by_role("button", name="Öffnen").click()
    expect(seite.get_by_text("Das Paket ist abgelaufen; ansehen geht nicht mehr.")).to_be_visible(timeout=15000)
    expect(seite.locator(".erfassungen-liste > li")).to_have_count(4)
    seite.get_by_role("button", name="Zurück").click()

    # wieder online: fünfmal falsche PIN → gelöscht
    k.set_offline(False)
    seite.goto(f"{BASIS}/{M}/aussendienst/auftraege")
    seite.get_by_role("button", name="Paket Begehung Westacker (E2E) öffnen").click(timeout=20000)
    for i in range(5):
        seite.get_by_label("PIN des Pakets").fill("000001")
        seite.get_by_role("button", name="Öffnen").click()
        expect(seite.get_by_role("alert")).to_contain_text("gelöscht" if i == 4 else f"Noch {4 - i} Versuch(e)", timeout=15000)
    expect(seite.get_by_role("heading", name="Aufträge und Pakete")).to_be_visible(timeout=10000)
    expect(seite.locator(".geraet-pakete")).to_have_count(0)
    k.close()


def mdm_paket(browser):
    k = browser.new_context(viewport={"width": 1280, "height": 1000}, locale="de-DE")
    seite = k.new_page()
    anmelden(seite, "v.verwaltung", "verwaltung/aussendienst")
    expect(seite.get_by_role("heading", name="Außendienst")).to_be_visible(timeout=20000)
    seite.get_by_label(re.compile("mit Geräteverwaltung")).check()
    seite.get_by_role("button", name="Speichern").click()
    expect(seite.get_by_text("Gespeichert.")).to_be_visible(timeout=10000)
    axe(seite, "Verwaltung Außendienst")
    k.close()

    k = browser.new_context(viewport={"width": 1280, "height": 1000}, locale="de-DE")
    seite = k.new_page()
    anmelden(seite, "f.feld", "aussendienst/auftraege")
    expect(seite.get_by_role("heading", name="Aufträge und Pakete")).to_be_visible(timeout=20000)
    karte = auftrag_anlegen(seite, "Kontrolle Ostfeld (E2E)")
    karte.get_by_role("button", name="Auf dieses Gerät laden …").click()
    expect(seite.get_by_text("geschützt ist es über die Geräteverwaltung")).to_be_visible()
    seite.get_by_role("button", name="Laden", exact=True).click()
    expect(seite.get_by_text("„Kontrolle Ostfeld (E2E)“ ist auf diesem Gerät")).to_be_visible(timeout=60000)
    seite.get_by_role("button", name="Paket Kontrolle Ostfeld (E2E) öffnen").click()
    expect(seite.get_by_role("heading", name="Kontrolle Ostfeld (E2E)")).to_be_visible(timeout=20000)  # ohne PIN
    seite.get_by_role("button", name="Paket schließen").click()
    # im Büro widerrufen → beim nächsten Kontakt gelöscht
    karte = seite.locator(".auftrag-karten > li").filter(has_text="Kontrolle Ostfeld (E2E)")
    karte.get_by_role("button", name="Paket widerrufen …").click()
    expect(karte).to_contain_text("auch Erfassungen, die noch nicht übertragen sind")
    karte.get_by_role("button", name="Widerrufen", exact=True).click()
    expect(seite.get_by_text("Gelöscht, weil abgelaufen oder widerrufen: Kontrolle Ostfeld (E2E).")).to_be_visible(timeout=15000)
    expect(seite.locator(".geraet-pakete")).to_have_count(0)
    karte.get_by_role("button", name="Auftrag erledigt").click()
    expect(seite.locator(".auftrag-karten > li").filter(has_text="Kontrolle Ostfeld (E2E)")).to_have_count(0, timeout=10000)
    k.close()


[(vertrag_id,)] = sql("SELECT id FROM pacht.vertrag WHERE vertragsnummer = 'PV-2024-001';")
[(aufgabe_id,)] = sql("INSERT INTO pacht.aufgabe (titel, vertrag_id, bezug) VALUES ('Zaunkontrolle (E2E)', %s, 'OHNE') RETURNING id;", vertrag_id)
sql("INSERT INTO pacht.aufgabe_objekt (aufgabe_id, vertrag_id, bezeichnung) VALUES (%s, %s, 'Zaun am Westrand (E2E)');",
    aufgabe_id, vertrag_id)
try:
    with sync_playwright() as pw:
        b = pw.chromium.launch()
        pin_paket(b)
        mdm_paket(b)
        b.close()
finally:
    sql("DELETE FROM pacht.einstellung WHERE schluessel = 'aussendienst.sicherheit';")
    sql("DELETE FROM pacht.aussendienst_auftrag WHERE titel LIKE '%%(E2E)';")
    sql("DELETE FROM pacht.aufgabe WHERE id = %s;", aufgabe_id)
print("Außendienst-Paket im Browser: ok")
