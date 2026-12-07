// Erweitert: gemeinsame Grenze zweier Pachtflächen verschieben (Phase 3.3b, #347) – nicht im Standardablauf, sondern
// unter „Erweitert“ in „Pachtfläche bearbeiten“. Nachbarfläche wählen, Stützpunkte auf der gemeinsamen Grenze ziehen;
// die Nachbarfläche folgt. Vorschau der Folgen für beide Flächen und Verträge (Probelauf), Speichern beider Flächen in
// einer Transaktion mit Begründung und Konfliktschutz. Adresse: /vertraege/{nr}/pachtflaeche/{id}/grenze
import { useEffect, useMemo, useState, type FormEvent } from 'react';
import { api } from '../anmeldung';
import { betrag, zahl } from '../format';
import { BegruendungFehler, KonfliktFehler, schreiben } from '../bearbeiten/schreiben';
import { Karte, type KartenTeil } from '../karte/Karte';
import type { GeoJsonGeometrie } from '../karte/zeichnen';
import { Ladezustand } from '../zustand';
import { useUngespeichert, verwerfenErlaubt } from '../ungespeichert';
import { Schliessen } from '../symbole';
import { PflichtHinweis } from '../bearbeiten/pflicht';

type Nachbar = { id: number; los: string; vertragsnummer: string; version: string; flaeche_m2: number;
  geometrie: GeoJsonGeometrie; grenze: GeoJsonGeometrie; laenge_m: number };
type Flaeche = { id: number; los: string; vertragsnummer: string; geometrie: GeoJsonGeometrie; vorher_m2: number;
  nachher_m2: number; differenz_m2: number; pachtzins_vorher: number | null; pachtzins_nachher: number | null };
type Vorschau = { flaechen: Flaeche[]; vertraege: { vertragsnummer: string; jahrespacht_vorher: number | null;
  jahrespacht_nachher: number | null; flaeche_vorher_m2: number; flaeche_nachher_m2: number }[] };
type Daten = { id: number; version: string; geometrie: GeoJsonGeometrie; flaeche_m2: number;
  angaben: { los_bezeichnung: string; vertragsnummer: string } };

function alsPolygon(g: GeoJsonGeometrie): GeoJsonGeometrie {
  return g.type === 'MultiPolygon' ? { type: 'Polygon', coordinates: (g.coordinates as number[][][][])[0] } : g;
}
const vorzeichen = (x: number, n = 2) => `${x > 0 ? '+' : ''}${zahl(x, n)}`;

type Props = { mandant: string; nummer: string; id: number; fertig: () => void; abbrechen: () => void };

export function GemeinsameGrenze({ mandant, nummer, id, fertig, abbrechen }: Props) {
  const [d, setD] = useState<Daten | null>(null);
  const [nachbarn, setNachbarn] = useState<Nachbar[] | null>(null);
  const [nachbarId, setNachbarId] = useState<number | null>(null);
  const [neu, setNeu] = useState<GeoJsonGeometrie | null>(null);
  const [vorschau, setVorschau] = useState<Vorschau | null>(null);
  const [grund, setGrund] = useState('');
  const [fehler, setFehler] = useState('');
  const [konflikt, setKonflikt] = useState(false);
  const [laeuft, setLaeuft] = useState(false);
  const [laden, setLaden] = useState(0);

  useEffect(() => {
    setNeu(null); setVorschau(null); setKonflikt(false);
    Promise.all([api<Daten>(mandant, `/pachtflaechen/${id}`), api<Nachbar[]>(mandant, `/pachtflaechen/${id}/nachbarn`)])
      .then(([x, n]) => {
        setD(x); setNachbarn(n); setFehler('');
        setNachbarId((alt) => (alt && n.some((y) => y.id === alt) ? alt : n.length === 1 ? n[0].id : null));
      })
      .catch((e: Error) => setFehler(e.message));
  }, [mandant, id, laden]);
  useEffect(() => { document.title = `Gemeinsame Grenze verschieben – ${nummer} – Pachtverwaltung`; }, [nummer]);

  const nachbar = nachbarn?.find((n) => n.id === nachbarId) ?? null;
  const freigeben = useUngespeichert(neu !== null);
  const schliessen = () => { if (verwerfenErlaubt(neu !== null)) { freigeben(); abbrechen(); } };

  // Vorschau nach jeder Änderung des Umrisses (kurze Pause)
  useEffect(() => {
    if (!neu || !nachbarId) { setVorschau(null); return undefined; }
    let aktiv = true;
    const t = window.setTimeout(() => {
      api<Vorschau>(mandant, `/pachtflaechen/${id}/grenze/vorschau`, { method: 'POST',
        body: JSON.stringify({ nachbar_id: nachbarId, geometrie: neu }) })
        .then((v) => { if (aktiv) { setVorschau(v); setFehler(''); } })
        .catch((e: Error) => { if (aktiv) { setVorschau(null); setFehler(e.message); } });
    }, 300);
    return () => { aktiv = false; window.clearTimeout(t); };
  }, [mandant, id, nachbarId, neu]);

  const zeichnen = useMemo(() => (d && nachbarId ? { werkzeug: 'flaeche' as const,
    geaendert: (g: GeoJsonGeometrie | null) => setNeu(g), start: alsPolygon(d.geometrie),
    schluessel: `grenze-${nachbarId}-${d.version}` } : undefined), [d?.version, nachbarId]);  // eslint-disable-line react-hooks/exhaustive-deps

  // Karte: die Nachbarfläche (nachher, sonst vorher) als markiertes Teil, die eigene neue Fläche als Vorschau
  const teile: KartenTeil[] = nachbar ? [{ nr: 1, art: 'los', markiert: true, text: nachbar.los,
    geometrie: vorschau?.flaechen[1]?.geometrie ?? nachbar.geometrie }] : [];

  const speichern = async (ev: FormEvent) => {
    ev.preventDefault();
    if (!d || !nachbar || !vorschau || !neu) { setFehler('Bitte zuerst die Grenze verschieben.'); return; }
    if (!grund.trim()) {
      setFehler('Bitte einen Grund der Änderung angeben.');
      document.getElementById('begruendung')?.focus();
      return;
    }
    setLaeuft(true); setFehler('');
    try {
      await schreiben(mandant, `/pachtflaechen/${id}/grenze`, 'POST', { nachbar_id: nachbar.id, geometrie: neu,
        version: d.version, nachbar_version: nachbar.version }, { grund });
      freigeben();
      fertig();
    } catch (e) {
      if (e instanceof KonfliktFehler) setKonflikt(true);
      else if (e instanceof BegruendungFehler) {
        setFehler(e.message);
        window.setTimeout(() => document.getElementById('begruendung')?.focus());
      } else setFehler((e as Error).message);
    } finally { setLaeuft(false); }
  };

  if (!d || !nachbarn) {
    return <section className="detail"><Ladezustand fehler={fehler} /></section>;
  }
  return (
    <div className="liste-detail mit-detail">
      <section className="liste detail bearbeitung" aria-labelledby="gg-titel">
        <div className="detail-kopf">
          <div><h1 id="gg-titel">Gemeinsame Grenze verschieben</h1>
            <p className="leise">{d.angaben.los_bezeichnung} · Vertrag {d.angaben.vertragsnummer} · {zahl(d.flaeche_m2, 2)} m²</p></div>
          <button type="button" className="leise-knopf" onClick={schliessen} aria-label="Abbrechen"><Schliessen /></button>
        </div>
        <PflichtHinweis />
        <p className="leise">Ziehen Sie Stützpunkte auf der Grenze zur gewählten Nachbarfläche – die Nachbarfläche folgt.
          Keine der beiden Flächen wächst über ihre gemeinsame Außengrenze hinaus; für andere Änderungen am Umriss gibt es
          „Umriss nachjustieren“.</p>

        {konflikt ? (
          <div className="konflikt" role="alertdialog" aria-labelledby="gg-konflikt">
            <h2 id="gg-konflikt">Inzwischen geändert</h2>
            <p>Eine der beiden Pachtflächen wurde inzwischen geändert – im Web oder im QGIS-Plugin. Bitte den aktuellen Stand
              laden und die Grenze noch einmal verschieben.</p>
            <button type="button" className="haupt-knopf" onClick={() => setLaden((x) => x + 1)}>Aktuellen Stand laden</button>
          </div>
        ) : !nachbarn.length ? (
          <p className="hinweis">Diese Pachtfläche teilt mit keiner anderen aktiven Pachtfläche eine Grenze.</p>
        ) : (
          <form onSubmit={speichern} noValidate>
            <fieldset className="auswahl-gruppe"><legend>Nachbarfläche</legend>
              {nachbarn.map((n) => (
                <label key={n.id}><input type="radio" name="gg-nachbar" checked={nachbarId === n.id}
                  onChange={() => { setNachbarId(n.id); setNeu(null); }} />
                  {' '}{n.los} · {n.vertragsnummer}{n.vertragsnummer === nummer ? ' (derselbe Vertrag)' : ''} · gemeinsame
                  Grenze {zahl(n.laenge_m, 1)} m</label>))}
            </fieldset>
            {nachbar && !neu && <p className="leise" aria-live="polite">Stützpunkte ziehen; Klick auf eine Kante setzt einen
              Punkt, Alt+Klick löscht ihn.</p>}

            {vorschau && (
              <section className="vorschau-folgen" aria-labelledby="gg-folgen">
                <h2 id="gg-folgen">Folgen</h2>
                <div className="gg-tabelle" tabIndex={0} role="region" aria-label="Folgen je Pachtfläche"><table className="tabelle klein">
                  <thead><tr><th scope="col">Pachtfläche</th><th scope="col" className="rechts">Fläche vorher → nachher</th>
                    <th scope="col" className="rechts">Differenz</th><th scope="col" className="rechts">Pachtzins</th></tr></thead>
                  <tbody>{vorschau.flaechen.map((f) => (
                    <tr key={f.id}><td>{f.los}<br /><span className="leise">{f.vertragsnummer}</span></td>
                      <td className="rechts">{zahl(f.vorher_m2, 0)} → {zahl(f.nachher_m2, 0)} m²</td>
                      <td className="rechts">{vorzeichen(f.differenz_m2, 0)} m²</td>
                      <td className="rechts">{f.pachtzins_nachher === null ? '–' : betrag(f.pachtzins_nachher)}</td></tr>))}</tbody>
                </table></div>
                <ul className="liste-schlicht">{vorschau.vertraege.map((v) => (
                  <li key={v.vertragsnummer}>Vertrag {v.vertragsnummer}: Fläche {zahl(v.flaeche_vorher_m2, 2)} → {zahl(v.flaeche_nachher_m2, 2)} m²
                    {v.jahrespacht_vorher !== null && `, Jahrespacht ${betrag(v.jahrespacht_vorher)} → ${betrag(v.jahrespacht_nachher ?? 0)}`}</li>))}
                </ul>
              </section>)}

            <div className="begruendung pflicht">
              <label htmlFor="begruendung">Grund der Änderung *</label>
              <textarea id="begruendung" rows={2} value={grund} onChange={(e) => setGrund(e.target.value)} aria-required
                placeholder="z. B. Grenze nach Vermessung angepasst" />
            </div>
            {fehler && <p className="warnung" role="alert">{fehler}</p>}
            <div className="knoepfe">
              <button type="submit" className="haupt-knopf" disabled={laeuft || !vorschau}>
                {laeuft ? 'Speichert …' : 'Beide Flächen speichern'}</button>
              <button type="button" className="leise-knopf" onClick={schliessen}>Abbrechen</button>
            </div>
          </form>)}
      </section>
      <div className="rechte-spalte">
        <Karte mandant={mandant} gross gewaehlt={nummer} zeichnen={konflikt ? undefined : zeichnen}
          vorschau={vorschau?.flaechen[0]?.geometrie ?? null} teile={teile} />
      </div>
    </div>
  );
}
