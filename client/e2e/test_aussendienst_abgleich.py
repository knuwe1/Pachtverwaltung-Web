"""
Oberflächentest Abgleich und Übernahme (#400) auf dem Wegwerf-Mandanten „e2e-schreiben“ (Worker läuft mit):

1. f.feld (Außendienst), Kommune „mit Geräteverwaltung“: Paket für einen Vertrag (bevorzugt PV-2024-001) laden und öffnen; Feststellung mit
   Foto, Flächenvorschlag für das erste Los (etwas kleiner), Notiz, Aufgabeneintrag abgehakt; „Jetzt übertragen“ →
   alles beim Server, auf dem Gerät nichts mehr offen; der abgehakte Eintrag ist direkt übernommen.
2. m.muster (Sachbearbeitung): Startseite „Außendienst – 3 neue Erfassung(en)“ → Eingang; Feststellung als Vermerk
   in die Vorgangsakte, Foto zusätzlich an den Vertrag; Notiz verwerfen (Grund Pflicht); Flächenvorschlag → Bearbeitung
   des Loses mit dem Vorschlag als Entwurf und vorbelegtem Grund → Speichern → zurück im Eingang, übernommen.
3. v.verwaltung (Fachadministration, ohne Recht „aussendienst“): im Bereich Außendienst nur der Eingang.
axe-core ohne Befund; Prüfsummenkette gültig.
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
DB = dict(host="localhost", port=int(os.environ.get("PACHT_DEMO_DB_PORT", "55436")), dbname="pacht_wegwerf_e2e_schreiben",
          user="pacht_admin", password=os.environ.get("PACHT_DEMO_DB_PASSWORT", "pacht_geheim"))
AXE = urllib.request.urlopen("https://cdn.jsdelivr.net/npm/axe-core@4.10.2/axe.min.js", timeout=30).read().decode()
REGELN = {"runOnly": {"type": "tag", "values": ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]}}
TITEL = "Abgleich Westacker (E2E)"


def sql(text: str, *werte):
    conn = psycopg2.connect(**DB)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute("SELECT set_config('pacht.quelle', 'QGIS (Test)', false), set_config('pacht.aenderungsgrund', 'Test', false);")
        cur.execute(text, werte)
        erg = cur.fetchall() if cur.description else None
    conn.close()
    return erg


def png(breite, hoehe):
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


def aussendienst(browser, los_name, innen):
    k = browser.new_context(viewport={"width": 1280, "height": 1000}, locale="de-DE")
    seite = k.new_page()
    anmelden(seite, "f.feld", "aussendienst/auftraege")
    seite.get_by_role("button", name="Neuer Auftrag …").click(timeout=20000)
    seite.get_by_label("Titel *").fill(TITEL)
    seite.get_by_label("Vertragsnummern").fill(VERTRAG)
    seite.get_by_label("Hintergrund ohne Netz").select_option(label="ohne Hintergrundkarte")
    seite.get_by_role("button", name="Auftrag anlegen").click()
    karte = seite.locator(".auftrag-karten > li").filter(has_text=TITEL)
    karte.get_by_role("button", name="Paket packen").click()
    expect(karte).to_contain_text("Paket bereit", timeout=60000)
    karte.get_by_role("button", name="Auf dieses Gerät laden …").click()
    seite.get_by_role("button", name="Laden", exact=True).click()
    expect(seite.get_by_text(f"„{TITEL}“ ist auf diesem Gerät")).to_be_visible(timeout=60000)
    seite.get_by_role("button", name=f"Paket {TITEL} öffnen").click()
    expect(seite.get_by_role("heading", name=TITEL)).to_be_visible(timeout=20000)

    seite.get_by_role("button", name=VERTRAG, exact=True).click()
    detail = seite.locator(".detail")
    detail.get_by_role("button", name="Notiz …").click()
    seite.get_by_label("Notiz zum Vertrag *").fill("Pächter bittet um Rückruf (E2E)")
    seite.get_by_role("button", name="Notiz speichern").click()
    detail.get_by_role("checkbox", name="Grenzsteine (E2E)").check()
    detail.get_by_role("button", name="Zur Liste").click()

    seite.get_by_role("button", name="Feststellung …").click()
    form = seite.locator("form.erfassen")
    form.get_by_label("Kategorie").select_option("Schaden")
    form.get_by_label("Was wurde festgestellt? *").fill("Wildschaden am Südrand (E2E)")
    form.get_by_label("Vertrag").select_option(label=VERTRAG)
    with open("/tmp/foto.png", "wb") as f:
        f.write(png(800, 600))
    form.locator("input[type=file]").set_input_files("/tmp/foto.png")
    expect(form.get_by_role("img", name="Foto 1")).to_be_visible(timeout=15000)
    form.get_by_role("button", name="Auf dem Gerät speichern").click()
    expect(seite.get_by_text("Feststellung auf dem Gerät gespeichert.")).to_be_visible(timeout=10000)

    seite.get_by_role("button", name="Fläche vorschlagen …").click()
    x0, y0, x1, y1 = innen
    seite.evaluate("(a) => window.__pachtKarte.getView().fit(a)", [x0 - 60, y0 - 60, x1 + 60, y1 + 60])
    seite.wait_for_timeout(800)
    for x, y in ((x0, y0), (x1, y0), (x1, y1)):
        seite.mouse.click(*pixel(seite, x, y))
        seite.wait_for_timeout(250)
    seite.mouse.dblclick(*pixel(seite, x0, y1))
    expect(seite.get_by_text(re.compile(r"Gezeichnet: [\d.]+ m²"))).to_be_visible(timeout=10000)
    seite.get_by_label("Vertrag", exact=True).select_option(label=VERTRAG)
    seite.get_by_label("Los", exact=True).select_option(label=los_name)
    seite.get_by_label("Bemerkung").fill("Randstreifen nicht bewirtschaftet (E2E)")
    seite.get_by_role("button", name="Auf dem Gerät speichern").click()
    expect(seite.get_by_text("4 Erfassung(en) noch nicht übertragen")).to_be_visible(timeout=10000)

    seite.get_by_role("button", name="Jetzt übertragen").click()
    expect(seite.get_by_text("4 Erfassung(en) übertragen – das Büro übernimmt sie.")).to_be_visible(timeout=30000)
    expect(seite.get_by_text("0 Erfassung(en) noch nicht übertragen")).to_be_visible()
    seite.get_by_role("button", name="Paket schließen").click()
    k.close()


def buero(browser, los_id):
    k = browser.new_context(viewport={"width": 1440, "height": 1000}, locale="de-DE")
    seite = k.new_page()
    anmelden(seite, "m.muster", "")
    kasten = seite.locator("section.ordner-kasten").filter(has=seite.get_by_role("heading", name="Außendienst", exact=True))
    expect(kasten).to_contain_text("3 neue Erfassung(en)", timeout=20000)
    kasten.get_by_role("button", name="Zum Eingang").click()
    expect(seite.get_by_role("heading", name="Eingang aus dem Außendienst")).to_be_visible(timeout=10000)
    axe(seite, "Eingang")

    # Feststellung → Vorgangsakte, Foto an den Vertrag
    seite.get_by_role("button", name=re.compile(r"^Feststellung \(Schaden\)")).click()
    detail = seite.locator(".eingang-detail")
    expect(detail.get_by_role("heading", name="Feststellung (Schaden)")).to_be_focused()
    expect(detail.get_by_role("img", name=re.compile("^Foto 1"))).to_be_visible(timeout=10000)
    detail.get_by_label("Foto 1 auch an den Vertrag").check()
    expect(detail.get_by_label(re.compile("Vorgangsakte"))).to_be_checked()
    axe(seite, "Erfassung im Eingang")
    detail.get_by_role("button", name="Übernehmen").click()
    expect(detail).to_contain_text("Vermerk in der Vorgangsakte, 1 Foto(s) am Vertrag", timeout=10000)

    # Notiz verwerfen – Grund ist Pflicht
    seite.get_by_role("button", name=re.compile(r"^Notiz")).click()
    detail.get_by_role("button", name="Verwerfen …").click()
    detail.get_by_role("button", name="Verwerfen", exact=True).click()
    expect(detail.get_by_role("alert")).to_contain_text("Grund")
    detail.get_by_label("Grund für das Verwerfen *").fill("Rückruf schon erledigt")
    detail.get_by_role("button", name="Verwerfen", exact=True).click()
    expect(detail).to_contain_text("Verworfen", timeout=10000)

    # Flächenvorschlag → Bearbeitung des Loses (Entwurf, Grund vorbelegt) → speichern → zurück, übernommen
    seite.get_by_role("button", name=re.compile(r"^Flächenvorschlag")).click()
    detail.get_by_role("button", name=re.compile(r"^Umriss von .* bearbeiten …")).click()
    expect(seite.get_by_role("heading", name="Pachtfläche bearbeiten")).to_be_visible(timeout=15000)
    expect(seite.get_by_label(re.compile("Grund"))).to_have_value(re.compile("^Außendienst"))
    speichern = seite.get_by_role("button", name=re.compile(r"^Speichern \("))
    try:
        expect(speichern).to_be_enabled(timeout=15000)
    except AssertionError:
        print("Meldungen:", seite.locator(".hinweis, .warnung, [role=alert]").all_inner_texts())
        print("Los:", sql("""SELECT id, los_bezeichnung, ST_AsText(geom), aktiv FROM pacht.pacht_flaeche WHERE id = %s;""", los_id))
        print("Vorschlag:", sql("SELECT ST_AsText(geom) FROM pacht.aussendienst_erfassung WHERE art = 'flaeche';"))
        print("Andere Lose darauf:", sql("""SELECT o.id, o.los_bezeichnung, round(ST_Area(ST_Intersection(o.geom, l.geom))::numeric)
            FROM pacht.pacht_flaeche o, pacht.pacht_flaeche l WHERE l.id = %s AND o.id <> l.id AND o.aktiv
            AND ST_Intersects(o.geom, l.geom) AND ST_Area(ST_Intersection(o.geom, l.geom)) > 1;""", los_id))
        raise
    vorher = float(sql("SELECT flaeche_gis_m2 FROM pacht.pacht_flaeche WHERE id = %s;", los_id)[0][0])
    speichern.click()
    expect(seite).to_have_url(re.compile(rf"/{M}/aussendienst/eingang/\d+$"), timeout=15000)
    expect(seite.locator(".eingang-detail")).to_contain_text("Übernommen", timeout=10000)
    nachher = float(sql("SELECT flaeche_gis_m2 FROM pacht.pacht_flaeche WHERE id = %s;", los_id)[0][0])
    assert nachher < vorher, (vorher, nachher)
    expect(seite.get_by_text("0 Erfassung(en) zu bearbeiten")).to_be_visible()
    k.close()


def fachadmin(browser):
    k = browser.new_context(viewport={"width": 1280, "height": 900}, locale="de-DE")
    seite = k.new_page()
    anmelden(seite, "v.verwaltung", "aussendienst")
    nav = seite.get_by_role("navigation", name="Außendienst")
    expect(nav.get_by_role("link")).to_have_count(1, timeout=20000)
    expect(nav.get_by_role("link", name="Eingang")).to_have_attribute("aria-current", "page")
    k.close()


# ein Los eines aktiven Vertrags (bevorzugt PV-2024-001), dessen Umriss sich nachjustieren lässt – einteilig, ohne
# Aussparung, Flurstücken zugeordnet – und das das um 10 % verkleinerte Rechteck enthält. Frühere Tests der Kette
# (Excel-Import, Aufteilen …) ändern die Lose der Demoverträge; Lose, die es überdecken, ruhen für den Test (sonst
# ist beim Nachjustieren keine Fläche frei).
[(vid, VERTRAG, los_id, los_name, x0, y0, x1, y1)] = sql(
    """WITH l AS (SELECT pf.id, pf.vertrag_id, v.vertragsnummer, pf.los_bezeichnung, pf.geom, ST_XMin(pf.geom) AS x0,
                        ST_YMin(pf.geom) AS y0, ST_XMax(pf.geom) AS x1, ST_YMax(pf.geom) AS y1
                 FROM pacht.pacht_flaeche pf JOIN pacht.vertrag v ON v.id = pf.vertrag_id
                 WHERE v.status = 'AKTIV' AND pf.aktiv
                   AND ST_NumGeometries(pf.geom) = 1 AND ST_NumInteriorRings(ST_GeometryN(pf.geom, 1)) = 0
                   AND EXISTS (SELECT 1 FROM pacht.pacht_flurstueck_ref r WHERE r.pacht_flaeche_id = pf.id
                               AND r.status_zuordnung = 'AKTIV'))
       SELECT vertrag_id, vertragsnummer, id, los_bezeichnung, x0, y0, x1, y1 FROM l
       WHERE ST_Contains(geom, ST_MakeEnvelope(x0 + (x1 - x0) * 0.1, y0 + (y1 - y0) * 0.1, x1 - (x1 - x0) * 0.1,
                                               y1 - (y1 - y0) * 0.1, 25832))
       ORDER BY vertragsnummer <> 'PV-2024-001', id LIMIT 1;""")
RUHEN = [i for (i,) in sql("""SELECT o.id FROM pacht.pacht_flaeche o, pacht.pacht_flaeche l WHERE l.id = %s
                                AND o.id <> l.id AND o.aktiv AND ST_Intersects(o.geom, l.geom)
                                AND ST_Area(ST_Intersection(o.geom, l.geom)) > 1;""", los_id)]
if RUHEN:
    sql("UPDATE pacht.pacht_flaeche SET aktiv = FALSE WHERE id = ANY(%s);", RUHEN)
dx, dy = (x1 - x0) * 0.1, (y1 - y0) * 0.1
INNEN = (x0 + dx, y0 + dy, x1 - dx, y1 - dy)
[(aufgabe,)] = sql("INSERT INTO pacht.aufgabe (titel, vertrag_id, bezug) VALUES ('Grenzbegang (E2E)', %s, 'OHNE') RETURNING id;", vid)
[(objekt,)] = sql("INSERT INTO pacht.aufgabe_objekt (aufgabe_id, vertrag_id, bezeichnung) VALUES (%s, %s, 'Grenzsteine (E2E)') "
                  "RETURNING id;", aufgabe, vid)
sql("INSERT INTO pacht.einstellung (schluessel, wert) VALUES ('aussendienst.sicherheit', 'mdm') "
    "ON CONFLICT (schluessel) DO UPDATE SET wert = 'mdm';")
try:
    with sync_playwright() as pw:
        b = pw.chromium.launch()
        aussendienst(b, los_name, INNEN)
        assert sql("SELECT erledigt, erledigt_von FROM pacht.aufgabe_objekt WHERE id = %s;", objekt)[0][0] is True
        buero(b, los_id)
        fachadmin(b)
        b.close()
    assert sql("SELECT count(*) FROM pacht.dokument WHERE vertrag_id = %s AND titel LIKE 'Foto Außendienst%%';", vid)[0][0] == 1
    aktionen = [a for (a,) in sql("SELECT aktion FROM pacht.vorgang_aktion WHERE aktion LIKE 'AUSSENDIENST%%';")]
    assert aktionen.count("AUSSENDIENST_ERFASST") == 4 and "AUSSENDIENST_VERMERK" in aktionen, aktionen
    assert sql("SELECT count(*) FROM pacht.fn_vorgang_pruefen();")[0][0] == 0
finally:
    sql("DELETE FROM pacht.einstellung WHERE schluessel = 'aussendienst.sicherheit';")
    sql("DELETE FROM pacht.aussendienst_auftrag WHERE titel = %s;", TITEL)
    sql("DELETE FROM pacht.aufgabe WHERE id = %s;", aufgabe)
    if RUHEN:
        sql("UPDATE pacht.pacht_flaeche SET aktiv = TRUE WHERE id = ANY(%s);", RUHEN)
print("Abgleich und Übernahme im Browser: ok")
