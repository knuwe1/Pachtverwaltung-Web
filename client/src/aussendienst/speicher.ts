// Speicher der Außendienst-Pakete auf dem Gerät (#398): IndexedDB, jeder Teil einzeln mit AES-GCM verschlüsselt.
// Sicherheit je Kommune:
// - „pin“ (ohne Geräteverwaltung, Standard): Der Schlüssel des Pakets ist mit einem aus der PIN abgeleiteten Schlüssel
//   (PBKDF2, SHA-256) verpackt; ohne PIN ist das Paket nicht lesbar. Nach MAX_FEHLVERSUCHE falschen PINs wird es gelöscht.
// - „mdm“ (mit Geräteverwaltung): Das Gerät ist verschlüsselt; der Schlüssel liegt als nicht exportierbarer CryptoKey
//   in der IndexedDB, eine PIN entfällt.
// Erfassungen (#399: Feststellungen, Flächenvorschläge, abgehakte Aufgaben, Notizen) und Fotos liegen ebenso
// verschlüsselt in eigenen Speichern. Läuft ein Paket ab, wird sein Inhalt gelöscht; nicht übertragene Erfassungen
// bleiben bis zum Abgleich, höchstens ERFASSUNG_FRIST_TAGE. Widerruf und zu viele falsche PINs löschen alles.

export type Sicherheit = 'pin' | 'mdm';
export type PaketMeta = {
  id: number; mandant: string; titel: string; termin: string | null; zustaendig: string; stand: string;
  gueltig_bis: string; groesse: number; sicherheit: Sicherheit; vollstaendig: boolean; geladen_am: string;
  inhalt?: { vertraege: number; kacheln: number; dokumente: number; km2: number };
  fehlversuche: number;
  /** abgelaufen: Inhalt gelöscht, nur noch Erfassungen bis zum Abgleich */
  abgelaufen?: boolean;
  /** pin: Salz, IV und verpackter Schlüssel; mdm: der Schlüssel selbst */
  salz?: Uint8Array; iv?: Uint8Array; verpackt?: ArrayBuffer; schluessel?: CryptoKey;
};
type Teil = { paket: number; name: string; typ: string; iv: Uint8Array; daten: ArrayBuffer };

export const MAX_FEHLVERSUCHE = 5;
export const ERFASSUNG_FRIST_TAGE = 30;
export const MIN_PIN = 6;
/** Mindestlänge, wenn die Kommune nichts eingestellt hat (#16) */
export const PIN_STANDARD = 12;
const DB_NAME = 'pacht-aussendienst';
const ITERATIONEN = 310_000;

function oeffneDb(): Promise<IDBDatabase> {
  return new Promise((ok, fehler) => {
    const r = indexedDB.open(DB_NAME, 2);
    r.onupgradeneeded = () => {
      const db = r.result;
      if (!db.objectStoreNames.contains('pakete')) db.createObjectStore('pakete', { keyPath: 'id' });
      if (!db.objectStoreNames.contains('teile')) db.createObjectStore('teile', { keyPath: ['paket', 'name'] });
      // #399: Erfassungen und Fotos je Paket (Schlüssel [paket, id])
      if (!db.objectStoreNames.contains('erfassungen')) db.createObjectStore('erfassungen', { keyPath: ['paket', 'id'] });
      if (!db.objectStoreNames.contains('fotos')) db.createObjectStore('fotos', { keyPath: ['paket', 'id'] });
    };
    r.onsuccess = () => ok(r.result);
    r.onerror = () => fehler(r.error ?? new Error('Der Speicher des Geräts ist nicht verfügbar.'));
  });
}

function anfrage<T>(r: IDBRequest<T>): Promise<T> {
  return new Promise((ok, fehler) => { r.onsuccess = () => ok(r.result); r.onerror = () => fehler(r.error); });
}

async function mitSpeicher<T>(stores: string[], modus: IDBTransactionMode, f: (t: IDBTransaction) => Promise<T>): Promise<T> {
  const db = await oeffneDb();
  try {
    const t = db.transaction(stores, modus);
    const fertig = new Promise<void>((ok, fehler) => { t.oncomplete = () => ok(); t.onerror = () => fehler(t.error);
      t.onabort = () => fehler(t.error ?? new Error('Speichern abgebrochen – ist der Speicher des Geräts voll?')); });
    const erg = await f(t);
    await fertig;
    return erg;
  } finally {
    db.close();
  }
}

export async function pakete(): Promise<PaketMeta[]> {
  try {
    const liste = await mitSpeicher(['pakete'], 'readonly', (t) => anfrage(t.objectStore('pakete').getAll() as IDBRequest<PaketMeta[]>));
    return liste.sort((a, b) => a.geladen_am.localeCompare(b.geladen_am));
  } catch {
    return [];
  }
}

export async function paket(id: number): Promise<PaketMeta | undefined> {
  return mitSpeicher(['pakete'], 'readonly', (t) => anfrage(t.objectStore('pakete').get(id) as IDBRequest<PaketMeta | undefined>));
}

async function metaSchreiben(m: PaketMeta): Promise<void> {
  await mitSpeicher(['pakete'], 'readwrite', (t) => anfrage(t.objectStore('pakete').put(m)).then(() => undefined));
}

const bereich = (id: number) => IDBKeyRange.bound([id, ''], [id, '\uffff']);

/** Paket mit allem löschen – auch nicht übertragene Erfassungen (Widerruf, falsche PINs, von Hand). */
export async function loeschen(id: number): Promise<void> {
  await mitSpeicher(['pakete', 'teile', 'erfassungen', 'fotos'], 'readwrite', async (t) => {
    t.objectStore('pakete').delete(id);
    for (const s of ['teile', 'erfassungen', 'fotos']) t.objectStore(s).delete(bereich(id));
  });
}

/** Nur den Inhalt des Pakets löschen (Ablauf); Erfassungen und Fotos bleiben bis zum Abgleich. */
async function inhaltLoeschen(m: PaketMeta): Promise<void> {
  await mitSpeicher(['pakete', 'teile'], 'readwrite', async (t) => {
    t.objectStore('teile').delete(bereich(m.id));
    t.objectStore('pakete').put({ ...m, abgelaufen: true });
  });
}

export async function anzahlErfassungen(id: number): Promise<number> {
  return mitSpeicher(['erfassungen'], 'readonly', (t) => anfrage(t.objectStore('erfassungen').count(bereich(id))));
}

// --- Schlüssel ----------------------------------------------------------------------------------------------
async function pinSchluessel(pin: string, salz: Uint8Array): Promise<CryptoKey> {
  const roh = await crypto.subtle.importKey('raw', new TextEncoder().encode(pin), 'PBKDF2', false, ['deriveKey']);
  return crypto.subtle.deriveKey({ name: 'PBKDF2', salt: salz, iterations: ITERATIONEN, hash: 'SHA-256' }, roh,
    { name: 'AES-GCM', length: 256 }, false, ['wrapKey', 'unwrapKey']);
}

export function pinPruefen(pin: string, wiederholung?: string, mindestens = MIN_PIN): string {
  const min = Math.max(MIN_PIN, mindestens);
  if (!/^\d+$/.test(pin)) return 'Die PIN besteht nur aus Ziffern.';
  if (pin.length < min) return `Die PIN braucht mindestens ${min} Ziffern.`;
  if (/^(\d)\1+$/.test(pin) || '0123456789012345'.includes(pin) || '9876543210987654'.includes(pin)) {
    return 'Bitte keine einfache Folge wie 111111 oder 123456.';
  }
  if (wiederholung !== undefined && pin !== wiederholung) return 'Die beiden PINs stimmen nicht überein.';
  return '';
}

/** Neues Paket anlegen (noch unvollständig); liefert den Schlüssel zum Verschlüsseln der Teile. */
export async function anlegen(m: Omit<PaketMeta, 'salz' | 'iv' | 'verpackt' | 'schluessel' | 'fehlversuche' | 'vollstaendig'>,
  pin: string | null): Promise<CryptoKey> {
  const meta: PaketMeta = { ...m, fehlversuche: 0, vollstaendig: false };
  let schluessel: CryptoKey;
  if (m.sicherheit === 'pin') {
    if (!pin || pinPruefen(pin)) throw new Error('Bitte eine gültige PIN angeben.');
    schluessel = await crypto.subtle.generateKey({ name: 'AES-GCM', length: 256 }, true, ['encrypt', 'decrypt']);
    meta.salz = crypto.getRandomValues(new Uint8Array(16));
    meta.iv = crypto.getRandomValues(new Uint8Array(12));
    meta.verpackt = await crypto.subtle.wrapKey('raw', schluessel, await pinSchluessel(pin, meta.salz),
      { name: 'AES-GCM', iv: meta.iv });
  } else {
    schluessel = await crypto.subtle.generateKey({ name: 'AES-GCM', length: 256 }, false, ['encrypt', 'decrypt']);
    meta.schluessel = schluessel;
  }
  await loeschen(m.id);  // ein früherer, abgebrochener Versuch
  await metaSchreiben(meta);
  return schluessel;
}

export async function teileSpeichern(id: number, schluessel: CryptoKey, saetze: { name: string; typ: string; daten: Uint8Array }[]) {
  const teile: Teil[] = [];
  for (const s of saetze) {
    const iv = crypto.getRandomValues(new Uint8Array(12));
    teile.push({ paket: id, name: s.name, typ: s.typ, iv,
      daten: await crypto.subtle.encrypt({ name: 'AES-GCM', iv }, schluessel, s.daten) });
  }
  await mitSpeicher(['teile'], 'readwrite', async (t) => { for (const x of teile) t.objectStore('teile').put(x); });
}

export async function abschliessen(id: number, inhalt: PaketMeta['inhalt']): Promise<void> {
  const m = await paket(id);
  if (m) await metaSchreiben({ ...m, vollstaendig: true, inhalt });
}

export type Oeffnen = { schluessel: CryptoKey; nurErfassungen?: boolean } | { fehler: string; geloescht?: boolean };

/** Paket öffnen: Ablauf prüfen, Schlüssel mit der PIN entpacken; falsche PINs zählen, nach MAX_FEHLVERSUCHE löschen.
 * Abgelaufen mit nicht übertragenen Erfassungen: nur noch die Erfassungen (`nurErfassungen`), bis zum Abgleich. */
export async function oeffnen(id: number, pin: string | null): Promise<Oeffnen> {
  const m = await paket(id);
  if (!m || !m.vollstaendig) return { fehler: 'Das Paket ist nicht (mehr) auf diesem Gerät.' };
  let nurErfassungen = false;
  if (m.abgelaufen || Date.now() > Date.parse(m.gueltig_bis)) {
    if (!await anzahlErfassungen(id)) {
      await loeschen(id);
      return { fehler: 'Das Paket ist abgelaufen und wurde gelöscht. Bitte im Büro ein neues packen.', geloescht: true };
    }
    if (!m.abgelaufen) await inhaltLoeschen(m);
    nurErfassungen = true;
  }
  if (m.sicherheit === 'mdm') return m.schluessel ? { schluessel: m.schluessel, nurErfassungen } : { fehler: 'Der Schlüssel fehlt.' };
  const aktuell = (await paket(id))!;
  try {
    const schluessel = await crypto.subtle.unwrapKey('raw', aktuell.verpackt!, await pinSchluessel(pin ?? '', aktuell.salz!),
      { name: 'AES-GCM', iv: aktuell.iv! }, { name: 'AES-GCM' }, false, ['encrypt', 'decrypt']);
    if (aktuell.fehlversuche) await metaSchreiben({ ...aktuell, fehlversuche: 0 });
    return { schluessel, nurErfassungen };
  } catch {
    const n = aktuell.fehlversuche + 1;
    if (n >= MAX_FEHLVERSUCHE) {
      await loeschen(id);
      return { fehler: `${n}-mal eine falsche PIN – das Paket wurde zum Schutz der Daten gelöscht.`, geloescht: true };
    }
    await metaSchreiben({ ...aktuell, fehlversuche: n });
    return { fehler: `Die PIN stimmt nicht. Noch ${MAX_FEHLVERSUCHE - n} Versuch(e), dann wird das Paket gelöscht.` };
  }
}

export async function teilLesen(id: number, name: string, schluessel: CryptoKey): Promise<{ typ: string; daten: ArrayBuffer } | null> {
  const t = await mitSpeicher(['teile'], 'readonly', (tx) => anfrage(tx.objectStore('teile').get([id, name]) as IDBRequest<Teil | undefined>));
  if (!t) return null;
  return { typ: t.typ, daten: await crypto.subtle.decrypt({ name: 'AES-GCM', iv: t.iv }, schluessel, t.daten) };
}

export async function jsonLesen<T>(id: number, name: string, schluessel: CryptoKey): Promise<T | null> {
  const t = await teilLesen(id, name, schluessel);
  return t ? JSON.parse(new TextDecoder().decode(t.daten)) as T : null;
}

/** Abgelaufene Pakete löschen – mit nicht übertragenen Erfassungen nur den Inhalt, bis zur Frist; liefert die Titel. */
export async function abgelaufeneLoeschen(): Promise<string[]> {
  const weg: string[] = [];
  for (const m of await pakete()) {
    const ab = Date.parse(m.gueltig_bis);
    if (!m.vollstaendig && Date.now() - Date.parse(m.geladen_am) > 86_400_000) {
      await loeschen(m.id);
    } else if (Date.now() > ab) {
      if (await anzahlErfassungen(m.id) && Date.now() < ab + ERFASSUNG_FRIST_TAGE * 86_400_000) {
        if (!m.abgelaufen) await inhaltLoeschen(m);
        continue;
      }
      await loeschen(m.id);
      weg.push(m.titel);
    }
  }
  return weg;
}

// --- Erfassungen und Fotos (#399) ---------------------------------------------------------------------------
export type Foto = { id: string; aufgenommen_am: string; punkt: [number, number] | null; groesse: number; typ: string };
export type Erfassung = {
  id: string; art: 'feststellung' | 'flaeche' | 'aufgabe_objekt' | 'aufgabe' | 'notiz';
  erstellt_am: string; geaendert_am: string; text: string; kategorie?: string;
  vertrag_id?: number | null; los_id?: number | null; gml_id?: string | null;
  aufgabe_id?: number | null; objekt_id?: number | null; erledigt?: boolean;
  punkt?: [number, number] | null; genauigkeit?: number | null;
  geometrie?: { type: string; coordinates: unknown } | null; flaeche_m2?: number | null;
  /** Flächenvorschlag: Umriss des Loses zum Stand des Pakets (für den Vergleich im Büro, #400) */
  geometrie_paket?: { type: string; coordinates: unknown } | null;
  fotos: Foto[];
};
type Verschluesselt = { paket: number; id: string; iv: Uint8Array; daten: ArrayBuffer; typ?: string };

async function verschluesseln(schluessel: CryptoKey, daten: BufferSource) {
  const iv = crypto.getRandomValues(new Uint8Array(12));
  return { iv, daten: await crypto.subtle.encrypt({ name: 'AES-GCM', iv }, schluessel, daten) };
}

export async function erfassungSpeichern(paketId: number, schluessel: CryptoKey, e: Erfassung): Promise<void> {
  const v = await verschluesseln(schluessel, new TextEncoder().encode(JSON.stringify(e)));
  await mitSpeicher(['erfassungen'], 'readwrite', async (t) => { t.objectStore('erfassungen').put({ paket: paketId, id: e.id, ...v }); });
}

export async function erfassungen(paketId: number, schluessel: CryptoKey): Promise<Erfassung[]> {
  const roh = await mitSpeicher(['erfassungen'], 'readonly',
    (t) => anfrage(t.objectStore('erfassungen').getAll(bereich(paketId)) as IDBRequest<Verschluesselt[]>));
  const liste = await Promise.all(roh.map(async (x) => JSON.parse(new TextDecoder().decode(
    await crypto.subtle.decrypt({ name: 'AES-GCM', iv: x.iv }, schluessel, x.daten))) as Erfassung));
  return liste.sort((a, b) => a.erstellt_am.localeCompare(b.erstellt_am));
}

/** Erfassung mit ihren Fotos löschen. */
export async function erfassungLoeschen(paketId: number, e: Erfassung): Promise<void> {
  await mitSpeicher(['erfassungen', 'fotos'], 'readwrite', async (t) => {
    t.objectStore('erfassungen').delete([paketId, e.id]);
    for (const f of e.fotos) t.objectStore('fotos').delete([paketId, f.id]);
  });
}

export async function fotoSpeichern(paketId: number, schluessel: CryptoKey, id: string, bild: Blob): Promise<void> {
  const v = await verschluesseln(schluessel, await bild.arrayBuffer());
  await mitSpeicher(['fotos'], 'readwrite', async (t) => { t.objectStore('fotos').put({ paket: paketId, id, typ: bild.type, ...v }); });
}

export async function fotoLoeschen(paketId: number, id: string): Promise<void> {
  await mitSpeicher(['fotos'], 'readwrite', async (t) => { t.objectStore('fotos').delete([paketId, id]); });
}

export async function fotoLesen(paketId: number, id: string, schluessel: CryptoKey): Promise<Blob | null> {
  const x = await mitSpeicher(['fotos'], 'readonly', (t) => anfrage(t.objectStore('fotos').get([paketId, id]) as IDBRequest<Verschluesselt | undefined>));
  if (!x) return null;
  return new Blob([await crypto.subtle.decrypt({ name: 'AES-GCM', iv: x.iv }, schluessel, x.daten)], { type: x.typ || 'image/jpeg' });
}
