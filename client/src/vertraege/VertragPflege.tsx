// Verträge anlegen, bearbeiten, löschen (Phase 2.4, #305) – Kopfdaten wie im Vertragsdialog des Plugins.
// Pachtflächen (Geometrie) folgen in Phase 3. Adressen: /{mandant}/vertraege/neu, …/{nummer}/bearbeiten.
import { useEffect, useState, type FormEvent, type ReactNode } from 'react';
import { api } from '../anmeldung';
import { Auswahl, Bearbeitung, Eingabe, Feld, Textbereich } from '../bearbeiten/Bearbeitung';
import { Fehleruebersicht, MitFeldfehlern, useFeldpruefung, type Feldfehler } from '../bearbeiten/feldfehler';
import { useUngespeichert, verwerfenErlaubt } from '../ungespeichert';
import { BegruendungFehler, schreiben, type Werte } from '../bearbeiten/schreiben';
import { STATUS_TEXT, type Vertrag } from './VertraegeBereich';
import { Ladezustand } from '../zustand';
import { allePaechter } from '../paechter/auswahl';
import { Schliessen } from '../symbole';
import { PflichtHinweis } from '../bearbeiten/pflicht';

type Vorgaben = { vertragsnummer: string; pachtbeginn: string; pachtende: string;
  arten: { code: string; titel: string; aktiv: boolean }[]; status: string[];
  zahlungsweisen: { code: string; titel: string }[]; pachtzins_berechnet: boolean };
type PaechterKurz = { id: number; name: string; partei_nr: string };

export const FELDER = [
  { name: 'vertragsnummer', titel: 'Vertragsnummer' }, { name: 'paechter_id', titel: 'Pächter' },
  { name: 'vertragsart', titel: 'Vertragsart' }, { name: 'status', titel: 'Status' },
  { name: 'pachtbeginn', titel: 'Pachtbeginn' }, { name: 'pachtende', titel: 'Pachtende' },
  { name: 'kuendigungsfrist_monate', titel: 'Kündigungsfrist' },
  { name: 'auto_verlaengerung_jahre', titel: 'Verlängerung' }, { name: 'zahlungsweise', titel: 'Zahlungsweise' },
  { name: 'pachtzins_pauschal_eur', titel: 'Jahrespacht' }, { name: 'aktenzeichen', titel: 'Aktenzeichen' },
  { name: 'besondere_vereinbarungen', titel: 'Besondere Vereinbarungen' },
];

/** Vorgaben und Pächterauswahl einmal laden; ein Ladefehler wird angezeigt statt endlos „lädt …“. */
function useAuswahl(mandant: string, aktuellerPaechter?: number) {
  const [vorgaben, setVorgaben] = useState<Vorgaben | null>(null);
  const [paechter, setPaechter] = useState<PaechterKurz[] | null>(null);
  const [ladefehler, setLadefehler] = useState('');
  useEffect(() => {
    api<Vorgaben>(mandant, '/vertrag-neu').then(setVorgaben).catch((e: Error) => setLadefehler(e.message));
    // auch inaktive: der bisherige Pächter eines Vertrags bleibt wählbar
    allePaechter(mandant, 'alle').then(setPaechter).catch((e: Error) => setLadefehler(e.message));
  }, [mandant, aktuellerPaechter]);
  return { vorgaben, paechter: paechter ?? [], geladen: Boolean(vorgaben && paechter), ladefehler };
}

function Felder({ w, setze, vorgaben, paechter }: { w: Werte; setze: (f: string, v: unknown) => void;
  vorgaben: Vorgaben; paechter: PaechterKurz[] }): ReactNode {
  const arten = vorgaben.arten.filter((a) => a.aktiv || a.code === w.vertragsart);
  return (
    <>
      <Feld name="vertragsnummer" titel="Vertragsnummer" werte={w} setze={setze} pflicht />
      <Auswahl name="paechter_id" titel="Pächter" werte={w} setze={setze} pflicht breit zahl
        optionen={paechter.map((p) => ({ code: p.id, titel: `${p.name} (${p.partei_nr})` }))} />
      <Auswahl name="vertragsart" titel="Vertragsart" werte={w} setze={setze} pflicht
        optionen={arten.map((a) => ({ code: a.code, titel: a.titel }))} />
      <Auswahl name="status" titel="Status" werte={w} setze={setze} pflicht
        optionen={vorgaben.status.map((s) => ({ code: s, titel: STATUS_TEXT[s] ?? s }))} />
      <Eingabe name="pachtbeginn" titel="Pachtbeginn" werte={w} setze={setze} typ="date" pflicht />
      <Eingabe name="pachtende" titel="Pachtende" werte={w} setze={setze} typ="date" hinweis="leer = unbefristet" />
      <Eingabe name="kuendigungsfrist_monate" titel="Kündigungsfrist (Monate)" werte={w} setze={setze} typ="number"
        min={0} max={60} />
      <Eingabe name="auto_verlaengerung_jahre" titel="Verlängerung (Jahre)" werte={w} setze={setze} typ="number"
        min={0} max={20} hinweis="0 = keine automatische Verlängerung" />
      <Auswahl name="zahlungsweise" titel="Zahlungsweise" werte={w} setze={setze} pflicht
        optionen={vorgaben.zahlungsweisen} />
      <Eingabe name="pachtzins_pauschal_eur" titel={vorgaben.pachtzins_berechnet ? 'Pauschalpacht (€, optional)' : 'Jahrespacht (€)'}
        werte={w} setze={setze} typ="number" min={0} schritt="0.01"
        hinweis={vorgaben.pachtzins_berechnet ? 'leer = aus den Pachtflächen berechnet' : undefined} />
      <Feld name="aktenzeichen" titel="Aktenzeichen" werte={w} setze={setze} />
      <Textbereich name="besondere_vereinbarungen" titel="Besondere Vereinbarungen / Auflagen" werte={w} setze={setze} />
    </>
  );
}

/** Prüfung vor dem Speichern – Fehler je Feld (#359). */
function pruefen(w: Werte): Feldfehler {
  const f: Feldfehler = {};
  if (!String(w.vertragsnummer ?? '').trim()) f.vertragsnummer = 'Bitte eine Vertragsnummer angeben.';
  if (!w.paechter_id) f.paechter_id = 'Bitte einen Pächter wählen.';
  if (!w.pachtbeginn) f.pachtbeginn = 'Bitte den Pachtbeginn angeben.';
  else if (w.pachtende && String(w.pachtende) < String(w.pachtbeginn)) f.pachtende = 'Das Pachtende liegt vor dem Pachtbeginn.';
  return f;
}

export function VertragBearbeiten({ mandant, v, gespeichert, abbrechen }: { mandant: string;
  v: Vertrag & Record<string, unknown>; gespeichert: (nummer: string) => void; abbrechen: () => void }) {
  const { vorgaben, paechter, geladen, ladefehler } = useAuswahl(mandant, v.paechter_id as number);
  if (!vorgaben || !geladen) return <section className="detail"><Ladezustand fehler={ladefehler} /></section>;
  return (
    <Bearbeitung mandant={mandant} objekt={{ art: 'VERTRAG', schluessel: String(v.id) }} titel={v.vertragsnummer}
      ausgang={Object.fromEntries(FELDER.map((f) => [f.name, v[f.name] ?? null]))} version={String(v.zeilenversion)}
      felder={FELDER} pfad={`/vertraege/${encodeURIComponent(v.vertragsnummer)}`} pruefen={pruefen}
      gespeichert={(a) => gespeichert((a as { vertrag?: Vertrag } | null)?.vertrag?.vertragsnummer ?? v.vertragsnummer)}
      abbrechen={abbrechen}>
      {(w, setze) => <Felder w={w} setze={setze} vorgaben={vorgaben} paechter={paechter} />}
    </Bearbeitung>
  );
}

export function NeuerVertrag({ mandant, angelegt, abbrechen }: { mandant: string; angelegt: (nummer: string) => void;
  abbrechen: () => void }) {
  const { vorgaben, paechter, geladen, ladefehler } = useAuswahl(mandant);
  const [werte, setWerte] = useState<Werte | null>(null);
  const [grund, setGrund] = useState('');
  const [grundPflicht, setGrundPflicht] = useState('');
  const [fehler, setFehler] = useState('');
  const [laeuft, setLaeuft] = useState(false);
  useEffect(() => {
    if (vorgaben && !werte) {
      setWerte({ vertragsnummer: vorgaben.vertragsnummer, vertragsart: 'LANDPACHT', status: 'AKTIV',
        pachtbeginn: vorgaben.pachtbeginn, pachtende: vorgaben.pachtende, kuendigungsfrist_monate: 6,
        auto_verlaengerung_jahre: 1, zahlungsweise: 'JAEHRLICH', paechter_id: null });
      window.setTimeout(() => document.getElementById('feld-paechter_id')?.focus());
    }
  }, [vorgaben, werte]);
  const [beruehrt, setBeruehrt] = useState(false);
  const pruefung = useFeldpruefung((w: Werte | null) => (w ? pruefen(w) : {}), werte);
  const freigeben = useUngespeichert(beruehrt);
  if (!vorgaben || !werte || !geladen) return <section className="detail"><Ladezustand fehler={ladefehler} /></section>;
  const setze = (f: string, w: unknown) => { setWerte((x) => ({ ...x, [f]: w })); setBeruehrt(true); };
  const schliessen = () => { if (verwerfenErlaubt(beruehrt)) { freigeben(); abbrechen(); } };

  const speichern = async (ev: FormEvent) => {
    ev.preventDefault();
    setFehler('');
    if (!pruefung.pruefe()) return;
    setLaeuft(true);
    try {
      const r = await schreiben<{ vertragsnummer: string }>(mandant, '/vertraege', 'POST', { daten: werte }, { grund });
      freigeben();
      angelegt(r.vertragsnummer);
    } catch (e) {
      if (e instanceof BegruendungFehler) setGrundPflicht(e.message);
      else setFehler((e as Error).message);
    } finally {
      setLaeuft(false);
    }
  };

  return (
    <section className="detail bearbeitung" aria-label="Neuer Vertrag">
      <div className="detail-kopf">
        <div><h2>Neuer Vertrag</h2><p className="leise">Pachtflächen fügen Sie danach im Reiter <em>Pachtflächen</em> hinzu.</p></div>
        <button type="button" className="leise-knopf" onClick={schliessen} aria-label="Anlegen abbrechen"><Schliessen /></button>
      </div>
      <PflichtHinweis />
      <form onSubmit={speichern} noValidate>
        <Fehleruebersicht fehler={pruefung.fehler} verweis={pruefung.uebersicht} />
        <MitFeldfehlern fehler={pruefung.fehler}>
          <div className="formular"><Felder w={werte} setze={setze} vorgaben={vorgaben} paechter={paechter} /></div>
        </MitFeldfehlern>
        <div className={`begruendung${grundPflicht ? ' pflicht' : ''}`}>
          <label htmlFor="begruendung">Begründung{grundPflicht ? ' (vorgeschrieben)' : ' (optional)'}</label>
          {grundPflicht && <p className="hinweis">{grundPflicht}</p>}
          <textarea id="begruendung" rows={2} value={grund} onChange={(e) => setGrund(e.target.value)} />
        </div>
        {fehler && <p className="warnung" role="alert">{fehler}</p>}
        <div className="knoepfe">
          <button type="submit" className="haupt-knopf" disabled={laeuft}>{laeuft ? 'Speichert …' : 'Anlegen'}</button>
          <button type="button" className="leise-knopf" onClick={schliessen}>Abbrechen</button>
        </div>
      </form>
    </section>
  );
}

type Pruefung = { vertragsnummer: string; paechter: string; hindernisse: string[]; mit_text: string };

export function VertragLoeschen({ mandant, nummer, geloescht, abbrechen }: { mandant: string; nummer: string;
  geloescht: () => void; abbrechen: () => void }) {
  const [p, setP] = useState<Pruefung | null>(null);
  const [grund, setGrund] = useState('');
  const [fehler, setFehler] = useState('');
  const [laeuft, setLaeuft] = useState(false);
  useEffect(() => {
    api<Pruefung[]>(mandant, '/vertraege-loeschen/pruefen', { method: 'POST', body: JSON.stringify({ nummern: [nummer] }) })
      .then((r) => setP(r[0])).catch((e: Error) => setFehler(e.message));
  }, [mandant, nummer]);
  const loeschen = async () => {
    if (!grund.trim()) { setFehler('Bitte eine Begründung angeben.'); document.getElementById('grund-loeschen')?.focus(); return; }
    setLaeuft(true);
    try {
      await schreiben(mandant, '/vertraege-loeschen', 'POST', { nummern: [nummer] }, { grund });
      geloescht();
    } catch (e) {
      setFehler((e as Error).message);
    } finally {
      setLaeuft(false);
    }
  };
  return (
    <section className="detail bearbeitung" aria-label={`Vertrag ${nummer} löschen`}>
      <div className="detail-kopf">
        <div><h2>Vertrag {nummer} löschen</h2>
          <p className="leise">Gelöscht wird endgültig; der Vertrag steht mit Begründung im Löschprotokoll, sein Vorgang bleibt.</p></div>
        <button type="button" className="leise-knopf" onClick={abbrechen} aria-label="Schließen"><Schliessen /></button>
      </div>
      <PflichtHinweis />
      {!p && !fehler && <p className="leise">prüft …</p>}
      {p && p.hindernisse.length > 0 && (
        <div className="hinweise" role="alert"><strong>Nicht löschbar</strong>, weil noch zugeordnet:
          <ul className="loeschen-liste">{p.hindernisse.map((h) => <li key={h}>{h}</li>)}</ul>
          Pachtflächen und Dokumente vorher entfernen oder einem anderen Vertrag zuordnen.</div>
      )}
      {p && !p.hindernisse.length && (
        <>
          <p>{p.paechter}{p.mit_text ? ` · mit dem Vertrag entfallen: ${p.mit_text}` : ''}</p>
          <div className="begruendung pflicht">
            <label htmlFor="grund-loeschen">Begründung (vorgeschrieben)</label>
            <textarea id="grund-loeschen" rows={2} value={grund} onChange={(e) => setGrund(e.target.value)} aria-required />
          </div>
        </>
      )}
      {fehler && <p className="warnung" role="alert">{fehler}</p>}
      <div className="knoepfe">
        {p && !p.hindernisse.length && (
          <button type="button" className="haupt-knopf gefahr" onClick={loeschen} disabled={laeuft}>Vertrag löschen</button>)}
        <button type="button" className="leise-knopf" onClick={abbrechen}>Abbrechen</button>
      </div>
    </section>
  );
}
