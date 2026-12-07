// Gliederung prüfen und reparieren, Doppelverpachtung (Phase 3.6, #338): Arbeitsliste aus dem jüngsten Prüflauf
// (Hintergrundaufgabe) mit Reparatur der angehakten Flurstücke und Bericht; doppelt verpachtete Flurstücke mit Karte,
// Sprung zu den beteiligten Verträgen und zum Aufteilen. Adresse: /{mandant}/flurstuecke/pruefen
import { useCallback, useEffect, useState } from 'react';
import { api, ereignisse } from '../anmeldung';
import { zahl, zeitpunkt } from '../format';
import { Karte, type KartenTeil } from '../karte/Karte';
import type { GeoJsonGeometrie } from '../karte/zeichnen';
import { useLive } from '../live';
import { schreiben } from '../bearbeiten/schreiben';
import { Laedt } from '../zustand';

export type Befund = { gml: string; gemarkung: string; flurnummer: number | null; flurstueck_nr: string;
  anzahl: number; aktuell: boolean; befund: string; text: string; aktion: string | null; aktion_text: string };
type Liste = { stand: string | null; von?: string; laeuft: boolean; befunde: Befund[]; erledigt?: number;
  gekuerzt?: number };
type Doppelt = { gml_id: string; flurstueck_nr: string; flurnummer: number | null; gemarkungsnummer: string;
  gemarkung_name: string | null; doppelt_m2: number; vertraege: string[]; geometrie: GeoJsonGeometrie | null;
  /** alle Flurstücke, über die dieselben Überschneidungen reichen (#390) – gemeinsam aufteilen */
  gebiet?: string[];
  ausdehnung: number[] | null };
export type Reparatur = { ergebnisse: { gml: string; ok: boolean; text: string }[]; ok: number };

const flst = (b: { gemarkung?: string; flurnummer: number | null; flurstueck_nr: string }) =>
  `${b.gemarkung ? `${b.gemarkung} ` : ''}Flur ${b.flurnummer ?? '–'} Flst. ${b.flurstueck_nr}`;

type Props = { mandant: string; darf: boolean; zurueck: () => void; oeffne: (gml: string) => void;
  aufteilen: (gml: string) => void; zuVertrag: (nummer: string) => void };

export function GliederungPruefen({ mandant, darf, zurueck, oeffne, aufteilen, zuVertrag }: Props) {
  const [liste, setListe] = useState<Liste | null>(null);
  const [doppelt, setDoppelt] = useState<Doppelt[] | null>(null);
  const [haken, setHaken] = useState<Set<string>>(new Set());
  const [fortschritt, setFortschritt] = useState('');
  const [fragen, setFragen] = useState(false);
  const [laeuft, setLaeuft] = useState(false);
  const [bericht, setBericht] = useState<string[]>([]);
  const [meldung, setMeldung] = useState('');
  const [fehler, setFehler] = useState('');
  const [gewaehlt, setGewaehlt] = useState('');

  const laden = useCallback(() => {
    api<Liste>(mandant, '/gliederung/befunde').then((l) => {
      setListe(l);
      // reparierbare sind angehakt (wie im Plugin); Haken verschwundener Befunde fallen weg
      setHaken((alt) => new Set(l.befunde.filter((b) => b.aktion && (alt.size === 0 || alt.has(b.gml))).map((b) => b.gml)));
    }).catch((e: Error) => setFehler(e.message));
    api<Doppelt[]>(mandant, '/doppelverpachtungen').then(setDoppelt).catch((e: Error) => setFehler(e.message));
  }, [mandant]);
  useEffect(laden, [laden]);
  useLive(() => laden(), 1500);

  // läuft ein Prüflauf (auch von jemand anderem), regelmäßig nachsehen
  useEffect(() => {
    if (!liste?.laeuft) return;
    const t = window.setInterval(laden, 3000);
    return () => window.clearInterval(t);
  }, [liste?.laeuft, laden]);

  const pruefen = async () => {
    setFehler('');
    setMeldung('');
    setHaken(new Set());
    try {
      const a = await api<{ id: number }>(mandant, '/auftraege', { method: 'POST',
        body: JSON.stringify({ art: 'gliederung_pruefen', parameter: {} }) });
      setFortschritt('Prüflauf wartet auf den Start …');
      await ereignisse<{ status: string; fortschritt_text: string | null; fehler: string | null }>(mandant,
        `/auftraege/${a.id}/verlauf`, (z) => {
          setFortschritt(z.fortschritt_text ?? z.status);
          if (z.status === 'fehler') setFehler(z.fehler ?? 'Prüflauf fehlgeschlagen.');
        });
    } catch (e) {
      setFehler((e as Error).message);
    } finally {
      setFortschritt('');
      laden();
    }
  };

  const befunde = liste?.befunde ?? [];
  const markiert = befunde.filter((b) => b.aktion && haken.has(b.gml));
  const reparieren = async () => {
    setLaeuft(true);
    setFehler('');
    try {
      const r = await schreiben<Reparatur>(mandant, '/gliederung/reparieren', 'POST',
        { eintraege: markiert.map((b) => ({ gml: b.gml, aktion: b.aktion })) });
      const name = new Map(befunde.map((b) => [b.gml, flst(b)]));
      setBericht((alt) => [...alt, ...r.ergebnisse.map((e) => `${name.get(e.gml) ?? e.gml}: ${e.ok ? '' : 'FEHLER '}${e.text}`)]);
      const falsch = r.ergebnisse.length - r.ok;
      setMeldung(`${r.ok} Gliederung(en) repariert${falsch ? `, ${falsch} mit Fehler (siehe Bericht)` : ''}.`);
      setFragen(false);
      laden();
    } catch (e) {
      setFehler((e as Error).message);
    } finally {
      setLaeuft(false);
    }
  };

  const berichtText = () => [`Gliederung prüfen und reparieren – ${new Date().toLocaleString('de-DE')}`,
    `${befunde.length} Befund(e)`, ...befunde.map((b) => `${flst(b)}: ${b.text} → ${b.aktion_text}`),
    ...(bericht.length ? ['', 'Reparaturen:', ...bericht] : [])].join('\n');
  const kopieren = () => navigator.clipboard.writeText(berichtText())
    .then(() => setMeldung('Bericht in die Zwischenablage kopiert.')).catch(() => setFehler('Kopieren nicht möglich.'));

  const auswahl = doppelt?.find((d) => d.gml_id === gewaehlt);
  const teile: KartenTeil[] = (doppelt ?? []).filter((d) => d.geometrie).map((d, i) => ({ nr: i + 1,
    geometrie: d.geometrie as GeoJsonGeometrie, art: 'offen', markiert: d.gml_id === gewaehlt,
    text: `Flst. ${d.flurstueck_nr}` }));

  return (
    <div className="liste-detail mit-detail flurstuecke">
      <section className="liste" aria-label="Gliederung prüfen">
        <div className="liste-kopf">
          <h1>Gliederung prüfen</h1>
          <div className="werkzeuge">
            <button type="button" className="leise-knopf" onClick={zurueck}>← Zur Flurstückssuche</button>
            {darf && <button type="button" className="haupt-knopf" onClick={pruefen}
              disabled={Boolean(fortschritt) || liste?.laeuft}>Prüflauf starten</button>}
          </div>
          <p className="leise">Geprüft werden alle geteilten Flurstücke. <strong>Gliederung auflösen</strong> entfernt
            übrig gebliebene Teilflächen, wenn keine davon verpachtet ist; <strong>neu abgleichen</strong> passt die
            Teilflächen an die Pachtlose an; <strong>neu aufbauen</strong> bildet sie aus den Pachtlosen neu
            (Bezeichnungen unverpachteter Teilflächen gehen verloren). Pachtlose und Verträge bleiben unverändert.</p>
          <p className="leise" aria-live="polite">
            {fortschritt || (liste?.laeuft ? 'Ein Prüflauf läuft gerade …'
              : liste?.stand ? `Prüflauf vom ${zeitpunkt(liste.stand)}${liste.von ? ` (${liste.von})` : ''}: `
                + (befunde.length ? `${befunde.length} Befund(e)` : 'alle Gliederungen sind in Ordnung')
                + (liste.erledigt ? `, ${liste.erledigt} inzwischen erledigt` : '')
                + (liste.gekuerzt ? ` · ${liste.gekuerzt} weitere nicht gezeigt` : '')
                : liste ? 'Noch kein Prüflauf – bitte starten.' : 'lädt …')}</p>
          {meldung && <p className="erfolg" role="status">{meldung}</p>}
          {fehler && <p className="warnung" role="alert">{fehler}</p>}
        </div>

        {befunde.length > 0 && (
          <div className="tabelle-rahmen">
            <table className="tabelle klein" aria-label="Befunde der Gliederung">
              <thead><tr>{darf && <th>Reparieren</th>}<th>Flurstück</th><th>Gemarkung</th><th>Flur</th>
                <th className="rechts">Teilflächen</th><th>Befund</th><th>Empfehlung</th></tr></thead>
              <tbody>{befunde.map((b) => (
                <tr key={`${b.gml}-${b.befund}`}>
                  {darf && <td>{b.aktion && <input type="checkbox" checked={haken.has(b.gml)}
                    aria-label={`Flurstück ${b.flurstueck_nr} reparieren`}
                    onChange={(e) => setHaken((h) => {
                      const n = new Set(h);
                      if (e.target.checked) n.add(b.gml); else n.delete(b.gml);
                      return n;
                    })} />}</td>}
                  <td>{b.aktuell ? <button type="button" className="verweis-knopf" onClick={() => oeffne(b.gml)}
                    title="Flurstück mit Gliederung öffnen">{b.flurstueck_nr}</button> : b.flurstueck_nr}</td>
                  <td>{b.gemarkung}</td><td>{b.flurnummer ?? ''}</td>
                  <td className="rechts">{b.anzahl}</td><td className="umbruch">{b.text}</td>
                  <td>{b.aktion ? b.aktion_text : '– (keine Reparatur)'}</td></tr>))}</tbody>
            </table>
          </div>
        )}
        {(befunde.length > 0 || bericht.length > 0) && (
          <div className="werkzeuge abstand">
            {darf && befunde.some((b) => b.aktion) && !fragen && (
              <button type="button" className="leise-knopf" disabled={!markiert.length}
                onClick={() => setFragen(true)}>Markierte reparieren …</button>)}
            <button type="button" className="leise-knopf" onClick={kopieren}>Bericht kopieren</button>
          </div>
        )}
        {fragen && (
          <form className="tafel" aria-label="Gliederungen reparieren" onSubmit={(e) => { e.preventDefault(); reparieren(); }}>
            <p>{markiert.length} Gliederung(en) reparieren? Pachtlose und Verträge bleiben unverändert.</p>
            <div className="werkzeuge">
              <button type="submit" className="haupt-knopf" disabled={laeuft || !markiert.length}>Reparieren</button>
              <button type="button" className="leise-knopf" onClick={() => setFragen(false)}>Abbrechen</button>
            </div>
          </form>
        )}
        {bericht.length > 0 && (
          <details className="abstand"><summary>Bericht der Reparaturen ({bericht.length})</summary>
            <ul>{bericht.map((z, i) => <li key={i}>{z}</li>)}</ul></details>)}

        <h2 className="abstand">Doppelt verpachtete Flurstücke</h2>
        <p className="leise">Flächen, die von Losen verschiedener aktiver Verträge zugleich überdeckt sind
          (überlagernde Nutzungsarten wie Ökokonto zählen nicht). Auflösen mit „Flurstück aufteilen“: jedes Teil
          bekommt genau ein Los. Reicht die Überschneidung über mehrere Flurstücke, teilt „Gebiet aufteilen“ sie
          gemeinsam auf.</p>
        {doppelt === null ? <Laedt /> : !doppelt.length
          ? <p role="status">Keine doppelt verpachteten Flurstücke.</p> : (
          <div className="tabelle-rahmen">
            <table className="tabelle klein doppelt" aria-label="Doppelt verpachtete Flurstücke">
              <thead><tr><th>Flurstück</th><th className="rechts">doppelt (m²)</th>
                <th>Verträge</th></tr></thead>
              <tbody>{doppelt.map((d) => (
                <tr key={d.gml_id} tabIndex={0} aria-current={d.gml_id === gewaehlt ? 'true' : undefined}
                  className={d.gml_id === gewaehlt ? 'gewaehlt' : ''} onClick={() => setGewaehlt(d.gml_id)}
                  onKeyDown={(e) => { if (e.target === e.currentTarget && (e.key === 'Enter' || e.key === ' ')) {
                    e.preventDefault(); setGewaehlt(d.gml_id); } }}>
                  <td><button type="button" className="verweis-knopf" onClick={() => oeffne(d.gml_id)}>
                    {d.flurstueck_nr}</button>
                    <span className="leise">{d.gemarkung_name ?? d.gemarkungsnummer}{d.flurnummer != null && `, Flur ${d.flurnummer}`}</span>
                    {darf && (d.gebiet && d.gebiet.length > 1
                    ? <button type="button" className="leise-knopf klein" onClick={() => aufteilen(d.gebiet!.join(','))}
                      aria-label={`Gebiet aufteilen: Flurstück ${d.flurstueck_nr} mit ${d.gebiet.length - 1} weiteren`}>
                      Gebiet aufteilen …</button>
                    : <button type="button" className="leise-knopf klein" onClick={() => aufteilen(d.gml_id)}
                      aria-label={`Flurstück ${d.flurstueck_nr} aufteilen`}>Aufteilen …</button>)}</td>
                  <td className="rechts">{zahl(d.doppelt_m2, 0)}</td>
                  <td className="vertraege-zelle">{d.vertraege.map((nr, i) => <span key={nr}>{i > 0 && ', '}
                    <button type="button" className="verweis-knopf" onClick={() => zuVertrag(nr)}>{nr}</button></span>)}</td>
                </tr>))}</tbody>
            </table>
          </div>
        )}
      </section>
      <div className="rechte-spalte">
        <Karte mandant={mandant} gross teile={teile} flurstueck={auswahl?.gml_id}
          zoomAuf={auswahl?.ausdehnung ?? undefined} onFlurstueck={oeffne} />
      </div>
    </div>
  );
}
