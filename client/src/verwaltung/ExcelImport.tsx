// Excel/ODS/CSV-Import (Phase 4.2, #368): Datei hochladen → Blatt, Zeilenbereich und Spalten prüfen (Vorschlag aus der
// Kopfzeile) → Prüflauf im Hintergrund mit Ampel je Zeile → Import ergänzen (Recht „importieren“) bzw. ersetzen (nur
// Mandantenadministration: Grund, Bestätigung, vorher automatisch eine Sicherung) → Nacharbeitsliste, auch als CSV.
import { useEffect, useMemo, useState } from 'react';
import { api, datei, speichern } from '../anmeldung';
import { hochladen, schreiben } from '../bearbeiten/schreiben';
import { Fehleruebersicht, MitFeldfehlern, useFeldfehler, useFeldpruefung, type Feldfehler } from '../bearbeiten/feldfehler';
import { useUngespeichert } from '../ungespeichert';
import { betrag, zahl } from '../format';
import { Badge, type BadgeArt } from '../badge';
import { Fortschritt, laeuft, verfolgen, type Auftrag } from './Sicherung';

type Vorgaben = { alkis_praefix: string; vertrags_praefix: string; paechter_praefix: string; ort: string;
  darf_ersetzen: boolean; felder: string[] };
type Blatt = { datei_id: number; dateiname: string; blaetter: string[]; blatt: string | null; start: number; ende: number;
  zeilen_gesamt: number; zuordnung: Record<string, number>; kopf: string[]; spalten: number; vorschau: string[][] };
type Zeile = { zeile: number; status: 'gruen' | 'gelb' | 'rot'; vertragsnummer: string; name: string;
  flurstuecke: string[]; flurstueck_roh: string; flaeche_m2: number; pachtzins_eur: number; hinweise: string[] };

const FELD_TITEL: Record<string, string> = {
  col_name: 'Name (Pächter)', col_buchungszeichen: 'Buchungszeichen', col_bezeichnung: 'Bezeichnung / Lage',
  col_nutzung: 'Nutzung', col_flurstueck: 'Flurstück', col_groesse_ar: 'Größe (Ar)', col_pacht_pro_ar: 'Pacht je Ar',
  col_pachtzins: 'Pachtzins', col_pacht_ab: 'Pacht ab', col_bemerkung: 'Bemerkung',
};
const AMPEL: Record<string, [BadgeArt, string]> = {
  gruen: ['erfolg', 'grün'], gelb: ['hinweis', 'gelb'], rot: ['warnung', 'rot'] };
const spalteName = (i: number) => (i < 26 ? String.fromCharCode(65 + i) : `${String.fromCharCode(64 + Math.floor(i / 26))}${String.fromCharCode(65 + (i % 26))}`);

function Ampel({ s }: { s: string }) {
  const [art, text] = AMPEL[s] ?? ['neutral', s];
  return <Badge art={art}>{text}</Badge>;
}

function Zeilen({ zeilen, mandant, mitVerweis }: { zeilen: Zeile[]; mandant: string; mitVerweis?: boolean }) {
  return (
    <div className="tabelle-rahmen">
      <table className="tabelle klein statisch" aria-label="Zeilen der Tabelle">
        <thead><tr><th>Zeile</th><th>Ampel</th><th>Vertrag</th><th>Name</th><th>Flurstücke</th>
          <th className="rechts">Pachtzins</th><th>Hinweis</th></tr></thead>
        <tbody>{zeilen.map((z) => (
          <tr key={z.zeile}>
            <td>{z.zeile}</td><td><Ampel s={z.status} /></td>
            <td>{z.status === 'rot' ? '–' : mitVerweis
              ? <a href={`/${mandant}/vertraege/${encodeURIComponent(z.vertragsnummer)}`}>{z.vertragsnummer}</a>
              : z.vertragsnummer}</td>
            <td>{z.name}</td><td>{z.flurstuecke.join(', ') || z.flurstueck_roh}</td>
            <td className="rechts">{betrag(z.pachtzins_eur)}</td>
            <td className="umbruch">{z.hinweise.join(' · ')}</td>
          </tr>))}</tbody>
      </table>
    </div>);
}

type Werte = { modus: string; grund: string; verstanden: boolean };
function pruefeImport(w: Werte): Feldfehler {
  if (w.modus !== 'ersetzen') return {};
  return { grund: w.grund.trim() ? '' : 'Bitte einen Grund angeben.',
    verstanden: w.verstanden ? '' : 'Bitte bestätigen, dass der Bestand ersetzt wird.' };
}

function Eingabe({ id, titel, wert, setze, hinweis, gesperrt }: { id: string; titel: string; wert: string;
  setze: (t: string) => void; hinweis?: string; gesperrt?: boolean }) {
  return (
    <div className="feld"><label htmlFor={id}>{titel}</label>
      <input id={id} value={wert} onChange={(e) => setze(e.target.value)} disabled={gesperrt}
        aria-describedby={hinweis ? `${id}-hinweis` : undefined} />
      {hinweis && <span id={`${id}-hinweis`} className="feld-hinweis">{hinweis}</span>}
    </div>);
}

function Grund({ wert, setze }: { wert: string; setze: (t: string) => void }) {
  const f = useFeldfehler('grund');
  return (
    <div className="begruendung pflicht"><label htmlFor="feld-grund">Grund *</label>
      <textarea id="feld-grund" rows={2} value={wert} onChange={(e) => setze(e.target.value)} {...f.attribute} />
      {f.meldung}</div>);
}

function Verstanden({ wert, setze }: { wert: boolean; setze: (b: boolean) => void }) {
  const f = useFeldfehler('verstanden');
  return (
    <div className="feld"><label><input id="feld-verstanden" type="checkbox" checked={wert}
      onChange={(e) => setze(e.target.checked)} {...f.attribute} />{' '}Ich habe verstanden: Alle jetzigen Pächter,
      Verträge und Pachtflächen werden gelöscht und aus der Tabelle neu aufgebaut. *</label>{f.meldung}</div>);
}

export function ExcelImportSeite({ mandant }: { mandant: string }) {
  const [v, setV] = useState<Vorgaben | null>(null);
  const [b, setB] = useState<Blatt | null>(null);
  const [fehler, setFehler] = useState('');
  const [laedt, setLaedt] = useState(false);
  const [bereich, setBereich] = useState({ start: '', ende: '' });
  const [zuordnung, setZuordnung] = useState<Record<string, number>>({});
  const [praefix, setPraefix] = useState({ alkis: '', vertrag: '', paechter: '', ort: '' });
  const [pruefung, setPruefung] = useState<Auftrag | null>(null);
  const [filter, setFilter] = useState<'alle' | 'gruen' | 'gelb' | 'rot'>('alle');
  const [modus, setModus] = useState<'ergaenzen' | 'ersetzen'>('ergaenzen');
  const [grund, setGrund] = useState('');
  const [verstanden, setVerstanden] = useState(false);
  const [importAuftrag, setImportAuftrag] = useState<Auftrag | null>(null);
  const werte = useMemo(() => ({ modus, grund, verstanden }), [modus, grund, verstanden]);
  const feldpruefung = useFeldpruefung(pruefeImport, werte);
  useUngespeichert(!!b && importAuftrag?.status !== 'fertig');

  useEffect(() => {
    api<Vorgaben>(mandant, '/import/excel/vorgaben').then((x) => {
      setV(x);
      setPraefix({ alkis: x.alkis_praefix, vertrag: x.vertrags_praefix, paechter: x.paechter_praefix, ort: x.ort });
    }).catch((e: Error) => setFehler(e.message));
  }, [mandant]);

  const uebernehmen = (x: Blatt) => {
    setB(x); setZuordnung(x.zuordnung); setBereich({ start: String(x.start), ende: String(x.ende) });
    setPruefung(null); setImportAuftrag(null);
  };
  const hoch = async (f: File | undefined) => {
    setFehler(''); setB(null); setPruefung(null); setImportAuftrag(null);
    if (!f) return;
    setLaedt(true);
    try { uebernehmen(await hochladen<Blatt>(mandant, '/import/excel/datei', f, { dateiname: f.name })); }
    catch (e) { setFehler((e as Error).message); }
    finally { setLaedt(false); }
  };
  const blattWaehlen = async (name: string) => {
    if (!b) return;
    try { uebernehmen(await schreiben<Blatt>(mandant, '/import/excel/blatt', 'POST', { datei_id: b.datei_id, blatt: name })); }
    catch (e) { setFehler((e as Error).message); }
  };
  const pruefen = async () => {
    if (!b) return;
    setFehler(''); setImportAuftrag(null);
    try {
      const a = await schreiben<Auftrag>(mandant, '/import/excel/pruefen', 'POST', { angaben: {
        datei_id: b.datei_id, blatt: b.blatt, start: Number(bereich.start), ende: Number(bereich.ende), zuordnung,
        alkis_praefix: praefix.alkis, vertrags_praefix: praefix.vertrag } });
      await verfolgen(mandant, a, setPruefung);
    } catch (e) { setFehler((e as Error).message); }
  };
  const importieren = async () => {
    if (!pruefung || !feldpruefung.pruefe()) return;
    setFehler('');
    try {
      const a = await schreiben<Auftrag>(mandant, '/import/excel/import', 'POST', { pruef_auftrag_id: pruefung.id, modus,
        paechter_praefix: praefix.paechter, ort: praefix.ort }, { grund: modus === 'ersetzen' ? grund : undefined });
      await verfolgen(mandant, a, setImportAuftrag);
    } catch (e) { setFehler((e as Error).message); }
  };
  const csv = async (a: Auftrag) => {
    try { const d = await datei(mandant, `/import/excel/${a.id}/nacharbeit.csv`); speichern(d.blob, d.name); }
    catch (e) { setFehler((e as Error).message); }
  };
  const vorher = async (a: Auftrag) => {
    try { const d = await datei(mandant, `/sicherung/${a.id}.gpkg?teil=vorher`); speichern(d.blob, d.name); }
    catch (e) { setFehler((e as Error).message); }
  };

  const pe = pruefung?.status === 'fertig' ? pruefung.ergebnis : null;
  const ie = importAuftrag?.status === 'fertig' ? importAuftrag.ergebnis : null;
  const zeilen: Zeile[] = (pe?.zeilen ?? []).filter((z: Zeile) => filter === 'alle' || z.status === filter);
  const gesperrt = laeuft(pruefung) || laeuft(importAuftrag);
  return (
    <div className="excel-import">
      <h2>Excel-Import</h2>
      <p className="leise">Übernimmt Pachtverträge aus einer Tabelle (.xlsx, .ods oder .csv): eine Zeile je Vertrag mit
        Pächter, Flurstück(en), Größe und Pachtzins. Der <strong>Prüflauf</strong> gleicht jede Zeile mit dem ALKIS-Bestand
        ab, bevor etwas gespeichert wird.</p>
      {fehler && <p className="warnung" role="alert">{fehler}</p>}

      <section className="tafel" aria-labelledby="excel-datei">
        <h3 id="excel-datei">1. Datei</h3>
        <div className="feld"><label htmlFor="excel-datei-wahl">Tabelle (.xlsx, .ods, .csv)</label>
          <input id="excel-datei-wahl" type="file" accept=".xlsx,.ods,.csv" disabled={gesperrt}
            onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ''; hoch(f); }} /></div>
        {laedt && <p role="status" className="leise">Datei wird gelesen …</p>}
      </section>

      {b && v && (
        <section className="tafel" aria-labelledby="excel-bereich">
          <h3 id="excel-bereich">2. Bereich und Spalten</h3>
          <p className="leise">{b.dateiname}: {b.zeilen_gesamt} Zeilen. Kopfzeile, Bereich und Spalten sind aus der Tabelle
            vorgeschlagen – bitte prüfen.</p>
          <div className="formular">
            {b.blaetter.length > 1 && (
              <div className="feld"><label htmlFor="excel-blatt">Blatt</label>
                <select id="excel-blatt" value={b.blatt ?? ''} onChange={(e) => blattWaehlen(e.target.value)} disabled={gesperrt}>
                  {b.blaetter.map((x) => <option key={x}>{x}</option>)}</select></div>)}
            <Eingabe id="excel-start" titel="Erste Datenzeile" wert={bereich.start} gesperrt={gesperrt}
              setze={(t) => setBereich({ ...bereich, start: t })} />
            <Eingabe id="excel-ende" titel="Letzte Datenzeile" wert={bereich.ende} gesperrt={gesperrt}
              setze={(t) => setBereich({ ...bereich, ende: t })} />
          </div>
          <fieldset className="auswahl-gruppe" disabled={gesperrt}><legend>Spalten</legend>
            <div className="formular">
              {v.felder.map((f) => (
                <div className="feld" key={f}><label htmlFor={`excel-${f}`}>{FELD_TITEL[f] ?? f}</label>
                  <select id={`excel-${f}`} value={zuordnung[f] ?? 0}
                    onChange={(e) => setZuordnung({ ...zuordnung, [f]: Number(e.target.value) })}>
                    {Array.from({ length: b.spalten }, (_, i) => (
                      <option key={i} value={i}>{spalteName(i)}{b.kopf[i] ? ` – ${b.kopf[i]}` : ''}</option>))}
                  </select></div>))}
            </div>
          </fieldset>
          <div className="tabelle-rahmen niedrig">
            <table className="tabelle klein statisch" aria-label="Vorschau der ersten Datenzeilen">
              <thead><tr>{b.kopf.map((k, i) => <th key={i}>{spalteName(i)}{k ? ` – ${k}` : ''}</th>)}</tr></thead>
              <tbody>{b.vorschau.map((z, i) => <tr key={i}>{z.map((c, j) => <td key={j}>{c}</td>)}</tr>)}</tbody>
            </table>
          </div>
          <div className="formular">
            <Eingabe id="excel-alkis" titel="ALKIS-Präfix" wert={praefix.alkis} gesperrt={gesperrt}
              setze={(t) => setPraefix({ ...praefix, alkis: t })} hinweis="Land, Gemarkung, Flur, z. B. 051245-003-" />
            <Eingabe id="excel-vertrag" titel="Präfix der Vertragsnummern" wert={praefix.vertrag} gesperrt={gesperrt}
              setze={(t) => setPraefix({ ...praefix, vertrag: t })} hinweis="Nummer = Präfix-Z + Zeile" />
          </div>
          <div className="knoepfe">
            <button type="button" className="haupt-knopf" onClick={pruefen} disabled={gesperrt}>Prüflauf starten</button>
          </div>
          {pruefung && laeuft(pruefung) && <Fortschritt a={pruefung} />}
          {pruefung?.status === 'fehler' && <p className="warnung" role="alert">{pruefung.fehler}</p>}
        </section>)}

      {pe && (
        <section className="tafel" aria-labelledby="excel-pruefung">
          <h3 id="excel-pruefung">3. Ergebnis des Prüflaufs</h3>
          <p role="status">{pe.zaehler.zeilen} Zeilen: <Ampel s="gruen" /> {pe.zaehler.gruen} direkt übernehmbar,{' '}
            <Ampel s="gelb" /> {pe.zaehler.gelb} mit Nacharbeit, <Ampel s="rot" /> {pe.zaehler.rot} nicht übernehmbar.
            Übernommen würden {pe.zaehler.flaechen} Pachtflächen mit {betrag(pe.zaehler.pachtzins_eur)} Pachtzins.</p>
          <div className="knoepfe" role="group" aria-label="Zeilen filtern">
            {(['alle', 'gruen', 'gelb', 'rot'] as const).map((f) => (
              <button key={f} type="button" className="leise-knopf klein" aria-pressed={filter === f} onClick={() => setFilter(f)}>
                {f === 'alle' ? 'alle' : AMPEL[f][1]}</button>))}
            <button type="button" className="leise-knopf klein" onClick={() => pruefung && csv(pruefung)}>Nacharbeitsliste (CSV)</button>
          </div>
          <Zeilen zeilen={zeilen} mandant={mandant} />

          <h3>4. Übernehmen</h3>
          <Fehleruebersicht fehler={feldpruefung.fehler} verweis={feldpruefung.uebersicht} />
          <MitFeldfehlern fehler={feldpruefung.fehler}>
            <div className="formular">
              <Eingabe id="excel-paechter" titel="Präfix neuer Pächternummern" wert={praefix.paechter} gesperrt={gesperrt}
                setze={(t) => setPraefix({ ...praefix, paechter: t })} hinweis="z. B. P- → P-001, P-002 …" />
              <Eingabe id="excel-ort" titel="Ort neuer Pächter (optional)" wert={praefix.ort} gesperrt={gesperrt}
                setze={(t) => setPraefix({ ...praefix, ort: t })} />
            </div>
            <fieldset className="auswahl-gruppe" disabled={gesperrt}><legend>Wie übernehmen?</legend>
              <label><input type="radio" name="excel-modus" checked={modus === 'ergaenzen'} onChange={() => setModus('ergaenzen')} />{' '}
                <strong>Ergänzen</strong> – neue Pächter und Verträge anlegen, Verträge mit gleicher Nummer aktualisieren
                (ihre Pachtflächen kommen aus der Tabelle).</label>
              {v?.darf_ersetzen && (
                <label><input type="radio" name="excel-modus" checked={modus === 'ersetzen'} onChange={() => setModus('ersetzen')} />{' '}
                  <strong>Ersetzen</strong> – alle Pächter, Verträge und Pachtflächen löschen und aus der Tabelle neu aufbauen.
                  Vorher entsteht automatisch eine Sicherung.</label>)}
            </fieldset>
            {modus === 'ersetzen' && <><Grund wert={grund} setze={setGrund} /><Verstanden wert={verstanden} setze={setVerstanden} /></>}
          </MitFeldfehlern>
          <div className="knoepfe">
            <button type="button" className={`haupt-knopf${modus === 'ersetzen' ? ' gefahr' : ''}`} onClick={importieren}
              disabled={gesperrt || importAuftrag?.status === 'fertig' || !(pe.zaehler.gruen + pe.zaehler.gelb)}>
              {modus === 'ersetzen' ? 'Bestand ersetzen' : `${pe.zaehler.gruen + pe.zaehler.gelb} Zeilen übernehmen`}</button>
          </div>
          {importAuftrag && laeuft(importAuftrag) && <Fortschritt a={importAuftrag} />}
          {importAuftrag?.status === 'fehler' && <p className="warnung" role="alert">{importAuftrag.fehler}</p>}
        </section>)}

      {ie && importAuftrag && (
        <section className="tafel" aria-labelledby="excel-ergebnis">
          <h3 id="excel-ergebnis">Übernommen</h3>
          <p role="status" className="erfolg">{ie.zaehler.vertraege} Verträge mit {ie.zaehler.pachtflaechen} Pachtflächen,{' '}
            {zahl(ie.zaehler.parteien)} Pächter. {ie.pruefkette_befunde === 0 ? 'Die Prüfkette der Vorgänge ist in Ordnung.'
              : `Die Prüfkette meldet ${ie.pruefkette_befunde} Befund(e).`}</p>
          {ie.vorher && <p><button type="button" className="leise-knopf" onClick={() => vorher(importAuftrag)}>
            Stand vor dem Import herunterladen</button></p>}
          {ie.nacharbeit.length > 0 && (
            <>
              <h4>Nacharbeitsliste ({ie.nacharbeit.length})</h4>
              <p className="leise">Gelb: übernommen, bitte nacharbeiten (z. B. Teilfläche zuschneiden). Rot: nicht übernommen,
                bitte von Hand klären.</p>
              <p><button type="button" className="leise-knopf" onClick={() => csv(importAuftrag)}>Als CSV herunterladen</button></p>
              <Zeilen zeilen={ie.nacharbeit} mandant={mandant} mitVerweis />
            </>)}
        </section>)}
    </div>);
}
