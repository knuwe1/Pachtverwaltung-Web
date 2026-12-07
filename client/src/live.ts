// Live-Aktualisierung (#289): ein Ereignisstrom je Kommune (/aenderungen), verteilt an die Bereiche. Bricht der
// Strom ab, wird neu verbunden (Wartezeit wächst bis 30 s) und danach einmal „neu_laden“ gemeldet.
import { useEffect, useRef, useState } from 'react';
import { ereignisse } from './anmeldung';

export type Objekt = { art: 'VERTRAG' | 'PAECHTER' | 'FLURSTUECK'; schluessel: string; bezeichnung: string | null };
export type LiveEreignis =
  | { art: 'aenderung'; objekte: Objekt[]; akteur?: string; quelle?: string; viele?: boolean }
  | { art: 'neu_laden' };
/** „wird gerade bearbeitet“ (#302): alle 30 s erneuert, aktiv=false beim Schließen */
export type Bearbeitung = { art: 'bearbeitung'; objekt: { art: string; schluessel: string };
  person: { kennung: string; name: string }; aktiv: boolean };

type Hoerer = (e: LiveEreignis) => void;
const hoerer = new Set<Hoerer>();
const bearbeitungsHoerer = new Set<(e: Bearbeitung) => void>();

/** Ende des Stroms mit Ablauf des Tokens (Web #18): sofort mit frischem Token neu verbinden */
type Erneuern = { art: 'erneuern' };

function verteilen(e: LiveEreignis | Bearbeitung) {
  if (e.art === 'bearbeitung') {
    bearbeitungsHoerer.forEach((h) => { try { h(e); } catch { /* weiter */ } });
    return;
  }
  hoerer.forEach((h) => { try { h(e); } catch { /* ein fehlerhafter Hörer stört die anderen nicht */ } });
}

/** Verbindung für die Kommune halten; liefert eine Funktion zum Beenden. */
export function verbinden(mandant: string): () => void {
  const abbruch = new AbortController();
  (async () => {
    let warten = 1000;
    let erstes = true;
    let erneuern = false;
    const empfangen = (e: LiveEreignis | Bearbeitung | Erneuern) => {
      if (e.art === 'erneuern') erneuern = true;
      else verteilen(e);
    };
    while (!abbruch.signal.aborted) {
      const beginn = Date.now();
      try {
        if (!erstes) verteilen({ art: 'neu_laden' });
        erstes = false;
        erneuern = false;
        await ereignisse<LiveEreignis | Bearbeitung | Erneuern>(mandant, '/aenderungen', empfangen, abbruch.signal);
      } catch { /* getrennt – unten neu verbinden */ }
      if (abbruch.signal.aborted) return;
      if (erneuern) { erstes = true; warten = 1000; continue; }  // geplantes Ende: ohne Pause und ohne Neuladen
      if (Date.now() - beginn > 60000) warten = 1000;  // lief eine Weile stabil
      await new Promise((r) => window.setTimeout(r, warten));
      warten = Math.min(warten * 2, 30000);
    }
  })();
  return () => abbruch.abort();
}

/** Trifft die Meldung ein Objekt? `neu_laden` und Sammelmeldungen („viele“) treffen immer. */
export function betrifft(e: LiveEreignis, art?: Objekt['art'], schluessel?: string): boolean {
  if (e.art === 'neu_laden' || e.viele) return true;
  return e.objekte.some((o) => (!art || o.art === art) && (schluessel === undefined || o.schluessel === schluessel));
}

/** Hörer für die Lebensdauer der Komponente; der Rückruf darf sich ändern, ohne neu anzumelden. Mehrere Meldungen
 *  kurz hintereinander (z. B. ein Speichern mit vielen Einträgen) lösen nur einen Aufruf aus. */
export function useLive(rueckruf: (e: LiveEreignis) => void, verzoegerung = 400): void {
  const ref = useRef(rueckruf);
  ref.current = rueckruf;
  useEffect(() => {
    let zeit = 0;
    let gesammelt: LiveEreignis | null = null;
    const h: Hoerer = (e) => {
      gesammelt = !gesammelt ? e : e.art === 'neu_laden' || gesammelt.art === 'neu_laden' ? { art: 'neu_laden' }
        : { ...gesammelt, objekte: [...gesammelt.objekte, ...e.objekte], viele: gesammelt.viele || e.viele,
            akteur: e.akteur ?? gesammelt.akteur, quelle: e.quelle ?? gesammelt.quelle };
      window.clearTimeout(zeit);
      zeit = window.setTimeout(() => { const g = gesammelt; gesammelt = null; if (g) ref.current(g); }, verzoegerung);
    };
    hoerer.add(h);
    return () => { hoerer.delete(h); window.clearTimeout(zeit); };
  }, [verzoegerung]);
}

/** Kurzer Text für den Hinweis „Aktualisiert“. */
export function wer(e: LiveEreignis): string {
  if (e.art === 'neu_laden') return 'Verbindung wiederhergestellt – Daten neu geladen';
  const von = [e.akteur, e.quelle && `(${e.quelle})`].filter(Boolean).join(' ');
  return `Soeben geändert${von ? ` von ${von}` : ''}`;
}

/** Wer bearbeitet dieses Objekt gerade (außer mir)? Einträge verfallen nach 75 s ohne Erneuerung. */
export function useBearbeiter(art: string, schluessel: string | undefined, ich: string): string[] {
  const [namen, setNamen] = useState<string[]>([]);
  useEffect(() => {
    if (!schluessel) { setNamen([]); return; }
    const zuletzt = new Map<string, { name: string; bis: number }>();
    const aktualisieren = () => {
      const jetzt = Date.now();
      zuletzt.forEach((v, k) => { if (v.bis < jetzt) zuletzt.delete(k); });
      setNamen([...zuletzt.values()].map((v) => v.name));
    };
    const h = (e: Bearbeitung) => {
      if (e.objekt.art !== art || e.objekt.schluessel !== schluessel || e.person.kennung === ich) return;
      if (e.aktiv) zuletzt.set(e.person.kennung, { name: e.person.name || e.person.kennung, bis: Date.now() + 75000 });
      else zuletzt.delete(e.person.kennung);
      aktualisieren();
    };
    bearbeitungsHoerer.add(h);
    const t = window.setInterval(aktualisieren, 15000);
    return () => { bearbeitungsHoerer.delete(h); window.clearInterval(t); };
  }, [art, schluessel, ich]);
  return namen;
}
