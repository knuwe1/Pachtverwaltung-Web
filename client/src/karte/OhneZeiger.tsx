// Zeichnen ohne Zeiger (#388, WCAG 2.1.1): Punkte im Fadenkreuz der Kartenmitte oder an eingegebenen Koordinaten
// setzen (mit Fangen), Fläche bzw. Linie abschließen und einen fertigen Umriss als Stützpunktliste bearbeiten.
// Tastatur auf der Kartenfläche: Pfeiltasten verschieben, Enter setzt einen Punkt im Fadenkreuz, Umschalt+Enter
// schließt ab, Rücktaste nimmt den letzten Punkt, Esc bricht ab (siehe zeichnen.ts).
import { useEffect, useState } from 'react';
import type OlMap from 'ol/Map';
import type { PunktErgebnis, Werkzeug, Zeichenebene } from './zeichnen';

/** Koordinate als Text (EPSG:25832, Dezimalkomma). */
export function koordinateText(p: number[]): string {
  return `${p[0].toFixed(2).replace('.', ',')} / ${p[1].toFixed(2).replace('.', ',')}`;
}

/** Zahl aus der Eingabe (Komma oder Punkt als Dezimaltrenner, Leerzeichen und Tausenderpunkte erlaubt). */
export function zahlLesen(text: string): number | null {
  const t = text.trim().replace(/\s/g, '');
  if (!t) return null;
  const normal = /,/.test(t) ? t.replace(/\./g, '').replace(',', '.') : t;
  const z = Number(normal);
  return Number.isFinite(z) ? z : null;
}

const IN_DEUTSCHLAND = (x: number, y: number) => x > 100000 && x < 1000000 && y > 5000000 && y < 6200000;

export function punktMeldung(e: PunktErgebnis | null, werkzeug: Werkzeug): string {
  if (!e) return 'Der Umriss ist fertig – bitte über die Stützpunktliste ändern oder „Neu beginnen“.';
  const mindestens = werkzeug === 'flaeche' ? 3 : 2;
  return `Punkt ${e.anzahl} gesetzt bei ${koordinateText(e.punkt)}`
    + (e.gefangen === 'Punkt' ? ', an einer Ecke gefangen' : e.gefangen === 'Kante' ? ', an einer Kante gefangen' : '')
    + (e.anzahl >= mindestens ? '. Umschalt+Enter schließt ab.' : '.');
}

type Props = { ebene: Zeichenebene | null; karte: OlMap | null; werkzeug: Werkzeug; stand: number;
  zeichnet: boolean; meldung: string; melden: (text: string) => void; offen: boolean; setOffen: (o: boolean) => void };

export function OhneZeiger({ ebene, karte, werkzeug, stand, zeichnet, meldung, melden, offen, setOffen }: Props) {
  const [rechts, setRechts] = useState('');
  const [hoch, setHoch] = useState('');
  const [fehler, setFehler] = useState('');
  const [liste, setListe] = useState<string[][] | null>(null);
  const [listeFehler, setListeFehler] = useState('');
  const ziel = werkzeug === 'flaeche' ? 'die Fläche' : 'die Linie';
  const mindestens = werkzeug === 'flaeche' ? 3 : 2;

  // Stützpunktliste nach jedem Schritt aus der Zeichenebene lesen
  useEffect(() => {
    const p = ebene?.stuetzpunkte() ?? null;
    setListe(p ? p.map((q) => [q[0].toFixed(2).replace('.', ','), q[1].toFixed(2).replace('.', ',')]) : null);
    setListeFehler('');
  }, [ebene, stand]);

  const eingabe = (): number[] | null => {
    const x = zahlLesen(rechts), y = zahlLesen(hoch);
    if (x === null || y === null) { setFehler('Bitte Rechtswert und Hochwert als Zahlen angeben.'); return null; }
    if (!IN_DEUTSCHLAND(x, y)) {
      setFehler('Die Koordinate liegt nicht in Deutschland (EPSG:25832, z. B. Rechtswert 405123,45, Hochwert 5755012,30).');
      return null;
    }
    setFehler('');
    return [x, y];
  };
  const setzen = (p: number[]) => melden(punktMeldung(ebene?.punktSetzen(p) ?? null, werkzeug));
  const mitte = () => karte?.getView().getCenter() ?? null;
  const abschliessen = () => melden(ebene?.abschliessen() || `${ziel === 'die Fläche' ? 'Fläche' : 'Linie'} abgeschlossen.`);

  const uebernehmen = () => {
    if (!liste || !ebene) return;
    const punkte: number[][] = [];
    for (const [i, [a, b]] of liste.entries()) {
      const x = zahlLesen(a), y = zahlLesen(b);
      if (x === null || y === null || !IN_DEUTSCHLAND(x, y)) {
        setListeFehler(`Punkt ${i + 1}: bitte gültige Koordinaten in EPSG:25832 angeben.`);
        return;
      }
      punkte.push([x, y]);
    }
    if (punkte.length < mindestens) { setListeFehler(`Es braucht mindestens ${mindestens} Punkte.`); return; }
    ebene.stuetzpunkteSetzen(punkte);
    melden(`Stützpunkte übernommen (${punkte.length} Punkte).`);
  };
  const zeile = (i: number, j: number, wert: string) =>
    setListe((l) => l && l.map((z, k) => (k === i ? (j === 0 ? [wert, z[1]] : [z[0], wert]) : z)));

  return (<>
    <details className="ohne-zeiger" open={offen} onToggle={(e) => setOffen((e.target as HTMLDetailsElement).open)}>
      <summary>Ohne Maus zeichnen (Tastatur, Koordinaten)</summary>
      <p className="leise">Auf der Karte: Pfeiltasten verschieben, Plus und Minus zoomen, <kbd>Enter</kbd> setzt einen
        Punkt im Fadenkreuz, <kbd>Umschalt</kbd>+<kbd>Enter</kbd> schließt {ziel} ab, die Rücktaste nimmt den letzten
        Punkt, <kbd>Esc</kbd> bricht ab. Ist „Fangen“ an, rastet der Punkt an Ecken und Kanten in der Nähe ein.</p>
      <div className="knoepfe">
        <button type="button" className="leise-knopf klein" disabled={!ebene?.kannPunktSetzen}
          onClick={() => { const m = mitte(); if (m) setzen(m); }}>Punkt im Fadenkreuz setzen</button>
        <button type="button" className="leise-knopf klein" disabled={!zeichnet} onClick={abschliessen}>
          {werkzeug === 'flaeche' ? 'Fläche abschließen' : 'Linie abschließen'}</button>
        <button type="button" className="leise-knopf klein" disabled={!zeichnet}
          onClick={() => { ebene?.letzterPunktWeg(); melden('Letzten Punkt entfernt.'); }}>Letzten Punkt entfernen</button>
      </div>
      <fieldset className="koordinate-eingabe">
        <legend>Koordinate (ETRS89 / UTM 32N)</legend>
        <label>Rechtswert <input inputMode="decimal" value={rechts} onChange={(e) => setRechts(e.target.value)}
          aria-invalid={fehler ? true : undefined} aria-describedby={fehler ? 'koordinate-fehler' : undefined} /></label>
        <label>Hochwert <input inputMode="decimal" value={hoch} onChange={(e) => setHoch(e.target.value)}
          aria-invalid={fehler ? true : undefined} aria-describedby={fehler ? 'koordinate-fehler' : undefined} /></label>
        <button type="button" className="leise-knopf klein" disabled={!ebene?.kannPunktSetzen}
          onClick={() => { const p = eingabe(); if (p) setzen(p); }}>Punkt setzen</button>
        <button type="button" className="leise-knopf klein" onClick={() => {
          const p = eingabe();
          if (p && karte) { karte.getView().setCenter(p); melden(`Karte auf ${koordinateText(p)} gestellt.`); }
        }}>Karte dorthin</button>
        {fehler && <span id="koordinate-fehler" className="feld-fehler">{fehler}</span>}
      </fieldset>
      {liste && !zeichnet && (
        <div className="stuetzpunkte">
          <div className="tabelle-rahmen">
            <table className="tabelle klein" aria-label="Stützpunkte">
              <thead><tr><th>Nr.</th><th>Rechtswert</th><th>Hochwert</th><th><span className="sr-only">Aktionen</span></th></tr></thead>
              <tbody>{liste.map(([a, b], i) => (
                <tr key={i}>
                  <td>{i + 1}</td>
                  <td><input inputMode="decimal" aria-label={`Punkt ${i + 1}: Rechtswert`} value={a}
                    onChange={(e) => zeile(i, 0, e.target.value)} /></td>
                  <td><input inputMode="decimal" aria-label={`Punkt ${i + 1}: Hochwert`} value={b}
                    onChange={(e) => zeile(i, 1, e.target.value)} /></td>
                  <td className="knoepfe-zelle">
                    <button type="button" className="leise-knopf klein" aria-label={`Nach Punkt ${i + 1} einfügen`}
                      onClick={() => setListe((l) => {
                        if (!l) return l;
                        const n = l[(i + 1) % l.length];
                        const mittel = [0, 1].map((k) => {
                          const x = zahlLesen(l[i][k]), y = zahlLesen(n[k]);
                          return x !== null && y !== null ? ((x + y) / 2).toFixed(2).replace('.', ',') : l[i][k];
                        });
                        return [...l.slice(0, i + 1), mittel, ...l.slice(i + 1)];
                      })}>Einfügen</button>
                    <button type="button" className="leise-knopf klein" aria-label={`Punkt ${i + 1} löschen`}
                      disabled={liste.length <= mindestens}
                      onClick={() => setListe((l) => l && l.filter((_z, k) => k !== i))}>Löschen</button>
                  </td>
                </tr>))}</tbody>
            </table>
          </div>
          {listeFehler && <p className="warnung" role="alert">{listeFehler}</p>}
          <button type="button" className="leise-knopf klein" onClick={uebernehmen}>Stützpunkte übernehmen</button>
        </div>)}
    </details>
    {/* außerhalb der Ausklappbox: auch Enter auf der Karte (Box zu) wird angesagt */}
    <p className="leise ohne-zeiger-meldung" role="status">{meldung}</p>
  </>);
}
