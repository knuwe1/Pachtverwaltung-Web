// Vertragsscan mit Texterkennung (Phase 2.8, #309): PDF hochladen → Analyse im Hintergrund (Textebene bzw.
// Texterkennung, Vertragsdaten, Unterschriften, Flurstücke aus ALKIS) → prüfen → neuer Vertrag oder neue Version an
// einem vorhandenen Vertrag. Nichts wird ungeprüft übernommen.
// Adresse: /{mandant}/vertraege/scan[/{datei_id}]
import { useEffect, useRef, useState, type DragEvent } from 'react';
import { api, ereignisse } from '../anmeldung';
import { datum, zahl } from '../format';
import { Auswahl, Eingabe, Feld, Textbereich } from '../bearbeiten/Bearbeitung';
import { BegruendungFehler, hochladen, schreiben, type Werte } from '../bearbeiten/schreiben';
import { DokumentVorschau } from '../dokumente/DokumentVorschau';
import { Begruendung } from './VertragAktionen';
import { STATUS_TEXT } from './VertraegeBereich';
import { allePaechter } from '../paechter/auswahl';
import { Schliessen } from '../symbole';
import { Badge } from '../badge';
import { PflichtHinweis } from '../bearbeiten/pflicht';

type Sicherheit = 'erkannt' | 'unsicher' | 'fehlt';
type FeldJ = { wert: unknown; sicherheit: Sicherheit; seite: number | null; beleg: string };
type Kandidat = { gml_id: string; text: string; gemarkung: string | null; flur: number | null; nummer: string | null;
  flaeche_m2: number | null; verpachtet_in: string | null };
type Flst = { bezeichnung: string; status: 'GEFUNDEN' | 'MEHRDEUTIG' | 'NICHT_GEFUNDEN'; gml_id: string | null;
  hinweis: string; kandidaten: Kandidat[] };
type Partei = { anrede: string; vorname: string; nachname_oder_firma: string; strasse_hausnr: string; plz: string;
  ort: string; betriebsnummer_lw: string; ansprechpartner: string };
type Analyse = { datei_id: number; dateiname: string; seiten: number; ocr_seiten: number; ocr_verfuegbar: boolean;
  felder: Record<string, FeldJ>; unterschriften: Record<string, FeldJ>; flurstuecke: Flst[];
  paechter_vorschlaege: { aehnlichkeit: number; id: number; partei_nr: string; name: string; ort: string | null }[];
  vertrag_vorschlaege: { gruende: string; vertragsnummer: string; status: string; paechter_name: string }[] };
type Vorgaben = { vertragsnummer: string; partei_nr: string; nutzungsarten: { code: string; titel: string }[];
  vertragsarten: { code: string; titel: string }[]; uebernehmbar: { feld: string; titel: string }[]; ocr: boolean };
type Zahlungsweisen = { zahlungsweisen: { code: string; titel: string }[] };
type Diff = { feld: string; titel: string; gespeichert: unknown; erkannt: unknown };
type Los = { an: boolean; gml_id: string; los_bezeichnung: string; nutzungsart_code: string };

const SICHERHEIT: Record<Sicherheit, string> = { erkannt: '✓ erkannt', unsicher: '? unsicher', fehlt: '– nicht gefunden' };
const ERKANNTE = [
  ['vertragsnummer', 'Vertragsnummer'], ['aktenzeichen', 'Aktenzeichen'], ['vertragsart', 'Vertragsart'],
  ['paechter', 'Pächter'], ['pachtbeginn', 'Pachtbeginn'], ['pachtende', 'Pachtende'], ['pachtzins', 'Pachtzins'],
  ['zahlungsweise', 'Zahlungsweise'], ['kuendigungsfrist_monate', 'Kündigungsfrist (Monate)'],
  ['auto_verlaengerung_jahre', 'Verlängerung (Jahre)'], ['vertragsdatum', 'Vertragsdatum'],
] as const;
const BEZUG: Record<string, string> = { JAHR: '€ je Jahr (pauschal)', HA: '€ je ha', AR: '€ je ar', QM: '€ je m²' };
const UEBERNEHMBAR = ['vertragsart', 'pachtbeginn', 'pachtende', 'kuendigungsfrist_monate', 'auto_verlaengerung_jahre',
  'zahlungsweise', 'faelligkeitstag', 'aktenzeichen', 'besondere_vereinbarungen'];

function anzeige(feld: string, w: unknown, codes: Record<string, string> = {}): string {
  if (w === null || w === undefined || w === '') return '';
  if (typeof w === 'string' && codes[w]) return codes[w];
  if (feld === 'paechter') {
    const p = w as Partial<Partei>;
    return [[p.nachname_oder_firma, p.vorname].filter(Boolean).join(', '), [p.plz, p.ort].filter(Boolean).join(' ')]
      .filter(Boolean).join(' · ');
  }
  if (feld === 'pachtzins') {
    const z = w as { betrag: number; bezug: string };
    return `${zahl(z.betrag, 2)} ${BEZUG[z.bezug] ?? z.bezug}`;
  }
  if (typeof w === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(w)) return datum(w);
  if (feld.endsWith('_eur') && (typeof w === 'number' || typeof w === 'string')) return `${zahl(w, 2)} €`;
  if (typeof w === 'boolean') return w ? 'ja' : 'nein';
  return String(w);
}

type Props = { mandant: string; dateiId: number | null; zeige: (id: number | null) => void;
  fertig: (nummer: string) => void; abbrechen: () => void };

export function Vertragsscan({ mandant, dateiId, zeige, fertig, abbrechen }: Props) {
  return dateiId === null
    ? <ScanHochladen mandant={mandant} weiter={zeige} abbrechen={abbrechen} />
    : <ScanPruefen key={dateiId} mandant={mandant} dateiId={dateiId} fertig={fertig} abbrechen={abbrechen} />;
}

function ScanHochladen({ mandant, weiter, abbrechen }: { mandant: string; weiter: (id: number) => void;
  abbrechen: () => void }) {
  const [v, setV] = useState<Vorgaben | null>(null);
  const [ziehen, setZiehen] = useState(false);
  const [fortschritt, setFortschritt] = useState('');
  const [fehler, setFehler] = useState('');
  const auswahl = useRef<HTMLInputElement>(null);
  useEffect(() => { api<Vorgaben>(mandant, '/vertragsscan-vorgaben').then(setV).catch((e: Error) => setFehler(e.message)); }, [mandant]);

  const starten = async (datei: File) => {
    setFehler('');
    if (!datei.name.toLowerCase().endsWith('.pdf')) { setFehler('Bitte den Vertragsscan als PDF wählen.'); return; }
    setFortschritt('lädt hoch …');
    try {
      const r = await hochladen<{ datei_id: number; auftrag: { id: number } }>(mandant, '/vertragsscan', datei,
        { dateiname: datei.name });
      setFortschritt('Analyse wartet auf den Start …');
      let ende: { status: string; fehler: string | null } = { status: 'wartend', fehler: null };
      await ereignisse<{ status: string; fortschritt_text: string | null; fehler: string | null }>(mandant,
        `/auftraege/${r.auftrag.id}/verlauf`, (z) => { ende = z; setFortschritt(z.fortschritt_text || 'Analyse läuft …'); });
      if (ende.status === 'fertig') weiter(r.datei_id);
      else { setFehler(ende.fehler ?? 'Die Analyse wurde nicht abgeschlossen.'); setFortschritt(''); }
    } catch (e) {
      setFehler((e as Error).message);
      setFortschritt('');
    }
  };
  const fallen = (e: DragEvent) => {
    e.preventDefault();
    setZiehen(false);
    if (e.dataTransfer.files.length && !fortschritt) starten(e.dataTransfer.files[0]);
  };

  return (
    <section className="detail bearbeitung" aria-label="Vertragsscan">
      <div className="detail-kopf">
        <div><h2>Vertragsscan</h2>
          <p className="leise">Unterschriebenen Vertrag als PDF hochladen – die Angaben werden erkannt und zur Prüfung
            vorgelegt.</p></div>
        <button type="button" className="leise-knopf" onClick={abbrechen} aria-label="Schließen"><Schliessen /></button>
      </div>
      <PflichtHinweis />
      {v && !v.ocr && <p className="hinweis">Die Texterkennung ist auf dem Server nicht verfügbar – gelesen wird nur
        die Textebene des PDFs.</p>}
      <div className={`ablagezone${ziehen ? ' aktiv' : ''}`} onDragOver={(e) => { e.preventDefault(); setZiehen(true); }}
        onDragLeave={() => setZiehen(false)} onDrop={fallen}>
        <span>PDF hierher ziehen oder</span>{' '}
        <button type="button" className="leise-knopf" disabled={Boolean(fortschritt)} onClick={() => auswahl.current?.click()}>
          PDF wählen …</button>
        <input ref={auswahl} type="file" accept="application/pdf,.pdf" hidden aria-label="Vertragsscan wählen"
          onChange={(e) => { if (e.target.files?.[0]) starten(e.target.files[0]); e.target.value = ''; }} />
      </div>
      <p className="leise" role="status" aria-live="polite">{fortschritt}</p>
      {fehler && <p className="warnung" role="alert">{fehler}</p>}
    </section>
  );
}

function ScanPruefen({ mandant, dateiId, fertig, abbrechen }: { mandant: string; dateiId: number;
  fertig: (nummer: string) => void; abbrechen: () => void }) {
  const [a, setA] = useState<Analyse | null>(null);
  const [v, setV] = useState<Vorgaben | null>(null);
  const [zw, setZw] = useState<Zahlungsweisen['zahlungsweisen']>([]);
  const [paechter, setPaechter] = useState<{ id: number; name: string; partei_nr: string }[]>([]);
  const [fehler, setFehler] = useState('');
  const [laeuft, setLaeuft] = useState(false);
  const [vorschau, setVorschau] = useState(false);
  const [ziel, setZiel] = useState<'neu' | 'vorhanden'>('neu');
  const [werte, setWerte] = useState<Werte>({});
  const [neuP, setNeuP] = useState<Werte>({});
  const [lose, setLose] = useState<Los[]>([]);
  const [nummer, setNummer] = useState('');
  const [aktiv, setAktiv] = useState(true);
  const [diffs, setDiffs] = useState<Diff[] | null>(null);
  const [gewaehlt, setGewaehlt] = useState<string[]>([]);
  const [grund, setGrund] = useState('');
  const [grundPflicht, setGrundPflicht] = useState('');

  useEffect(() => {
    let aus = false;
    let t = 0;
    const laden = () => api<Analyse>(mandant, `/vertragsscan/${dateiId}`).then((x) => { if (!aus) setA(x); })
      .catch((e: Error) => {
        if (aus) return;
        if (/läuft noch/.test(e.message)) t = window.setTimeout(laden, 2000);
        else setFehler(e.message);
      });
    laden();
    api<Vorgaben>(mandant, '/vertragsscan-vorgaben').then(setV).catch((e: Error) => { if (!aus) setFehler(e.message); });
    api<Zahlungsweisen>(mandant, '/vertrag-neu').then((x) => setZw(x.zahlungsweisen)).catch(() => undefined);
    allePaechter(mandant, 'aktiv').then(setPaechter).catch(() => undefined);  // nur Vorschläge – Formular geht auch ohne
    return () => { aus = true; window.clearTimeout(t); };
  }, [mandant, dateiId]);

  // Formular aus dem Erkannten vorbelegen, sobald Analyse und Vorgaben da sind
  useEffect(() => {
    if (!a || !v) return;
    const f = (n: string) => a.felder[n]?.wert ?? null;
    const zins = f('pachtzins') as { betrag: number; bezug: string } | null;
    const bester = a.paechter_vorschlaege[0];
    setWerte({
      vertragsnummer: (f('vertragsnummer') as string) || v.vertragsnummer, vertragsart: f('vertragsart') || 'LANDPACHT',
      pachtbeginn: f('pachtbeginn'), pachtende: f('pachtende'), kuendigungsfrist_monate: f('kuendigungsfrist_monate') ?? 6,
      auto_verlaengerung_jahre: f('auto_verlaengerung_jahre') ?? 1, zahlungsweise: f('zahlungsweise') || 'JAEHRLICH',
      faelligkeitstag: f('faelligkeitstag'), aktenzeichen: f('aktenzeichen'),
      besondere_vereinbarungen: f('besondere_vereinbarungen'),
      zins_betrag: zins?.betrag ?? null, zins_bezug: zins?.bezug ?? 'JAHR',
      paechter_id: bester && bester.aehnlichkeit >= 0.9 ? bester.id : 0,
    });
    const p = (f('paechter') ?? {}) as Partial<Partei>;
    setNeuP({ partei_nr: v.partei_nr, anrede: p.anrede ?? '', vorname: p.vorname ?? '',
      nachname_oder_firma: p.nachname_oder_firma ?? '', strasse_hausnr: p.strasse_hausnr ?? '', plz: p.plz ?? '',
      ort: p.ort ?? '', betriebsnummer_lw: p.betriebsnummer_lw ?? '', ansprechpartner: p.ansprechpartner ?? '' });
    const nutzung = (f('nutzungsart') as string) || v.nutzungsarten[0]?.code || '';
    setLose(a.flurstuecke.map((x, i) => ({ an: x.status === 'GEFUNDEN', gml_id: x.gml_id ?? x.kandidaten[0]?.gml_id ?? '',
      los_bezeichnung: `Los ${i + 1} – Flst. ${x.kandidaten[0]?.nummer ?? x.bezeichnung}`, nutzungsart_code: nutzung })));
    if (a.vertrag_vorschlaege.length) { setZiel('vorhanden'); setNummer(a.vertrag_vorschlaege[0].vertragsnummer); }
  }, [a, v]);

  useEffect(() => { setDiffs(null); setGewaehlt([]); }, [nummer]);

  if (fehler && !a) {
    return (
      <section className="detail bearbeitung" aria-label="Vertragsscan prüfen">
        <div className="detail-kopf"><h2>Vertragsscan</h2>
          <button type="button" className="leise-knopf" onClick={abbrechen} aria-label="Schließen"><Schliessen /></button></div>
        <PflichtHinweis />
        <p className="warnung" role="alert">{fehler}</p>
      </section>);
  }
  if (!a || !v) return <section className="detail"><p className="leise" role="status">Analyse läuft …</p></section>;

  const setze = (f: string, x: unknown) => setWerte((w) => ({ ...w, [f]: x }));
  const setzeP = (f: string, x: unknown) => setNeuP((w) => ({ ...w, [f]: x }));
  const setzeLos = (i: number, teil: Partial<Los>) => setLose((l) => l.map((x, j) => (j === i ? { ...x, ...teil } : x)));
  const vorschlagIds = new Set(a.paechter_vorschlaege.map((p) => p.id));
  const paechterOptionen = [{ code: 0, titel: 'Neuer Pächter aus dem Scan' },
    ...a.paechter_vorschlaege.map((p) => ({ code: p.id, titel: `${p.name} (${p.partei_nr}) – ${Math.round(p.aehnlichkeit * 100)} % ähnlich` })),
    ...paechter.filter((p) => !vorschlagIds.has(p.id)).map((p) => ({ code: p.id, titel: `${p.name} (${p.partei_nr})` }))];

  const vergleichswerte = (): Werte => {
    const w: Werte = {};
    for (const k of UEBERNEHMBAR) if (werte[k] !== null && werte[k] !== undefined && werte[k] !== '') w[k] = werte[k];
    if (werte.zins_bezug === 'JAHR' && werte.zins_betrag) w.pachtzins_pauschal_eur = werte.zins_betrag;
    return w;
  };

  const ausfuehren = async (aufruf: () => Promise<{ vertragsnummer: string }>) => {
    setLaeuft(true);
    setFehler('');
    try {
      fertig((await aufruf()).vertragsnummer);
    } catch (e) {
      if (e instanceof BegruendungFehler) {
        setGrundPflicht(e.message);
        window.setTimeout(() => document.getElementById('grund-aktion')?.focus());
      } else setFehler((e as Error).message);
    } finally {
      setLaeuft(false);
    }
  };

  const anlegen = () => {
    if (!String(werte.vertragsnummer ?? '').trim()) { setFehler('Bitte eine Vertragsnummer angeben.'); return; }
    if (!werte.pachtbeginn) { setFehler('Bitte den Pachtbeginn angeben.'); return; }
    if (werte.pachtende && String(werte.pachtende) < String(werte.pachtbeginn)) {
      setFehler('Das Pachtende liegt vor dem Pachtbeginn.'); return;
    }
    if (!werte.paechter_id && (!String(neuP.nachname_oder_firma ?? '').trim() || !String(neuP.partei_nr ?? '').trim())) {
      setFehler('Für den neuen Pächter sind Pächternummer und Name bzw. Firma Pflicht.'); return;
    }
    const { zins_betrag: betrag, zins_bezug: bezug, paechter_id: pid, ...felder } = werte;
    const daten = { ...felder, pachtzins: { betrag: betrag ?? 0, bezug },
      ...(pid ? { paechter_id: pid } : { neuer_paechter: neuP }),
      flurstuecke: lose.filter((l) => l.an && l.gml_id).map(({ an: _, ...l }) => l) };
    ausfuehren(() => schreiben(mandant, `/vertragsscan/${dateiId}/anlegen`, 'POST', { daten }, { grund }));
  };

  const vergleichen = async () => {
    setFehler('');
    try {
      setDiffs(await schreiben<Diff[]>(mandant, `/vertragsscan/${dateiId}/vergleich`, 'POST',
        { vertragsnummer: nummer.trim(), werte: vergleichswerte() }));
      setGewaehlt([]);
    } catch (e) { setFehler((e as Error).message); }
  };

  const zuordnen = () => {
    if (!nummer.trim()) { setFehler('Bitte den Vertrag angeben.'); return; }
    const uebernehmen = Object.fromEntries((diffs ?? []).filter((d) => gewaehlt.includes(d.feld)).map((d) => [d.feld, d.erkannt]));
    ausfuehren(() => schreiben(mandant, `/vertragsscan/${dateiId}/zuordnen`, 'POST',
      { vertragsnummer: nummer.trim(), aktiv, uebernehmen }, { grund }));
  };

  const verwerfen = async () => {
    try {
      await schreiben(mandant, `/vertragsscan/${dateiId}`, 'DELETE', undefined);
      abbrechen();
    } catch (e) { setFehler((e as Error).message); }
  };

  const unterschriften = Object.entries(a.unterschriften);
  const codes = Object.fromEntries([...v.vertragsarten, ...zw].map((x) => [x.code, x.titel]));
  return (
    <section className="detail bearbeitung scan-pruefen" aria-label="Vertragsscan prüfen">
      <div className="detail-kopf">
        <div><h2>Vertragsscan prüfen</h2>
          <p className="leise">{a.dateiname} · {a.seiten} Seite(n)
            {a.ocr_seiten ? ` · ${a.ocr_seiten} per Texterkennung gelesen` : ' · Textebene gelesen'}</p></div>
        <div className="werkzeuge">
          <button type="button" className="leise-knopf" onClick={() => setVorschau(true)}>Scan ansehen</button>
          <button type="button" className="leise-knopf" onClick={abbrechen} aria-label="Schließen"><Schliessen /></button>
        </div>
      </div>
      <PflichtHinweis />
      {vorschau && <DokumentVorschau mandant={mandant} pfad={`/vertragsscan/${dateiId}/inhalt`} titel={a.dateiname}
        schliessen={() => setVorschau(false)} />}
      {!a.ocr_seiten && !a.ocr_verfuegbar && !a.felder.vertragsnummer?.wert && (
        <p className="hinweis">Das PDF hat keine Textebene und die Texterkennung ist nicht verfügbar – bitte die
          Angaben von Hand eintragen.</p>)}

      <h3>Erkannte Angaben</h3>
      <div className="tabelle-rahmen" tabIndex={0} role="region" aria-label="Erkannte Angaben">
      <table className="tabelle erkannt">
        <thead><tr><th>Angabe</th><th>Wert</th><th>Sicherheit</th><th>Fundstelle</th></tr></thead>
        <tbody>
          {ERKANNTE.map(([feld, titel]) => {
            const x = a.felder[feld];
            const s = x?.sicherheit ?? 'fehlt';
            return (
              <tr key={feld}><td>{titel}</td><td>{anzeige(feld, x?.wert, codes)}</td>
                <td className={`sicherheit ${s}`}>{SICHERHEIT[s]}</td>
                <td className="leise fundstelle" title={x?.beleg || undefined}>
                  {x?.seite ? `S. ${x.seite}` : ''}{x?.beleg ? `: „${x.beleg.replace(/\s+/g, ' ')}“` : ''}</td></tr>);
          })}
          {unterschriften.map(([rolle, x]) => (
            <tr key={rolle}><td>Unterschrift {rolle === 'paechter' ? 'Pächter' : rolle === 'verpaechter' ? 'Verpächter' : rolle}</td>
              <td>{x.sicherheit === 'fehlt' ? '' : x.wert ? 'vorhanden' : 'keine erkannt'}</td>
              <td className={`sicherheit ${x.wert === false ? 'unsicher' : x.sicherheit}`}>
                {x.wert === false ? <Badge art="hinweis">bitte prüfen</Badge> : SICHERHEIT[x.sicherheit]}</td>
              <td className="leise">{x.seite ? `S. ${x.seite}` : ''}</td></tr>))}
        </tbody>
      </table>
      </div>

      <fieldset className="ziel">
        <legend>Was soll mit dem Scan geschehen?</legend>
        <label><input type="radio" name="ziel" checked={ziel === 'neu'} onChange={() => setZiel('neu')} />{' '}
          Neuen Vertrag anlegen</label>
        <label><input type="radio" name="ziel" checked={ziel === 'vorhanden'} onChange={() => setZiel('vorhanden')} />{' '}
          Einem vorhandenen Vertrag zuordnen (neue Version des Scans)</label>
      </fieldset>

      {ziel === 'neu' ? (
        <>
          <h3>Vertrag</h3>
          <div className="formular">
            <Feld name="vertragsnummer" titel="Vertragsnummer" werte={werte} setze={setze} pflicht />
            <Auswahl name="vertragsart" titel="Vertragsart" werte={werte} setze={setze} pflicht optionen={v.vertragsarten} />
            <Feld name="aktenzeichen" titel="Aktenzeichen" werte={werte} setze={setze} />
            <Eingabe name="pachtbeginn" titel="Pachtbeginn" werte={werte} setze={setze} typ="date" pflicht />
            <Eingabe name="pachtende" titel="Pachtende" werte={werte} setze={setze} typ="date" hinweis="leer = unbefristet" />
            <Eingabe name="kuendigungsfrist_monate" titel="Kündigungsfrist (Monate)" werte={werte} setze={setze}
              typ="number" min={0} max={60} />
            <Eingabe name="auto_verlaengerung_jahre" titel="Verlängerung (Jahre)" werte={werte} setze={setze}
              typ="number" min={0} max={20} />
            <Auswahl name="zahlungsweise" titel="Zahlungsweise" werte={werte} setze={setze} pflicht optionen={zw} />
            <Eingabe name="zins_betrag" titel="Pachtzins (€)" werte={werte} setze={setze} typ="number" min={0} schritt="0.01" />
            <Auswahl name="zins_bezug" titel="Pachtzins bezogen auf" werte={werte} setze={setze} pflicht
              optionen={Object.entries(BEZUG).map(([code, titel]) => ({ code, titel }))} />
            <Textbereich name="besondere_vereinbarungen" titel="Besondere Vereinbarungen" werte={werte} setze={setze} zeilen={2} />
          </div>

          <h3>Pächter</h3>
          <div className="formular">
            <Auswahl name="paechter_id" titel="Pächter" werte={werte} setze={setze} pflicht breit zahl optionen={paechterOptionen} />
          </div>
          {!werte.paechter_id && (
            <div className="formular">
              <Feld name="partei_nr" titel="Pächternummer" werte={neuP} setze={setzeP} pflicht />
              <Feld name="anrede" titel="Anrede" werte={neuP} setze={setzeP} />
              <Feld name="vorname" titel="Vorname" werte={neuP} setze={setzeP} />
              <Feld name="nachname_oder_firma" titel="Name bzw. Firma" werte={neuP} setze={setzeP} pflicht />
              <Feld name="strasse_hausnr" titel="Straße und Hausnummer" werte={neuP} setze={setzeP} breit />
              <Feld name="plz" titel="PLZ" werte={neuP} setze={setzeP} />
              <Feld name="ort" titel="Ort" werte={neuP} setze={setzeP} />
            </div>)}

          <h3>Pachtflächen aus ALKIS</h3>
          {!lose.length && <p className="leise">Im Scan wurden keine Flurstücke erkannt – Pachtflächen fügen Sie danach
            im Plugin hinzu (im Web ab Phase 3).</p>}
          {lose.length > 0 && (
            <div className="tabelle-rahmen" tabIndex={0} role="region" aria-label="Pachtflächen aus ALKIS"><table className="tabelle">
              <thead><tr><th>übernehmen</th><th>Flurstück laut Scan</th><th>in ALKIS</th><th>Los</th><th>Nutzungsart</th></tr></thead>
              <tbody>
                {a.flurstuecke.map((x, i) => {
                  const l = lose[i];
                  const k = x.kandidaten.find((c) => c.gml_id === l.gml_id);
                  return (
                    <tr key={i}>
                      <td><input type="checkbox" checked={l.an} disabled={!x.kandidaten.length}
                        aria-label={`Flurstück ${x.bezeichnung} übernehmen`} onChange={(e) => setzeLos(i, { an: e.target.checked })} /></td>
                      <td>{x.bezeichnung}</td>
                      <td>{x.kandidaten.length > 1 ? (
                        <select aria-label={`Flurstück ${x.bezeichnung} in ALKIS`} value={l.gml_id}
                          onChange={(e) => setzeLos(i, { gml_id: e.target.value })}>
                          {x.kandidaten.map((c) => <option key={c.gml_id} value={c.gml_id}>
                            {c.gemarkung} Flur {c.flur} Nr. {c.nummer}</option>)}
                        </select>) : k ? `${k.gemarkung} Flur ${k.flur} Nr. ${k.nummer}` : <span className="warnung">{x.hinweis || 'nicht gefunden'}</span>}
                        {k?.flaeche_m2 ? <span className="leise"> · {zahl(k.flaeche_m2, 0)} m²</span> : null}
                        {k?.verpachtet_in && <div className="hinweis">bereits verpachtet: {k.verpachtet_in}</div>}</td>
                      <td><input value={l.los_bezeichnung} aria-label={`Los für Flurstück ${x.bezeichnung}`}
                        onChange={(e) => setzeLos(i, { los_bezeichnung: e.target.value })} /></td>
                      <td><select value={l.nutzungsart_code} aria-label={`Nutzungsart für Flurstück ${x.bezeichnung}`}
                        onChange={(e) => setzeLos(i, { nutzungsart_code: e.target.value })}>
                        {v.nutzungsarten.map((n) => <option key={n.code} value={n.code}>{n.titel}</option>)}</select></td>
                    </tr>);
                })}
              </tbody>
            </table></div>)}
          <p className="leise">Der Vertrag wird als Entwurf angelegt, der Scan als aktive Version gespeichert.</p>
        </>
      ) : (
        <>
          <h3>Vorhandener Vertrag</h3>
          {a.vertrag_vorschlaege.length > 0 && (
            <ul className="vorschlaege">
              {a.vertrag_vorschlaege.map((x) => (
                <li key={x.vertragsnummer}><label><input type="radio" name="scan-vertrag" checked={nummer === x.vertragsnummer}
                  onChange={() => setNummer(x.vertragsnummer)} />{' '}
                  <strong>{x.vertragsnummer}</strong> · {x.paechter_name} · {STATUS_TEXT[x.status] ?? x.status}
                  <span className="leise"> – {x.gruende}</span></label></li>))}
            </ul>)}
          <div className="formular">
            <div className="feld"><label htmlFor="scan-nummer">Vertragsnummer *</label>
              <input id="scan-nummer" value={nummer} onChange={(e) => setNummer(e.target.value)} autoComplete="off" /></div>
          </div>
          <label className="zeile"><input type="checkbox" checked={aktiv} onChange={(e) => setAktiv(e.target.checked)} />{' '}
            als aktive Version (die bisherige bleibt als ältere Version erhalten)</label>
          <div className="knoepfe">
            <button type="button" className="leise-knopf" onClick={vergleichen} disabled={!nummer.trim()}>
              Erkannte Angaben vergleichen</button>
          </div>
          {diffs && !diffs.length && <p className="leise" role="status">Keine Abweichungen zu den gespeicherten Angaben.</p>}
          {diffs && diffs.length > 0 && (
            <div className="tabelle-rahmen" tabIndex={0} role="region" aria-label="Abweichungen"><table className="tabelle">
              <caption>Abweichungen – angehakte Angaben werden in den Vertrag übernommen</caption>
              <thead><tr><th>übernehmen</th><th>Angabe</th><th>gespeichert</th><th>laut Scan</th></tr></thead>
              <tbody>
                {diffs.map((d) => (
                  <tr key={d.feld}>
                    <td><input type="checkbox" checked={gewaehlt.includes(d.feld)} aria-label={`${d.titel} übernehmen`}
                      onChange={(e) => setGewaehlt((g) => (e.target.checked ? [...g, d.feld] : g.filter((x) => x !== d.feld)))} /></td>
                    <td>{d.titel}</td><td>{anzeige(d.feld, d.gespeichert, codes) || '–'}</td><td>{anzeige(d.feld, d.erkannt, codes)}</td>
                  </tr>))}
              </tbody>
            </table></div>)}
        </>
      )}

      <Begruendung wert={grund} setze={setGrund} pflicht={grundPflicht} />
      {fehler && <p className="warnung" role="alert">{fehler}</p>}
      <div className="knoepfe">
        {ziel === 'neu'
          ? <button type="button" className="haupt-knopf" onClick={anlegen} disabled={laeuft}>
            {laeuft ? 'Speichert …' : 'Vertrag anlegen'}</button>
          : <button type="button" className="haupt-knopf" onClick={zuordnen} disabled={laeuft || !nummer.trim()}>
            {laeuft ? 'Speichert …' : 'Scan zuordnen'}</button>}
        <button type="button" className="leise-knopf" onClick={verwerfen} disabled={laeuft}>Scan verwerfen</button>
      </div>
    </section>
  );
}
