// Hilfe (Phase 1.8, #290): Handbuch als Web-Seite mit Suche (Bereich „Hilfe“, Adresse /{mandant}/hilfe[/{abschnitt}])
// und Kontexthilfe je Bereich bzw. Unterseite als nicht-modales Seitenpanel (F1 oder „?“ im Kopf).
import { useEffect, useMemo, useRef, useState } from 'react';
// Handbuch: Kapitel 3 der Dokumentation im Kern (Submodul kern/)
import text from '../../../kern/docs/03-web-bedienung.md?raw';
import { abschnitte, klartext, Markdown, type Abschnitt } from './markdown';
import { Schliessen } from '../symbole';
import { useFokusZurueck } from '../fokus';
import { Ueber, WasIstNeu } from './Ueber';

export const HANDBUCH: Abschnitt[] = abschnitte(text);

/** Abschnitt zur Kontexthilfe je Bereich. */
export const KONTEXT: Record<string, string> = {
  start: 'start', vertraege: 'vertraege', paechter: 'paechter', flurstuecke: 'flurstuecke', aufgaben: 'aufgaben',
  auswertungen: 'auswertungen', verwaltung: 'verwaltung', hilfe: 'start', aussendienst: 'aussendienst',
};

/** Genauerer Abschnitt nach der Unterseite (#313): Formular, Reiter Vertragstext, Lageplan, Dokumente, Vorgang, Journal. */
const UNTERSEITE: [string, string][] = [
  ['pachtflaeche-neu', 'pachtflaechen'], ['pachtflaeche', 'pachtflaechen'], ['pachtflaechen-aktion', 'pachtflaechen'], ['aufteilen', 'aufteilen'], ['pruefen', 'gliederung-pruefen'], ['fortfuehrungen', 'fortfuehrungen'], ['abfrage', 'raeumliche-abfrage'], ['paket', 'paechter-paket'], ['bearbeiten', 'bearbeiten'], ['neu', 'bearbeiten'], ['vertragstext', 'vertragstext'], ['lageplan', 'lageplan'], ['kartenkopie', 'kartenkopie'], ['serien-lageplaene', 'serien-lageplaene'], ['dokumente', 'dokumente'],
  ['vorgang', 'vorgaenge'], ['journal', 'vorgaenge'], ['zugriffe', 'vorgaenge'],
];
/** Unterseiten der Auswertungen (#374) */
const AUSWERTUNG: Record<string, string> = { bericht: 'statistikbericht', eigene: 'eigene-auswertungen',
  karte: 'kartenthemen' };

export function kontextAbschnitt(bereich: string, rest: string[] = []): string {
  if (bereich === 'verwaltung' && ['sicherung', 'excel-import', 'alkis-import', 'ansichten'].includes(rest[0])) return rest[0];
  if (bereich === 'auswertungen' && AUSWERTUNG[rest[0]]) return AUSWERTUNG[rest[0]];
  if (bereich !== 'verwaltung') {
    const treffer = UNTERSEITE.find(([teil]) => rest.includes(teil));
    if (treffer) return treffer[1];
  }
  return KONTEXT[bereich] ?? 'start';
}

function normal(s: string): string {
  return s.toLowerCase().replace(/ä/g, 'ae').replace(/ö/g, 'oe').replace(/ü/g, 'ue').replace(/ß/g, 'ss');
}

type Treffer = { a: Abschnitt; punkte: number; auszug: string };

function suchen(anfrage: string): Treffer[] {
  const woerter = normal(anfrage).split(/\s+/).filter((w) => w.length >= 2);
  if (!woerter.length) return [];
  return HANDBUCH.map((a) => {
    const t = klartext(a.text);
    const n = normal(t);
    const titel = normal(a.titel);
    if (!woerter.every((w) => n.includes(w) || titel.includes(w))) return null;
    const punkte = woerter.reduce((s, w) => s + (titel.includes(w) ? 5 : 0) + n.split(w).length - 1, 0);
    const pos = Math.max(0, n.indexOf(woerter[0]) - 60);
    const auszug = (pos > 0 ? '… ' : '') + t.slice(pos, pos + 180) + (pos + 180 < t.length ? ' …' : '');
    return { a, punkte, auszug };
  }).filter((x): x is Treffer => x !== null).sort((x, y) => y.punkte - x.punkte);
}

/** Seiten neben dem Handbuch (#409) */
const SEITEN: { id: string; titel: string }[] = [{ id: 'neu', titel: 'Was ist neu' },
  { id: 'ueber', titel: 'Über die Pachtverwaltung' }];

export function HilfeBereich({ mandant, rest, navigiere }: { mandant: string; rest: string[];
  navigiere: (rest: string[]) => void }) {
  const seite = SEITEN.find((s) => s.id === rest[0]);
  const aktiv = HANDBUCH.find((a) => a.id === rest[0]) ?? HANDBUCH[0];
  const [anfrage, setAnfrage] = useState('');
  const treffer = useMemo(() => suchen(anfrage), [anfrage]);
  const inhalt = useRef<HTMLElement>(null);

  useEffect(() => {
    if (rest[0]) inhalt.current?.focus();
  }, [rest]);

  return (
    <div className="hilfe">
      <nav className="hilfe-navigation" aria-label="Handbuch">
        <h1>Hilfe</h1>
        <input type="search" value={anfrage} onChange={(e) => setAnfrage(e.target.value)} placeholder="Im Handbuch suchen"
          aria-label="Im Handbuch suchen" aria-controls={anfrage.trim().length >= 2 ? 'hilfe-treffer' : undefined} />
        {anfrage.trim().length >= 2 ? (
          <div id="hilfe-treffer" aria-live="polite">
            <p className="leise">{treffer.length ? `${treffer.length} Abschnitte gefunden` : 'Nichts gefunden.'}</p>
            <ul className="hilfe-treffer">{treffer.map((t) => (
              <li key={t.a.id}><button onClick={() => { navigiere([t.a.id]); setAnfrage(''); }}>
                <strong>{t.a.titel}</strong><span className="leise">{t.auszug}</span></button></li>))}</ul>
          </div>
        ) : (
          <ol className="hilfe-inhalt">{HANDBUCH.map((a) => (
            <li key={a.id}><button aria-current={!seite && a.id === aktiv.id ? 'page' : undefined}
              className={!seite && a.id === aktiv.id ? 'aktiv' : ''} onClick={() => navigiere([a.id])}>{a.titel}</button></li>))}</ol>
        )}
        <ul className="hilfe-inhalt hilfe-seiten">{SEITEN.map((s) => (
          <li key={s.id}><button aria-current={seite?.id === s.id ? 'page' : undefined}
            className={seite?.id === s.id ? 'aktiv' : ''} onClick={() => navigiere([s.id])}>{s.titel}</button></li>))}</ul>
      </nav>
      <article ref={inhalt} className="hilfe-text" tabIndex={-1} aria-labelledby="hilfe-titel">
        <h2 id="hilfe-titel">{seite ? seite.titel : aktiv.titel}</h2>
        {seite?.id === 'ueber' ? <Ueber mandant={mandant} zuAbschnitt={(id) => navigiere([id])} />
          : seite?.id === 'neu' ? <WasIstNeu zuAbschnitt={(id) => navigiere([id])} />
            : <Markdown text={aktiv.text} verweis={(id) => navigiere([id])} />}
      </article>
    </div>
  );
}

/** Kontexthilfe: nicht-modales Seitenpanel mit dem Abschnitt zum aktuellen Bereich. */
export function KontextHilfe({ bereich, rest = [], schliessen, imHandbuch }: { bereich: string; rest?: string[];
  schliessen: () => void; imHandbuch: (id: string) => void }) {
  const ziel = kontextAbschnitt(bereich, rest);
  const [id, setId] = useState(ziel);
  useEffect(() => setId(ziel), [ziel]);
  const a = HANDBUCH.find((x) => x.id === id) ?? HANDBUCH[0];
  const panel = useRef<HTMLElement>(null);
  useFokusZurueck();  // vor dem eigenen Fokus: merkt sich den Auslöser (Hilfe-Knopf oder F1-Stelle, #361)
  useEffect(() => { panel.current?.focus(); }, []);
  return (
    <aside ref={panel} className="kontexthilfe" aria-labelledby="kontexthilfe-titel" tabIndex={-1}
      onKeyDown={(e) => { if (e.key === 'Escape') { e.stopPropagation(); schliessen(); } }}>
      <div className="kontexthilfe-kopf">
        <h2 id="kontexthilfe-titel">Hilfe: {a.titel}</h2>
        <button className="leise-knopf" onClick={schliessen} aria-label="Hilfe schließen"><Schliessen /></button>
      </div>
      <div className="kontexthilfe-text">
        <Markdown text={a.text} verweis={setId} />
      </div>
      <button className="leise-knopf" onClick={() => imHandbuch(a.id)}>Im Handbuch öffnen</button>
    </aside>
  );
}
