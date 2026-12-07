// Statistik – Phase 4.8 (#374): eigene Auswertungen pflegen (Baukasten und SQL, mit Vorschau), Export CSV/XLSX,
// Statistikbericht als PDF (Hintergrundaufgabe), Stichtage der Kennzahlen, Kartenthemen mit Legende und GeoPackage.
import { useEffect, useMemo, useRef, useState } from 'react';
import { api, datei, speichern } from '../anmeldung';
import { schreiben } from '../bearbeiten/schreiben';
import { Feld } from '../bearbeiten/Bearbeitung';
import { Fehleruebersicht, MitFeldfehlern, useFeldpruefung, type Feldfehler } from '../bearbeiten/feldfehler';
import { KriterienFelder, type Abfrage, type Vorgaben } from '../aufgaben/AufgabenPflege';
import { datum, zahl, zeitpunkt } from '../format';
import { Laedt } from '../zustand';
import { Badge } from '../badge';
import { Karte, type KartenThema } from '../karte/Karte';
import { Fortschritt, laeuft, verfolgen, type Auftrag } from '../verwaltung/Sicherung';
import { ErgebnisAnsicht, type Ergebnis, type Katalog } from './AuswertungenBereich';

type Option = { code: string; titel: string };

// --- Export -------------------------------------------------------------------------------------------------------
export function ExportKnoepfe({ mandant, code }: { mandant: string; code: string }) {
  const [fehler, setFehler] = useState('');
  const laden = async (format: 'xlsx' | 'csv') => {
    setFehler('');
    try {
      const d = await datei(mandant, `/statistik/auswertungen/${encodeURIComponent(code)}/export?format=${format}`);
      speichern(d.blob, d.name);
    } catch (e) { setFehler((e as Error).message); }
  };
  return (
    <div className="werkzeuge" role="group" aria-label="Auswertung exportieren">
      <button type="button" className="leise-knopf" onClick={() => laden('xlsx')}>Excel (XLSX)</button>
      <button type="button" className="leise-knopf" onClick={() => laden('csv')}>CSV</button>
      {fehler && <p className="warnung" role="alert">{fehler}</p>}
    </div>);
}

// --- Stichtage ----------------------------------------------------------------------------------------------------
type Stichtag = { stichtag: string; werte: number; von: string | null; am: string };

export function Stichtage({ mandant, darf }: { mandant: string; darf: boolean }) {
  const [liste, setListe] = useState<Stichtag[] | null>(null);
  const [meldung, setMeldung] = useState('');
  const [fehler, setFehler] = useState('');
  const [stand, setStand] = useState(0);
  useEffect(() => {
    api<Stichtag[]>(mandant, '/statistik/stichtage').then(setListe).catch((e: Error) => setFehler(e.message));
  }, [mandant, stand]);
  const ausfuehren = async (f: () => Promise<string>) => {
    setFehler(''); setMeldung('');
    try { setMeldung(await f()); setStand((s) => s + 1); } catch (e) { setFehler((e as Error).message); }
  };
  return (
    <section className="tafel abstand" aria-labelledby="stichtage-titel">
      <h2 id="stichtage-titel">Stichtage</h2>
      <p className="leise">Die Kennzahlen werden einmal im Monat automatisch als Stichtag gespeichert; daraus entstehen
        die Verläufe und die Änderungen „seit …“.</p>
      {darf && (
        <button type="button" className="leise-knopf" onClick={() => ausfuehren(async () => {
          const r = await schreiben<{ stichtag: string; werte: number }>(mandant, '/statistik/stichtage', 'POST', {});
          return `Kennzahlen unter dem Stichtag ${datum(r.stichtag)} gespeichert (${r.werte} Werte).`;
        })}>Kennzahlen von heute als Stichtag speichern</button>)}
      <div aria-live="polite">{meldung && <p className="erfolg" role="status">{meldung}</p>}</div>
      {fehler && <p className="warnung" role="alert">{fehler}</p>}
      {liste === null ? <Laedt /> : !liste.length ? <p className="leise">Noch kein Stichtag gespeichert.</p> : (
        <div className="tabelle-rahmen">
          <table className="tabelle klein" aria-label="Gespeicherte Stichtage">
            <thead><tr><th>Stichtag</th><th className="rechts">Werte</th><th>gespeichert von</th><th>am</th>
              {darf && <th><span className="sr-only">Aktion</span></th>}</tr></thead>
            <tbody>{liste.slice(0, 24).map((s) => (
              <tr key={s.stichtag}><td>{datum(s.stichtag)}</td><td className="rechts">{s.werte}</td><td>{s.von}</td>
                <td>{zeitpunkt(s.am)}</td>
                {darf && <td><button type="button" className="leise-knopf klein"
                  aria-label={`Stichtag ${datum(s.stichtag)} löschen`}
                  onClick={() => ausfuehren(async () => {
                    await schreiben(mandant, `/statistik/stichtage/${s.stichtag}`, 'DELETE', undefined);
                    return `Stichtag ${datum(s.stichtag)} gelöscht.`;
                  })}>Löschen</button></td>}</tr>))}</tbody>
          </table>
        </div>)}
    </section>);
}

// --- Eigene Auswertungen ------------------------------------------------------------------------------------------
type Baukasten = Pick<Vorgaben, 'objektarten' | 'kriterien' | 'ohne_wert'> & {
  gruppen: Record<string, Option[]>; werte: Record<string, Option[]>; diagramme: Option[] };
type Eigene = { id: number; code: string; titel: string; beschreibung: string | null; art: 'BAUKASTEN' | 'SQL';
  definition: { abfrage: Abfrage; gruppe: string; wert: string } | null; sql_text: string | null; diagramm: string;
  kurz: string; erstellt_von: string | null; geaendert_am: string | null };
type Entwurf = { titel: string; beschreibung: string; art: 'BAUKASTEN' | 'SQL'; diagramm: string; sql_text: string;
  abfrage: Abfrage; gruppe: string; wert: string };

const LEER: Entwurf = { titel: '', beschreibung: '', art: 'BAUKASTEN', diagramm: 'balken', sql_text: '',
  abfrage: { objekt: 'VERTRAG', verknuepfung: 'UND', bedingungen: [] }, gruppe: '', wert: 'objekte' };

function pruefeEntwurf(w: Entwurf): Feldfehler {
  return { titel: w.titel.trim() ? '' : 'Bitte einen Titel angeben.',
    sql_text: w.art === 'SQL' && !w.sql_text.trim() ? 'Bitte eine SELECT-Abfrage eingeben.' : '' };
}

export function EigeneAuswertungen({ mandant, id, oeffne, zeige }: { mandant: string; id: number | 'neu' | null;
  oeffne: (id: number | 'neu' | null) => void; zeige: (code: string) => void }) {
  const [liste, setListe] = useState<Eigene[] | null>(null);
  const [v, setV] = useState<Baukasten | null>(null);
  const [fehler, setFehler] = useState('');
  const [meldung, setMeldung] = useState('');
  const [stand, setStand] = useState(0);
  useEffect(() => {
    api<Eigene[]>(mandant, '/statistik/eigene').then(setListe).catch((e: Error) => setFehler(e.message));
  }, [mandant, stand]);
  useEffect(() => {
    api<Baukasten>(mandant, '/statistik/baukasten').then(setV).catch((e: Error) => setFehler(e.message));
  }, [mandant]);

  if (id !== null) {
    if (!v || !liste) return fehler ? <p className="warnung" role="alert">{fehler}</p> : <Laedt />;
    const vorhanden = id === 'neu' ? null : liste.find((x) => x.id === id) ?? null;
    if (id !== 'neu' && !vorhanden) return <p className="warnung" role="alert">Diese Auswertung gibt es nicht (mehr).</p>;
    return <AuswertungBearbeiten key={String(id)} mandant={mandant} v={v} vorhanden={vorhanden}
      fertig={(text) => { setMeldung(text); setStand((s) => s + 1); oeffne(null); }} abbrechen={() => oeffne(null)} />;
  }
  const loeschen = async (e: Eigene) => {
    setFehler(''); setMeldung('');
    try {
      await schreiben(mandant, `/statistik/eigene/${e.id}`, 'DELETE', undefined);
      setMeldung(`„${e.titel}“ gelöscht.`);
      setStand((s) => s + 1);
    } catch (x) { setFehler((x as Error).message); }
  };
  return (
    <section aria-labelledby="eigene-titel">
      <div className="liste-kopf">
        <h2 id="eigene-titel">Eigene Auswertungen</h2>
        <p className="leise">Auswertungen aus dem Baukasten (Verträge, Pächter oder Pachtlose nach Kriterien, gruppiert)
          oder als SQL-Abfrage. Sie stehen allen unter <em>Auswertungen</em> zur Verfügung – auch im Plugin.</p>
        <button type="button" className="haupt-knopf" onClick={() => oeffne('neu')}>Neue Auswertung</button>
        <div aria-live="polite">{meldung && <p className="erfolg" role="status">{meldung}</p>}</div>
        {fehler && <p className="warnung" role="alert">{fehler}</p>}
      </div>
      {liste === null ? <Laedt /> : !liste.length ? <p className="leise">Noch keine eigenen Auswertungen.</p> : (
        <div className="tabelle-rahmen">
          <table className="tabelle" aria-label="Eigene Auswertungen">
            <thead><tr><th>Titel</th><th>Art</th><th>Inhalt</th><th>von</th><th><span className="sr-only">Aktionen</span></th></tr></thead>
            <tbody>{liste.map((e) => (
              <tr key={e.id}>
                <td><button type="button" className="verweis-knopf" onClick={() => zeige(e.code)}>{e.titel}</button></td>
                <td>{e.art === 'SQL' ? <Badge art="hinweis">SQL</Badge> : 'Baukasten'}</td>
                <td className="umbruch">{e.beschreibung || e.kurz}</td>
                <td>{e.erstellt_von}</td>
                <td className="knoepfe-zelle">
                  <button type="button" className="leise-knopf klein" aria-label={`${e.titel} bearbeiten`}
                    onClick={() => oeffne(e.id)}>Bearbeiten</button>
                  <button type="button" className="leise-knopf klein" aria-label={`${e.titel} löschen`}
                    onClick={() => loeschen(e)}>Löschen</button>
                </td>
              </tr>))}</tbody>
          </table>
        </div>)}
    </section>);
}

function AuswertungBearbeiten({ mandant, v, vorhanden, fertig, abbrechen }: { mandant: string; v: Baukasten;
  vorhanden: Eigene | null; fertig: (text: string) => void; abbrechen: () => void }) {
  const [w, setW] = useState<Entwurf>(() => vorhanden ? {
    titel: vorhanden.titel, beschreibung: vorhanden.beschreibung ?? '', art: vorhanden.art,
    diagramm: vorhanden.diagramm ?? '', sql_text: vorhanden.sql_text ?? '',
    abfrage: vorhanden.definition?.abfrage ?? LEER.abfrage, gruppe: vorhanden.definition?.gruppe ?? '',
    wert: vorhanden.definition?.wert ?? 'objekte' } : LEER);
  const [vorschau, setVorschau] = useState<Ergebnis | null>(null);
  const [fehler, setFehler] = useState('');
  const [laeuftJetzt, setLaeuftJetzt] = useState(false);
  const { fehler: feldfehler, pruefe, uebersicht } = useFeldpruefung(pruefeEntwurf, w);
  const vorschauKopf = useRef<HTMLHeadingElement>(null);
  const setze = (f: string, x: unknown) => { setW((a) => ({ ...a, [f]: x })); setVorschau(null); };
  const daten = () => ({ titel: w.titel.trim(), beschreibung: w.beschreibung, art: w.art, diagramm: w.diagramm,
    ...(w.art === 'SQL' ? { sql_text: w.sql_text }
      : { definition: { abfrage: w.abfrage, gruppe: w.gruppe, wert: w.wert } }) });
  const gruppen = v.gruppen[w.abfrage.objekt] ?? [];
  const werte = v.werte[w.abfrage.objekt] ?? [];

  const zeigen = async () => {
    setFehler(''); setLaeuftJetzt(true);
    try {
      setVorschau(await schreiben<Ergebnis>(mandant, '/statistik/eigene/vorschau', 'POST', { daten: daten() }));
      window.setTimeout(() => vorschauKopf.current?.focus());
    } catch (e) { setFehler((e as Error).message); setVorschau(null); } finally { setLaeuftJetzt(false); }
  };
  const sichern = async () => {
    if (!pruefe()) return;
    setFehler(''); setLaeuftJetzt(true);
    try {
      if (vorhanden) await schreiben(mandant, `/statistik/eigene/${vorhanden.id}`, 'PUT', { daten: daten() });
      else await schreiben(mandant, '/statistik/eigene', 'POST', { daten: daten() });
      fertig(`„${w.titel.trim()}“ gespeichert.`);
    } catch (e) { setFehler((e as Error).message); } finally { setLaeuftJetzt(false); }
  };

  return (
    <section className="bearbeitung eigene-auswertung" aria-labelledby="ea-titel">
      <h2 id="ea-titel">{vorhanden ? `„${vorhanden.titel}“ bearbeiten` : 'Neue Auswertung'}</h2>
      <form noValidate onSubmit={(e) => { e.preventDefault(); sichern(); }}>
        <Fehleruebersicht fehler={feldfehler} verweis={uebersicht} />
        <MitFeldfehlern fehler={feldfehler}>
          <div className="formular">
            <Feld name="titel" titel="Titel" pflicht werte={w} setze={setze} />
            <Feld name="beschreibung" titel="Beschreibung" breit werte={w} setze={setze} />
          </div>
          <fieldset className="ziel-wahl">
            <legend>Art</legend>
            <label><input type="radio" name="ea-art" checked={w.art === 'BAUKASTEN'} onChange={() => setze('art', 'BAUKASTEN')} />
              {' '}Baukasten – Kriterien und Gruppierung</label>
            <label><input type="radio" name="ea-art" checked={w.art === 'SQL'} onChange={() => setze('art', 'SQL')} />
              {' '}SQL-Abfrage (nur lesend)</label>
          </fieldset>
          {w.art === 'BAUKASTEN' ? (
            <div className="kriterien">
              <KriterienFelder v={v} k={w.abfrage} setK={(k) => {
                setW((a) => ({ ...a, abfrage: k, ...(k.objekt !== a.abfrage.objekt ? { gruppe: '', wert: 'objekte' } : {}) }));
                setVorschau(null);
              }} />
              <div className="formular">
                <div className="feld"><label htmlFor="ea-gruppe">Gruppieren nach</label>
                  <select id="ea-gruppe" value={w.gruppe} onChange={(e) => setze('gruppe', e.target.value)}
                    aria-describedby="ea-gruppe-hinweis">
                    <option value="">nicht gruppieren (Liste der Treffer)</option>
                    {gruppen.map((g) => <option key={g.code} value={g.code}>{g.titel}</option>)}
                  </select>
                  <span id="ea-gruppe-hinweis" className="feld-hinweis">Mit Gruppe zählt die Auswertung je Gruppe und summiert die Zahlen.</span></div>
                <div className="feld"><label htmlFor="ea-wert">Wert im Diagramm</label>
                  <select id="ea-wert" value={w.wert} onChange={(e) => setze('wert', e.target.value)}>
                    {werte.map((x) => <option key={x.code} value={x.code}>{x.titel}</option>)}
                  </select></div>
              </div>
            </div>
          ) : (
            <div className="feld breit">
              <label htmlFor="feld-sql_text">SQL-Abfrage *</label>
              <textarea id="feld-sql_text" rows={8} className="sql-eingabe" value={w.sql_text} spellCheck={false}
                onChange={(e) => setze('sql_text', e.target.value)} aria-required="true"
                aria-invalid={feldfehler.sql_text ? true : undefined}
                aria-describedby={`ea-sql-hinweis${feldfehler.sql_text ? ' feld-sql_text-fehler' : ''}`} />
              <span id="ea-sql-hinweis" className="feld-hinweis">Eine einzelne SELECT- oder WITH-Abfrage. Sie läuft nur
                lesend. Spalten auf _ha, _eur, _eur_ha oder _prozent werden als Hektar, Euro usw. angezeigt; die erste
                Spalte beschriftet das Diagramm.</span>
              {feldfehler.sql_text && <span id="feld-sql_text-fehler" className="feld-fehler">{feldfehler.sql_text}</span>}
            </div>
          )}
          <div className="formular">
            <div className="feld"><label htmlFor="ea-diagramm">Diagramm</label>
              <select id="ea-diagramm" value={w.diagramm} onChange={(e) => setze('diagramm', e.target.value)}>
                {v.diagramme.map((d) => <option key={d.code} value={d.code}>{d.titel}</option>)}
              </select></div>
          </div>
        </MitFeldfehlern>
        {fehler && <p className="warnung" role="alert">{fehler}</p>}
        <div className="knoepfe">
          <button type="button" className="leise-knopf" onClick={zeigen} disabled={laeuftJetzt}>Vorschau</button>
          <button type="submit" className="haupt-knopf" disabled={laeuftJetzt}>Speichern</button>
          <button type="button" className="leise-knopf" onClick={abbrechen}>Abbrechen</button>
          {laeuftJetzt && <span className="leise" role="status">rechnet …</span>}
        </div>
      </form>
      {vorschau && (
        <div className="tafel abstand auswertung-ergebnis">
          <h3 ref={vorschauKopf} tabIndex={-1} className="ohne-fokusrand">Vorschau – noch nicht gespeichert</h3>
          <ErgebnisAnsicht erg={vorschau} />
        </div>)}
    </section>);
}

// --- Bericht ------------------------------------------------------------------------------------------------------
export function BerichtSeite({ mandant, zurueck }: { mandant: string; zurueck: () => void }) {
  const [v, setV] = useState<{ standard: string[]; katalog: Katalog } | null>(null);
  const [gewaehlt, setGewaehlt] = useState<Set<string>>(new Set());
  const [ueberblick, setUeberblick] = useState(true);
  const [tabellen, setTabellen] = useState(true);
  const [diagramme, setDiagramme] = useState(true);
  const [auftrag, setAuftrag] = useState<Auftrag | null>(null);
  const [fehler, setFehler] = useState('');
  useEffect(() => {
    api<{ standard: string[]; katalog: Katalog }>(mandant, '/statistik/bericht').then((r) => {
      setV(r);
      const alle = new Set(r.katalog.flatMap((g) => g.auswertungen.map((a) => a.code)));
      setGewaehlt(new Set(r.standard.filter((c) => alle.has(c))));
    }).catch((e: Error) => setFehler(e.message));
  }, [mandant]);
  const umschalten = (code: string, an: boolean) => setGewaehlt((g) => {
    const n = new Set(g);
    if (an) n.add(code); else n.delete(code);
    return n;
  });
  const reihenfolge = useMemo(() => v?.katalog.flatMap((g) => g.auswertungen.map((a) => a.code)) ?? [], [v]);
  const starten = async () => {
    setFehler('');
    try {
      const a = await schreiben<Auftrag>(mandant, '/statistik/bericht', 'POST', {
        codes: reihenfolge.filter((c) => gewaehlt.has(c)), ueberblick, tabellen, diagramme });
      await verfolgen(mandant, a, setAuftrag);
    } catch (e) { setFehler((e as Error).message); }
  };
  const herunterladen = async () => {
    if (!auftrag) return;
    try {
      const d = await datei(mandant, `/statistik/bericht/${auftrag.id}.pdf`);
      speichern(d.blob, d.name);
    } catch (e) { setFehler((e as Error).message); }
  };
  if (!v) return fehler ? <p className="warnung" role="alert">{fehler}</p> : <Laedt />;
  const beschaeftigt = laeuft(auftrag);
  return (
    <section className="bericht-wahl" aria-labelledby="bericht-titel">
      <div className="liste-kopf">
        <h2 id="bericht-titel">Statistikbericht (PDF)</h2>
        <button type="button" className="leise-knopf" onClick={zurueck}>← Zu den Auswertungen</button>
        <p className="leise">Kopf mit Logo und Name der Kommune, auf Wunsch der Überblick, dann je Auswertung Diagramm und
          Tabelle. Der Bericht entsteht im Hintergrund.</p>
      </div>
      <fieldset className="ziel-wahl">
        <legend>Inhalt</legend>
        <label><input type="checkbox" checked={ueberblick} onChange={(e) => setUeberblick(e.target.checked)} /> Überblick (Kennzahlen)</label>
        <label><input type="checkbox" checked={diagramme} onChange={(e) => setDiagramme(e.target.checked)} /> Diagramme</label>
        <label><input type="checkbox" checked={tabellen} onChange={(e) => setTabellen(e.target.checked)} /> Tabellen</label>
      </fieldset>
      {v.katalog.map((g) => (
        <fieldset key={g.gruppe} className="ziel-wahl bericht-gruppe">
          <legend>{g.gruppe}</legend>
          {g.auswertungen.map((a) => (
            <label key={a.code}><input type="checkbox" name="bericht-auswertung" value={a.code}
              checked={gewaehlt.has(a.code)} onChange={(e) => umschalten(a.code, e.target.checked)} /> {a.titel}</label>))}
        </fieldset>))}
      {fehler && <p className="warnung" role="alert">{fehler}</p>}
      <div className="knoepfe">
        <button type="button" className="haupt-knopf" disabled={beschaeftigt || (!gewaehlt.size && !ueberblick)}
          onClick={starten}>Bericht erstellen</button>
        <span className="leise">{gewaehlt.size} Auswertung(en) gewählt</span>
      </div>
      <div aria-live="polite">
        {auftrag && beschaeftigt && <Fortschritt a={auftrag} />}
        {auftrag?.status === 'fertig' && (
          <div className="erfolg" role="status">
            <p>Der Bericht ist fertig ({auftrag.ergebnis?.auswertungen} Auswertung(en)).</p>
            {(auftrag.ergebnis?.fehler ?? []).length > 0 && (
              <ul>{(auftrag.ergebnis?.fehler as string[]).map((f) => <li key={f}>{f}</li>)}</ul>)}
            <button type="button" className="haupt-knopf" onClick={herunterladen}>PDF herunterladen</button>
          </div>)}
        {auftrag?.status === 'fehler' && <p className="warnung" role="alert">{auftrag.fehler}</p>}
      </div>
    </section>);
}

// --- Kartenthemen -------------------------------------------------------------------------------------------------
type Thema = { code: string; titel: string; beschreibung: string; deckkraft: number; bereit: boolean;
  braucht_eigentuemer: boolean };
type Legende = { code: string; titel: string; beschreibung: string; deckkraft: number; anzahl: number; ha: number;
  klassen: { klasse: string; farbe: string; anzahl: number; ha: number }[] };

export function Kartenthemen({ mandant, rechte }: { mandant: string; rechte: string[] }) {
  const [themen, setThemen] = useState<{ themen: Thema[]; eigentuemer: string } | null>(null);
  const [code, setCode] = useState('nutzungsart');
  const [legende, setLegende] = useState<Legende | null>(null);
  const [fehler, setFehler] = useState('');
  const [stand, setStand] = useState(0);
  const [export_, setExport] = useState<Set<string>>(new Set());
  useEffect(() => {
    api<{ themen: Thema[]; eigentuemer: string }>(mandant, '/statistik/themen').then((t) => {
      setThemen(t);
      setExport(new Set(t.themen.filter((x) => x.bereit).map((x) => x.code)));
    }).catch((e: Error) => setFehler(e.message));
  }, [mandant, stand]);
  const thema = themen?.themen.find((t) => t.code === code) ?? null;
  useEffect(() => {
    setLegende(null);
    if (!thema?.bereit) return;
    setFehler('');
    api<Legende>(mandant, `/statistik/themen/${code}`).then(setLegende).catch((e: Error) => setFehler(e.message));
  }, [mandant, code, thema?.bereit]);  // eslint-disable-line react-hooks/exhaustive-deps
  const kartenThema: KartenThema | null = useMemo(() => legende
    ? { code: legende.code, klassen: legende.klassen, deckkraft: legende.deckkraft } : null, [legende]);

  const gpkg = async () => {
    setFehler('');
    try {
      const d = await datei(mandant, '/statistik/themen.gpkg', { codes: [...export_] });
      speichern(d.blob, d.name);
    } catch (e) { setFehler((e as Error).message); }
  };
  if (!themen) return fehler ? <p className="warnung" role="alert">{fehler}</p> : <Laedt />;
  return (
    <section className="kartenthemen" aria-labelledby="themen-titel">
      <h2 id="themen-titel" className="sr-only">Kartenthemen</h2>
      <div className="themen-spalte">
        <fieldset className="ziel-wahl">
          <legend>Kartenthema</legend>
          {themen.themen.map((t) => (
            <label key={t.code}><input type="radio" name="thema" checked={code === t.code} onChange={() => setCode(t.code)} />
              {' '}{t.titel}{!t.bereit && <> {' '}<Badge art="hinweis">Eigentümer fehlt</Badge></>}</label>))}
        </fieldset>
        {thema && <p className="leise">{thema.beschreibung}</p>}
        {thema && !thema.bereit && (
          rechte.includes('stammdaten_pflegen')
            ? <EigentuemerKommune mandant={mandant} gespeichert={() => setStand((s) => s + 1)} />
            : <p className="warnung">Für dieses Thema muss die Fachadministration angeben, unter welchem Namen die Kommune
              in ALKIS als Eigentümer geführt wird.</p>)}
        {fehler && <p className="warnung" role="alert">{fehler}</p>}
        {thema?.bereit && !legende && !fehler && <Laedt />}
        {legende && (
          <div className="tabelle-rahmen">
            <table className="tabelle klein legende-tabelle" aria-label={`Legende: ${legende.titel}`}>
              <thead><tr><th>Klasse</th><th className="rechts">Flächen</th><th className="rechts">Hektar</th></tr></thead>
              <tbody>{legende.klassen.map((k) => (
                <tr key={k.klasse}><td><span className="farbfeld" style={{ background: k.farbe }} aria-hidden="true" />
                  {k.klasse}</td><td className="rechts">{k.anzahl}</td><td className="rechts">{zahl(k.ha, 2)}</td></tr>))}</tbody>
              <tfoot><tr><th>Summe</th><th className="rechts">{legende.anzahl}</th><th className="rechts">{zahl(legende.ha, 2)}</th></tr></tfoot>
            </table>
          </div>)}
        {rechte.includes('stammdaten_pflegen') && thema?.braucht_eigentuemer && thema.bereit && (
          <details className="abstand"><summary>Eigentümer der Kommune ändern</summary>
            <EigentuemerKommune mandant={mandant} gespeichert={() => setStand((s) => s + 1)} /></details>)}
        {rechte.includes('personendaten_exportieren') && (
          <fieldset className="ziel-wahl abstand">
            <legend>Als GeoPackage (mit Darstellung für QGIS)</legend>
            {themen.themen.filter((t) => t.bereit).map((t) => (
              <label key={t.code}><input type="checkbox" name="gpkg-thema" value={t.code} checked={export_.has(t.code)}
                onChange={(e) => setExport((s) => {
                const n = new Set(s);
                if (e.target.checked) n.add(t.code); else n.delete(t.code);
                return n;
              })} /> {t.titel}</label>))}
            <div><button type="button" className="leise-knopf" disabled={!export_.size} onClick={gpkg}>GeoPackage herunterladen</button></div>
          </fieldset>)}
      </div>
      <div className="themen-karte">
        <Karte mandant={mandant} thema={kartenThema} />
      </div>
    </section>);
}

function EigentuemerKommune({ mandant, gespeichert }: { mandant: string; gespeichert: () => void }) {
  const [daten, setDaten] = useState<{ eigentuemer: string; vorschlaege: { name: string; anzahl: number }[] } | null>(null);
  const [wert, setWert] = useState('');
  const [fehler, setFehler] = useState('');
  useEffect(() => {
    api<NonNullable<typeof daten>>(mandant, '/statistik/eigentuemer').then((d) => { setDaten(d); setWert(d.eigentuemer); })
      .catch((e: Error) => setFehler(e.message));
  }, [mandant]);
  const sichern = async () => {
    setFehler('');
    try {
      await schreiben(mandant, '/statistik/eigentuemer', 'PUT', { eigentuemer: wert });
      gespeichert();
    } catch (e) { setFehler((e as Error).message); }
  };
  if (!daten) return fehler ? <p className="warnung" role="alert">{fehler}</p> : <Laedt />;
  return (
    <form className="tafel" aria-label="Eigentümer der Kommune" onSubmit={(e) => { e.preventDefault(); sichern(); }}>
      <div className="feld">
        <label htmlFor="eigentuemer-kommune">Eigentümer der Kommune laut ALKIS</label>
        <input id="eigentuemer-kommune" value={wert} onChange={(e) => setWert(e.target.value)} list="eigentuemer-vorschlaege"
          aria-describedby="eigentuemer-hinweis" />
        <datalist id="eigentuemer-vorschlaege">{daten.vorschlaege.map((v) => <option key={v.name} value={v.name} />)}</datalist>
        <span id="eigentuemer-hinweis" className="feld-hinweis">Name oder Teil davon; mehrere durch „;“ trennen. Vorschläge:
          die häufigsten Eigentümer ({daten.vorschlaege.slice(0, 3).map((v) => `${v.name} – ${v.anzahl}`).join('; ')}).</span>
      </div>
      {fehler && <p className="warnung" role="alert">{fehler}</p>}
      <div className="knoepfe"><button type="submit" className="haupt-knopf">Speichern</button></div>
    </form>);
}
