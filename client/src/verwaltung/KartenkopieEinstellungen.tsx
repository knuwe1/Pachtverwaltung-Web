// Kartenkopie-Einstellungen in den Stammdaten (#341): Elemente des Textblocks (an/aus, Texte mit Platzhaltern,
// Reihenfolge, weitere Textzeilen) und Vorgaben für Papier, Umriss und PNG-Auflösung – gemeinsam mit dem Plugin.
import { useEffect, useState } from 'react';
import { api } from '../anmeldung';
import { schreiben } from '../bearbeiten/schreiben';
import { Rahmen } from './Stammdaten';
import { Ladezustand } from '../zustand';
import { useUngespeichert } from '../ungespeichert';

type Element = { typ: string; an: boolean; text?: string; zeilen?: number };
type Werte = { elemente: Element[]; papier: string; umriss: string; png_dpi: number };
type Stand = Werte & { elementarten: { typ: string; text: string }[]; mit_text: string[];
  platzhalter: { name: string; text: string }[]; papiere: string[]; umrisse: { code: string; text: string }[];
  standard: Werte };

const B = '/stammdaten/kartenkopie';
const werte = (s: Werte): Werte => ({ elemente: s.elemente, papier: s.papier, umriss: s.umriss, png_dpi: s.png_dpi });

export function KartenkopieSeite({ mandant }: { mandant: string }) {
  const [s, setS] = useState<Stand | null>(null);
  const [e, setE] = useState<Werte | null>(null);
  const [fehler, setFehler] = useState('');
  const [meldung, setMeldung] = useState('');
  const uebernehmen = (x: Stand) => { setS(x); setE(werte(x)); };
  useEffect(() => { api<Stand>(mandant, B).then(uebernehmen).catch((x: Error) => setFehler(x.message)); }, [mandant]);
  useUngespeichert(Boolean(s && e && JSON.stringify(e) !== JSON.stringify(werte(s))));
  if (!s || !e) return <Ladezustand fehler={fehler} />;

  const geaendert = JSON.stringify(e) !== JSON.stringify(werte(s));
  const setze = (x: Partial<Werte>) => { setE({ ...e, ...x }); setMeldung(''); };
  const element = (i: number, x: Partial<Element>) => setze({ elemente: e.elemente.map((y, j) => (j === i ? { ...y, ...x } : y)) });
  const verschieben = (i: number, um: number) => {
    const l = [...e.elemente];
    [l[i], l[i + um]] = [l[i + um], l[i]];
    setze({ elemente: l });
  };
  const art = (typ: string) => s.elementarten.find((a) => a.typ === typ)?.text ?? typ;
  const speichern = () => schreiben<Stand>(mandant, B, 'PUT', { daten: e })
    .then((x) => { uebernehmen(x); setMeldung('Gespeichert.'); setFehler(''); })
    .catch((x: Error) => { setFehler(x.message); setMeldung(''); });

  return (
    <Rahmen titel="Kartenkopie" fehler={fehler} meldung={meldung} text="Der Textblock steht unten rechts auf jeder
      Kartenkopie. Haken Sie die Elemente an, die erscheinen sollen, ändern Sie die Texte und legen Sie die Reihenfolge
      fest. Die Einstellungen gelten im Web und im Plugin.">
      <details className="kk-platzhalter">
        <summary>Platzhalter für Texte</summary>
        <dl>{s.platzhalter.map((p) => <div key={p.name}><dt><code>{`{${p.name}}`}</code></dt><dd>{p.text}</dd></div>)}</dl>
      </details>
      <table className="kk-elemente">
        <caption className="sr-only">Elemente des Textblocks in ihrer Reihenfolge</caption>
        <thead><tr><th scope="col">an</th><th scope="col">Element</th><th scope="col">Text bzw. Zeilen</th>
          <th scope="col"><span className="sr-only">Aktionen</span></th></tr></thead>
        <tbody>
          {e.elemente.map((x, i) => {
            const name = `${art(x.typ)} (${i + 1})`;
            return (
              <tr key={i}>
                <td><input type="checkbox" checked={x.an} aria-label={`${name} anzeigen`}
                  onChange={(ev) => element(i, { an: ev.target.checked })} /></td>
                <td>{art(x.typ)}</td>
                <td>{s.mit_text.includes(x.typ)
                  ? <input value={x.text ?? ''} aria-label={`Text ${name}`} onChange={(ev) => element(i, { text: ev.target.value })} />
                  : x.typ === 'objekte'
                    ? <label className="kk-zeilen">höchstens{' '}
                      <input type="number" min={1} max={40} value={x.zeilen ?? 6} aria-label={`Zeilen ${name}`}
                        onChange={(ev) => element(i, { zeilen: Number(ev.target.value) || 1 })} /> Zeilen</label>
                    : <span className="leise">–</span>}</td>
                <td className="kk-aktionen">
                  <button type="button" className="leise-knopf klein" disabled={i === 0} aria-label={`${name} nach oben`}
                    onClick={() => verschieben(i, -1)}>↑</button>
                  <button type="button" className="leise-knopf klein" disabled={i === e.elemente.length - 1}
                    aria-label={`${name} nach unten`} onClick={() => verschieben(i, 1)}>↓</button>
                  {x.typ === 'text' && <button type="button" className="leise-knopf klein" aria-label={`${name} entfernen`}
                    onClick={() => setze({ elemente: e.elemente.filter((_, j) => j !== i) })}>Entfernen</button>}
                </td>
              </tr>);
          })}
        </tbody>
      </table>
      <div className="knoepfe">
        <button type="button" className="leise-knopf" onClick={() => setze({ elemente: [...e.elemente, { typ: 'text', an: true, text: '' }] })}>
          + Textzeile</button>
        <button type="button" className="leise-knopf" onClick={() => setze({ elemente: s.standard.elemente })}>
          Standard-Elemente</button>
      </div>

      <fieldset className="auswahl-gruppe"><legend>Vorgaben für neue Kartenkopien</legend>
        <div className="kartenkopie-zeile" role="radiogroup" aria-label="Papier">
          {s.papiere.map((p) => <label key={p}><input type="radio" name="kks-papier" checked={e.papier === p}
            onChange={() => setze({ papier: p })} /> DIN {p}</label>)}
        </div>
        {s.umrisse.map((u) => <label key={u.code}><input type="radio" name="kks-umriss" checked={e.umriss === u.code}
          onChange={() => setze({ umriss: u.code })} />{' '}{u.text}</label>)}
        <div className="feld schmal"><label htmlFor="kks-dpi">Auflösung für PNG (dpi)</label>
          <input id="kks-dpi" type="number" min={72} max={600} step={1} value={e.png_dpi}
            onChange={(ev) => setze({ png_dpi: Number(ev.target.value) || 300 })} /></div>
      </fieldset>
      <div className="knoepfe">
        <button className="haupt-knopf" disabled={!geaendert} onClick={speichern}>Speichern</button>
        {geaendert && <button className="leise-knopf" onClick={() => uebernehmen(s)}>Verwerfen</button>}
      </div>
    </Rahmen>
  );
}
