// Vorgangsakte eines Vertrags, Pächters oder Flurstücks (#284, #288): Einträge neueste zuerst, wahlweise mit
// Bearbeitungsschritten, dazu die verknüpften Vorgänge (Vertrag ↔ Pächter ↔ Flurstücke) als Sprungziele.
import { useEffect, useState } from 'react';
import { api, datei, speichern } from '../anmeldung';
import { zeitpunkt } from '../format';
import { schreiben } from '../bearbeiten/schreiben';
import { DokumentVorschau } from '../dokumente/DokumentVorschau';
import { useRechte } from '../rechte';
import { Laedt } from '../zustand';

export type ObjektArt = 'VERTRAG' | 'PAECHTER' | 'FLURSTUECK';
type Aktion = { id: number; zeitpunkt: string; akteur: string; akteur_name: string | null; aktion_text: string;
  ebene: string; text: string | null; grund: string | null; quelle: string | null };
type Verknuepft = { objekt_art: ObjektArt; schluessel: string; bezeichnung: string; beziehung: string };
type Akte = { vorgang: { vorgangsnummer: string; titel: string; abgeschlossen_am: string | null;
  abschlussgrund: string | null } | null; aktionen: Aktion[]; verknuepfte: Verknuepft[]; anzahl: Record<string, number> };

type Props = { mandant: string; objektArt: ObjektArt; schluessel: string;
  /** Sprung zu einem verknüpften Objekt (Vertrag: Vertragsnummer, Pächter: ID, Flurstück: gml_id) */
  oeffne?: (art: ObjektArt, schluessel: string, bezeichnung: string) => void;
  /** ändert sich bei Live-Meldungen → neu laden */
  stand?: number };

export function VorgangAkte({ mandant, objektArt, schluessel, oeffne, stand = 0 }: Props) {
  const [akte, setAkte] = useState<Akte | null>(null);
  const [mitBearbeitung, setMitBearbeitung] = useState(false);
  const [fehler, setFehler] = useState('');

  useEffect(() => {
    api<Akte>(mandant, `/vorgaenge/${objektArt}/${encodeURIComponent(schluessel)}?sicht=${mitBearbeitung ? 'bearbeitung' : 'fachlich'}`)
      .then(setAkte).catch((e: Error) => setFehler(e.message));
  }, [mandant, objektArt, schluessel, mitBearbeitung, stand]);

  if (fehler) return <p className="warnung" role="alert">{fehler}</p>;
  if (!akte) return <Laedt />;
  if (!akte.vorgang) return <p className="leise">Zu diesem Objekt gibt es noch keinen Vorgang.</p>;
  const bearbeitungen = akte.anzahl.BEARBEITUNG ?? 0;
  return (
    <div className="vorgang">
      <Auszug mandant={mandant} objektArt={objektArt} schluessel={schluessel} vorgangsnummer={akte.vorgang.vorgangsnummer}
        offen={!akte.vorgang.abgeschlossen_am} />
      <p><strong>{akte.vorgang.vorgangsnummer}</strong> <span className="leise">{akte.vorgang.titel}</span>
        {akte.vorgang.abgeschlossen_am && <span className="leise"> · abgeschlossen ({akte.vorgang.abschlussgrund})</span>}</p>
      {bearbeitungen > 0 && (
        <label className="zeile"><input type="checkbox" checked={mitBearbeitung}
          onChange={(e) => setMitBearbeitung(e.target.checked)} /> auch Bearbeitungsschritte zeigen ({bearbeitungen})</label>)}
      {akte.verknuepfte.length > 0 && oeffne && (
        <p className="verknuepft">Verknüpft: {akte.verknuepfte.map((v, i) => (
          <span key={`${v.objekt_art}-${v.schluessel}`}>{i > 0 && ', '}
            <button className="verweis-knopf" onClick={() => oeffne(v.objekt_art, v.schluessel, v.bezeichnung)}>
              {v.bezeichnung}</button> <span className="leise">({v.beziehung})</span></span>))}</p>)}
      <ol className="aktionen">
        {[...akte.aktionen].reverse().map((a) => (
          <li key={a.id}>
            <div className="aktion-kopf"><strong>{a.aktion_text}</strong>
              <span className="leise">{zeitpunkt(a.zeitpunkt)} · {a.akteur_name || a.akteur}{a.quelle ? ` · ${a.quelle}` : ''}</span></div>
            {a.text && <p>{a.text}</p>}
            {a.grund && <p className="leise">Begründung: {a.grund}</p>}
          </li>
        ))}
      </ol>
    </div>
  );
}

/** Vorgangsauszug (#312, Recht vorgaenge_pruefen): Sicht und Zeitraum wählen, PDF ansehen, CSV herunterladen, beim
 *  Vertrag als Dokument ablegen. */
function Auszug({ mandant, objektArt, schluessel, vorgangsnummer, offen }: { mandant: string; objektArt: ObjektArt;
  schluessel: string; vorgangsnummer: string; offen: boolean }) {
  const rechte = useRechte();
  const [auf, setAuf] = useState(false);
  const [sicht, setSicht] = useState('fachlich');
  const [von, setVon] = useState('');
  const [bis, setBis] = useState('');
  const [vorschau, setVorschau] = useState(false);
  const [meldung, setMeldung] = useState('');
  const [fehler, setFehler] = useState('');
  if (!rechte.includes('vorgaenge_pruefen')) return null;
  const q = new URLSearchParams({ sicht, von, bis }).toString();
  const pfad = `/vorgaenge/${objektArt}/${encodeURIComponent(schluessel)}/auszug`;
  if (!auf) return <p><button type="button" className="leise-knopf" onClick={() => setAuf(true)}>Vorgangsauszug …</button></p>;
  return (
    <fieldset className="auszug ordner-kasten"><legend>Vorgangsauszug {vorgangsnummer}</legend>
      <div className="formular">
        <div className="feld"><label htmlFor="az-sicht">Sicht</label>
          <select id="az-sicht" value={sicht} onChange={(e) => setSicht(e.target.value)}>
            <option value="fachlich">fachlich</option><option value="bearbeitung">fachlich und Bearbeitung</option>
            <option value="komplett">alle Ebenen</option></select></div>
        <div className="feld"><label htmlFor="az-von">von</label><input id="az-von" type="date" value={von} onChange={(e) => setVon(e.target.value)} /></div>
        <div className="feld"><label htmlFor="az-bis">bis</label><input id="az-bis" type="date" value={bis} onChange={(e) => setBis(e.target.value)} /></div>
      </div>
      <div className="knoepfe">
        <button type="button" className="haupt-knopf" onClick={() => { setFehler(''); setVorschau(true); }}>Auszug (PDF)</button>
        <button type="button" className="leise-knopf" onClick={() => datei(mandant, `${pfad}.csv?${q}`)
          .then((d) => speichern(d.blob, d.name)).catch((e: Error) => setFehler(e.message))}>CSV</button>
        {objektArt === 'VERTRAG' && offen && rechte.includes('bearbeiten') && (
          <button type="button" className="leise-knopf" onClick={() => schreiben<{ titel: string }>(mandant,
            `${pfad}/ablegen`, 'POST', { sicht, von, bis })
            .then((r) => { setMeldung(`„${r.titel}“ unter Dokumente abgelegt.`); setFehler(''); })
            .catch((e: Error) => setFehler(e.message))}>Am Vertrag ablegen</button>)}
        <button type="button" className="leise-knopf" onClick={() => setAuf(false)}>Schließen</button>
      </div>
      {meldung && <p className="erfolg" role="status">{meldung}</p>}
      {fehler && <p className="warnung" role="alert">{fehler}</p>}
      {vorschau && <DokumentVorschau mandant={mandant} pfad={`${pfad}.pdf?${q}`} titel={`Vorgangsauszug ${vorgangsnummer}`}
        schliessen={() => setVorschau(false)} />}
    </fieldset>
  );
}
