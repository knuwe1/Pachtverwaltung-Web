// Anmeldung über OpenID Connect mit PKCE (#270). Nur Standard-OIDC – der Anmeldedienst ist austauschbar.
// Je Kommune ein eigener Anmeldebereich; die Angaben dazu liefert die API (/api/m/{mandant}/anmeldung).
import { User, UserManager, WebStorageStateStore } from 'oidc-client-ts';

export const RUECKKEHR = '/anmeldung-rueckkehr';
const MERKER = 'pacht.anmeldung.mandant';
const manager = new Map<string, UserManager>();

async function holeManager(mandant: string): Promise<UserManager> {
  const vorhanden = manager.get(mandant);
  if (vorhanden) return vorhanden;
  const r = await fetch(`/api/m/${mandant}/anmeldung`);
  if (!r.ok) throw new Error('Anmeldedienst nicht erreichbar');
  const { authority, client_id } = await r.json();
  const m = new UserManager({
    authority,
    client_id,
    redirect_uri: window.location.origin + RUECKKEHR,
    post_logout_redirect_uri: `${window.location.origin}/${mandant}`,
    response_type: 'code',
    scope: 'openid profile',
    automaticSilentRenew: true,
    userStore: new WebStorageStateStore({ store: window.sessionStorage }),
  });
  manager.set(mandant, m);
  return m;
}

/** Angemeldete Person der Kommune oder null (abgelaufen bzw. nie angemeldet). */
export async function angemeldet(mandant: string): Promise<User | null> {
  const user = await (await holeManager(mandant)).getUser();
  return user && !user.expired ? user : null;
}

/** Zur Anmeldung weiterleiten; danach geht es an derselben Stelle weiter. */
export async function anmelden(mandant: string): Promise<void> {
  sessionStorage.setItem(MERKER, mandant);
  await (await holeManager(mandant)).signinRedirect({ state: { pfad: window.location.pathname } });
}

/** Rückkehr vom Anmeldedienst verarbeiten; liefert die Adresse, an der es weitergeht. */
export async function rueckkehr(): Promise<string> {
  const mandant = sessionStorage.getItem(MERKER);
  if (!mandant) return '/';
  const user = await (await holeManager(mandant)).signinRedirectCallback();
  const pfad = (user.state as { pfad?: string } | undefined)?.pfad;
  return pfad && pfad !== RUECKKEHR ? pfad : `/${mandant}`;
}

export async function abmelden(mandant: string): Promise<void> {
  await (await holeManager(mandant)).signoutRedirect();
}

/** Zugriffstoken für eigene Abrufe (z. B. Kartenkacheln); leitet bei Bedarf zur Anmeldung. */
export async function token(mandant: string): Promise<string> {
  const user = await angemeldet(mandant);
  if (!user) {
    await anmelden(mandant);
    throw new Error('Anmeldung erforderlich');
  }
  return user.access_token;
}

/** Anfrage an die API mit Zugriffstoken; bei 401 neu anmelden. */
export async function api<T>(mandant: string, pfad: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  headers.set('Authorization', `Bearer ${await token(mandant)}`);
  if (init.body) headers.set('Content-Type', 'application/json');
  const r = await fetch(`/api/m/${mandant}${pfad}`, { ...init, headers });
  if (r.status === 401) {
    await anmelden(mandant);
    throw new Error('Anmeldung erforderlich');
  }
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail ?? `Fehler ${r.status}`);
  return r.json();
}

/** Datei mit Zugriffstoken holen (Dokumente, CSV); der Name kommt aus Content-Disposition. */
export async function datei(mandant: string, pfad: string, rumpf?: unknown): Promise<{ blob: Blob; name: string;
  inline: boolean; hinweise: string[] }> {
  // mit `rumpf`: POST mit JSON (z. B. Kartenkopie, deren Auswahl nicht in die Adresse passt)
  const r = await fetch(`/api/m/${mandant}${pfad}`, rumpf === undefined
    ? { headers: { Authorization: `Bearer ${await token(mandant)}` } }
    : { method: 'POST', body: JSON.stringify(rumpf),
      headers: { Authorization: `Bearer ${await token(mandant)}`, 'Content-Type': 'application/json' } });
  if (r.status === 401) {
    await anmelden(mandant);
    throw new Error('Anmeldung erforderlich');
  }
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail ?? `Fehler ${r.status}`);
  const cd = r.headers.get('Content-Disposition') ?? '';
  const utf8 = /filename\*=UTF-8''([^;]+)/i.exec(cd);
  const einfach = /filename="([^"]+)"/i.exec(cd);
  const name = utf8 ? decodeURIComponent(utf8[1]) : einfach ? einfach[1] : 'download';
  // Hinweise des Servers, z. B. „Kartendienst antwortet nicht“ beim Lageplan (#340)
  const hinweis = decodeURIComponent(r.headers.get('X-Pacht-Hinweis') ?? '');
  return { blob: await r.blob(), name, inline: cd.toLowerCase().startsWith('inline'),
    hinweise: hinweis ? hinweis.split('\n') : [] };
}

/** Blob als Datei speichern (Herunterladen im Browser). */
export function speichern(blob: Blob, name: string): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 10000);
}

/** Server-Sent Events mit Zugriffstoken lesen (EventSource kann keine Kopfzeilen senden). */
export async function ereignisse<T>(mandant: string, pfad: string, beiEreignis: (daten: T) => void,
                                    signal?: AbortSignal): Promise<void> {
  const r = await fetch(`/api/m/${mandant}${pfad}`, {
    headers: { Authorization: `Bearer ${await token(mandant)}`, Accept: 'text/event-stream' }, signal,
  });
  if (!r.ok || !r.body) throw new Error(`Fehler ${r.status}`);
  const leser = r.body.pipeThrough(new TextDecoderStream()).getReader();
  let puffer = '';
  for (;;) {
    const { value, done } = await leser.read();
    if (done) return;
    puffer += value;
    let ende: number;
    while ((ende = puffer.indexOf('\n\n')) >= 0) {
      const block = puffer.slice(0, ende);
      puffer = puffer.slice(ende + 2);
      const daten = block.split('\n').filter((z) => z.startsWith('data: ')).map((z) => z.slice(6)).join('\n');
      if (daten) beiEreignis(JSON.parse(daten) as T);
    }
  }
}

/** Verlauf eines Auftrags verfolgen, bis er beendet ist. Der Server beendet den Strom spätestens mit dem Ablauf des
 *  Tokens (Web #18); dann wird mit frischem Token neu verbunden. Kommt nach dem Verbinden nichts mehr (Auftrag weg),
 *  endet die Verfolgung. */
export async function auftragVerfolgen<T extends { status: string }>(mandant: string, id: number,
                                                                     beiStand: (a: T) => void,
                                                                     signal?: AbortSignal): Promise<void> {
  const ende = ['fertig', 'fehler', 'abgebrochen'];
  for (let runde = 0; runde < 200; runde++) {
    let letzter: T | null = null;
    await ereignisse<T>(mandant, `/auftraege/${id}/verlauf`, (a) => { letzter = a; beiStand(a); }, signal);
    const stand = letzter as T | null;
    if (signal?.aborted || !stand || ende.includes(stand.status)) return;
  }
}
