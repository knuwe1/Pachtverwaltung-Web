// Vertragstext im Web (Phase 2.9, #310): Reiter am Vertrag (Entwurf, Fassungen, Vorschau, Endfassung, aus Vorlage
// anlegen) und Bearbeitungsseite (Abschnitte, Seite mit Kopf-/Fußzeile, Anlagen) mit dem TipTap-Editor.
// Adressen: …/vertraege/{nummer}/vertragstext bzw. …/{nummer}/vertragstext-bearbeiten
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { anmelden, api, speichern as dateiSpeichern, token } from '../anmeldung';
import { datum, zeitpunkt } from '../format';
import { schreiben } from '../bearbeiten/schreiben';
import { DokumentVorschau } from '../dokumente/DokumentVorschau';
import { TextEditor, type Platzhalter } from './TextEditor';
import { Ladezustand } from '../zustand';
import { useUngespeichert, verwerfenErlaubt } from '../ungespeichert';
import { Schliessen } from '../symbole';

type Abschnitt = { titel: string; abschnitt_typ: string; nummeriert: boolean; pflicht: boolean; aktiv: boolean;
  html: string; herkunft: { baustein_id: number; version: number; bezeichnung: string } | null };
type Layout = Record<string, string | number | boolean>;
export type Inhalt = { vorlage_id: number | null; vorlage: string | null; titel: string; layout: Layout;
  abschnitte: Abschnitt[]; anlagen: string[]; format?: string; bearbeiter?: string; aktualisiert_am?: string };
type Fassung = { id: number; titel: string; version: number; ist_aktiv: boolean; erstellt_am: string;
  ersteller: string | null; mit_entwurf: boolean; fehlend: string[] };
type Vorlage = { id: number; bezeichnung: string; vertragsart: string | null; titel: string; anzahl_abschnitte: number };
export type Stand = { vertragsnummer: string; vertrag_id: number; entwurf: Inhalt | null; version: string | null;
  vorlagen: Vorlage[]; fassungen: Fassung[]; abschnitt_typen: { code: string; titel: string }[]; standard_layout: Layout };
type Katalog = { gruppen: { gruppe: string; eintraege: Platzhalter[] }[]; nur_kopf_fuss: string[] };
type VorlageDetail = { id: number; abschnitte: { id: number; titel: string; standard_baustein_id: number | null;
  bausteine: { id: number; bezeichnung: string; version: number }[] }[] };

const pfad = (nummer: string) => `/vertraege/${encodeURIComponent(nummer)}/vertragstext`;

/** PDF bzw. ODT holen (mit Token), fehlende Angaben aus dem Kopf. `inhalt`: undefined → GET, null → gespeicherter
 *  Entwurf per POST, sonst der Stand des Editors. */
export async function holen(mandant: string, adresse: string, inhalt?: Inhalt | null): Promise<{ blob: Blob; fehlend: string[] }> {
  const r = await fetch(`/api/m/${mandant}${adresse}`, {
    method: inhalt === undefined ? 'GET' : 'POST',
    headers: { Authorization: `Bearer ${await token(mandant)}`, 'Content-Type': 'application/json' },
    body: inhalt === undefined ? undefined : JSON.stringify({ inhalt }) });
  if (r.status === 401) { await anmelden(mandant); throw new Error('Anmeldung erforderlich'); }
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail ?? `Fehler ${r.status}`);
  const f = decodeURIComponent(r.headers.get('X-Pacht-Fehlend') ?? '');
  return { blob: await r.blob(), fehlend: f ? f.split(',') : [] };
}

export function useKatalog(mandant: string) {
  const [k, setK] = useState<Katalog | null>(null);
  useEffect(() => { api<Katalog>(mandant, '/vertragstext-platzhalter').then(setK).catch(() => undefined); }, [mandant]);
  return useMemo(() => k && { liste: k.gruppen.flatMap((g) => g.eintraege), nurKopfFuss: k.nur_kopf_fuss }, [k]);
}

export function Fehlend({ liste }: { liste: string[] }) {
  if (!liste.length) return null;
  return <p className="hinweis" role="status">Ohne Angabe (im Text „…………“): {liste.map((x) => `«${x}»`).join(', ')}</p>;
}

export function PdfDialog({ url, titel, schliessen }: { url: string; titel: string; schliessen: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => { dialog.current?.showModal(); }, []);
  return (
    <dialog ref={dialog} className="vorschau" aria-label={titel} onClose={schliessen}>
      <div className="vorschau-kopf"><strong>{titel}</strong>
        <button className="leise-knopf" onClick={() => dialog.current?.close()} aria-label="Vorschau schließen"><Schliessen /></button></div>
      <iframe className="vorschau-inhalt" src={url} title={titel} />
    </dialog>
  );
}

// --- Reiter am Vertrag -----------------------------------------------------------------------------------------
export function VertragstextReiter({ mandant, nummer, stand, rechte, bearbeiten, neu }: { mandant: string; nummer: string;
  stand: Stand; rechte: string[]; bearbeiten: () => void; neu: () => void }) {
  const darf = rechte.includes('bearbeiten');
  const drucken = rechte.includes('drucken');
  const [vorschau, setVorschau] = useState<{ url: string; titel: string } | null>(null);
  const [fassung, setFassung] = useState<Fassung | null>(null);
  const [fehlend, setFehlend] = useState<string[]>([]);
  const [meldung, setMeldung] = useState('');
  const [fehler, setFehler] = useState('');
  const [laeuft, setLaeuft] = useState(false);
  const [endfassungFragen, setEndfassungFragen] = useState(false);
  const [loeschenFragen, setLoeschenFragen] = useState(false);
  useEffect(() => () => { if (vorschau) URL.revokeObjectURL(vorschau.url); }, [vorschau]);

  const tun = async (f: () => Promise<unknown>, text: string) => {
    setLaeuft(true); setFehler(''); setMeldung('');
    try { await f(); setMeldung(text); neu(); } catch (e) { setFehler((e as Error).message); } finally { setLaeuft(false); }
  };
  const ansehen = async () => {
    setFehler('');
    try {
      const r = await holen(mandant, `${pfad(nummer)}.pdf`);
      setFehlend(r.fehlend);
      setVorschau({ url: URL.createObjectURL(r.blob), titel: `Vorschau Vertragstext ${nummer}` });
    } catch (e) { setFehler((e as Error).message); }
  };
  const odt = async () => {
    try { dateiSpeichern((await holen(mandant, `${pfad(nummer)}/odt`, null)).blob, `Vertragstext ${nummer}.odt`); }
    catch (e) { setFehler((e as Error).message); }
  };
  const e = stand.entwurf;

  return (
    <div className="vertragstext-reiter">
      {meldung && <p className="erfolg" role="status">{meldung}</p>}
      {fehler && <p className="warnung" role="alert">{fehler}</p>}
      {e ? (
        <section aria-label="Entwurf">
          <h3>Entwurf: {e.titel || 'ohne Titel'}</h3>
          <p className="leise">{e.abschnitte.filter((a) => a.aktiv).length} Abschnitte{e.vorlage ? ` · aus „${e.vorlage}“` : ''}
            {e.aktualisiert_am ? ` · zuletzt geändert ${zeitpunkt(e.aktualisiert_am)}${e.bearbeiter ? ` (${e.bearbeiter})` : ''}` : ''}</p>
          <Fehlend liste={fehlend} />
          <div className="knoepfe">
            {darf && <button type="button" className="haupt-knopf" onClick={bearbeiten}>Bearbeiten</button>}
            {drucken && <button type="button" className="leise-knopf" onClick={ansehen}>Vorschau (PDF)</button>}
            {drucken && <button type="button" className="leise-knopf" onClick={odt}>Als ODT herunterladen</button>}
            {darf && drucken && <button type="button" className="leise-knopf" disabled={laeuft} onClick={() => setEndfassungFragen(true)}>
              Endfassung erstellen …</button>}
            {darf && <button type="button" className="leise-knopf gefahr-text" onClick={() => setLoeschenFragen(true)}>Entwurf löschen …</button>}
          </div>
          {endfassungFragen && (
            <div className="rueckfrage" role="group" aria-label="Endfassung erstellen">
              <p>Die Endfassung wird als PDF mit den heutigen Angaben des Vertrags gespeichert und als neue aktive Version
                unter <em>Dokumente</em> abgelegt. Den Entwurf können Sie danach weiter bearbeiten.</p>
              <div className="knoepfe">
                <button type="button" className="haupt-knopf" disabled={laeuft} onClick={() => tun(async () => {
                  const r = await schreiben<{ version: number; fehlend: string[] }>(mandant, `${pfad(nummer)}/endfassung`, 'POST', {});
                  setFehlend(r.fehlend);
                  setEndfassungFragen(false);
                }, 'Endfassung gespeichert.')}>Endfassung erstellen</button>
                <button type="button" className="leise-knopf" onClick={() => setEndfassungFragen(false)}>Abbrechen</button>
              </div>
            </div>)}
          {loeschenFragen && (
            <div className="rueckfrage" role="group" aria-label="Entwurf löschen">
              <p>Den Entwurf löschen? Abgelegte Fassungen bleiben erhalten; aus ihnen lässt sich der Entwurf wiederholen.</p>
              <div className="knoepfe">
                <button type="button" className="haupt-knopf gefahr" onClick={() => tun(
                  () => schreiben(mandant, pfad(nummer), 'DELETE', undefined), 'Entwurf gelöscht.')}>Wirklich löschen</button>
                <button type="button" className="leise-knopf" onClick={() => setLoeschenFragen(false)}>Abbrechen</button>
              </div>
            </div>)}
        </section>
      ) : (
        <section aria-label="Kein Entwurf">
          <p className="leise">Für diesen Vertrag gibt es noch keinen Vertragstext-Entwurf.</p>
          {darf && <AusVorlage mandant={mandant} nummer={nummer} vorlagen={stand.vorlagen} stammdaten={rechte.includes('stammdaten_pflegen')}
            neu={neu} angelegt={(t) => { setMeldung(t); neu(); bearbeiten(); }} />}
        </section>)}

      <h3>Abgelegte Fassungen</h3>
      {!stand.fassungen.length ? <p className="leise">Noch keine Endfassung.</p> : (
        <table className="tabelle klein">
          <thead><tr><th>Version</th><th>Titel</th><th>erstellt</th><th /></tr></thead>
          <tbody>
            {stand.fassungen.map((f) => (
              <tr key={f.id}>
                <td>{f.version}{f.ist_aktiv ? ' – aktiv' : ''}</td><td>{f.titel}</td>
                <td>{datum(f.erstellt_am)}{f.ersteller ? ` · ${f.ersteller}` : ''}</td>
                <td className="aktionen-zelle">
                  <button type="button" className="leise-knopf klein" onClick={() => setFassung(f)}
                    aria-label={`Fassung ${f.version} ansehen`}>Ansehen</button>
                  {darf && f.mit_entwurf && (
                    <button type="button" className="leise-knopf klein" disabled={laeuft}
                      aria-label={`Fassung ${f.version} als Entwurf übernehmen`}
                      onClick={() => tun(() => schreiben(mandant, `${pfad(nummer)}/aus-fassung/${f.id}`, 'POST', undefined),
                        `Entwurf aus Fassung ${f.version} übernommen.`)}>Als Entwurf</button>)}
                </td>
              </tr>))}
          </tbody>
        </table>)}
      {vorschau && <PdfDialog url={vorschau.url} titel={vorschau.titel} schliessen={() => setVorschau(null)} />}
      {fassung && <DokumentVorschau mandant={mandant} dokumentId={fassung.id} titel={fassung.titel} schliessen={() => setFassung(null)} />}
    </div>
  );
}

function AusVorlage({ mandant, nummer, vorlagen, angelegt, stammdaten, neu }: { mandant: string; nummer: string;
  vorlagen: Vorlage[]; angelegt: (text: string) => void; stammdaten: boolean; neu: () => void }) {
  const [id, setId] = useState<number | null>(vorlagen[0]?.id ?? null);
  const [detail, setDetail] = useState<VorlageDetail | null>(null);
  const [auswahl, setAuswahl] = useState<Record<number, number | null>>({});
  const [fehler, setFehler] = useState('');
  useEffect(() => {
    setDetail(null);
    if (!id) return;
    api<VorlageDetail>(mandant, `/vertragsvorlagen/${id}`).then((d) => {
      setDetail(d);
      setAuswahl(Object.fromEntries(d.abschnitte.map((a) => [a.id, a.standard_baustein_id])));
    }).catch((e: Error) => setFehler(e.message));
  }, [mandant, id]);
  if (!vorlagen.length) {
    return (
      <div>
        <p className="hinweis">Für diese Vertragsart gibt es keine Vorlage. Vorlagen und Textbausteine pflegt die
          Fachadministration in den Stammdaten.</p>
        {stammdaten && (
          <button type="button" className="leise-knopf" onClick={() => schreiben(mandant, '/vertragsvorlagen/grundgerueste',
            'POST', undefined).then(neu).catch((e: Error) => setFehler(e.message))}>
            Grundgerüste anlegen (je Vertragsart eine neutrale Vorlage)</button>)}
        {fehler && <p className="warnung" role="alert">{fehler}</p>}
      </div>);
  }
  const anlegen = async () => {
    setFehler('');
    try {
      await schreiben(mandant, pfad(nummer), 'POST', { vorlage_id: id, auswahl });
      angelegt('Entwurf angelegt.');
    } catch (e) { setFehler((e as Error).message); }
  };
  return (
    <div className="aus-vorlage">
      <div className="formular">
        <div className="feld breit"><label htmlFor="vt-vorlage">Vorlage</label>
          <select id="vt-vorlage" value={id ?? ''} onChange={(e) => setId(Number(e.target.value))}>
            {vorlagen.map((v) => <option key={v.id} value={v.id}>{v.bezeichnung}{v.vertragsart ? '' : ' (alle Vertragsarten)'}</option>)}
          </select></div>
      </div>
      {detail && (
        <table className="tabelle klein">
          <thead><tr><th>Abschnitt</th><th>Textbaustein</th></tr></thead>
          <tbody>{detail.abschnitte.map((a) => (
            <tr key={a.id}><td>{a.titel}</td><td>
              <select aria-label={`Textbaustein für ${a.titel}`} value={auswahl[a.id] ?? ''}
                onChange={(e) => setAuswahl((x) => ({ ...x, [a.id]: e.target.value ? Number(e.target.value) : null }))}>
                <option value="">– leer –</option>
                {a.bausteine.map((b) => <option key={b.id} value={b.id}>{b.bezeichnung} (V{b.version})</option>)}
              </select></td></tr>))}</tbody>
        </table>)}
      {fehler && <p className="warnung" role="alert">{fehler}</p>}
      <button type="button" className="haupt-knopf" disabled={!detail} onClick={anlegen}>Entwurf anlegen</button>
    </div>
  );
}

// --- Bearbeiten ------------------------------------------------------------------------------------------------
const LAYOUT_ZAHLEN: [string, string][] = [['rand_links_mm', 'Rand links (mm)'], ['rand_rechts_mm', 'Rand rechts (mm)'],
  ['rand_oben_mm', 'Rand oben (mm)'], ['rand_unten_mm', 'Rand unten (mm)'], ['kopf_hoehe_mm', 'Höhe Kopfzeile (mm)'],
  ['fuss_hoehe_mm', 'Höhe Fußzeile (mm)'], ['schriftgroesse', 'Schriftgröße (pt)']];

export function VertragstextBearbeiten({ mandant, nummer, zurueck }: { mandant: string; nummer: string; zurueck: () => void }) {
  const katalog = useKatalog(mandant);
  const [stand, setStand] = useState<Stand | null>(null);
  const [inhalt, setInhalt] = useState<Inhalt | null>(null);
  const [version, setVersion] = useState<string | null>(null);
  const [geaendert, setGeaendert] = useState(false);
  const [gewaehlt, setGewaehlt] = useState<number | 'seite' | 'anlagen'>(0);
  const [meldung, setMeldung] = useState('');
  const [fehler, setFehler] = useState('');
  const [konflikt, setKonflikt] = useState(false);
  const [laeuft, setLaeuft] = useState(false);
  const [vorschau, setVorschau] = useState<string | null>(null);
  const [fehlend, setFehlend] = useState<string[]>([]);

  const laden = useCallback(() => {
    api<Stand>(mandant, pfad(nummer)).then((s) => {
      setStand(s); setInhalt(s.entwurf); setVersion(s.version); setGeaendert(false); setKonflikt(false);
    }).catch((e: Error) => setFehler(e.message));
  }, [mandant, nummer]);
  useEffect(laden, [laden]);

  // nicht gespeicherte Änderungen: beim Verlassen nachfragen (Tab schließen und Wechsel in der Anwendung, #359)
  const freigeben = useUngespeichert(geaendert);

  // „wird gerade bearbeitet“ (am Vertrag)
  const vid = stand?.vertrag_id;
  useEffect(() => {
    if (!vid) return undefined;
    const melden = (aktiv: boolean) => api(mandant, '/bearbeitung', { method: 'POST',
      body: JSON.stringify({ objekt_art: 'VERTRAG', schluessel: String(vid), aktiv }) }).catch(() => undefined);
    melden(true);
    const t = window.setInterval(() => melden(true), 30000);
    return () => { window.clearInterval(t); melden(false); };
  }, [mandant, vid]);

  const setze = (f: (x: Inhalt) => Inhalt) => { setInhalt((x) => (x ? f(x) : x)); setGeaendert(true); setMeldung(''); };
  const setzeAbschnitt = (i: number, teil: Partial<Abschnitt>) =>
    setze((x) => ({ ...x, abschnitte: x.abschnitte.map((a, j) => (j === i ? { ...a, ...teil } : a)) }));
  const verschieben = (i: number, d: number) => setze((x) => {
    const l = [...x.abschnitte];
    [l[i], l[i + d]] = [l[i + d], l[i]];
    return { ...x, abschnitte: l };
  });

  const speichern = useCallback(async (): Promise<boolean> => {
    if (!inhalt) return false;
    setLaeuft(true); setFehler(''); setMeldung('');
    try {
      const r = await schreiben<{ version: string }>(mandant, pfad(nummer), 'PUT', { version, inhalt });
      setVersion(r.version); setGeaendert(false); freigeben(); setMeldung('Gespeichert.');
      return true;
    } catch (e) {
      const text = (e as Error).message;
      setFehler(text);
      if (/inzwischen/.test(text)) setKonflikt(true);
      return false;
    } finally { setLaeuft(false); }
  }, [inhalt, mandant, nummer, version]);

  // Strg+S speichert
  useEffect(() => {
    const f = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') { e.preventDefault(); if (geaendert) speichern(); }
    };
    window.addEventListener('keydown', f);
    return () => window.removeEventListener('keydown', f);
  }, [geaendert, speichern]);

  const ansehen = async () => {
    if (!inhalt) return;
    setFehler('');
    try {
      const r = await holen(mandant, `${pfad(nummer)}/vorschau`, inhalt);
      setFehlend(r.fehlend);
      setVorschau(URL.createObjectURL(r.blob));
    } catch (e) { setFehler((e as Error).message); }
  };
  const odt = async () => {
    if (!inhalt) return;
    try { dateiSpeichern((await holen(mandant, `${pfad(nummer)}/odt`, inhalt)).blob, `Vertragstext ${nummer}.odt`); }
    catch (e) { setFehler((e as Error).message); }
  };

  if (!stand || !katalog) return <div className="vertragstext-bearbeiten"><Ladezustand fehler={fehler} /></div>;
  if (!inhalt) {
    return (
      <div className="vertragstext-bearbeiten">
        <p className="leise">Für {nummer} gibt es noch keinen Entwurf – bitte zuerst im Reiter <em>Vertragstext</em> aus
          einer Vorlage anlegen.</p>
        <button className="leise-knopf" onClick={zurueck}>← Zum Vertrag</button>
      </div>);
  }
  const a = typeof gewaehlt === 'number' ? inhalt.abschnitte[gewaehlt] : null;
  let nr = 0;
  const nummern = inhalt.abschnitte.map((x) => (x.aktiv && x.nummeriert ? `§ ${++nr}` : ''));
  const lay = inhalt.layout;
  const setzeLayout = (k: string, w: string | number | boolean) => setze((x) => ({ ...x, layout: { ...x.layout, [k]: w } }));

  return (
    <div className="vertragstext-bearbeiten">
      <div className="liste-kopf">
        <h1>Vertragstext {nummer}</h1>
        <div className="werkzeuge">
          <button className="leise-knopf" onClick={() => {
            if (verwerfenErlaubt(geaendert)) { freigeben(); zurueck(); }
          }}>← Zum Vertrag</button>
          <button className="haupt-knopf" disabled={!geaendert || laeuft} onClick={speichern}>
            {laeuft ? 'Speichert …' : geaendert ? 'Speichern (Strg+S)' : 'Gespeichert'}</button>
          <button className="leise-knopf" onClick={ansehen}>Vorschau (PDF)</button>
          <button className="leise-knopf" onClick={odt}>ODT</button>
        </div>
        <div className="formular">
          <div className="feld breit"><label htmlFor="vt-titel">Überschrift des Vertrags</label>
            <input id="vt-titel" value={inhalt.titel} onChange={(e) => setze((x) => ({ ...x, titel: e.target.value }))} /></div>
        </div>
        {meldung && <p className="erfolg" role="status">{meldung}</p>}
        {fehler && <p className="warnung" role="alert">{fehler}</p>}
        {konflikt && (
          <div className="rueckfrage" role="group" aria-label="Konflikt">
            <p>Der Entwurf wurde inzwischen an anderer Stelle geändert. Sie können Ihren Stand als ODT sichern und dann
              neu laden.</p>
            <div className="knoepfe">
              <button className="leise-knopf" onClick={odt}>Meinen Stand als ODT sichern</button>
              <button className="haupt-knopf" onClick={laden}>Neu laden (meine Änderungen verwerfen)</button>
            </div>
          </div>)}
        <Fehlend liste={fehlend} />
      </div>

      <div className="vt-raster">
        <nav className="vt-abschnitte" aria-label="Abschnitte">
          <ol>
            {inhalt.abschnitte.map((x, i) => (
              <li key={i} className={`${gewaehlt === i ? 'gewaehlt' : ''}${x.aktiv ? '' : ' inaktiv'}`}>
                <button type="button" className="vt-abschnitt" aria-current={gewaehlt === i ? 'true' : undefined}
                  onClick={() => setGewaehlt(i)}>{nummern[i] && <span className="leise">{nummern[i]} </span>}{x.titel || 'ohne Titel'}</button>
                <span className="vt-schieben">
                  <button type="button" className="leise-knopf klein" disabled={i === 0} aria-label={`${x.titel} nach oben`}
                    onClick={() => { verschieben(i, -1); if (gewaehlt === i) setGewaehlt(i - 1); }}>↑</button>
                  <button type="button" className="leise-knopf klein" disabled={i === inhalt.abschnitte.length - 1}
                    aria-label={`${x.titel} nach unten`}
                    onClick={() => { verschieben(i, 1); if (gewaehlt === i) setGewaehlt(i + 1); }}>↓</button>
                </span>
              </li>))}
          </ol>
          <button type="button" className="leise-knopf klein" onClick={() => {
            setze((x) => ({ ...x, abschnitte: [...x.abschnitte, { titel: 'Neuer Abschnitt', abschnitt_typ: 'SONSTIGES',
              nummeriert: true, pflicht: false, aktiv: true, html: '<p></p>', herkunft: null }] }));
            setGewaehlt(inhalt.abschnitte.length);
          }}>+ Abschnitt</button>
          <hr />
          <button type="button" className={`vt-abschnitt${gewaehlt === 'seite' ? ' gewaehlt' : ''}`}
            aria-current={gewaehlt === 'seite' ? 'true' : undefined} onClick={() => setGewaehlt('seite')}>Seite, Kopf- und Fußzeile</button>
          <button type="button" className={`vt-abschnitt${gewaehlt === 'anlagen' ? ' gewaehlt' : ''}`}
            aria-current={gewaehlt === 'anlagen' ? 'true' : undefined} onClick={() => setGewaehlt('anlagen')}>
            Anlagen ({inhalt.anlagen.length})</button>
        </nav>

        <section className="vt-inhalt" aria-label="Bearbeiten">
          {a && typeof gewaehlt === 'number' && (
            <>
              <div className="formular">
                <div className="feld breit"><label htmlFor="vt-abschnitt-titel">Titel des Abschnitts</label>
                  <input id="vt-abschnitt-titel" value={a.titel} onChange={(e) => setzeAbschnitt(gewaehlt, { titel: e.target.value })} /></div>
                <div className="feld"><label htmlFor="vt-typ">Art</label>
                  <select id="vt-typ" value={a.abschnitt_typ} onChange={(e) => setzeAbschnitt(gewaehlt, { abschnitt_typ: e.target.value })}>
                    {stand.abschnitt_typen.map((t) => <option key={t.code} value={t.code}>{t.titel}</option>)}</select></div>
              </div>
              <div className="zeile-optionen">
                <label><input type="checkbox" checked={a.nummeriert} onChange={(e) => setzeAbschnitt(gewaehlt, { nummeriert: e.target.checked })} /> nummeriert (§)</label>
                <label><input type="checkbox" checked={a.aktiv} disabled={a.pflicht}
                  onChange={(e) => setzeAbschnitt(gewaehlt, { aktiv: e.target.checked })} /> im Vertrag{a.pflicht ? ' (Pflicht)' : ''}</label>
                {a.herkunft && <span className="leise">aus Baustein „{a.herkunft.bezeichnung}“ (V{a.herkunft.version})</span>}
                {!a.pflicht && (
                  <button type="button" className="leise-knopf klein gefahr-text" onClick={() => {
                    setze((x) => ({ ...x, abschnitte: x.abschnitte.filter((_, j) => j !== gewaehlt) }));
                    setGewaehlt(Math.max(0, gewaehlt - 1));
                  }}>Abschnitt entfernen</button>)}
              </div>
              <TextEditor key={`a${gewaehlt}`} html={a.html} katalog={katalog}
                titel={`Text des Abschnitts ${a.titel}`} aendern={(h) => setzeAbschnitt(gewaehlt, { html: h })} />
            </>)}
          {gewaehlt === 'seite' && (
            <>
              <div className="formular">
                {LAYOUT_ZAHLEN.map(([k, t]) => (
                  <div className="feld" key={k}><label htmlFor={`vt-${k}`}>{t}</label>
                    <input id={`vt-${k}`} type="number" step="0.5" min={0} value={Number(lay[k] ?? 0)}
                      onChange={(e) => setzeLayout(k, Number(e.target.value))} /></div>))}
                <div className="feld"><label htmlFor="vt-schrift">Schrift</label>
                  <input id="vt-schrift" value={String(lay.schrift ?? '')} onChange={(e) => setzeLayout('schrift', e.target.value)} /></div>
              </div>
              <div className="zeile-optionen">
                <label><input type="checkbox" checked={Boolean(lay.unterschrift)} onChange={(e) => setzeLayout('unterschrift', e.target.checked)} /> Unterschriftenblock</label>
                <label><input type="checkbox" checked={Boolean(lay.anlagenverzeichnis)} onChange={(e) => setzeLayout('anlagenverzeichnis', e.target.checked)} /> Anlagenverzeichnis</label>
                <label><input type="checkbox" checked={Boolean(lay.briefbogen)} onChange={(e) => setzeLayout('briefbogen', e.target.checked)} /> eigener Kopf auf Seite 1 (Briefbogen)</label>
              </div>
              <h3>Kopfzeile</h3>
              <TextEditor key="kopf" kompakt bereich="kopf_fuss" html={String(lay.kopf_html ?? '')} katalog={katalog}
                titel="Kopfzeile" aendern={(h) => setzeLayout('kopf_html', h)} />
              {Boolean(lay.briefbogen) && (
                <>
                  <h3>Kopf der ersten Seite</h3>
                  <TextEditor key="kopf1" kompakt bereich="kopf_fuss" html={String(lay.kopf_erste_seite_html ?? '')} katalog={katalog}
                    titel="Kopf der ersten Seite" aendern={(h) => setzeLayout('kopf_erste_seite_html', h)} />
                </>)}
              <h3>Fußzeile</h3>
              <TextEditor key="fuss" kompakt bereich="kopf_fuss" html={String(lay.fuss_html ?? '')} katalog={katalog}
                titel="Fußzeile" aendern={(h) => setzeLayout('fuss_html', h)} />
            </>)}
          {gewaehlt === 'anlagen' && (
            <>
              <p className="leise">Anlagen erscheinen im Anlagenverzeichnis am Ende des Vertrags.</p>
              <ol className="vt-anlagen">
                {inhalt.anlagen.map((x, i) => (
                  <li key={i}><input value={x} aria-label={`Anlage ${i + 1}`}
                    onChange={(e) => setze((y) => ({ ...y, anlagen: y.anlagen.map((z, j) => (j === i ? e.target.value : z)) }))} />
                    <button type="button" className="leise-knopf klein" aria-label={`Anlage ${i + 1} entfernen`}
                      onClick={() => setze((y) => ({ ...y, anlagen: y.anlagen.filter((_, j) => j !== i) }))}><Schliessen /></button></li>))}
              </ol>
              <button type="button" className="leise-knopf" onClick={() => setze((y) => ({ ...y, anlagen: [...y.anlagen, 'Lageplan'] }))}>
                + Anlage</button>
            </>)}
        </section>
      </div>
      {vorschau && <PdfDialog url={vorschau} titel={`Vorschau Vertragstext ${nummer}`}
        schliessen={() => { URL.revokeObjectURL(vorschau); setVorschau(null); }} />}
    </div>
  );
}
