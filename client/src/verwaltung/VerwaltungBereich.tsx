// Bereich „Verwaltung“: Stammdaten der Web-Anwendung (Recht stammdaten_pflegen). Mit #310 die Vertragstexte –
// Vorlagen, Textbausteine (versioniert), Verpächter und die Umstellung „Vertragstexte nur im Web“; weitere Seiten
// folgen mit #311. Adresse: /{mandant}/verwaltung[/{seite}[/{id}]]
import { useCallback, useEffect, useState } from 'react';
import { anmelden, api, token } from '../anmeldung';
import { zeitpunkt } from '../format';
import { schreiben } from '../bearbeiten/schreiben';
import { TextEditor } from '../vertragstext/TextEditor';
import { Fehlend, PdfDialog, useKatalog } from '../vertragstext/Vertragstext';
import { LageplanSeite } from './LageplanEinstellungen';
import { KartenkopieSeite } from './KartenkopieEinstellungen';
import { AussendienstSeite } from './AussendienstEinstellungen';
import { KartendiensteSeite } from './KartendiensteEinstellungen';
import { AblageSeite, AufgabenSeite, ErstellerSeite, NamensregelnSeite, NutzungsartenSeite, PachtflaechenSeite, PachtzinsSeite,
  SonstigeDokumenteSeite, TexterkennungSeite, VertraegeSeite, VertragsartenSeite, VorgaengeSeite } from './Stammdaten';
import { Ladezustand, LeerZeile } from '../zustand';
import { useUngespeichert, verwerfenErlaubt } from '../ungespeichert';
import { Schliessen } from '../symbole';
import { SicherungSeite } from './Sicherung';
import { ExcelImportSeite } from './ExcelImport';
import { AlkisImportSeite } from './AlkisImport';
import { AnsichtenSeite } from './Ansichten';

const GRUPPEN = [
  { titel: 'Allgemein', seiten: [
    { id: 'ersteller', titel: 'Ersteller' }, { id: 'vertragsarten', titel: 'Vertragsarten' },
    { id: 'nutzungsarten', titel: 'Nutzungsarten' }, { id: 'pachtzins', titel: 'Pachtzins' },
    { id: 'pachtflaechen', titel: 'Pachtflächen' }, { id: 'aufgaben', titel: 'Aufgaben' }] },
  { titel: 'Dokumente und Abläufe', seiten: [
    { id: 'dokumentablage', titel: 'Dokumentablage' }, { id: 'sonstige-dokumente', titel: 'Sonstige Dokumente' },
    { id: 'texterkennung', titel: 'Texterkennung' }, { id: 'namenserkennung', titel: 'Namenserkennung' },
    { id: 'vertraege', titel: 'Verträge' }, { id: 'vorgaenge', titel: 'Vorgänge' }] },
  { titel: 'Karte und Druck', seiten: [{ id: 'ansichten', titel: 'Ansichten' },
    { id: 'kartendienste', titel: 'Kartendienste' }, { id: 'lageplan', titel: 'Lageplan' },
    { id: 'kartenkopie', titel: 'Kartenkopie' }, { id: 'aussendienst', titel: 'Außendienst' }] },
  { titel: 'Vertragstexte', seiten: [
    { id: 'vertragsvorlagen', titel: 'Vertragsvorlagen' }, { id: 'textbausteine', titel: 'Textbausteine' },
    { id: 'verpaechter', titel: 'Verpächter' }, { id: 'umstellung', titel: 'Vertragstexte im Web' }] },
  // Bestand (Phase 4, #367): nicht an „Stammdaten pflegen“ gebunden – die Mandantenadministration darf einspielen
  { titel: 'Bestand', bestand: true, seiten: [{ id: 'sicherung', titel: 'Sicherung' },
    { id: 'excel-import', titel: 'Excel-Import' }, { id: 'alkis-import', titel: 'ALKIS-Import' }] },
] as const;
/** Seiten der Gruppe „Bestand“ und die Rechte, die sie öffnen */
const SEITEN_RECHTE: Record<string, string[]> = {
  sicherung: ['personendaten_exportieren', 'bestand_verwalten'], 'excel-import': ['importieren'],
  'alkis-import': ['bestand_verwalten'] };

type Typ = { code: string; titel: string };
type Art = { code: string; titel: string; aktiv: boolean };

/** PDF per POST holen (Vorschau mit Musterwerten). */
async function pdf(mandant: string, pfad: string, rumpf: unknown): Promise<{ url: string; fehlend: string[] }> {
  const r = await fetch(`/api/m/${mandant}${pfad}`, { method: 'POST', body: JSON.stringify(rumpf),
    headers: { Authorization: `Bearer ${await token(mandant)}`, 'Content-Type': 'application/json' } });
  if (r.status === 401) { await anmelden(mandant); throw new Error('Anmeldung erforderlich'); }
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail ?? `Fehler ${r.status}`);
  const f = decodeURIComponent(r.headers.get('X-Pacht-Fehlend') ?? '');
  return { url: URL.createObjectURL(await r.blob()), fehlend: f ? f.split(',') : [] };
}

function useGrunddaten(mandant: string) {
  const [typen, setTypen] = useState<Typ[]>([]);
  const [arten, setArten] = useState<Art[]>([]);
  useEffect(() => {
    api<{ arten: Art[] }>(mandant, '/vertrag-neu').then((v) => setArten(v.arten)).catch(() => undefined);
    api<{ abschnitt_typen: Typ[] }>(mandant, '/vertragstext-typen').then((v) => setTypen(v.abschnitt_typen))
      .catch(() => undefined);
  }, [mandant]);
  return { typen, arten };
}

type Props = { mandant: string; rest: string[]; navigiere: (rest: string[], ersetzen?: boolean) => void; rechte: string[] };

export function VerwaltungBereich({ mandant, rest, navigiere, rechte }: Props) {
  const darf = rechte.includes('stammdaten_pflegen');
  const erlaubt = (id: string) => !SEITEN_RECHTE[id] || SEITEN_RECHTE[id].some((r) => rechte.includes(r));
  const gruppen = GRUPPEN.map((g) => ({ ...g, seiten: g.seiten.filter((s) => erlaubt(s.id)) }))
    .filter((g) => g.seiten.length && ('bestand' in g || darf));
  const sichtbar = gruppen.flatMap((g) => [...g.seiten] as { id: string; titel: string }[]);
  const seite = sichtbar.find((s) => s.id === rest[0])?.id ?? sichtbar[0]?.id;
  if (!sichtbar.length) {
    return (
      <div className="verwaltung">
        <h1>Verwaltung</h1>
        <p className="leise">Die Stammdaten pflegt die Fachadministration. Für Ihre Rolle gibt es hier nichts zu tun.</p>
      </div>);
  }
  const id = rest[1] ? (rest[1] === 'neu' ? 'neu' : Number(rest[1])) : null;
  return (
    <div className="verwaltung">
      <h1>Verwaltung</h1>
      <div className="verwaltung-raster">
        <nav aria-label="Stammdaten" className="verwaltung-nav">
          {gruppen.map((g) => (
            <div key={g.titel}>
              <h2 className="leise klein">{g.titel}</h2>
              <ul>{g.seiten.map((s) => (
                <li key={s.id}><button type="button" className={`vt-abschnitt${seite === s.id ? ' gewaehlt' : ''}`}
                  aria-current={seite === s.id ? 'page' : undefined} onClick={() => navigiere([s.id])}>{s.titel}</button></li>))}
              </ul>
            </div>))}
        </nav>
        <section className="verwaltung-inhalt">
          {seite === 'vertragsvorlagen' && (id === null
            ? <VorlagenListe mandant={mandant} oeffne={(x) => navigiere(['vertragsvorlagen', String(x)])} />
            : <VorlageBearbeiten key="vorlage" mandant={mandant} id={id} zurueck={() => navigiere(['vertragsvorlagen'])}
              gespeichert={(x) => navigiere(['vertragsvorlagen', String(x)], true)} />)}
          {seite === 'textbausteine' && (id === null
            ? <BausteinListe mandant={mandant} oeffne={(x) => navigiere(['textbausteine', String(x)])} />
            : <BausteinBearbeiten key="baustein" mandant={mandant} id={id} zurueck={() => navigiere(['textbausteine'])}
              gespeichert={(x) => navigiere(['textbausteine', String(x)], true)} />)}
          {seite === 'verpaechter' && <Verpaechter mandant={mandant} />}
          {seite === 'ersteller' && <ErstellerSeite mandant={mandant} />}
          {seite === 'vertragsarten' && <VertragsartenSeite mandant={mandant} />}
          {seite === 'nutzungsarten' && <NutzungsartenSeite mandant={mandant} />}
          {seite === 'pachtzins' && <PachtzinsSeite mandant={mandant} />}
          {seite === 'pachtflaechen' && <PachtflaechenSeite mandant={mandant} />}
          {seite === 'aufgaben' && <AufgabenSeite mandant={mandant} />}
          {seite === 'dokumentablage' && <AblageSeite mandant={mandant} />}
          {seite === 'sonstige-dokumente' && <SonstigeDokumenteSeite mandant={mandant} />}
          {seite === 'texterkennung' && <TexterkennungSeite mandant={mandant} />}
          {seite === 'namenserkennung' && <NamensregelnSeite mandant={mandant} />}
          {seite === 'vertraege' && <VertraegeSeite mandant={mandant} />}
          {seite === 'vorgaenge' && <VorgaengeSeite mandant={mandant} />}
          {seite === 'lageplan' && <LageplanSeite mandant={mandant} />}
          {seite === 'kartenkopie' && <KartenkopieSeite mandant={mandant} />}
          {seite === 'aussendienst' && <AussendienstSeite mandant={mandant} />}
          {seite === 'kartendienste' && <KartendiensteSeite mandant={mandant} />}
          {seite === 'ansichten' && <AnsichtenSeite mandant={mandant} id={id}
            oeffne={(x) => navigiere(['ansichten', String(x)])} zurueck={() => navigiere(['ansichten'])} />}
          {seite === 'umstellung' && <Umstellung mandant={mandant} />}
          {seite === 'sicherung' && <SicherungSeite mandant={mandant} rechte={rechte} />}
          {seite === 'excel-import' && <ExcelImportSeite mandant={mandant} />}
          {seite === 'alkis-import' && <AlkisImportSeite mandant={mandant} />}
        </section>
      </div>
    </div>
  );
}

// --- Vorlagen ----------------------------------------------------------------------------------------------------
type VorlageKurz = { id: number; bezeichnung: string; vertragsart: string | null; titel: string; aktiv: boolean;
  anzahl_abschnitte: number };
type VAbschnitt = { titel: string; abschnitt_typ: string; pflicht: boolean; nummeriert: boolean;
  standard_baustein_id: number | null };
type Vorlage = { id?: number; bezeichnung: string; vertragsart_code: string | null; titel: string; aktiv: boolean;
  layout: Record<string, string | number | boolean>; abschnitte: VAbschnitt[]; version?: string };
type BausteinKurz = { id: number; bezeichnung: string; abschnitt_typ: string; vertragsarten: string[]; aktiv: boolean;
  version: number; bearbeiter: string | null; geaendert_am: string };

function VorlagenListe({ mandant, oeffne }: { mandant: string; oeffne: (id: number | 'neu') => void }) {
  const [liste, setListe] = useState<VorlageKurz[] | null>(null);
  const [inaktive, setInaktive] = useState(false);
  const [fehler, setFehler] = useState('');
  const laden = useCallback(() => {
    api<VorlageKurz[]>(mandant, `/vertragsvorlagen?inaktive=${inaktive}`).then(setListe).catch((e: Error) => setFehler(e.message));
  }, [mandant, inaktive]);
  useEffect(laden, [laden]);
  return (
    <>
      <div className="liste-kopf">
        <h2>Vertragsvorlagen</h2>
        <p className="leise">Eine Vorlage legt je Vertragsart die Abschnitte (§) mit ihrem Standard-Textbaustein und das
          Seitenlayout fest. Verträge übernehmen beim Anlegen des Entwurfs eine Kopie.</p>
        <div className="werkzeuge">
          <button className="haupt-knopf" onClick={() => oeffne('neu')}>Neue Vorlage</button>
          <button className="leise-knopf" onClick={() => schreiben(mandant, '/vertragsvorlagen/grundgerueste', 'POST', undefined)
            .then(laden).catch((e: Error) => setFehler(e.message))}>Fehlende Grundgerüste anlegen</button>
          <label className="zeile"><input type="checkbox" checked={inaktive} onChange={(e) => setInaktive(e.target.checked)} /> inaktive zeigen</label>
        </div>
        {fehler && <p className="warnung" role="alert">{fehler}</p>}
      </div>
      <div className="tabelle-rahmen"><table className="tabelle">
        <thead><tr><th>Bezeichnung</th><th>Vertragsart</th><th>Überschrift</th><th className="rechts">Abschnitte</th><th>aktiv</th></tr></thead>
        <tbody>
          {liste?.map((v) => (
            <tr key={v.id}><td><button type="button" className="verweis-knopf" onClick={() => oeffne(v.id)}>{v.bezeichnung}</button></td>
              <td>{v.vertragsart ?? 'alle'}</td><td>{v.titel}</td><td className="rechts">{v.anzahl_abschnitte}</td>
              <td>{v.aktiv ? 'ja' : 'nein'}</td></tr>))}
          {liste && !liste.length && <LeerZeile spalten={5}>Noch keine Vorlage.</LeerZeile>}
        </tbody>
      </table></div>
    </>
  );
}

const LAYOUT_ZAHLEN: [string, string][] = [['rand_links_mm', 'Rand links (mm)'], ['rand_rechts_mm', 'Rand rechts (mm)'],
  ['rand_oben_mm', 'Rand oben (mm)'], ['rand_unten_mm', 'Rand unten (mm)'], ['kopf_hoehe_mm', 'Höhe Kopfzeile (mm)'],
  ['fuss_hoehe_mm', 'Höhe Fußzeile (mm)'], ['schriftgroesse', 'Schriftgröße (pt)']];

function VorlageBearbeiten({ mandant, id, zurueck, gespeichert }: { mandant: string; id: number | 'neu';
  zurueck: () => void; gespeichert: (id: number) => void }) {
  const katalog = useKatalog(mandant);
  const { typen, arten } = useGrunddaten(mandant);
  const [v, setV] = useState<Vorlage | null>(null);
  const [bausteine, setBausteine] = useState<BausteinKurz[]>([]);
  const [fehler, setFehler] = useState('');
  const [meldung, setMeldung] = useState('');
  const [geaendert, setGeaendert] = useState(false);
  const freigeben = useUngespeichert(geaendert);
  const [vorschau, setVorschau] = useState<string | null>(null);
  const [fehlend, setFehlend] = useState<string[]>([]);
  const [loeschen, setLoeschen] = useState(false);

  useEffect(() => {
    api<BausteinKurz[]>(mandant, '/vertragsbausteine').then(setBausteine).catch(() => undefined);
    if (id === 'neu') {
      api<{ standard_layout: Vorlage['layout'] }>(mandant, '/vertragstext-typen').then((x) => setV({
        bezeichnung: '', vertragsart_code: null, titel: '', aktiv: true, layout: x.standard_layout,
        abschnitte: [{ titel: 'Vertragsparteien', abschnitt_typ: 'VERTRAGSPARTEIEN', pflicht: true, nummeriert: false,
          standard_baustein_id: null }] })).catch((e: Error) => setFehler(e.message));
    } else {
      api<Vorlage>(mandant, `/vertragsvorlagen/${id}/bearbeiten`).then(setV).catch((e: Error) => setFehler(e.message));
    }
  }, [mandant, id]);
  if (!v || !katalog) return <Ladezustand fehler={fehler} />;
  const setze = (teil: Partial<Vorlage>) => { setV({ ...v, ...teil }); setGeaendert(true); setMeldung(''); };
  const setzeA = (i: number, teil: Partial<VAbschnitt>) =>
    setze({ abschnitte: v.abschnitte.map((a, j) => (j === i ? { ...a, ...teil } : a)) });
  const setzeL = (k: string, w: string | number | boolean) => setze({ layout: { ...v.layout, [k]: w } });
  const passend = (a: VAbschnitt) => bausteine.filter((b) => b.abschnitt_typ === a.abschnitt_typ && (b.aktiv || b.id === a.standard_baustein_id)
    && (!v.vertragsart_code || !b.vertragsarten.length || b.vertragsarten.includes(v.vertragsart_code)));

  const speichern = async () => {
    setFehler('');
    try {
      const r = id === 'neu'
        ? await schreiben<Vorlage & { id: number }>(mandant, '/vertragsvorlagen', 'POST', { daten: v })
        : await schreiben<Vorlage & { id: number }>(mandant, `/vertragsvorlagen/${id}`, 'PUT', { daten: v, version: v.version });
      setV(r); setGeaendert(false); freigeben(); setMeldung('Gespeichert.');
      if (id === 'neu') gespeichert(r.id);
    } catch (e) { setFehler((e as Error).message); }
  };
  const ansehen = async () => {
    try { const r = await pdf(mandant, '/vertragsvorlagen/vorschau', { vorlage: v }); setVorschau(r.url); setFehlend(r.fehlend); }
    catch (e) { setFehler((e as Error).message); }
  };

  return (
    <div className="vorlage-bearbeiten">
      <div className="liste-kopf">
        <h2>{id === 'neu' ? 'Neue Vorlage' : v.bezeichnung}</h2>
        <div className="werkzeuge">
          <button className="leise-knopf" onClick={() => { if (verwerfenErlaubt(geaendert)) { freigeben(); zurueck(); } }}>
            ← Alle Vorlagen</button>
          <button className="haupt-knopf" disabled={!geaendert} onClick={speichern}>{geaendert ? 'Speichern' : 'Gespeichert'}</button>
          <button className="leise-knopf" onClick={ansehen}>Vorschau mit Musterwerten</button>
          {id !== 'neu' && <button className="leise-knopf gefahr-text" onClick={() => setLoeschen(true)}>Löschen …</button>}
        </div>
        {meldung && <p className="erfolg" role="status">{meldung}</p>}
        {fehler && <p className="warnung" role="alert">{fehler}</p>}
        <Fehlend liste={fehlend} />
        {loeschen && (
          <div className="rueckfrage" role="group" aria-label="Vorlage löschen">
            <p>Vorlage „{v.bezeichnung}“ löschen? Entwürfe und Textbausteine bleiben erhalten.</p>
            <div className="knoepfe">
              <button className="haupt-knopf gefahr" onClick={() => schreiben(mandant, `/vertragsvorlagen/${id}`, 'DELETE', undefined)
                .then(zurueck).catch((e: Error) => setFehler(e.message))}>Wirklich löschen</button>
              <button className="leise-knopf" onClick={() => setLoeschen(false)}>Abbrechen</button>
            </div>
          </div>)}
      </div>
      <div className="formular">
        <div className="feld breit"><label htmlFor="vl-bez">Bezeichnung *</label>
          <input id="vl-bez" value={v.bezeichnung} onChange={(e) => setze({ bezeichnung: e.target.value })} /></div>
        <div className="feld"><label htmlFor="vl-art">Vertragsart</label>
          <select id="vl-art" value={v.vertragsart_code ?? ''} onChange={(e) => setze({ vertragsart_code: e.target.value || null })}>
            <option value="">alle Vertragsarten</option>
            {arten.map((a) => <option key={a.code} value={a.code}>{a.titel}</option>)}</select></div>
        <div className="feld breit"><label htmlFor="vl-titel">Überschrift des Vertrags</label>
          <input id="vl-titel" value={v.titel} onChange={(e) => setze({ titel: e.target.value })} /></div>
        <label className="zeile"><input type="checkbox" checked={v.aktiv} onChange={(e) => setze({ aktiv: e.target.checked })} /> aktiv</label>
      </div>

      <h3>Abschnitte</h3>
      <div className="tabelle-rahmen" tabIndex={0} role="region" aria-label="Abschnitte der Vorlage"><table className="tabelle">
        <thead><tr><th>#</th><th>Titel</th><th>Art</th><th>Standard-Textbaustein</th><th>Pflicht</th><th>§</th><th /></tr></thead>
        <tbody>{v.abschnitte.map((a, i) => (
          <tr key={i}>
            <td>{i + 1}</td>
            <td><input aria-label={`Titel Abschnitt ${i + 1}`} value={a.titel} onChange={(e) => setzeA(i, { titel: e.target.value })} /></td>
            <td><select aria-label={`Art Abschnitt ${i + 1}`} value={a.abschnitt_typ}
              onChange={(e) => setzeA(i, { abschnitt_typ: e.target.value, standard_baustein_id: null })}>
              {typen.map((t) => <option key={t.code} value={t.code}>{t.titel}</option>)}</select></td>
            <td><select aria-label={`Textbaustein Abschnitt ${i + 1}`} value={a.standard_baustein_id ?? ''}
              onChange={(e) => setzeA(i, { standard_baustein_id: e.target.value ? Number(e.target.value) : null })}>
              <option value="">– leer –</option>
              {passend(a).map((b) => <option key={b.id} value={b.id}>{b.bezeichnung} (V{b.version})</option>)}</select></td>
            <td><input type="checkbox" aria-label={`Abschnitt ${i + 1} Pflicht`} checked={a.pflicht} onChange={(e) => setzeA(i, { pflicht: e.target.checked })} /></td>
            <td><input type="checkbox" aria-label={`Abschnitt ${i + 1} nummeriert`} checked={a.nummeriert} onChange={(e) => setzeA(i, { nummeriert: e.target.checked })} /></td>
            <td className="aktionen-zelle">
              <button type="button" className="leise-knopf klein" disabled={i === 0} aria-label={`Abschnitt ${i + 1} nach oben`}
                onClick={() => { const l = [...v.abschnitte]; [l[i - 1], l[i]] = [l[i], l[i - 1]]; setze({ abschnitte: l }); }}>↑</button>
              <button type="button" className="leise-knopf klein" disabled={i === v.abschnitte.length - 1} aria-label={`Abschnitt ${i + 1} nach unten`}
                onClick={() => { const l = [...v.abschnitte]; [l[i + 1], l[i]] = [l[i], l[i + 1]]; setze({ abschnitte: l }); }}>↓</button>
              <button type="button" className="leise-knopf klein" aria-label={`Abschnitt ${i + 1} entfernen`}
                onClick={() => setze({ abschnitte: v.abschnitte.filter((_, j) => j !== i) })}><Schliessen /></button>
            </td>
          </tr>))}</tbody>
      </table></div>
      <button type="button" className="leise-knopf" onClick={() => setze({ abschnitte: [...v.abschnitte,
        { titel: 'Neuer Abschnitt', abschnitt_typ: 'SONSTIGES', pflicht: false, nummeriert: true, standard_baustein_id: null }] })}>
        + Abschnitt</button>

      <h3>Seite</h3>
      <div className="formular">
        {LAYOUT_ZAHLEN.map(([k, t]) => (
          <div className="feld" key={k}><label htmlFor={`vl-${k}`}>{t}</label>
            <input id={`vl-${k}`} type="number" step="0.5" min={0} value={Number(v.layout[k] ?? 0)}
              onChange={(e) => setzeL(k, Number(e.target.value))} /></div>))}
        <div className="feld"><label htmlFor="vl-schrift">Schrift</label>
          <input id="vl-schrift" value={String(v.layout.schrift ?? '')} onChange={(e) => setzeL('schrift', e.target.value)} /></div>
      </div>
      <div className="zeile-optionen">
        <label><input type="checkbox" checked={Boolean(v.layout.unterschrift)} onChange={(e) => setzeL('unterschrift', e.target.checked)} /> Unterschriftenblock</label>
        <label><input type="checkbox" checked={Boolean(v.layout.anlagenverzeichnis)} onChange={(e) => setzeL('anlagenverzeichnis', e.target.checked)} /> Anlagenverzeichnis</label>
        <label><input type="checkbox" checked={Boolean(v.layout.briefbogen)} onChange={(e) => setzeL('briefbogen', e.target.checked)} /> eigener Kopf auf Seite 1 (Briefbogen)</label>
      </div>
      <h3>Kopfzeile</h3>
      <TextEditor kompakt bereich="kopf_fuss" html={String(v.layout.kopf_html ?? '')} katalog={katalog} titel="Kopfzeile der Vorlage"
        aendern={(h) => setzeL('kopf_html', h)} />
      {Boolean(v.layout.briefbogen) && (
        <>
          <h3>Kopf der ersten Seite</h3>
          <TextEditor kompakt bereich="kopf_fuss" html={String(v.layout.kopf_erste_seite_html ?? '')} katalog={katalog}
            titel="Kopf der ersten Seite der Vorlage" aendern={(h) => setzeL('kopf_erste_seite_html', h)} />
        </>)}
      <h3>Fußzeile</h3>
      <TextEditor kompakt bereich="kopf_fuss" html={String(v.layout.fuss_html ?? '')} katalog={katalog} titel="Fußzeile der Vorlage"
        aendern={(h) => setzeL('fuss_html', h)} />
      {vorschau && <PdfDialog url={vorschau} titel="Vorschau der Vorlage" schliessen={() => { URL.revokeObjectURL(vorschau); setVorschau(null); }} />}
    </div>
  );
}

// --- Textbausteine -----------------------------------------------------------------------------------------------
type Baustein = { id?: number; bezeichnung: string; abschnitt_typ: string; vertragsarten: string[]; aktiv: boolean;
  inhalt_html: string; version?: number; versionen?: { version: number; bearbeiter: string | null; erstellt_am: string;
    inhalt_html: string }[] };

function BausteinListe({ mandant, oeffne }: { mandant: string; oeffne: (id: number | 'neu') => void }) {
  const { typen, arten } = useGrunddaten(mandant);
  const [liste, setListe] = useState<BausteinKurz[] | null>(null);
  const [ladefehler, setLadefehler] = useState('');
  const [typ, setTyp] = useState('');
  const [art, setArt] = useState('');
  const [inaktive, setInaktive] = useState(false);
  useEffect(() => {
    api<BausteinKurz[]>(mandant, `/vertragsbausteine?${new URLSearchParams({ typ, art, inaktive: String(inaktive) })}`)
      .then((l) => { setListe(l); setLadefehler(''); }).catch((e: Error) => setLadefehler(e.message));
  }, [mandant, typ, art, inaktive]);
  const typText = Object.fromEntries(typen.map((t) => [t.code, t.titel]));
  const artText = Object.fromEntries(arten.map((a) => [a.code, a.titel]));
  return (
    <>
      <div className="liste-kopf">
        <h2>Textbausteine</h2>
        <p className="leise">Textbausteine füllen die Abschnitte der Vorlagen. Jede Änderung am Text wird eine neue
          Version; Verträge behalten ihre Kopie.</p>
        <div className="werkzeuge">
          <button className="haupt-knopf" onClick={() => oeffne('neu')}>Neuer Textbaustein</button>
          <select aria-label="Abschnitt" value={typ} onChange={(e) => setTyp(e.target.value)}>
            <option value="">alle Abschnitte</option>{typen.map((t) => <option key={t.code} value={t.code}>{t.titel}</option>)}</select>
          <select aria-label="Vertragsart" value={art} onChange={(e) => setArt(e.target.value)}>
            <option value="">alle Vertragsarten</option>{arten.map((a) => <option key={a.code} value={a.code}>{a.titel}</option>)}</select>
          <label className="zeile"><input type="checkbox" checked={inaktive} onChange={(e) => setInaktive(e.target.checked)} /> inaktive zeigen</label>
        </div>
      </div>
      <div className="tabelle-rahmen"><table className="tabelle">
        <thead><tr><th>Bezeichnung</th><th>Abschnitt</th><th>Vertragsarten</th><th className="rechts">Version</th><th>geändert</th><th>aktiv</th></tr></thead>
        <tbody>
          {liste?.map((b) => (
            <tr key={b.id}><td><button type="button" className="verweis-knopf" onClick={() => oeffne(b.id)}>{b.bezeichnung}</button></td>
              <td>{typText[b.abschnitt_typ] ?? b.abschnitt_typ}</td>
              <td>{b.vertragsarten.length ? b.vertragsarten.map((c) => artText[c] ?? c).join(', ') : 'alle'}</td>
              <td className="rechts">{b.version}</td><td>{zeitpunkt(b.geaendert_am)}{b.bearbeiter ? ` · ${b.bearbeiter}` : ''}</td>
              <td>{b.aktiv ? 'ja' : 'nein'}</td></tr>))}
          {liste && !liste.length && <LeerZeile spalten={6}>Keine Textbausteine.</LeerZeile>}
          {!liste && <LeerZeile spalten={6}><Ladezustand fehler={ladefehler} /></LeerZeile>}
        </tbody>
      </table></div>
    </>
  );
}

function BausteinBearbeiten({ mandant, id, zurueck, gespeichert }: { mandant: string; id: number | 'neu';
  zurueck: () => void; gespeichert: (id: number) => void }) {
  const katalog = useKatalog(mandant);
  const { typen, arten } = useGrunddaten(mandant);
  const [b, setB] = useState<Baustein | null>(null);
  const [fehler, setFehler] = useState('');
  const [meldung, setMeldung] = useState('');
  const [geaendert, setGeaendert] = useState(false);
  const freigeben = useUngespeichert(geaendert);
  const [vorschau, setVorschau] = useState<string | null>(null);
  const [fehlend, setFehlend] = useState<string[]>([]);
  useEffect(() => {
    if (id === 'neu') setB({ bezeichnung: '', abschnitt_typ: 'SONSTIGES', vertragsarten: [], aktiv: true, inhalt_html: '<p></p>' });
    else api<Baustein>(mandant, `/vertragsbausteine/${id}`).then(setB).catch((e: Error) => setFehler(e.message));
  }, [mandant, id]);
  if (!b || !katalog) return <Ladezustand fehler={fehler} />;
  const setze = (teil: Partial<Baustein>) => { setB({ ...b, ...teil }); setGeaendert(true); setMeldung(''); };
  const daten = { bezeichnung: b.bezeichnung, abschnitt_typ: b.abschnitt_typ, vertragsarten: b.vertragsarten, aktiv: b.aktiv,
    inhalt_html: b.inhalt_html };
  const speichern = async () => {
    setFehler('');
    try {
      const r = id === 'neu'
        ? await schreiben<Baustein & { id: number }>(mandant, '/vertragsbausteine', 'POST', { daten })
        : await schreiben<Baustein & { id: number }>(mandant, `/vertragsbausteine/${id}`, 'PUT', { daten, version: b.version });
      setB(r); setGeaendert(false); freigeben(); setMeldung(`Gespeichert – Version ${r.version}.`);
      if (id === 'neu') gespeichert(r.id);
    } catch (e) { setFehler((e as Error).message); }
  };
  const ansehen = async () => {
    try { const r = await pdf(mandant, '/vertragsbausteine/vorschau', { inhalt_html: b.inhalt_html }); setVorschau(r.url); setFehlend(r.fehlend); }
    catch (e) { setFehler((e as Error).message); }
  };
  return (
    <div className="baustein-bearbeiten">
      <div className="liste-kopf">
        <h2>{id === 'neu' ? 'Neuer Textbaustein' : `${b.bezeichnung} (Version ${b.version})`}</h2>
        <div className="werkzeuge">
          <button className="leise-knopf" onClick={() => { if (verwerfenErlaubt(geaendert)) { freigeben(); zurueck(); } }}>
            ← Alle Textbausteine</button>
          <button className="haupt-knopf" disabled={!geaendert} onClick={speichern}>{geaendert ? 'Speichern' : 'Gespeichert'}</button>
          <button className="leise-knopf" onClick={ansehen}>Vorschau mit Musterwerten</button>
        </div>
        {meldung && <p className="erfolg" role="status">{meldung}</p>}
        {fehler && <p className="warnung" role="alert">{fehler}</p>}
        <Fehlend liste={fehlend} />
      </div>
      <div className="formular">
        <div className="feld breit"><label htmlFor="bs-bez">Bezeichnung *</label>
          <input id="bs-bez" value={b.bezeichnung} onChange={(e) => setze({ bezeichnung: e.target.value })} /></div>
        <div className="feld"><label htmlFor="bs-typ">Abschnitt</label>
          <select id="bs-typ" value={b.abschnitt_typ} onChange={(e) => setze({ abschnitt_typ: e.target.value })}>
            {typen.map((t) => <option key={t.code} value={t.code}>{t.titel}</option>)}</select></div>
        <label className="zeile"><input type="checkbox" checked={b.aktiv} onChange={(e) => setze({ aktiv: e.target.checked })} /> aktiv</label>
      </div>
      <fieldset className="zeile-optionen"><legend>Gilt für (keine Auswahl: alle Vertragsarten)</legend>
        {arten.map((a) => (
          <label key={a.code}><input type="checkbox" checked={b.vertragsarten.includes(a.code)}
            onChange={(e) => setze({ vertragsarten: e.target.checked ? [...b.vertragsarten, a.code] : b.vertragsarten.filter((x) => x !== a.code) })} /> {a.titel}</label>))}
      </fieldset>
      <TextEditor html={b.inhalt_html} katalog={katalog} titel="Text des Bausteins" aendern={(h) => setze({ inhalt_html: h })} />
      {b.versionen && b.versionen.length > 1 && (
        <details className="versionen"><summary>Frühere Versionen ({b.versionen.length - 1})</summary>
          <ul>{b.versionen.slice(1).map((x) => (
            <li key={x.version}>Version {x.version} · {zeitpunkt(x.erstellt_am)}{x.bearbeiter ? ` · ${x.bearbeiter}` : ''}{' '}
              <button type="button" className="leise-knopf klein" onClick={() => setze({ inhalt_html: x.inhalt_html })}>
                Text übernehmen</button></li>))}</ul>
        </details>)}
      {vorschau && <PdfDialog url={vorschau} titel="Vorschau des Textbausteins" schliessen={() => { URL.revokeObjectURL(vorschau); setVorschau(null); }} />}
    </div>
  );
}

// --- Verpächter und Umstellung -----------------------------------------------------------------------------------
const VP: [string, string, string][] = [['name', 'Name', 'z. B. Stadt Musterstadt'],
  ['anschrift', 'Anschrift', 'z. B. Rathausplatz 1, 48143 Musterstadt'], ['ort', 'Ort', 'für „Ort, den …“'],
  ['vertreten', 'Vertreten durch', 'z. B. vertreten durch den Bürgermeister']];

function Verpaechter({ mandant }: { mandant: string }) {
  const [w, setW] = useState<Record<string, string> | null>(null);
  const [meldung, setMeldung] = useState('');
  const [fehler, setFehler] = useState('');
  useEffect(() => { api<Record<string, string>>(mandant, '/vertragstext-verpaechter').then(setW).catch((e: Error) => setFehler(e.message)); }, [mandant]);
  if (!w) return <Ladezustand fehler={fehler} />;
  return (
    <>
      <h2>Verpächter</h2>
      <p className="leise">Für die Platzhalter «Verpächter.Name», «Verpächter.Anschrift», «Verpächter.Ort» und
        «Verpächter.Vertreten» in allen Vertragstexten.</p>
      <div className="formular">
        {VP.map(([k, t, tip]) => (
          <div className="feld breit" key={k}><label htmlFor={`vp-${k}`}>{t}</label>
            <input id={`vp-${k}`} value={w[k] ?? ''} placeholder={tip} onChange={(e) => { setW({ ...w, [k]: e.target.value }); setMeldung(''); }} /></div>))}
      </div>
      {meldung && <p className="erfolg" role="status">{meldung}</p>}
      {fehler && <p className="warnung" role="alert">{fehler}</p>}
      <button className="haupt-knopf" onClick={() => schreiben<Record<string, string>>(mandant, '/vertragstext-verpaechter', 'PUT', { angaben: w })
        .then((r) => { setW(r); setMeldung('Gespeichert.'); setFehler(''); }).catch((e: Error) => setFehler(e.message))}>Speichern</button>
    </>
  );
}

type UmStand = { nur_im_web: boolean; bausteine: number; vorlagen: number; entwuerfe: number;
  umgestellt?: { bausteine: number; vorlagen: number; entwuerfe: number } };

function Umstellung({ mandant }: { mandant: string }) {
  const [s, setS] = useState<UmStand | null>(null);
  const [fehler, setFehler] = useState('');
  const [laeuft, setLaeuft] = useState(false);
  useEffect(() => { api<UmStand>(mandant, '/vertragstext-umstellung').then(setS).catch((e: Error) => setFehler(e.message)); }, [mandant]);
  const setzen = async (aktiv: boolean) => {
    setLaeuft(true); setFehler('');
    try { setS(await schreiben<UmStand>(mandant, '/vertragstext-umstellung', 'POST', { aktiv })); }
    catch (e) { setFehler((e as Error).message); } finally { setLaeuft(false); }
  };
  if (!s) return <Ladezustand fehler={fehler} />;
  const alt = s.bausteine + s.vorlagen + s.entwuerfe;
  return (
    <>
      <h2>Vertragstexte im Web</h2>
      <p>Vertragstexte, Vorlagen und Textbausteine werden ab Phase 2 nur noch im Web bearbeitet. Das QGIS-Plugin zeigt
        und druckt sie weiter, sperrt aber seinen Editor.</p>
      <p role="status"><strong>{s.nur_im_web ? '✓ Umgestellt: Bearbeitung nur im Web.' : 'Noch nicht umgestellt: das Plugin kann Vertragstexte noch bearbeiten.'}</strong></p>
      {s.umgestellt && <p className="erfolg" role="status">Übernommen: {s.umgestellt.bausteine} Textbaustein(e) als neue Version,
        {' '}{s.umgestellt.vorlagen} Vorlage(n), {s.umgestellt.entwuerfe} Entwurf/Entwürfe.</p>}
      <p className="leise">Noch im Format des Plugins: {s.bausteine} Textbaustein(e), {s.vorlagen} Vorlage(n),
        {' '}{s.entwuerfe} Entwurf/Entwürfe{alt ? ' – sie werden bei der Umstellung einmalig übernommen (Textbausteine als neue Version, die alte bleibt).' : '.'}</p>
      {fehler && <p className="warnung" role="alert">{fehler}</p>}
      <div className="knoepfe">
        {!s.nur_im_web || alt
          ? <button className="haupt-knopf" disabled={laeuft} onClick={() => setzen(true)}>
            {s.nur_im_web ? 'Restliche Texte übernehmen' : 'Übernehmen und Editor im Plugin sperren'}</button> : null}
        {s.nur_im_web && <button className="leise-knopf" disabled={laeuft} onClick={() => setzen(false)}>
          Bearbeitung im Plugin wieder erlauben</button>}
      </div>
    </>
  );
}
