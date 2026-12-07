"""
Abnahme Phase 5 (#401): Feldtest-Ablauf mit den Konfliktfällen auf drei Geräteprofilen, auf dem Wegwerf-Mandanten
„e2e-schreiben“ (Worker läuft mit). Echte Tablets ersetzt das nicht (GPS, Kamera, Speicherdruck) – siehe Bericht.

Je Gerät (iPad mit WebKit und PIN, Android-Tablet mit Chromium und Geräteverwaltung, Windows-Tablet mit Chromium,
Touch und PIN) als f.feld:
1. Auftrag für einen Vertrag packen, aufs Gerät laden, öffnen. Kein waagerechtes Scrollen, Knöpfe und Felder
   mindestens 44 px; Android und Windows im Quer- und Hochformat, das iPad im Hochformat (die WebKit-Emulation
   dreht nicht zur Laufzeit). axe-core ohne Befund.
2. Ohne Netz erfassen: zwei Aufgabeneinträge abhaken, Feststellung mit drei Fotos, Flächenvorschlag für ein Los.
   (WebKit-Emulation: die Fotos mit Netz – ohne Netz liest sie keine Dateien; Safari selbst schon. Dort auch ohne
   Service Worker, weil Playwright nur in Chromium Anfragen durch ihn abfangen kann.)
3. Inzwischen im Büro: einen der Einträge abgehakt, den Umriss des Loses geändert.
4. Abgleich bricht beim zweiten Foto ab (Verbindung weg) und wird wiederholt: nichts doppelt, alle Fotos da.
   Der schon abgehakte Eintrag kommt als Hinweis, der andere ist direkt übernommen.
5. Paket abgelaufen mit offener Notiz: ansehen geht nicht mehr, die Notiz lässt sich übertragen.
6. Zweites Paket, offene Notiz, im Büro widerrufen: der Server lehnt ab, beim nächsten Kontakt löscht das Gerät es.
Danach m.muster im Eingang: Konflikt beim Flächenvorschlag (Umriss geändert), Hinweis beim Aufgabeneintrag.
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
PIN = "731864920357"
DB = dict(host="localhost", port=int(os.environ.get("PACHT_DEMO_DB_PORT", "55436")), dbname="pacht_wegwerf_e2e_schreiben",
          user="pacht_admin", password=os.environ.get("PACHT_DEMO_DB_PASSWORT", "pacht_geheim"))
AXE = urllib.request.urlopen("https://cdn.jsdelivr.net/npm/axe-core@4.10.2/axe.min.js", timeout=30).read().decode()
REGELN = {"runOnly": {"type": "tag", "values": ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]}}
WINDOWS_TABLET = {"viewport": {"width": 1280, "height": 800}, "device_scale_factor": 1.5, "has_touch": True,
                  "is_mobile": False, "user_agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, "
                  "like Gecko) Chrome/128.0.0.0 Safari/537.36 Edg/128.0.0.0"}


def sql(text: str, *werte):
    conn = psycopg2.connect(**DB)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute("SELECT set_config('pacht.quelle', 'QGIS (Test)', false), set_config('pacht.aenderungsgrund', 'Test', false);")
        cur.execute(text, werte)
        erg = cur.fetchall() if cur.description else None
    conn.close()
    return erg


def png(breite, hoehe, farbe):
    def block(art, daten):
        return struct.pack(">I", len(daten)) + art + daten + struct.pack(">I", zlib.crc32(art + daten) & 0xFFFFFFFF)
    zeilen = b"".join(b"\x00" + farbe * breite for _ in range(hoehe))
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


def layout(seite, name):
    """kein waagerechtes Scrollen; sichtbare Knöpfe, Links, Auswahlfelder mindestens 44 px hoch (Touch)"""
    breite = seite.evaluate("() => [document.documentElement.scrollWidth, document.documentElement.clientWidth]")
    assert breite[0] <= breite[1] + 1, f"{name}: waagerecht scrollbar {breite}"
    klein = seite.evaluate("""() => [...document.querySelectorAll('main button, main select, main a')]
        .filter((e) => e.offsetParent !== null && e.getBoundingClientRect().height < 44 && !e.closest('.ol-attribution'))
        .map((e) => (e.textContent || e.getAttribute('aria-label') || e.tagName).trim().slice(0, 40))""")
    assert not klein, f"{name}: unter 44 px: {klein}"


def drehen(seite, name):
    """im aktuellen und im gedrehten Format prüfen, danach zurück"""
    v = seite.viewport_size
    layout(seite, f"{name} ({'quer' if v['width'] > v['height'] else 'hoch'})")
    if seite.context.browser.browser_type.name == "webkit":
        return  # die WebKit-Emulation dreht ein Mobilgerät nicht zur Laufzeit (das Layout bliebe beim alten Format)
    seite.set_viewport_size({"width": v["height"], "height": v["width"]})
    seite.wait_for_timeout(300)
    layout(seite, f"{name} ({'hoch' if v['width'] > v['height'] else 'quer'})")
    seite.set_viewport_size(v)
    seite.wait_for_timeout(300)


def auftrag_laden(seite, titel, pin):
    seite.get_by_role("button", name="Neuer Auftrag …").click(timeout=20000)
    seite.get_by_label("Titel *").fill(titel)
    seite.get_by_label("Vertragsnummern").fill(VERTRAG)
    seite.get_by_label("Hintergrund ohne Netz").select_option(label="ohne Hintergrundkarte")
    seite.get_by_role("button", name="Auftrag anlegen").click()
    karte = seite.locator(".auftrag-karten > li").filter(has_text=titel)
    karte.get_by_role("button", name="Paket packen").click()
    expect(karte).to_contain_text("Paket bereit", timeout=60000)
    karte.get_by_role("button", name="Auf dieses Gerät laden …").click()
    if pin:
        seite.get_by_label("PIN *", exact=True).fill(pin)
        seite.get_by_label("PIN wiederholen *").fill(pin)
    seite.get_by_role("button", name="Laden", exact=True).click()
    expect(seite.get_by_text(f"„{titel}“ ist auf diesem Gerät")).to_be_visible(timeout=60000)


def oeffnen(seite, titel, pin):
    seite.get_by_role("button", name=f"Paket {titel} öffnen").click(timeout=20000)
    if pin:
        seite.get_by_label("PIN des Pakets").fill(pin)
        seite.get_by_role("button", name="Öffnen").click()


def notiz(seite, text):
    seite.get_by_role("button", name=VERTRAG, exact=True).click()
    detail = seite.locator(".detail")
    detail.get_by_role("button", name="Notiz …").click()
    seite.get_by_label("Notiz zum Vertrag *").fill(text)
    seite.get_by_role("button", name="Notiz speichern").click()
    expect(seite.get_by_text("Notiz auf dem Gerät gespeichert.")).to_be_visible()
    detail.get_by_role("button", name="Zur Liste").click()


def zur_liste(seite):
    """auf schmalen Geräten zeigt die Ansicht entweder Karte oder Liste"""
    knopf = seite.get_by_role("group", name="Ansicht").get_by_role("button", name="Liste")
    if knopf.is_visible():
        knopf.click()


def feldtest(browser, geraet, profil, sicherheit, erwartet_geraet):
    titel, titel2 = f"Feldtest {geraet} (Abnahme E2E)", f"Widerruf {geraet} (Abnahme E2E)"
    pin = PIN if sicherheit == "pin" else None
    sql("INSERT INTO pacht.einstellung (schluessel, wert) VALUES ('aussendienst.sicherheit', %s) "
        "ON CONFLICT (schluessel) DO UPDATE SET wert = EXCLUDED.wert;", sicherheit)
    aufgaben, objekte, k = [], [], None
    [(umriss,)] = sql("SELECT ST_AsEWKT(geom) FROM pacht.pacht_flaeche WHERE id = %s;", LOS_ID)
    try:
        for name in ("Pfahl Nord (E2E)", "Pfahl Süd (E2E)"):  # je Aufgabe ein Eintrag je Vertrag
            [(a,)] = sql("INSERT INTO pacht.aufgabe (titel, vertrag_id, bezug) VALUES ('Feldtest (E2E)', %s, 'OHNE') "
                         "RETURNING id;", VERTRAG_ID)
            aufgaben.append(a)
            objekte.append(sql("INSERT INTO pacht.aufgabe_objekt (aufgabe_id, vertrag_id, bezeichnung) VALUES (%s, %s, %s) "
                               "RETURNING id;", a, VERTRAG_ID, name)[0][0])
        obj_buero, obj_feld = objekte
        # Anfragen durch den Service Worker fängt Playwright nur in Chromium ab – für den Abbruch im Abgleich ohne ihn
        k = browser.new_context(**profil, locale="de-DE",
                                service_workers="block" if browser.browser_type.name == "webkit" else "allow")
        seite = k.new_page()
        anmelden(seite, "f.feld", "aussendienst/auftraege")
        expect(seite.get_by_role("heading", name="Aufträge und Pakete")).to_be_visible(timeout=20000)
        drehen(seite, f"{geraet}, Aufträge")
        auftrag_laden(seite, titel, pin)
        axe(seite, f"{geraet}, Aufträge mit Paket")
        oeffnen(seite, titel, pin)
        expect(seite.get_by_role("heading", name=titel)).to_be_visible(timeout=20000)
        drehen(seite, f"{geraet}, Paket")
        axe(seite, f"{geraet}, Paket")

        # 2. erfassen – ohne Netz (WebKit-Emulation: die Feststellung mit Fotos vorher mit Netz, sie liest ohne Netz
        # keine Dateien; Safari selbst schon – siehe Bericht)
        webkit = browser.browser_type.name == "webkit"
        if not webkit:
            k.set_offline(True)
        zur_liste(seite)
        seite.get_by_role("button", name="Feststellung …").click()
        form = seite.locator("form.erfassen")
        form.get_by_label("Kategorie").select_option("Schaden")
        form.get_by_label("Was wurde festgestellt? *").fill(f"Zaun beschädigt ({geraet}, E2E)")
        form.get_by_label("Vertrag").select_option(label=VERTRAG)
        dateien = []
        for i, farbe in enumerate((b"\x30\x80\x40", b"\x80\x30\x40", b"\x40\x30\x80")):
            dateien.append(f"/tmp/feldtest-{i}.png")
            with open(dateien[-1], "wb") as f:
                f.write(png(1200, 900, farbe))
        form.locator("input[type=file]").set_input_files(dateien)
        try:
            expect(form.get_by_role("img", name="Foto 3")).to_be_visible(timeout=20000)
        except AssertionError:
            print("Formular:", form.inner_text())
            raise
        drehen(seite, f"{geraet}, Feststellung")
        axe(seite, f"{geraet}, Feststellung")
        form.get_by_role("button", name="Auf dem Gerät speichern").click()
        expect(seite.get_by_text("Feststellung auf dem Gerät gespeichert.")).to_be_visible(timeout=15000)

        if webkit:
            k.set_offline(True)
        zur_liste(seite)
        seite.get_by_role("button", name=VERTRAG, exact=True).click()
        detail = seite.locator(".detail")
        detail.get_by_role("checkbox", name="Pfahl Nord (E2E)").check()
        detail.get_by_role("checkbox", name="Pfahl Süd (E2E)").check()
        drehen(seite, f"{geraet}, Vertrag im Paket")
        detail.get_by_role("button", name="Zur Liste").click()

        seite.get_by_role("button", name="Fläche vorschlagen …").click()
        x0, y0, x1, y1 = INNEN
        seite.evaluate("() => document.querySelector('.karte-flaeche').scrollIntoView({ block: 'end' })")  # Hochformat
        seite.evaluate("(a) => window.__pachtKarte.getView().fit(a)", [x0 - 60, y0 - 60, x1 + 60, y1 + 60])
        seite.wait_for_timeout(800)
        for x, y in ((x0, y0), (x1, y0), (x1, y1)):
            seite.mouse.click(*pixel(seite, x, y))
            seite.wait_for_timeout(250)
        seite.mouse.dblclick(*pixel(seite, x0, y1))
        weiter = seite.get_by_role("button", name="Weiter zu den Angaben")
        if weiter.is_visible():  # Hochformat: Karte und Formular nacheinander
            weiter.click()
        expect(seite.get_by_text(re.compile(r"Gezeichnet: [\d.]+ m²"))).to_be_visible(timeout=10000)
        seite.get_by_label("Vertrag", exact=True).select_option(label=VERTRAG)
        seite.get_by_label("Los", exact=True).select_option(label=LOS_NAME)
        seite.get_by_role("button", name="Auf dem Gerät speichern").click()
        expect(seite.get_by_text("4 Erfassung(en) noch nicht übertragen")).to_be_visible(timeout=10000)

        # 3. inzwischen im Büro
        sql("UPDATE pacht.aufgabe_objekt SET erledigt = TRUE, erledigt_am = now(), erledigt_von = 'Büro (E2E)' WHERE id = %s;",
            obj_buero)
        sql("UPDATE pacht.pacht_flaeche SET geom = ST_Multi(ST_Buffer(geom, -2)) WHERE id = %s;", LOS_ID)

        # 4. Abgleich bricht beim zweiten Foto ab und wird wiederholt
        fotos = {"n": 0}

        def stoeren(route):
            fotos["n"] += 1
            if fotos["n"] == 2:
                route.abort()  # Verbindung weg
            else:
                route.continue_()
        seite.route(re.compile(r"/aussendienst/erfassungen/.*/fotos/"), stoeren)
        k.set_offline(False)
        knopf = seite.get_by_role("button", name="Jetzt übertragen")
        meldung = seite.get_by_text("Keine Verbindung zum Server – die Erfassungen bleiben auf dem Gerät.")
        try:
            expect(meldung).to_be_visible(timeout=10000)  # automatisch, sobald das Netz wieder da ist
        except AssertionError:
            knopf.click()
            expect(meldung).to_be_visible(timeout=20000)
        assert fotos["n"] == 2, fotos
        offen = int(re.search(r"(\d+) Erfassung", seite.get_by_text(re.compile(r"Erfassung\(en\) noch nicht übertragen"))
                              .inner_text()).group(1))
        assert 1 <= offen <= 4, offen
        seite.unroute(re.compile(r"/aussendienst/erfassungen/.*/fotos/"))
        knopf.click()
        expect(seite.get_by_text(f"{offen} Erfassung(en) übertragen")).to_be_visible(timeout=30000)
        expect(seite.get_by_text("0 Erfassung(en) noch nicht übertragen")).to_be_visible()
        if offen == 4:  # der Hinweis kommt bei der Übertragung, in der der Eintrag dabei war
            expect(seite.get_by_text(re.compile("Hinweis: Der Eintrag ist inzwischen schon abgehakt"))).to_be_visible()
        [(n, kennungen, n_fotos, geraete)] = sql(
            """SELECT count(*), count(DISTINCT kennung), (SELECT count(*) FROM pacht.aussendienst_foto f
                                                         WHERE f.auftrag_id = e.auftrag_id), array_agg(DISTINCT geraet)
               FROM pacht.aussendienst_erfassung e JOIN pacht.aussendienst_auftrag a ON a.id = e.auftrag_id
               WHERE a.titel = %s GROUP BY e.auftrag_id;""", titel)
        assert (n, kennungen, n_fotos) == (4, 4, 3), (n, kennungen, n_fotos)
        assert geraete == [erwartet_geraet], geraete
        assert sql("SELECT erledigt_von FROM pacht.aufgabe_objekt WHERE id = %s;", obj_buero)[0][0] == "Büro (E2E)"
        assert sql("SELECT erledigt FROM pacht.aufgabe_objekt WHERE id = %s;", obj_feld)[0][0] is True

        # 5. ohne Netz abgelaufen, mit offener Notiz (mit Netz überträgt die Paketliste bei Geräteverwaltung sofort)
        k.set_offline(True)
        notiz(seite, f"Nachpflanzung nötig ({geraet}, E2E)")
        seite.get_by_role("button", name="Paket schließen").click()
        expect(seite.get_by_text("Ohne Netz – die Aufträge erscheinen wieder")).to_be_visible(timeout=10000)
        seite.evaluate("""() => new Promise((ok) => { const r = indexedDB.open('pacht-aussendienst');
            r.onsuccess = () => { const s = r.result.transaction('pakete', 'readwrite').objectStore('pakete'); const g = s.getAll();
              g.onsuccess = () => { for (const p of g.result) { p.gueltig_bis = new Date(Date.now() - 86400000).toISOString(); s.put(p); } ok(true); }; }; })""")
        oeffnen(seite, titel, pin)
        expect(seite.get_by_text("Das Paket ist abgelaufen; ansehen geht nicht mehr.")).to_be_visible(timeout=15000)
        layout(seite, f"{geraet}, abgelaufen")
        k.set_offline(False)
        seite.get_by_role("button", name="Jetzt übertragen").click()
        expect(seite.get_by_text("1 Erfassung(en) übertragen")).to_be_visible(timeout=20000)
        seite.get_by_role("button", name="Zurück").click()

        # 6. zweites Paket, offene Notiz, im Büro widerrufen
        auftrag_laden(seite, titel2, pin)
        expect(seite.locator(".geraet-pakete")).not_to_contain_text(titel, timeout=15000)  # übertragen und abgelaufen → weg
        oeffnen(seite, titel2, pin)
        expect(seite.get_by_role("heading", name=titel2)).to_be_visible(timeout=20000)
        zur_liste(seite)
        notiz(seite, f"Pächter nicht angetroffen ({geraet}, E2E)")
        sql("""UPDATE pacht.aussendienst_paket SET status = 'widerrufen' WHERE auftrag_id =
               (SELECT id FROM pacht.aussendienst_auftrag WHERE titel = %s);""", titel2)
        seite.get_by_role("button", name="Jetzt übertragen").click()
        expect(seite.get_by_text("Das Paket wurde widerrufen.")).to_be_visible(timeout=20000)
        expect(seite.get_by_text("1 Erfassung(en) noch nicht übertragen")).to_be_visible()
        # zurück auf „Aufträge und Pakete“: die Seite gleicht beim Öffnen ab und löscht das Paket. Kein Neuladen – war
        # der Abgleich schon durch, wäre die Meldung damit weg und das Paket nicht mehr da (Web #1)
        seite.get_by_role("button", name="Paket schließen").click()
        expect(seite.get_by_role("heading", name="Aufträge und Pakete")).to_be_visible(timeout=20000)
        expect(seite.get_by_text(f"Gelöscht, weil abgelaufen oder widerrufen: {titel2}.")).to_be_visible(timeout=20000)
        expect(seite.locator(".geraet-pakete")).to_have_count(0)
        k.close()

        # im Büro: Konflikt beim Flächenvorschlag, Hinweis beim Aufgabeneintrag
        k = browser.new_context(viewport={"width": 1440, "height": 1000}, locale="de-DE")
        seite = k.new_page()
        anmelden(seite, "m.muster", "aussendienst/eingang")
        expect(seite.get_by_role("heading", name="Eingang aus dem Außendienst")).to_be_visible(timeout=20000)
        detail = seite.locator(".eingang-detail")
        seite.get_by_role("button", name=re.compile(r"^Flächenvorschlag")).click()
        expect(detail).to_contain_text("Der Umriss des Loses wurde seit dem Stand des Pakets geändert", timeout=10000)
        seite.get_by_role("button", name=re.compile(r"^Aufgabeneintrag abgehakt")).click()
        expect(detail).to_contain_text("Der Eintrag ist inzwischen schon abgehakt (von Büro (E2E))", timeout=10000)
        expect(seite.get_by_role("button", name=re.compile(r"^Notiz"))).to_have_count(1)  # die widerrufene fehlt
        axe(seite, f"{geraet}, Eingang mit Konflikt")
    finally:
        if k:
            k.close()
        sql("DELETE FROM pacht.aussendienst_auftrag WHERE titel IN (%s, %s);", titel, titel2)
        sql("DELETE FROM pacht.aufgabe WHERE id = ANY(%s);", aufgaben)
        sql("UPDATE pacht.pacht_flaeche SET geom = %s::geometry WHERE id = %s;", umriss, LOS_ID)
        sql("DELETE FROM pacht.einstellung WHERE schluessel = 'aussendienst.sicherheit';")
    print(f"  {geraet}: ok")


# ein Los eines aktiven Vertrags (bevorzugt PV-2024-001), einteilig, das das um 10 % verkleinerte Rechteck enthält
[(VERTRAG_ID, VERTRAG, LOS_ID, LOS_NAME, x0, y0, x1, y1)] = sql(
    """WITH l AS (SELECT pf.id, pf.vertrag_id, v.vertragsnummer, pf.los_bezeichnung, pf.geom, ST_XMin(pf.geom) AS x0,
                        ST_YMin(pf.geom) AS y0, ST_XMax(pf.geom) AS x1, ST_YMax(pf.geom) AS y1
                 FROM pacht.pacht_flaeche pf JOIN pacht.vertrag v ON v.id = pf.vertrag_id
                 WHERE v.status = 'AKTIV' AND pf.aktiv AND ST_NumGeometries(pf.geom) = 1)
       SELECT vertrag_id, vertragsnummer, id, los_bezeichnung, x0, y0, x1, y1 FROM l
       WHERE ST_Contains(geom, ST_MakeEnvelope(x0 + (x1 - x0) * 0.1, y0 + (y1 - y0) * 0.1, x1 - (x1 - x0) * 0.1,
                                               y1 - (y1 - y0) * 0.1, 25832))
       ORDER BY vertragsnummer <> 'PV-2024-001', id LIMIT 1;""")
dx, dy = (x1 - x0) * 0.1, (y1 - y0) * 0.1
INNEN = (x0 + dx, y0 + dy, x1 - dx, y1 - dy)

with sync_playwright() as pw:
    nur = os.environ.get("NUR_GERAET")
    for geraet, typ, profil, sicherheit, erwartet in (
            ("iPad", "webkit", pw.devices["iPad (gen 7)"], "pin", "iPad, Safari"),
            ("Android-Tablet", "chromium", pw.devices["Galaxy Tab S4 landscape"], "mdm", "Android, Chrome"),
            ("Windows-Tablet", "chromium", WINDOWS_TABLET, "pin", "Windows, Edge")):
        if nur and nur != geraet:
            continue
        profil = {s: w for s, w in profil.items() if s != "default_browser_type"}
        b = getattr(pw, typ).launch()
        try:
            feldtest(b, geraet, profil, sicherheit, erwartet)
        finally:
            b.close()
print("Abnahme Phase 5, Feldtest-Ablauf auf drei Geräteprofilen: ok")
