// Außendienst-Paket auf das Gerät laden (#398): Blöcke nacheinander holen, Datensätze lesen, verschlüsselt speichern,
// dem Server „erhalten“ melden (er löscht seine Kopie). Dazu die App-Hülle für den Start ohne Netz sichern und
// dauerhaften Speicher anfordern. Online prüft `abgleichen`, ob Pakete widerrufen oder abgelaufen sind.
import { api, token } from '../anmeldung';
import { schreiben } from '../bearbeiten/schreiben';
import { PaketLeser } from './paketformat';
import * as speicher from './speicher';

export type PaketInfo = { id: number; auftrag_id: number; titel: string; status: string; groesse: number; bloecke: number;
  gueltig_bis: string; stand: string };
type Kopf = { paket_id: number; auftrag: { titel: string; termin: string | null; zustaendig_name: string };
  stand: string; gueltig_bis: string; sicherheit: speicher.Sicherheit };

/** Name des Geräts für die Liste im Büro (ohne Personenbezug): Plattform und Browser. */
export function geraetName(): string {
  const ua = navigator.userAgent;
  const system = /iPad/.test(ua) || (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1) ? 'iPad'
    : /Android/.test(ua) ? 'Android' : /Windows/.test(ua) ? 'Windows' : /Linux/.test(ua) ? 'Linux' : 'Gerät';
  const browser = /Edg\//.test(ua) ? 'Edge' : /Chrome\//.test(ua) ? 'Chrome' : /Safari\//.test(ua) ? 'Safari' : 'Browser';
  return `${system}, ${browser}`;
}

/** Programmdateien der Anwendung für den Start ohne Netz in den Zwischenspeicher des Service Workers legen. */
export async function huelleSichern(): Promise<void> {
  if (!('caches' in window)) return;
  const urls = new Set<string>(['/index.html', '/manifest.webmanifest', '/icons/symbol-192.png']);
  document.querySelectorAll<HTMLScriptElement>('script[src]').forEach((s) => urls.add(new URL(s.src).pathname));
  document.querySelectorAll<HTMLLinkElement>('link[rel=stylesheet][href], link[rel=modulepreload][href]')
    .forEach((l) => urls.add(new URL(l.href).pathname));
  for (const e of performance.getEntriesByType('resource')) {
    const p = new URL(e.name).pathname;
    if (new URL(e.name).origin === location.origin && (p.startsWith('/assets/') || p.startsWith('/icons/'))) urls.add(p);
  }
  try {
    const c = await caches.open('pacht-huelle-v1');
    await Promise.all([...urls].map((u) => c.add(u).catch(() => undefined)));
  } catch { /* ohne Zwischenspeicher startet die App ohne Netz nicht – das Paket bleibt trotzdem erhalten */ }
}

export type Fortschritt = (geladen: number, gesamt: number, text: string) => void;

export async function aufsGeraet(mandant: string, paketId: number, pin: string | null, maxPakete: number,
  fortschritt: Fortschritt): Promise<speicher.PaketMeta> {
  const vorhanden = (await speicher.pakete()).filter((p) => p.id !== paketId && p.vollstaendig);
  if (vorhanden.length >= maxPakete) {
    throw new Error(`Auf diesem Gerät sind schon ${vorhanden.length} Pakete – höchstens ${maxPakete}. Bitte zuerst eins löschen.`);
  }
  const info = await api<PaketInfo>(mandant, `/aussendienst/pakete/${paketId}`);
  if (navigator.storage?.estimate) {
    const s = await navigator.storage.estimate().catch(() => null);
    if (s?.quota && s.usage !== undefined && s.quota - s.usage < info.groesse * 1.2) {
      throw new Error('Auf diesem Gerät ist nicht genug Speicher für das Paket frei.');
    }
  }
  await navigator.storage?.persist?.().catch(() => false);
  const leser = new PaketLeser();
  let schluessel: CryptoKey | null = null;
  let kopf: Kopf | null = null;
  let index: { inhalt: speicher.PaketMeta['inhalt'] } | null = null;
  const warten: { name: string; typ: string; daten: Uint8Array }[] = [];
  let geladen = 0;
  for (let nr = 0; nr < info.bloecke; nr++) {
    const r = await fetch(`/api/m/${mandant}/aussendienst/pakete/${paketId}/bloecke/${nr}`,
      { headers: { Authorization: `Bearer ${await token(mandant)}` } });
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail ?? `Herunterladen fehlgeschlagen (${r.status}).`);
    const block = new Uint8Array(await r.arrayBuffer());
    geladen += block.length;
    for (const s of leser.weiter(block)) {
      if (s.name === 'kopf.json') {
        kopf = JSON.parse(new TextDecoder().decode(s.daten)) as Kopf;
        if (kopf.paket_id !== paketId) throw new Error('Das Paket passt nicht zum Auftrag.');
        schluessel = await speicher.anlegen({ id: paketId, mandant, titel: kopf.auftrag.titel, termin: kopf.auftrag.termin,
          zustaendig: kopf.auftrag.zustaendig_name, stand: kopf.stand, gueltig_bis: kopf.gueltig_bis, groesse: info.groesse,
          sicherheit: kopf.sicherheit, geladen_am: new Date().toISOString() }, pin);
      }
      if (s.name === 'index.json') index = JSON.parse(new TextDecoder().decode(s.daten));
      warten.push(s);
    }
    if (!schluessel) throw new Error('Das Paket beginnt nicht mit seinem Kopf.');
    await speicher.teileSpeichern(paketId, schluessel, warten.splice(0));
    fortschritt(geladen, info.groesse, `${Math.round(100 * geladen / info.groesse)} % geladen`);
  }
  if (!leser.fertig || !kopf) {
    await speicher.loeschen(paketId);
    throw new Error('Das Paket ist unvollständig angekommen – bitte noch einmal laden.');
  }
  await speicher.abschliessen(paketId, index?.inhalt);
  await huelleSichern();
  await schreiben(mandant, `/aussendienst/pakete/${paketId}/erhalten`, 'POST', { geraet: geraetName() });
  return (await speicher.paket(paketId))!;
}

/** Online: widerrufene und abgelaufene Pakete dieser Kommune vom Gerät löschen; liefert eine Meldung oder ''. */
export async function abgleichen(mandant: string): Promise<string> {
  const weg = await speicher.abgelaufeneLoeschen();
  const eigene = (await speicher.pakete()).filter((p) => p.mandant === mandant);
  if (eigene.length) {
    const st = await api<Record<string, string>>(mandant, '/aussendienst/pakete/status', { method: 'POST',
      body: JSON.stringify({ ids: eigene.map((p) => p.id) }) }).catch(() => null);
    for (const p of eigene) {
      if (st && st[String(p.id)] && st[String(p.id)] !== 'gueltig') {
        await speicher.loeschen(p.id);
        weg.push(p.titel);
      }
    }
  }
  return weg.length ? `Gelöscht, weil abgelaufen oder widerrufen: ${weg.join(', ')}.` : '';
}

export type Uebertragung = { uebertragen: number; hinweise: string[]; fehler: string };

/** Erfassungen eines geöffneten Pakets zum Server übertragen (#400): je Erfassung erst die Angaben, dann die Fotos;
 * was der Server bestätigt hat, löscht das Gerät. Wiederholbar – der Server erkennt Doppeltes an der Kennung. */
export async function uebertragen(mandant: string, paketId: number, schluessel: CryptoKey,
  fortschritt?: (i: number, n: number) => void): Promise<Uebertragung> {
  const liste = await speicher.erfassungen(paketId, schluessel);
  const erg: Uebertragung = { uebertragen: 0, hinweise: [], fehler: '' };
  const geraet = geraetName();
  try {
    for (const [i, e] of liste.entries()) {
      fortschritt?.(i, liste.length);
      const r = await api<{ status: string; hinweis?: string | null }>(mandant, `/aussendienst/pakete/${paketId}/erfassungen`,
        { method: 'POST', body: JSON.stringify({ erfassung: e, geraet }) });
      if (r.hinweis) erg.hinweise.push(r.hinweis);
      for (const f of e.fotos) {
        const bild = await speicher.fotoLesen(paketId, f.id, schluessel);
        if (!bild) continue;
        const q = new URLSearchParams({ aufgenommen_am: f.aufgenommen_am,
          ...(f.punkt ? { x: f.punkt[0].toFixed(2), y: f.punkt[1].toFixed(2) } : {}) });
        const rf = await fetch(`/api/m/${mandant}/aussendienst/erfassungen/${e.id}/fotos/${f.id}?${q}`, { method: 'PUT',
          body: bild, headers: { Authorization: `Bearer ${await token(mandant)}`, 'Content-Type': bild.type || 'image/jpeg' } });
        if (!rf.ok) throw new Error((await rf.json().catch(() => ({}))).detail ?? `Foto nicht übertragen (${rf.status}).`);
      }
      await speicher.erfassungLoeschen(paketId, e);
      erg.uebertragen += 1;
    }
    fortschritt?.(liste.length, liste.length);
  } catch (e) {
    erg.fehler = e instanceof TypeError ? 'Keine Verbindung zum Server – die Erfassungen bleiben auf dem Gerät.'
      : (e as Error).message;
  }
  return erg;
}

/** Text zum Ergebnis einer Übertragung (leer, wenn es nichts zu sagen gibt). */
export function uebertragungText(u: Uebertragung): string {
  return [u.uebertragen ? `${u.uebertragen} Erfassung(en) übertragen – das Büro übernimmt sie.` : '',
    ...u.hinweise.map((h) => `Hinweis: ${h}`), u.fehler].filter(Boolean).join(' ');
}
