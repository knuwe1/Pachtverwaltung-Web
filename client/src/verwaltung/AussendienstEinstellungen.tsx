// Außendienst-Einstellungen der Kommune (#398): Schutz der Pakete (ohne Geräteverwaltung mit PIN – Standard – oder mit
// Geräteverwaltung/MDM), Gültigkeit und Obergrenzen. Gelten für neu gepackte Pakete.
import { useEffect, useState } from 'react';
import { api } from '../anmeldung';
import { schreiben } from '../bearbeiten/schreiben';
import { Ladezustand } from '../zustand';
import { useUngespeichert } from '../ungespeichert';
import { Rahmen } from './Stammdaten';

type Werte = { sicherheit: 'pin' | 'mdm'; gueltig_tage: number; max_mb: number; max_km2: number; max_vertraege: number;
  max_pakete_geraet: number; fotos_je_auftrag: number; fotos_je_feststellung: number; foto_kante_px: number;
  pin_min: number; kategorien: string[] };
const FELDER: [keyof Werte, string, string, number, number, number][] = [
  ['pin_min', 'PIN mindestens (Ziffern)', 'nur ohne Geräteverwaltung; 6 Ziffern schützen nur vor Gelegenheitszugriff, gegen eine Kopie des Gerätespeichers erst etwa 12 (Standard)', 6, 20, 1],
  ['gueltig_tage', 'Gültigkeit eines Pakets (Tage)', 'danach lässt es sich nicht mehr öffnen und wird gelöscht', 1, 90, 1],
  ['max_mb', 'Größe eines Pakets höchstens (MB)', 'Kartenkacheln und Dokumente machen den Großteil aus', 10, 2000, 10],
  ['max_km2', 'Kartenfläche höchstens (km²)', 'Pachtflächen bzw. Gebiet mit 200 m Rand', 0.5, 500, 0.5],
  ['max_vertraege', 'Verträge je Paket höchstens', '', 1, 5000, 1],
  ['max_pakete_geraet', 'Pakete je Gerät höchstens', '', 1, 10, 1],
  ['fotos_je_auftrag', 'Fotos je Auftrag höchstens', 'Fotos werden Dokumente am Außendienst-Auftrag', 0, 500, 1],
  ['fotos_je_feststellung', 'Fotos je Feststellung höchstens', '', 0, 50, 1],
  ['foto_kante_px', 'Fotos verkleinern auf (Pixel, längste Kante)', 'auf dem Gerät, als JPEG; 2.048 px ≈ 0,5–1 MB je Foto', 800, 4096, 64],
];

export function AussendienstSeite({ mandant }: { mandant: string }) {
  const [s, setS] = useState<Werte | null>(null);
  const [e, setE] = useState<Werte | null>(null);
  const [fehler, setFehler] = useState('');
  const [meldung, setMeldung] = useState('');
  useEffect(() => {
    api<Werte>(mandant, '/aussendienst/einstellungen').then((x) => { setS(x); setE(x); }).catch((x: Error) => setFehler(x.message));
  }, [mandant]);
  const geaendert = Boolean(s && e && JSON.stringify(s) !== JSON.stringify(e));
  useUngespeichert(geaendert);
  if (!s || !e) return <Ladezustand fehler={fehler} />;
  const speichern = () => schreiben<Werte>(mandant, '/aussendienst/einstellungen', 'PUT', e)
    .then((x) => { setS(x); setE(x); setMeldung('Gespeichert.'); setFehler(''); })
    .catch((x: Error) => { setFehler(x.message); setMeldung(''); });
  return (
    <Rahmen titel="Außendienst" fehler={fehler} meldung={meldung} text="Pakete für die Arbeit ohne Netz: wie sie auf
      den Tablets geschützt sind, wie lange sie gelten und wie groß sie werden dürfen. Die Einstellungen gelten für neu
      gepackte Pakete.">
      <fieldset className="auswahl-gruppe"><legend>Schutz der Pakete auf dem Gerät</legend>
        <label><input type="radio" name="ad-sicherheit" checked={e.sicherheit === 'pin'}
          onChange={() => { setE({ ...e, sicherheit: 'pin' }); setMeldung(''); }} />
          {' '}ohne Geräteverwaltung: die App verschlüsselt jedes Paket, Öffnen nur mit PIN (Standard)</label>
        <label><input type="radio" name="ad-sicherheit" checked={e.sicherheit === 'mdm'}
          onChange={() => { setE({ ...e, sicherheit: 'mdm' }); setMeldung(''); }} />
          {' '}mit Geräteverwaltung (MDM): die Tablets sind verschlüsselt und gesperrt, keine eigene PIN</label>
      </fieldset>
      <div className="formular">
        {FELDER.map(([k, t, h, lo, hi, schritt]) => (
          <div className="feld" key={k}><label htmlFor={`ad-${k}`}>{t}</label>
            <input id={`ad-${k}`} type="number" min={lo} max={hi} step={schritt} value={String(e[k])}
              aria-describedby={h ? `ad-${k}-hilfe` : undefined}
              onChange={(ev) => { setE({ ...e, [k]: Number(ev.target.value) }); setMeldung(''); }} />
            {h && <p id={`ad-${k}-hilfe`} className="leise">{h}</p>}</div>))}
      </div>
      <div className="feld"><label htmlFor="ad-kategorien">Kategorien der Feststellungen</label>
        <textarea id="ad-kategorien" rows={5} value={e.kategorien.join('\n')} aria-describedby="ad-kategorien-hilfe"
          onChange={(ev) => { setE({ ...e, kategorien: ev.target.value.split('\n') }); setMeldung(''); }} />
        <p id="ad-kategorien-hilfe" className="leise">eine je Zeile</p></div>
      <div className="knoepfe">
        <button type="button" className="haupt-knopf" disabled={!geaendert} onClick={() => void speichern()}>Speichern</button>
        <button type="button" className="leise-knopf" disabled={!geaendert} onClick={() => setE(s)}>Verwerfen</button>
      </div>
    </Rahmen>);
}
