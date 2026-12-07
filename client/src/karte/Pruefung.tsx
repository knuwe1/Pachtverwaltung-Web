// Prüfung vor dem Speichern (Phase 3.1, #333): Anzeige des Ergebnisses von POST /geometrie/pruefen – Fläche,
// betroffene Flurstücke, außerhalb, Überlappungen, Hinweise und (mit Pachtfläche bzw. Vertrag) der Probelauf über die
// Trigger: Fläche, Teilfläche und Pachtzins vorher/nachher. Wird von allen Geometriewerkzeugen genutzt.
import { useEffect, useState } from 'react';
import { api } from '../anmeldung';
import { betrag, zahl } from '../format';
import type { GeoJsonGeometrie } from './zeichnen';
import { Warnung } from '../symbole';

type Flst = { gml_id: string; nr: string; gemarkung: string | null; anteil_m2: number; ganz: boolean };
type Ueberlappung = { id: number; vertragsnummer: string; los: string; ueberlappung_m2: number; ueberlagernd: boolean };
type Stand = { flaeche_gis_m2?: number; ist_teilflaeche?: boolean; pachtzins_berechnet_eur?: number;
  vertrag: { vertragsnummer: string; flaeche_m2: number; jahrespacht_eur: number | null } };
export type PruefErgebnis = { gueltig: boolean; flaeche_m2: number; flurstuecke: Flst[]; ueberlappungen: Ueberlappung[];
  ausserhalb_m2: number; hinweise: string[]; probelauf?: { vorher: Stand; nachher: Stand } };

/** Prüft die Geometrie kurz nach jeder Änderung; liefert Ergebnis, Fehler und „prüft …“. */
export function usePruefung(mandant: string, geometrie: GeoJsonGeometrie | null,
  bezug: { pacht_flaeche_id?: number; vertrag_id?: number } = {}) {
  const [ergebnis, setErgebnis] = useState<PruefErgebnis | null>(null);
  const [fehler, setFehler] = useState('');
  const [laeuft, setLaeuft] = useState(false);
  const schluessel = JSON.stringify([geometrie, bezug]);
  useEffect(() => {
    if (!geometrie || geometrie.type === 'LineString') { setErgebnis(null); setFehler(''); return undefined; }
    const abbruch = new AbortController();
    const t = window.setTimeout(() => {
      setLaeuft(true);
      api<PruefErgebnis>(mandant, '/geometrie/pruefen', { method: 'POST', signal: abbruch.signal,
        body: JSON.stringify({ geometrie, ...bezug }) })
        .then((r) => { setErgebnis(r); setFehler(''); })
        .catch((e: Error) => { if (!abbruch.signal.aborted) setFehler(e.message); })
        .finally(() => setLaeuft(false));
    }, 300);
    return () => { window.clearTimeout(t); abbruch.abort(); };
  }, [mandant, schluessel]);  // eslint-disable-line react-hooks/exhaustive-deps
  return { ergebnis, fehler, laeuft };
}

const m2 = (v: number | undefined) => `${zahl(v ?? 0, 2)} m²`;

export function Pruefung({ ergebnis, fehler, laeuft }: { ergebnis: PruefErgebnis | null; fehler: string;
  laeuft: boolean }) {
  if (fehler) return <p className="warnung" role="alert">{fehler}</p>;
  if (!ergebnis) return <p className="leise" aria-live="polite">{laeuft ? 'prüft …' : ''}</p>;
  const p = ergebnis.probelauf;
  return (
    <div className="pruefung" aria-live="polite" aria-busy={laeuft}>
      <dl className="felder">
        <dt>Fläche</dt><dd>{m2(ergebnis.flaeche_m2)} ({zahl(ergebnis.flaeche_m2 / 10000, 4)} ha)</dd>
        <dt>Flurstücke</dt>
        <dd>{ergebnis.flurstuecke.length ? (
          <ul className="schlicht">{ergebnis.flurstuecke.map((f) => (
            <li key={f.gml_id}>{f.gemarkung ? `${f.gemarkung} ` : ''}{f.nr}: {f.ganz ? 'ganz' : m2(f.anteil_m2)}</li>))}
          </ul>) : '–'}</dd>
        {ergebnis.ausserhalb_m2 >= 0.5 && <><dt>Außerhalb</dt><dd>{m2(ergebnis.ausserhalb_m2)} ohne Flurstück</dd></>}
        {ergebnis.ueberlappungen.length > 0 && <><dt>Überlappt</dt><dd>
          <ul className="schlicht">{ergebnis.ueberlappungen.map((u) => (
            <li key={u.id}>{u.vertragsnummer} {u.los}: {m2(u.ueberlappung_m2)}{u.ueberlagernd ? ' (überlagernd)' : ''}</li>))}
          </ul></dd></>}
      </dl>
      {ergebnis.hinweise.length > 0 && (
        <ul className="hinweise" aria-label="Hinweise">{ergebnis.hinweise.map((h) => <li key={h}><Warnung /> {h}</li>)}</ul>)}
      {p && (
        <table className="tabelle statisch vergleich" aria-label="Folgen beim Speichern">
          <thead><tr><th scope="col">Folgen</th><th scope="col" className="rechts">vorher</th>
            <th scope="col" className="rechts">nachher</th></tr></thead>
          <tbody>
            {p.nachher.flaeche_gis_m2 !== undefined && (
              <tr><th scope="row">Fläche des Loses</th>
                <td className="rechts">{p.vorher.flaeche_gis_m2 !== undefined ? m2(p.vorher.flaeche_gis_m2) : '–'}</td>
                <td className="rechts">{m2(p.nachher.flaeche_gis_m2)}</td></tr>)}
            {p.nachher.ist_teilflaeche !== undefined && (
              <tr><th scope="row">Teilfläche</th>
                <td className="rechts">{p.vorher.ist_teilflaeche === undefined ? '–' : p.vorher.ist_teilflaeche ? 'ja' : 'nein'}</td>
                <td className="rechts">{p.nachher.ist_teilflaeche ? 'ja' : 'nein'}</td></tr>)}
            {p.nachher.pachtzins_berechnet_eur !== undefined && (
              <tr><th scope="row">Pachtzins des Loses</th>
                <td className="rechts">{p.vorher.pachtzins_berechnet_eur !== undefined ? betrag(p.vorher.pachtzins_berechnet_eur) : '–'}</td>
                <td className="rechts">{betrag(p.nachher.pachtzins_berechnet_eur)}</td></tr>)}
            <tr><th scope="row">Fläche Vertrag {p.nachher.vertrag.vertragsnummer}</th>
              <td className="rechts">{m2(p.vorher.vertrag.flaeche_m2)}</td>
              <td className="rechts">{m2(p.nachher.vertrag.flaeche_m2)}</td></tr>
            <tr><th scope="row">Jahrespacht</th>
              <td className="rechts">{p.vorher.vertrag.jahrespacht_eur === null ? '–' : betrag(p.vorher.vertrag.jahrespacht_eur)}</td>
              <td className="rechts">{p.nachher.vertrag.jahrespacht_eur === null ? '–' : betrag(p.nachher.vertrag.jahrespacht_eur)}</td></tr>
          </tbody>
        </table>)}
    </div>
  );
}
