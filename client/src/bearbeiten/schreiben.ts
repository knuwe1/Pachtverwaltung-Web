// Speichern mit Konfliktschutz und Begründung (#302): PATCH mit Version, Änderungen und Stand beim Laden („basis“).
// 409 → Konflikt (Felder mit beiden Werten), 422 mit begruendung_noetig → Begründung erfragen.
import { anmelden, token } from '../anmeldung';

export type Werte = Record<string, unknown>;
export type KonfliktFeld = { feld: string; ihr_wert: unknown; basis: unknown; aktuell: unknown };

export class KonfliktFehler extends Error {
  constructor(public version: string, public konflikte: KonfliktFeld[], public aktuell: Werte) {
    super('Der Datensatz wurde inzwischen von jemand anderem geändert.');
  }
}
export class BegruendungFehler extends Error {
  constructor(message: string, public aktionText: string | null) { super(message); }
}

export type Ergebnis<T> = { version: string; geaendert: string[] } & T;

export async function schreiben<T>(mandant: string, pfad: string, methode: 'PATCH' | 'POST' | 'PUT' | 'DELETE',
  daten: unknown, optionen: { grund?: string; geschaeftsvorfall?: number } = {}): Promise<T> {
  const headers = new Headers({ Authorization: `Bearer ${await token(mandant)}`, 'Content-Type': 'application/json' });
  // Kopfzeilen erlauben nur ISO-8859-1 – die Begründung geht URL-kodiert
  if (optionen.grund?.trim()) headers.set('X-Pacht-Begruendung', encodeURIComponent(optionen.grund.trim()));
  if (optionen.geschaeftsvorfall) headers.set('X-Pacht-Geschaeftsvorfall', String(optionen.geschaeftsvorfall));
  const r = await fetch(`/api/m/${mandant}${pfad}`, { method: methode, headers,
    body: daten === undefined ? undefined : JSON.stringify(daten) });
  if (r.status === 401) { await anmelden(mandant); throw new Error('Anmeldung erforderlich'); }
  const antwort = await r.json().catch(() => ({}));
  if (r.status === 409 && antwort.konflikt) throw new KonfliktFehler(antwort.version, antwort.konflikte, antwort.aktuell);
  if (r.status === 422 && antwort.begruendung_noetig) throw new BegruendungFehler(antwort.detail, antwort.aktion_text);
  if (!r.ok) throw new Error(antwort.detail ?? `Fehler ${r.status}`);
  return antwort as T;
}

/** Datei hochladen: Inhalt als Anfrage-Rumpf, Angaben in der Adresse (#308). */
export async function hochladen<T>(mandant: string, pfad: string, datei: Blob, angaben: Record<string, string>): Promise<T> {
  const r = await fetch(`/api/m/${mandant}${pfad}?${new URLSearchParams(angaben)}`, { method: 'POST', body: datei,
    headers: { Authorization: `Bearer ${await token(mandant)}`, 'Content-Type': datei.type || 'application/octet-stream' } });
  if (r.status === 401) { await anmelden(mandant); throw new Error('Anmeldung erforderlich'); }
  const antwort = await r.json().catch(() => ({}));
  if (r.status === 413 && !antwort.detail) throw new Error('Die Datei ist zu groß für den Server.');
  if (!r.ok) throw new Error(antwort.detail ?? `Fehler ${r.status}`);
  return antwort as T;
}
