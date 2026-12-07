// Rahmen nach dem Bedienkonzept (Konzept Kap. 11): Bereiche links, globale Suche oben, Inhalt rechts.
// Adressen wie im Konzept: /{mandant}/{bereich}, z. B. /musterstadt/vertraege (#269).
// Anmeldung über den Anmeldedienst der Kommune (#270).
import { useEffect, useState, useRef } from 'react';
import { RUECKKEHR, abmelden, anmelden, angemeldet, api, rueckkehr } from './anmeldung';
import { Auftraege } from './Auftraege';
import { GlobaleSuche } from './GlobaleSuche';
import { VertraegeBereich } from './vertraege/VertraegeBereich';
import { PaechterBereich } from './paechter/PaechterBereich';
import { FlurstueckeBereich } from './flurstuecke/FlurstueckeBereich';
import { AufgabenBereich, Arbeitskorb } from './aufgaben/AufgabenBereich';
import { FortfuehrungenKasten } from './flurstuecke/Fortfuehrungen';
import { AuswertungenBereich, KennzahlLeiste } from './auswertungen/AuswertungenBereich';
import type { ObjektArt } from './vorgang/VorgangAkte';
import { verbinden } from './live';
import { HilfeBereich, KontextHilfe } from './hilfe/Hilfe';
import { VerwaltungBereich } from './verwaltung/VerwaltungBereich';
import { IntegritaetKasten } from './vorgang/Integritaet';
import { RechteKontext } from './rechte';
import { verlassenErlaubt } from './ungespeichert';
import { Ausklappen, BEREICH, Einklappen } from './symbole';
import { AussendienstBereich } from './aussendienst/AussendienstBereich';
import { OhneNetz } from './aussendienst/OhneNetz';
import { EingangKasten } from './aussendienst/EingangSeite';
import { pakete as geraetPakete } from './aussendienst/speicher';
import { useScrollbereiche } from './scrollbereich';

const BEREICHE = [
  { id: 'start', name: 'Start' },
  { id: 'vertraege', name: 'Verträge' },
  { id: 'paechter', name: 'Pächter' },
  { id: 'flurstuecke', name: 'Flurstücke & Karte' },
  { id: 'aussendienst', name: 'Außendienst' },
  { id: 'aufgaben', name: 'Aufgaben' },
  { id: 'auswertungen', name: 'Auswertungen' },
  { id: 'verwaltung', name: 'Verwaltung' },
  { id: 'hilfe', name: 'Hilfe' },
] as const;
type BereichId = (typeof BEREICHE)[number]['id'];

const ROLLEN: Record<string, string> = {
  auskunft: 'Auskunft',
  sachbearbeitung: 'Sachbearbeitung',
  aussendienst: 'Außendienst',
  fachadministration: 'Fachadministration',
  mandantenadministration: 'Mandantenadministration',
  pruefung: 'Prüfung und Revision',
};

type Mandant = { kennung: string; name: string };
type Ich = { kennung: string; name: string; rollen: string[]; rechte: string[] };
type MandantZustand = { schema: boolean };

type Ort = { mandant: string; bereich: BereichId; rest: string[] };

/** Adresse: /{mandant}/{bereich}/{rest …}, z. B. /musterstadt/vertraege/PV-2024-001/pachtflaechen */
function adresse(): Ort {
  const [, mandant = '', teil = '', ...rest] = window.location.pathname.split('/');
  const bereich = (BEREICHE.find((b) => b.id === teil)?.id ?? 'start') as BereichId;
  return { mandant, bereich, rest: rest.filter(Boolean).map(decodeURIComponent) };
}

function gehe(mandant: string, bereich: BereichId, ersetzen = false, rest: string[] = []) {
  const ziel = `/${mandant}` + (bereich === 'start' ? '' : `/${bereich}`) + rest.map((r) => `/${encodeURIComponent(r)}`).join('');
  if (ziel === window.location.pathname) return;
  if (ersetzen) window.history.replaceState(null, '', ziel);
  else window.history.pushState(null, '', ziel);
}

export function App() {
  const [ort, setOrt] = useState(adresse);
  const [mandanten, setMandanten] = useState<Mandant[] | null>(null);
  const [ich, setIch] = useState<Ich | null>(null);
  const [zustand, setZustand] = useState<MandantZustand | null>(null);
  const [fehler, setFehler] = useState('');
  const [ohneNetz, setOhneNetz] = useState(false);

  // Zurück/Vor im Browser: bei ungespeicherten Änderungen nachfragen; sonst die Adresse wiederherstellen (#359)
  const letzteAdresse = useRef(window.location.pathname);
  useEffect(() => { letzteAdresse.current = window.location.pathname; }, [ort]);
  useEffect(() => {
    const zurueck = () => {
      if (!verlassenErlaubt()) { window.history.pushState(null, '', letzteAdresse.current); return; }
      setOrt(adresse());
    };
    window.addEventListener('popstate', zurueck);
    return () => window.removeEventListener('popstate', zurueck);
  }, []);

  // Start: Rückkehr von der Anmeldung verarbeiten, Mandanten laden, ggf. ersten Mandanten wählen
  useEffect(() => {
    (async () => {
      if (window.location.pathname === RUECKKEHR) {
        window.history.replaceState(null, '', await rueckkehr());
        setOrt(adresse());
      }
      let r: Response;
      try {
        r = await fetch('/api/mandanten');
      } catch (e) {
        // kein Netz (#398): mit Außendienst-Paketen auf dem Gerät nur diese zeigen
        if ((await geraetPakete()).some((p) => p.vollstaendig)) { setOhneNetz(true); return; }
        throw e;
      }
      if (!r.ok) {
        if (r.status >= 500 && (await geraetPakete()).some((p) => p.vollstaendig)) { setOhneNetz(true); return; }
        throw new Error('Server nicht erreichbar');
      }
      const liste: Mandant[] = await r.json();
      setMandanten(liste);
      const jetzt = adresse();
      if (liste.length && !liste.some((m) => m.kennung === jetzt.mandant)) {
        // Start ohne Kommune (z. B. die installierte App, #397): zuletzt genutzte Kommune, sonst die erste
        let zuletzt = '';
        try { zuletzt = window.localStorage.getItem('pacht.mandant') ?? ''; } catch { /* ohne Speicher */ }
        const wahl = liste.find((m) => m.kennung === zuletzt) ?? liste[0];
        gehe(wahl.kennung, jetzt.bereich, true);
        setOrt({ mandant: wahl.kennung, bereich: jetzt.bereich, rest: [] });
      }
    })().catch((e: Error) => setFehler(e.message));
  }, []);

  // je Kommune: angemeldet? sonst zur Anmeldung; danach Person und Zustand laden
  useEffect(() => {
    if (!ort.mandant || !mandanten?.some((m) => m.kennung === ort.mandant)) return;
    try { window.localStorage.setItem('pacht.mandant', ort.mandant); } catch { /* ohne Speicher */ }
    setIch(null);
    setZustand(null);
    (async () => {
      if (!(await angemeldet(ort.mandant))) {
        await anmelden(ort.mandant);
        return;
      }
      const person = await api<Ich>(ort.mandant, '/ich');
      setIch(person);
      if (person.rechte.includes('lesen')) setZustand(await api<MandantZustand>(ort.mandant, '/bereit'));
    })().catch((e: Error) => setFehler(e.message));
  }, [ort.mandant, mandanten]);

  // Live-Aktualisierung: ein Ereignisstrom je Kommune, solange die Person lesen darf (#289)
  const darfLesen = Boolean(ich?.rechte.includes('lesen'));
  useEffect(() => (darfLesen && ort.mandant ? verbinden(ort.mandant) : undefined), [ort.mandant, darfLesen]);

  // jeder Wechsel innerhalb der Anwendung fragt bei ungespeicherten Änderungen nach (#359)
  const wechsle = (bereich: BereichId) => {
    if (!verlassenErlaubt()) return;
    gehe(ort.mandant, bereich);
    setOrt({ ...ort, bereich, rest: [] });
  };
  const wechsleMandant = (mandant: string) => {
    if (!verlassenErlaubt()) return;
    gehe(mandant, ort.bereich);
    setOrt({ ...ort, mandant, rest: [] });
  };
  /** In einen anderen Bereich mit Unteradresse springen (z. B. aus der Karte zum Vertrag). */
  const springe = (bereich: BereichId, rest: string[]) => {
    if (!verlassenErlaubt()) return;
    gehe(ort.mandant, bereich, false, rest);
    setOrt({ ...ort, bereich, rest });
  };
  /** Unteradresse im Bereich setzen (z. B. Vertrag und Reiter); `ersetzen` für Zwischenschritte ohne Verlauf. */
  const navigiere = (rest: string[], ersetzen = false) => {
    if (!verlassenErlaubt()) return;
    gehe(ort.mandant, ort.bereich, ersetzen, rest);
    setOrt({ ...ort, rest });
  };
  /** Sprung zu einem Objekt aus einer Vorgangsakte (Vertrag über die Nummer, Pächter über die ID, Flurstück gml_id). */
  const oeffne = (art: ObjektArt, schluessel: string, bezeichnung: string) =>
    art === 'VERTRAG' ? springe('vertraege', [bezeichnung])
      : art === 'PAECHTER' ? springe('paechter', [schluessel]) : springe('flurstuecke', [schluessel]);
  const aktuell = BEREICHE.find((b) => b.id === ort.bereich)!;
  const name = mandanten?.find((m) => m.kennung === ort.mandant)?.name;

  // Seitentitel je Bereich (WCAG 2.4.2), z. B. „Verträge – PV-2024-001 – Pachtverwaltung“
  useEffect(() => {
    document.title = [aktuell.id === 'start' ? '' : aktuell.name, ort.rest[0] ?? '', 'Pachtverwaltung']
      .filter(Boolean).join(' – ');
  }, [aktuell, ort.rest]);

  useScrollbereiche();
  // Seitenleiste eingeklappt (Tablet, große Karte) – nur eine Bequemlichkeit je Browser, darf fehlen (#363)
  const [eingeklappt, setEingeklappt] = useState(() => {
    try { return window.localStorage.getItem('pacht.seitenleiste') === 'eingeklappt'; } catch { return false; }
  });
  const schalteEingeklappt = (wert: boolean) => {
    setEingeklappt(wert);
    try { window.localStorage.setItem('pacht.seitenleiste', wert ? 'eingeklappt' : 'offen'); } catch { /* ohne Speicher */ }
  };

  // Kontexthilfe: F1 blendet sie ein und aus
  const [hilfeOffen, setHilfeOffen] = useState(false);
  useEffect(() => {
    const taste = (e: KeyboardEvent) => {
      if (e.key === 'F1') { e.preventDefault(); setHilfeOffen((o) => !o); }
    };
    window.addEventListener('keydown', taste);
    return () => window.removeEventListener('keydown', taste);
  }, []);

  if (ohneNetz) return <OhneNetz erneut={() => window.location.reload()} />;
  if (!ich) {
    return (
      <div className="warten" aria-live="polite">
        {fehler ? <p className="warnung" role="alert">{fehler}</p> : <p>Anmeldung wird vorbereitet …</p>}
      </div>
    );
  }

  return (
    <div className={`rahmen${hilfeOffen ? ' mit-hilfe' : ''}${eingeklappt ? ' eingeklappt' : ''}`}>
      <a className="zum-inhalt" href="#inhalt"
        onClick={(e) => { e.preventDefault(); document.getElementById('inhalt')?.focus(); }}>Zum Inhalt springen</a>
      <header className="kopf">
        <span className="marke">Pachtverwaltung{name && mandanten?.length === 1 ? ` · ${name}` : ''}</span>
        {mandanten && mandanten.length > 1 && (
          <select aria-label="Kommune" value={ort.mandant} onChange={(ev) => wechsleMandant(ev.target.value)}>
            {mandanten.map((m) => <option key={m.kennung} value={m.kennung}>{m.name}</option>)}
          </select>
        )}
        {ich.rechte.includes('lesen') && (
          <GlobaleSuche mandant={ort.mandant} springe={(z) => springe(z.bereich, z.rest)} />)}
        <span className="benutzer">{ich.name}</span>
        <button className="leise-knopf hilfe-knopf" aria-expanded={hilfeOffen} aria-controls="kontexthilfe"
          onClick={() => setHilfeOffen(!hilfeOffen)} title="Hilfe zu dieser Seite (F1)">
          <span aria-hidden="true">?</span><span className="sr-only">Hilfe zu dieser Seite (F1)</span></button>
        <button className="leise-knopf" onClick={() => abmelden(ort.mandant)}>Abmelden</button>
      </header>
      <nav className="bereiche" aria-label="Bereiche">
        {BEREICHE.filter((b) => b.id !== 'aussendienst' || ich.rechte.includes('aussendienst') || ich.rechte.includes('bearbeiten')).map((b) => {
          const Symbol = BEREICH[b.id];
          // echte Links (#361): öffnen auch in neuem Tab; ein normaler Klick wechselt ohne Neuladen
          return (
            <a key={b.id} className="bereich-link" href={`/${ort.mandant}${b.id === 'start' ? '' : `/${b.id}`}`}
              aria-current={b.id === ort.bereich ? 'page' : undefined} title={b.name}
              onClick={(e) => {
                if (e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
                e.preventDefault();
                wechsle(b.id);
              }}>
              {Symbol && <Symbol groesse={18} />}<span className={eingeklappt ? 'sr-only' : undefined}>{b.name}</span>
            </a>);
        })}
        <button type="button" className="leise-knopf einklappen" aria-expanded={!eingeklappt}
          onClick={() => schalteEingeklappt(!eingeklappt)}
          title={eingeklappt ? 'Seitenleiste ausklappen' : undefined}>
          {eingeklappt ? <Ausklappen groesse={18} /> : <Einklappen groesse={18} />}
          <span className={eingeklappt ? 'sr-only' : undefined}>Seitenleiste {eingeklappt ? 'ausklappen' : 'einklappen'}</span>
        </button>
      </nav>
      <RechteKontext.Provider value={ich.rechte}>
      <main className="inhalt" id="inhalt" tabIndex={-1}>
        {!['vertraege', 'paechter', 'flurstuecke', 'aussendienst', 'aufgaben', 'auswertungen', 'verwaltung', 'hilfe'].includes(ort.bereich) && <h1>{aktuell.name}</h1>}
        {fehler && <p className="warnung" role="alert">{fehler}</p>}
        {ort.bereich === 'start' ? (
          <section aria-live="polite">
            <h2>Zustand</h2>
            <dl>
              <dt>Kommune</dt><dd>{name}</dd>
              <dt>Angemeldet als</dt><dd>{ich.name} ({ich.kennung})</dd>
              <dt>Rollen</dt><dd>{ich.rollen.map((r) => ROLLEN[r] ?? r).join(', ') || 'keine – bitte bei der Verwaltung melden'}</dd>
              {zustand && <><dt>Datenbank</dt><dd className={zustand.schema ? '' : 'warnung'}>{zustand.schema ? 'bereit' : 'Schema fehlt'}</dd></>}
            </dl>
            {ich.rechte.includes('lesen') && <KennzahlLeiste mandant={ort.mandant}
              alle={() => springe('auswertungen', ['kennzahlen'])} />}
            {ich.rechte.includes('lesen') && <Arbeitskorb mandant={ort.mandant} oeffne={(id) => springe('aufgaben', [String(id)])}
              alle={() => springe('aufgaben', [])} />}
            {(ich.rechte.includes('bearbeiten') || ich.rechte.includes('aussendienst')) && <EingangKasten mandant={ort.mandant}
              oeffne={() => springe('aussendienst', ['eingang'])} />}
            {ich.rechte.includes('bearbeiten') && <FortfuehrungenKasten mandant={ort.mandant}
              oeffne={() => springe('flurstuecke', ['fortfuehrungen'])} />}
            {ich.rechte.includes('vorgaenge_pruefen') && <IntegritaetKasten mandant={ort.mandant} />}
            {ich.rechte.includes('lesen') && <Auftraege mandant={ort.mandant}
              gehe={(bereich, rest) => springe(bereich as BereichId, rest)} />}
          </section>
        ) : ort.bereich === 'flurstuecke' ? (
          <FlurstueckeBereich key={ort.mandant} mandant={ort.mandant} rest={ort.rest} navigiere={navigiere}
            zuVertrag={(nr) => springe('vertraege', [nr])} oeffneObjekt={oeffne}
            neueAufgabe={() => springe('aufgaben', ['neu'])} zurVertragsliste={() => springe('vertraege', [])} />
        ) : ort.bereich === 'paechter' ? (
          <PaechterBereich key={ort.mandant} mandant={ort.mandant} rest={ort.rest} navigiere={navigiere}
            zuVertrag={(nr) => springe('vertraege', [nr])} oeffneObjekt={oeffne} rechte={ich.rechte} ich={ich.kennung}
            neueAufgabe={() => springe('aufgaben', ['neu'])} />
        ) : ort.bereich === 'aussendienst' && (ich.rechte.includes('aussendienst') || ich.rechte.includes('bearbeiten')) ? (
          <AussendienstBereich key={ort.mandant} mandant={ort.mandant} rest={ort.rest} navigiere={navigiere} rechte={ich.rechte}
            zuVertrag={(nr) => springe('vertraege', [nr])} zuAufgabe={(id) => springe('aufgaben', [String(id)])}
            gehe={(pfad) => springe(pfad[0] as BereichId, pfad.slice(1))} />
        ) : ort.bereich === 'hilfe' ? (
          <HilfeBereich mandant={ort.mandant} rest={ort.rest} navigiere={navigiere} />
        ) : ort.bereich === 'aufgaben' ? (
          <AufgabenBereich key={ort.mandant} mandant={ort.mandant} rest={ort.rest} navigiere={navigiere}
            zuVertrag={(nr) => springe('vertraege', [nr])} zuPaechter={(id) => springe('paechter', [String(id)])}
            zuPruefliste={(id) => springe('vertraege', ['dokumentpruefung', String(id)])} rechte={ich.rechte} />
        ) : ort.bereich === 'auswertungen' ? (
          <AuswertungenBereich key={ort.mandant} mandant={ort.mandant} rest={ort.rest} navigiere={navigiere}
            rechte={ich.rechte} />
        ) : ort.bereich === 'verwaltung' ? (
          <VerwaltungBereich key={ort.mandant} mandant={ort.mandant} rest={ort.rest} navigiere={navigiere} rechte={ich.rechte} />
        ) : ort.bereich === 'vertraege' ? (
          <VertraegeBereich key={ort.mandant} mandant={ort.mandant} rest={ort.rest} navigiere={navigiere}
            rechte={ich.rechte} oeffneObjekt={oeffne} ich={ich.kennung}
            neueAufgabe={(nr) => springe('aufgaben', ['neu', nr])} kartenkopie={() => springe('flurstuecke', ['kartenkopie'])}
            zuFortfuehrung={(id) => springe('flurstuecke', ['fortfuehrungen', String(id)])} />
        ) : (
          <p className="leise">Dieser Bereich entsteht in einer späteren Phase (siehe Konzept, Kap. 14).</p>
        )}
      </main>
      </RechteKontext.Provider>
      {hilfeOffen && (
        <div id="kontexthilfe" className="kontexthilfe-spalte">
          <KontextHilfe bereich={ort.bereich} rest={ort.rest} schliessen={() => setHilfeOffen(false)}
            imHandbuch={(id) => { setHilfeOffen(false); springe('hilfe', [id]); }} />
        </div>)}
    </div>
  );
}
