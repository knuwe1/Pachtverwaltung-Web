// Bereich „Auswertungen“ (Phase 1.6, #288): Kennzahlen, Auswertungen des Plugins (Tabelle mit Summen und einfachem
// Balkendiagramm) und – mit Recht „vorgaenge_pruefen“ – das Vorgangsjournal mit Filtern und CSV-Export.
// Phase 4.8 (#374): Stichtage, Export CSV/XLSX, Statistikbericht (PDF), eigene Auswertungen pflegen, Kartenthemen.
// Sicherheit #44: Zugriffsprotokoll (wer hat welche Personendaten exportiert oder angesehen), Recht „vorgaenge_pruefen“.
// Adresse: /{mandant}/auswertungen[/kennzahlen|/auswertung/{code}|/bericht|/eigene[/{id}|/neu]|/karte|/journal|/zugriffe]
import { useEffect, useState, type KeyboardEvent } from 'react';
import { api, datei, speichern } from '../anmeldung';
import { datum, zahl, zeitpunkt } from '../format';
import { useLive } from '../live';
import { Laedt } from '../zustand';
import { Badge } from '../badge';
import { BerichtSeite, EigeneAuswertungen, ExportKnoepfe, Kartenthemen, Stichtage } from './StatistikPflege';

type Kennzahl = { code: string; titel: string; typ: string; text: string; hinweis: string; warnung: boolean;
  aenderung: string };
export type Katalog = { gruppe: string; auswertungen: { code: string; titel: string; beschreibung: string; sql: boolean }[] }[];
type Spalte = { name: string; titel: string; typ: string; summe: boolean };
export type Ergebnis = { code: string; titel: string; beschreibung: string; spalten: Spalte[];
  zeilen: Record<string, unknown>[]; summen: Record<string, number> | null; stand: string; begrenzt: boolean;
  diagramm: { art: string; labels: string[]; reihen: { titel: string; werte: number[] }[] } | null };

/** Wert nach Spaltentyp wie im Plugin (statistik.wert_text). */
export function wertText(w: unknown, typ: string): string {
  if (w === null || w === undefined || w === '') return '';
  switch (typ) {
    case 'zahl': return zahl(w as number, 0);
    case 'ha': return `${zahl(w as number, 2)} ha`;
    case 'euro': return `${zahl(w as number, 2)} €`;
    case 'euro_ha': return `${zahl(w as number, 2)} €/ha`;
    case 'prozent': return `${zahl(w as number, 1)} %`;
    case 'datum': return datum(String(w));
    default: return typeof w === 'boolean' ? (w ? 'ja' : 'nein') : String(w);
  }
}
const RECHTS = new Set(['zahl', 'ha', 'euro', 'euro_ha', 'prozent']);

type Props = { mandant: string; rest: string[]; navigiere: (rest: string[]) => void; rechte: string[] };

export function AuswertungenBereich({ mandant, rest, navigiere, rechte }: Props) {
  const journalErlaubt = rechte.includes('vorgaenge_pruefen');
  const pflegen = rechte.includes('eigene_auswertungen');
  const REITER = [
    { id: 'kennzahlen', titel: 'Kennzahlen' },
    { id: 'auswertung', titel: 'Auswertungen' },
    ...(pflegen ? [{ id: 'eigene', titel: 'Eigene Auswertungen' }] : []),
    { id: 'karte', titel: 'Kartenthemen' },
    ...(journalErlaubt ? [{ id: 'journal', titel: 'Vorgangsjournal' }, { id: 'zugriffe', titel: 'Zugriffsprotokoll' }] : []),
  ];
  const bericht = rest[0] === 'bericht' && rechte.includes('drucken');
  const aktiv = bericht ? 'auswertung' : REITER.some((r) => r.id === rest[0]) ? rest[0] : 'kennzahlen';
  const eigeneId = rest[1] === 'neu' ? 'neu' as const : rest[1] ? Number(rest[1]) || null : null;
  const tastatur = (e: KeyboardEvent) => {
    if (e.key !== 'ArrowRight' && e.key !== 'ArrowLeft') return;
    const i = REITER.findIndex((r) => r.id === aktiv);
    const neu = REITER[(i + (e.key === 'ArrowRight' ? 1 : REITER.length - 1)) % REITER.length];
    navigiere([neu.id]);
    window.setTimeout(() => document.getElementById(`aw-reiter-${neu.id}`)?.focus());
  };
  return (
    <div className="auswertungen">
      <h1>Auswertungen</h1>
      <div role="tablist" aria-label="Auswertungen" className="reiter" onKeyDown={tastatur}>
        {REITER.map((r) => (
          <button key={r.id} id={`aw-reiter-${r.id}`} role="tab" aria-selected={aktiv === r.id}
            aria-controls="aw-inhalt" tabIndex={aktiv === r.id ? 0 : -1} onClick={() => navigiere([r.id])}>{r.titel}</button>
        ))}
      </div>
      <div id="aw-inhalt" role="tabpanel" aria-labelledby={`aw-reiter-${aktiv}`}>
        {aktiv === 'kennzahlen' && <Kennzahlen mandant={mandant} darf={pflegen} />}
        {aktiv === 'auswertung' && (bericht
          ? <BerichtSeite mandant={mandant} zurueck={() => navigiere(['auswertung'])} />
          : <Auswertungen mandant={mandant} code={rest[1] ?? ''} rechte={rechte}
            waehle={(c) => navigiere(['auswertung', c])} bericht={() => navigiere(['bericht'])} />)}
        {aktiv === 'eigene' && pflegen && <EigeneAuswertungen mandant={mandant} id={eigeneId}
          oeffne={(id) => navigiere(id === null ? ['eigene'] : ['eigene', String(id)])}
          zeige={(c) => navigiere(['auswertung', c])} />}
        {aktiv === 'karte' && <Kartenthemen mandant={mandant} rechte={rechte} />}
        {aktiv === 'journal' && journalErlaubt && <Journal mandant={mandant} />}
        {aktiv === 'zugriffe' && journalErlaubt && <Zugriffe mandant={mandant} />}
      </div>
    </div>
  );
}

function Kennzahlen({ mandant, darf }: { mandant: string; darf: boolean }) {
  const [daten, setDaten] = useState<{ kennzahlen: Kennzahl[]; vergleich_stichtag: string | null } | null>(null);
  const [fehler, setFehler] = useState('');
  const [stand, setStand] = useState(0);
  useLive(() => setStand((s) => s + 1), 2000);  // jede Änderung kann Kennzahlen betreffen; gebündelt
  useEffect(() => {
    api<typeof daten>(mandant, '/statistik/kennzahlen').then(setDaten).catch((e: Error) => setFehler(e.message));
  }, [mandant, stand]);
  if (fehler) return <p className="warnung" role="alert">{fehler}</p>;
  if (!daten) return <Laedt />;
  return (
    <>
      <ul className="kacheln">{daten.kennzahlen.map((k) => <KennzahlKachel key={k.code} k={k} />)}</ul>
      <p className="leise">{daten.vergleich_stichtag
        ? `Änderungen gegenüber dem Stichtag ${datum(daten.vergleich_stichtag)}.`
        : 'Noch kein Stichtag zum Vergleich gespeichert (die Kennzahlen werden monatlich gesichert).'}</p>
      <Stichtage mandant={mandant} darf={darf} />
    </>
  );
}

/** Eine Kennzahl: Hinweis und Warnung als sichtbarer Text, nicht nur im title bzw. in der Farbe (#361) */
function KennzahlKachel({ k }: { k: Kennzahl }) {
  return (
    <li className={k.warnung ? 'kachel warnend' : 'kachel'}>
      <span className="kachel-titel">{k.titel}</span>
      <span className="kachel-wert">{k.text}</span>
      {k.aenderung && <span className="leise kachel-aenderung">{k.aenderung}</span>}
      {k.warnung && <Badge art="hinweis">bitte prüfen</Badge>}
      {k.hinweis && <span className="kachel-hinweis">{k.hinweis}</span>}
    </li>);
}

/** KPI-Leiste auf der Startseite (#363): die ersten Kennzahlen, Weg zu allen */
export function KennzahlLeiste({ mandant, alle }: { mandant: string; alle: () => void }) {
  const [daten, setDaten] = useState<{ kennzahlen: Kennzahl[] } | null>(null);
  const [stand, setStand] = useState(0);
  useLive(() => setStand((s) => s + 1), 2000);
  useEffect(() => {
    api<{ kennzahlen: Kennzahl[] }>(mandant, '/statistik/kennzahlen').then(setDaten).catch(() => setDaten(null));
  }, [mandant, stand]);
  if (!daten?.kennzahlen.length) return null;  // ohne Kennzahlen bleibt die Startseite wie bisher
  return (
    <section aria-labelledby="kpi-titel">
      <h2 id="kpi-titel">Kennzahlen</h2>
      <ul className="kpi-leiste">{daten.kennzahlen.slice(0, 4).map((k) => <KennzahlKachel key={k.code} k={k} />)}</ul>
      {daten.kennzahlen.length > 4 && (
        <p className="kpi-mehr"><a href={`/${mandant}/auswertungen/kennzahlen`} className="verweis"
          onClick={(e) => { if (e.button || e.ctrlKey || e.metaKey || e.shiftKey) return; e.preventDefault(); alle(); }}>
          Alle {daten.kennzahlen.length} Kennzahlen anzeigen</a></p>)}
    </section>);
}

function Auswertungen({ mandant, code, waehle, rechte, bericht }: { mandant: string; code: string;
  waehle: (c: string) => void; rechte: string[]; bericht: () => void }) {
  const [katalog, setKatalog] = useState<Katalog | null>(null);
  const [erg, setErg] = useState<Ergebnis | null>(null);
  const [fehler, setFehler] = useState('');
  const [laedt, setLaedt] = useState(false);
  useEffect(() => {
    api<Katalog>(mandant, '/statistik/auswertungen').then(setKatalog).catch((e: Error) => setFehler(e.message));
  }, [mandant]);
  useEffect(() => {
    setErg(null);
    setFehler('');
    if (!code) return;
    setLaedt(true);
    api<Ergebnis>(mandant, `/statistik/auswertungen/${encodeURIComponent(code)}`).then(setErg)
      .catch((e: Error) => setFehler(e.message)).finally(() => setLaedt(false));
  }, [mandant, code]);

  return (
    <div className="auswertung-layout">
      <nav className="auswertung-katalog" aria-label="Auswertung wählen">
        {katalog?.map((g) => (
          <div key={g.gruppe}>
            <h3>{g.gruppe}</h3>
            <ul>{g.auswertungen.map((a) => (
              <li key={a.code}><button className={a.code === code ? 'aktiv' : ''} aria-current={a.code === code || undefined}
                title={a.beschreibung || undefined} onClick={() => waehle(a.code)}>{a.titel}</button></li>))}</ul>
          </div>))}
      </nav>
      <section className="auswertung-ergebnis" aria-live="polite">
        {rechte.includes('drucken') && (
          <p><button type="button" className="leise-knopf" onClick={bericht}>Statistikbericht (PDF) …</button></p>)}
        {!code && <p className="leise">Links eine Auswertung wählen.</p>}
        {laedt && <p className="leise">rechnet …</p>}
        {fehler && <p className="warnung" role="alert">{fehler}</p>}
        {erg && <ErgebnisAnsicht erg={erg} />}
        {erg && rechte.includes('personendaten_exportieren') && <ExportKnoepfe mandant={mandant} code={erg.code} />}
      </section>
    </div>
  );
}

export function ErgebnisAnsicht({ erg }: { erg: Ergebnis }) {
  return (
    <>
      <h2>{erg.titel}</h2>
      {erg.beschreibung && <p className="leise">{erg.beschreibung}</p>}
      {erg.diagramm && erg.diagramm.reihen.length > 0 && <Balken d={erg.diagramm} typ={
        erg.spalten.find((s) => s.titel === erg.diagramm!.reihen[0].titel)?.typ ?? 'zahl'} />}
      {!erg.zeilen.length ? <p className="leise">Keine Daten.</p> : (
        <div className="tabelle-rahmen">
          <table className="tabelle statisch" aria-label={erg.titel}>
            <thead><tr>{erg.spalten.map((s) => <th key={s.name} className={RECHTS.has(s.typ) ? 'rechts' : ''}>{s.titel}</th>)}</tr></thead>
            <tbody>{erg.zeilen.map((z, i) => (
              <tr key={i}>{erg.spalten.map((s) => (
                <td key={s.name} className={RECHTS.has(s.typ) ? 'rechts' : ''}>{wertText(z[s.name], s.typ)}</td>))}</tr>))}</tbody>
            {erg.summen && (
              <tfoot><tr>{erg.spalten.map((s, i) => (
                <th key={s.name} className={RECHTS.has(s.typ) ? 'rechts' : ''}>
                  {erg.summen![s.name] !== undefined ? wertText(erg.summen![s.name], s.typ) : i === 0 ? 'Summe' : ''}</th>))}</tr></tfoot>)}
          </table>
        </div>
      )}
      <p className="leise">Stand {zeitpunkt(erg.stand)}{erg.begrenzt ? ' · nur die ersten 5.000 Zeilen' : ''}</p>
    </>
  );
}

/** Waagerechte Balken der ersten Reihe (eine Farbe, Werte als Text daneben, Tabelle darunter als Vollansicht). */
function Balken({ d, typ }: { d: NonNullable<Ergebnis['diagramm']>; typ: string }) {
  const reihe = d.reihen[0];
  const max = Math.max(...reihe.werte.map((w) => Math.abs(w)), 0) || 1;
  return (
    <figure className="balken" aria-label={`Diagramm: ${reihe.titel}`}>
      <figcaption className="leise">{reihe.titel}{d.reihen.length > 1 ? ' (weitere Werte in der Tabelle)' : ''}</figcaption>
      <ul>
        {d.labels.map((l, i) => (
          <li key={l + i} title={`${l}: ${wertText(reihe.werte[i], typ)}`}>
            <span className="balken-name">{l}</span>
            <span className="balken-spur"><span className="balken-wert" style={{ width: `${(Math.abs(reihe.werte[i]) / max) * 100}%` }} /></span>
            <span className="balken-zahl">{wertText(reihe.werte[i], typ)}</span>
          </li>))}
      </ul>
    </figure>
  );
}

type JournalZeile = { id: number; zeitpunkt: string; vorgangsnummer: string; objekt_art: string; bezeichnung: string | null;
  aktion_text: string; ebene: string; text: string | null; grund: string | null; akteur: string;
  akteur_name: string | null; quelle: string | null };
type JournalSeite = { eintraege: JournalZeile[]; gesamt: number; seite: number; seiten: number; begrenzt: boolean };
type Auswahl = { code: string; titel: string };
type JournalFilter = { akteure: Auswahl[]; quellen: string[]; aktionen: Auswahl[]; objektarten: Auswahl[] };
const OBJEKT: Record<string, string> = { VERTRAG: 'Vertrag', PAECHTER: 'Pächter', FLURSTUECK: 'Flurstück' };

function Journal({ mandant }: { mandant: string }) {
  const [f, setF] = useState({ von: '', bis: '', objekt_art: '', sicht: 'fachlich', aktion: '', akteur: '', quelle: '', suche: '' });
  const [gesucht, setGesucht] = useState(f);
  const [seite, setSeite] = useState(1);
  const [werte, setWerte] = useState<JournalFilter | null>(null);
  const [daten, setDaten] = useState<JournalSeite | null>(null);
  const [fehler, setFehler] = useState('');

  useEffect(() => { api<JournalFilter>(mandant, '/journal-filter').then(setWerte).catch(() => undefined); }, [mandant]);
  useEffect(() => {
    const t = window.setTimeout(() => { setGesucht(f); setSeite(1); }, 300);
    return () => window.clearTimeout(t);
  }, [f]);
  useEffect(() => {
    const p = new URLSearchParams({ ...gesucht, seite: String(seite), groesse: '50' });
    api<JournalSeite>(mandant, `/journal?${p}`).then((d) => { setDaten(d); setFehler(''); })
      .catch((e: Error) => setFehler(e.message));
  }, [mandant, gesucht, seite]);

  const exportieren = () => datei(mandant, `/journal.csv?${new URLSearchParams(gesucht)}`)
    .then((d) => speichern(d.blob, d.name)).catch((e: Error) => setFehler(e.message));
  const setze = (k: keyof typeof f) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value });

  return (
    <section aria-label="Vorgangsjournal">
      <div className="werkzeuge journal-filter">
        <input type="search" value={f.suche} onChange={setze('suche')} placeholder="Text, Vorgang, Akteur …"
          aria-label="Journal durchsuchen" />
        <label>von <input type="date" value={f.von} onChange={setze('von')} /></label>
        <label>bis <input type="date" value={f.bis} onChange={setze('bis')} /></label>
        <select aria-label="Objektart" value={f.objekt_art} onChange={setze('objekt_art')}>
          <option value="">alle Objekte</option>
          {werte?.objektarten.map((o) => <option key={o.code} value={o.code}>{o.titel}</option>)}
        </select>
        <select aria-label="Sicht" value={f.sicht} onChange={setze('sicht')}>
          <option value="fachlich">fachlich</option><option value="bearbeitung">mit Bearbeitung</option>
          <option value="komplett">alle Ebenen</option>
        </select>
        <select aria-label="Aktion" value={f.aktion} onChange={setze('aktion')}>
          <option value="">alle Aktionen</option>
          {werte?.aktionen.map((o) => <option key={o.code} value={o.code}>{o.titel}</option>)}
        </select>
        <select aria-label="Akteur" value={f.akteur} onChange={setze('akteur')}>
          <option value="">alle Akteure</option>
          {werte?.akteure.map((o) => <option key={o.code} value={o.code}>{o.titel}</option>)}
        </select>
        <select aria-label="Quelle" value={f.quelle} onChange={setze('quelle')}>
          <option value="">alle Quellen</option>
          {werte?.quellen.map((q) => <option key={q} value={q}>{q}</option>)}
        </select>
        <button className="leise-knopf" onClick={exportieren}>Als CSV exportieren</button>
      </div>
      <p className="leise" aria-live="polite">{daten && `${daten.gesamt} Einträge`}
        {daten?.begrenzt ? ' · nur die neuesten 5.000 – Zeitraum oder Filter enger fassen' : ''}</p>
      {fehler && <p className="warnung" role="alert">{fehler}</p>}
      <div className="tabelle-rahmen">
        <table className="tabelle statisch" aria-label="Journal">
          <thead><tr><th>Zeitpunkt</th><th>Vorgang</th><th>Objekt</th><th>Aktion</th><th>Text</th><th>Akteur</th></tr></thead>
          <tbody>{daten?.eintraege.map((z) => (
            <tr key={z.id}><td>{zeitpunkt(z.zeitpunkt)}</td><td>{z.vorgangsnummer}</td>
              <td>{OBJEKT[z.objekt_art] ?? z.objekt_art} {z.bezeichnung}</td><td>{z.aktion_text}</td>
              <td className="umbruch">{z.text}{z.grund && <span className="leise"> · Begründung: {z.grund}</span>}</td>
              <td>{z.akteur_name || z.akteur}{z.quelle ? <span className="leise"> · {z.quelle}</span> : null}</td></tr>))}
            {daten && !daten.eintraege.length && <tr><td colSpan={6} className="leise">Keine Einträge.</td></tr>}
          </tbody>
        </table>
      </div>
      {daten && daten.seiten > 1 && (
        <nav className="seiten" aria-label="Seiten">
          <button className="leise-knopf" disabled={seite <= 1} onClick={() => setSeite(seite - 1)}>Zurück</button>
          <span>Seite {daten.seite} von {daten.seiten}</span>
          <button className="leise-knopf" disabled={seite >= daten.seiten} onClick={() => setSeite(seite + 1)}>Weiter</button>
        </nav>
      )}
    </section>
  );
}

type Zugriff = { id: number; zeit: string; kennung: string; rollen: string; aktion: string; aktion_text: string;
  objekt_art: string; objekt_text: string; objekt_schluessel: string; beschreibung: string; quelle: string };
type ZugriffSeite = { eintraege: Zugriff[]; gesamt: number; seite: number; seiten: number;
  aktionen: Auswahl[]; personen: string[]; lesen_protokolliert: boolean; aufbewahrung_tage: number };

/** Zugriffsprotokoll (#44): Exporte, Auskünfte, angesehene Bankverbindungen, auf Wunsch der Kommune Lesezugriffe. */
function Zugriffe({ mandant }: { mandant: string }) {
  const [f, setF] = useState({ von: '', bis: '', aktion: '', kennung: '', objekt_art: '', schluessel: '' });
  const [gesucht, setGesucht] = useState(f);
  const [seite, setSeite] = useState(1);
  const [daten, setDaten] = useState<ZugriffSeite | null>(null);
  const [fehler, setFehler] = useState('');

  useEffect(() => {
    const t = window.setTimeout(() => { setGesucht(f); setSeite(1); }, 300);
    return () => window.clearTimeout(t);
  }, [f]);
  useEffect(() => {
    const p = new URLSearchParams({ ...gesucht, seite: String(seite), groesse: '50' });
    api<ZugriffSeite>(mandant, `/zugriffe?${p}`).then((d) => { setDaten(d); setFehler(''); })
      .catch((e: Error) => setFehler(e.message));
  }, [mandant, gesucht, seite]);
  const setze = (k: keyof typeof f) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value });

  return (
    <section aria-label="Zugriffsprotokoll">
      <p className="leise">
        Exporte mit Personendaten, Auskünfte (Pächter-Paket) und angesehene Bankverbindungen
        {daten?.lesen_protokolliert ? ', dazu alle Lesezugriffe auf Pächter und Verträge' : ''}.
        {daten ? ` Einträge bleiben ${daten.aufbewahrung_tage} Tage erhalten.` : ''}
      </p>
      <div className="werkzeuge journal-filter">
        <label>von <input type="date" value={f.von} onChange={setze('von')} /></label>
        <label>bis <input type="date" value={f.bis} onChange={setze('bis')} /></label>
        <select aria-label="Zugriffsart" value={f.aktion} onChange={setze('aktion')}>
          <option value="">alle Zugriffe</option>
          {daten?.aktionen.map((o) => <option key={o.code} value={o.code}>{o.titel}</option>)}
        </select>
        <select aria-label="Person" value={f.kennung} onChange={setze('kennung')}>
          <option value="">alle Personen</option>
          {daten?.personen.map((p) => <option key={p} value={p}>{p}</option>)}
        </select>
        <select aria-label="Objektart" value={f.objekt_art} onChange={setze('objekt_art')}>
          <option value="">alle Objekte</option>
          <option value="PAECHTER">Pächter</option><option value="VERTRAG">Vertrag</option>
        </select>
        {f.objekt_art && <input value={f.schluessel} onChange={setze('schluessel')} inputMode="numeric"
          aria-label="Nummer des Objekts (ID)" placeholder="ID" />}
      </div>
      <p className="leise" aria-live="polite">{daten && `${daten.gesamt} Einträge`}</p>
      {fehler && <p className="warnung" role="alert">{fehler}</p>}
      <div className="tabelle-rahmen">
        <table className="tabelle statisch" aria-label="Zugriffe">
          <thead><tr><th>Zeitpunkt</th><th>Person</th><th>Zugriff</th><th>Objekt</th><th>Angabe</th></tr></thead>
          <tbody>{daten?.eintraege.map((z) => (
            <tr key={z.id}><td>{zeitpunkt(z.zeit)}</td>
              <td>{z.kennung}{z.rollen && <span className="leise"> · {z.rollen}</span>}</td>
              <td>{z.aktion_text}</td>
              <td>{z.objekt_art ? `${z.objekt_text} ${z.objekt_schluessel}` : '–'}</td>
              <td className="umbruch">{z.beschreibung}</td></tr>))}
            {daten && !daten.eintraege.length && <tr><td colSpan={5} className="leise">Keine Einträge.</td></tr>}
          </tbody>
        </table>
      </div>
      {daten && daten.seiten > 1 && (
        <nav className="seiten" aria-label="Seiten des Zugriffsprotokolls">
          <button className="leise-knopf" disabled={seite <= 1} onClick={() => setSeite(seite - 1)}>Zurück</button>
          <span>Seite {daten.seite} von {daten.seiten}</span>
          <button className="leise-knopf" disabled={seite >= daten.seiten} onClick={() => setSeite(seite + 1)}>Weiter</button>
        </nav>
      )}
    </section>
  );
}
