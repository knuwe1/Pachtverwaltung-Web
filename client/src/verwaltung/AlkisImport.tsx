// ALKIS-Import aus NAS (Phase 4.3, #369): NAS-Datei hochladen → Prüflauf im Hintergrund (Objekte, neue, entfallene und
// fortgeführte Flurstücke, betroffene Pachtlose) → nach Bestätigung den ALKIS-Bestand ersetzen. Nur ALKIS – die
// Fachdaten bleiben; betroffene Lose werden offene Fortführungen. Recht „bestand_verwalten“ (Mandantenadministration).
import { useState } from 'react';
import { hochladen, schreiben } from '../bearbeiten/schreiben';
import { Fehleruebersicht, MitFeldfehlern, useFeldfehler, useFeldpruefung, type Feldfehler } from '../bearbeiten/feldfehler';
import { useUngespeichert } from '../ungespeichert';
import { zahl } from '../format';
import { Fortschritt, laeuft, verfolgen, type Auftrag } from './Sicherung';

type Hochgeladen = { datei_id: number; dateiname: string; groesse: number };
const ARTEN: [string, string][] = [['flurstuecke', 'Flurstücke'], ['gemarkungen', 'Gemarkungen'],
  ['buchungsblaetter', 'Buchungsblätter'], ['buchungsstellen', 'Buchungsstellen'], ['personen', 'Personen (Eigentümer)'],
  ['namensnummern', 'Namensnummern'], ['landwirtschaft', 'Nutzungsflächen Landwirtschaft']];
const mb = (b: number) => `${zahl(b / 1024 / 1024, 1)} MB`;

function pruefeBestaetigung(w: { verstanden: boolean }): Feldfehler {
  return { verstanden: w.verstanden ? '' : 'Bitte bestätigen, dass der ALKIS-Bestand ersetzt wird.' };
}

function Verstanden({ wert, setze, gesperrt }: { wert: boolean; setze: (b: boolean) => void; gesperrt: boolean }) {
  const f = useFeldfehler('verstanden');
  return (
    <div className="feld"><label><input id="feld-verstanden" type="checkbox" checked={wert} disabled={gesperrt}
      onChange={(e) => setze(e.target.checked)} {...f.attribute} />{' '}Ich habe verstanden: Der ALKIS-Bestand
      (Flurstücke, Eigentümer, Nutzung) wird durch die Datei ersetzt. Betroffene Pachtlose werden offene Fortführungen. *</label>
      {f.meldung}</div>);
}

function Liste({ titel, eintraege, anzahl }: { titel: string; eintraege: string[]; anzahl: number }) {
  if (!anzahl) return null;
  return (
    <details><summary>{titel}: {anzahl}</summary>
      <p className="klein">{eintraege.join(', ')}{anzahl > eintraege.length ? ' …' : ''}</p></details>);
}

export function AlkisImportSeite({ mandant }: { mandant: string }) {
  const [datei, setDatei] = useState<Hochgeladen | null>(null);
  const [laedt, setLaedt] = useState(false);
  const [fehler, setFehler] = useState('');
  const [pruefung, setPruefung] = useState<Auftrag | null>(null);
  const [importAuftrag, setImportAuftrag] = useState<Auftrag | null>(null);
  const [verstanden, setVerstanden] = useState(false);
  const feldpruefung = useFeldpruefung(pruefeBestaetigung, { verstanden });
  useUngespeichert(!!datei && importAuftrag?.status !== 'fertig');
  const gesperrt = laedt || laeuft(pruefung) || laeuft(importAuftrag);

  const hoch = async (f: File | undefined) => {
    setFehler(''); setDatei(null); setPruefung(null); setImportAuftrag(null); setVerstanden(false);
    if (!f) return;
    setLaedt(true);
    try {
      const d = await hochladen<Hochgeladen>(mandant, '/import/alkis/datei', f, { dateiname: f.name });
      setDatei(d);
      await verfolgen(mandant, await schreiben<Auftrag>(mandant, '/import/alkis/pruefen', 'POST', { datei_id: d.datei_id }),
        setPruefung);
    } catch (e) { setFehler((e as Error).message); }
    finally { setLaedt(false); }
  };
  const importieren = async () => {
    if (!pruefung || !feldpruefung.pruefe()) return;
    setFehler('');
    try {
      await verfolgen(mandant, await schreiben<Auftrag>(mandant, '/import/alkis/import', 'POST',
        { pruef_auftrag_id: pruefung.id }), setImportAuftrag);
    } catch (e) { setFehler((e as Error).message); }
  };

  const p = pruefung?.status === 'fertig' ? pruefung.ergebnis : null;
  const ie = importAuftrag?.status === 'fertig' ? importAuftrag.ergebnis : null;
  return (
    <div className="alkis-import">
      <h2>ALKIS-Import</h2>
      <p className="leise">Aktualisiert den Katasterbestand (Flurstücke, Buchungen, Eigentümer, Nutzung) aus einem
        Bestandsdatenauszug im NAS-Format. Verträge, Pächter und Pachtflächen bleiben unverändert; Pachtlose auf
        entfallenen oder fortgeführten Flurstücken erscheinen danach als <strong>offene Fortführungen</strong>.</p>
      {fehler && <p className="warnung" role="alert">{fehler}</p>}

      <section className="tafel" aria-labelledby="alkis-datei">
        <h3 id="alkis-datei">1. NAS-Datei</h3>
        <div className="feld"><label htmlFor="alkis-datei-wahl">Bestandsdatenauszug (.xml, .nas)</label>
          <input id="alkis-datei-wahl" type="file" accept=".xml,.nas" disabled={gesperrt}
            onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ''; hoch(f); }} /></div>
        {laedt && !pruefung && <p role="status" className="leise">Datei wird hochgeladen …</p>}
        {datei && <p className="leise">{datei.dateiname} ({mb(datei.groesse)})</p>}
        {pruefung && laeuft(pruefung) && <Fortschritt a={pruefung} />}
        {pruefung?.status === 'fehler' && <p className="warnung" role="alert">{pruefung.fehler}</p>}
      </section>

      {p && (
        <section className="tafel" aria-labelledby="alkis-pruefung">
          <h3 id="alkis-pruefung">2. Ergebnis des Prüflaufs</h3>
          <div className="tabelle-rahmen">
            <table className="tabelle klein statisch" aria-label="Objekte in der Datei">
              <thead><tr><th>Objektart</th><th className="rechts">Anzahl</th></tr></thead>
              <tbody>{ARTEN.map(([k, t]) => <tr key={k}><td>{t}</td><td className="rechts">{zahl(p.zaehler[k])}</td></tr>)}</tbody>
            </table>
          </div>
          <p role="status">Flurstücke bisher {zahl(p.flurstuecke_bisher)}, in der Datei {zahl(p.flurstuecke_neu)}:{' '}
            {zahl(p.hinzu)} neu, {zahl(p.entfallen)} entfallen, {zahl(p.fortgefuehrt)} fortgeführt.</p>
          <Liste titel="Neue Flurstücke" eintraege={p.hinzu_liste} anzahl={p.hinzu} />
          <Liste titel="Entfallene Flurstücke" eintraege={p.entfallen_liste} anzahl={p.entfallen} />
          <Liste titel="Fortgeführte Flurstücke" eintraege={p.fortgefuehrt_liste} anzahl={p.fortgefuehrt} />
          {p.betroffen_anzahl > 0 ? (
            <>
              <p className="hinweis">{p.betroffen_anzahl} Pachtlos(e) in {p.vertraege_betroffen} Vertrag/Verträgen werden zu
                offenen Fortführungen:</p>
              <div className="tabelle-rahmen">
                <table className="tabelle klein statisch" aria-label="Betroffene Pachtlose">
                  <thead><tr><th>Vertrag</th><th>Los</th><th>Flurstück</th></tr></thead>
                  <tbody>{p.betroffen.map((b: { vertragsnummer: string; los: string; flurstueck: string }, i: number) => (
                    <tr key={i}><td><a href={`/${mandant}/vertraege/${encodeURIComponent(b.vertragsnummer)}`}>{b.vertragsnummer}</a></td>
                      <td>{b.los}</td><td>{b.flurstueck}</td></tr>))}</tbody>
                </table>
              </div>
            </>) : <p className="leise">Kein Pachtlos ist von den Änderungen betroffen.</p>}
          {p.fortfuehrungen_bereits_offen > 0 && (
            <p className="leise">Bereits offen (aus früheren Fortführungen): {p.fortfuehrungen_bereits_offen}.</p>)}

          <h3>3. Einspielen</h3>
          <Fehleruebersicht fehler={feldpruefung.fehler} verweis={feldpruefung.uebersicht} />
          <MitFeldfehlern fehler={feldpruefung.fehler}>
            <Verstanden wert={verstanden} setze={setVerstanden} gesperrt={gesperrt || importAuftrag?.status === 'fertig'} />
          </MitFeldfehlern>
          <div className="knoepfe">
            <button type="button" className="haupt-knopf" onClick={importieren}
              disabled={gesperrt || importAuftrag?.status === 'fertig'}>ALKIS-Bestand aktualisieren</button>
          </div>
          {importAuftrag && laeuft(importAuftrag) && <Fortschritt a={importAuftrag} />}
          {importAuftrag?.status === 'fehler' && <p className="warnung" role="alert">{importAuftrag.fehler}</p>}
        </section>)}

      {ie && (
        <section className="tafel" aria-labelledby="alkis-ergebnis">
          <h3 id="alkis-ergebnis">Aktualisiert</h3>
          <p role="status" className="erfolg">{zahl(ie.zaehler.flurstuecke)} Flurstücke eingespielt ({zahl(ie.hinzu)} neu,{' '}
            {zahl(ie.entfallen)} entfallen, {zahl(ie.fortgefuehrt)} fortgeführt).{' '}
            {ie.fortfuehrungen_offen
              ? `Offene Fortführungen: ${zahl(ie.fortfuehrungen_offen)} in ${zahl(ie.fortfuehrungen_vertraege)} Vertrag/Verträgen – in der Vertragsliste mit „Fortführung offen“ gekennzeichnet.`
              : 'Keine offenen Fortführungen.'}</p>
        </section>)}
    </div>);
}
