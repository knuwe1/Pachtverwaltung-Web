// Pächter-Doubletten (Phase 2.3, #304): Arbeitsliste aus dem jüngsten Suchlauf (Hintergrundaufgabe), Vergleich
// je Paar mit Wahl der Angaben, Vorschau der Folgen, Vereinigen oder „keine Doublette“.
// Adresse: /{mandant}/paechter/doubletten[/{a}-{b}]
import { useCallback, useEffect, useState } from 'react';
import { api, ereignisse } from '../anmeldung';
import { zeitpunkt } from '../format';
import { useLive } from '../live';
import { BegruendungFehler, schreiben } from '../bearbeiten/schreiben';
import { Laedt } from '../zustand';
import { Schliessen, Warnung } from '../symbole';

type Kurz = { id: number; name: string; partei_nr: string | null; ort: string | null; aktiv: boolean; vertraege: number };
type Kandidat = { a: Kurz; b: Kurz; aehnlichkeit: number; gruende: string[] };
type Liste = { stand: string | null; von?: string; laeuft: boolean; auftrag_id?: number; kandidaten: Kandidat[];
  erledigt?: number };
type Vergleich = { felder: { name: string; titel: string }[]; parteien: (Kurz & Record<string, unknown>)[];
  ziel_vorschlag: number; werte_vorschlag: Record<string, string>; begruendung_pflicht: boolean };
type Vorschau = { vertraege: { vertragsnummer: string; status: string }[]; bewirtschafter: number; aufgaben: number;
  hinweise: string[] };

const prozent = (x: number) => `${Math.round(x * 100)} %`;

type Props = { mandant: string; paar: string | undefined; waehle: (paar: string | null) => void;
  zurueck: () => void; oeffne: (id: number) => void; darfLoeschen: boolean };

export function Doubletten({ mandant, paar, waehle, zurueck, oeffne, darfLoeschen }: Props) {
  const [liste, setListe] = useState<Liste | null>(null);
  const [fortschritt, setFortschritt] = useState('');
  const [meldung, setMeldung] = useState('');
  const [fehler, setFehler] = useState('');
  const laden = useCallback(() => {
    api<Liste>(mandant, '/doubletten').then(setListe).catch((e: Error) => setFehler(e.message));
  }, [mandant]);
  useEffect(laden, [laden]);
  useLive(() => laden(), 1000);  // vereinigt oder gelöscht (auch im Plugin) → Liste bereinigen

  // läuft ein Suchlauf (auch von jemand anderem), regelmäßig nachsehen
  useEffect(() => {
    if (!liste?.laeuft) return;
    const t = window.setInterval(laden, 3000);
    return () => window.clearInterval(t);
  }, [liste?.laeuft, laden]);

  const suchlaufStarten = async () => {
    setFehler('');
    setMeldung('');
    try {
      const a = await api<{ id: number }>(mandant, '/auftraege', { method: 'POST',
        body: JSON.stringify({ art: 'paechter_doubletten', parameter: {} }) });
      setFortschritt('Suchlauf wartet auf den Start …');
      await ereignisse<{ status: string; fortschritt_text: string | null; fehler: string | null }>(mandant,
        `/auftraege/${a.id}/verlauf`, (z) => {
          setFortschritt(z.fortschritt_text ?? z.status);
          if (z.status === 'fehler') setFehler(z.fehler ?? 'Suchlauf fehlgeschlagen.');
        });
    } catch (e) {
      setFehler((e as Error).message);
    } finally {
      setFortschritt('');
      laden();
    }
  };

  const [aId, bId] = (paar ?? '').split('-').map(Number);
  const gewaehlt = liste?.kandidaten.find((k) => k.a.id === aId && k.b.id === bId);

  return (
    <div className="doubletten">
      <div className="liste-kopf">
        <h1>Pächter-Doubletten</h1>
        <div className="werkzeuge">
          <button className="leise-knopf" onClick={zurueck}>← Zur Pächterliste</button>
          <button className="haupt-knopf" onClick={suchlaufStarten} disabled={Boolean(fortschritt) || liste?.laeuft}>
            Suchlauf starten</button>
        </div>
        <p className="leise" aria-live="polite">
          {fortschritt || (liste?.laeuft ? 'Ein Suchlauf läuft gerade …'
            : liste?.stand ? `Suchlauf vom ${zeitpunkt(liste.stand)}${liste.von ? ` (${liste.von})` : ''}: `
              + `${liste.kandidaten.length} offen${liste.erledigt ? `, ${liste.erledigt} erledigt` : ''}`
              : liste ? 'Noch kein Suchlauf – bitte starten.' : 'lädt …')}</p>
        {meldung && <p className="erfolg" role="status">{meldung}</p>}
        {fehler && <p className="warnung" role="alert">{fehler}</p>}
      </div>
      <div className={`liste-detail${gewaehlt ? ' mit-detail' : ''}`}>
        <section className="liste" aria-label="Mögliche Doubletten">
          {liste && liste.kandidaten.length > 0 && (
            <div className="tabelle-rahmen">
              <table className="tabelle">
                <thead><tr><th>Pächter</th><th>möglicherweise derselbe wie</th><th className="rechts">Ähnlichkeit</th>
                  <th>Gründe</th></tr></thead>
                <tbody>{liste.kandidaten.map((k) => {
                  const schluessel = `${k.a.id}-${k.b.id}`;
                  const an = schluessel === paar;
                  return (
                    <tr key={schluessel} tabIndex={0} aria-current={an ? 'true' : undefined} className={an ? 'gewaehlt' : ''}
                      onClick={() => waehle(schluessel)}
                      onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); waehle(schluessel); } }}>
                      <td>{k.a.name} <span className="leise">{k.a.partei_nr}</span></td>
                      <td>{k.b.name} <span className="leise">{k.b.partei_nr}</span></td>
                      <td className="rechts">{prozent(k.aehnlichkeit)}</td>
                      <td className="umbruch">{k.gruende.join(', ')}</td>
                    </tr>);
                })}</tbody>
              </table>
            </div>
          )}
        </section>
        {gewaehlt && (
          <VergleichAnsicht key={paar} mandant={mandant} kandidat={gewaehlt} darfLoeschen={darfLoeschen} oeffne={oeffne}
            schliessen={() => waehle(null)}
            erledigt={(text) => { setMeldung(text); waehle(null); laden(); }} />
        )}
      </div>
    </div>
  );
}

function VergleichAnsicht({ mandant, kandidat, darfLoeschen, oeffne, schliessen, erledigt }: { mandant: string;
  kandidat: Kandidat; darfLoeschen: boolean; oeffne: (id: number) => void; schliessen: () => void;
  erledigt: (text: string) => void }) {
  const [v, setV] = useState<Vergleich | null>(null);
  const [ziel, setZiel] = useState<number | null>(null);
  const [werte, setWerte] = useState<Record<string, string>>({});
  const [vorschau, setVorschau] = useState<Vorschau | null>(null);
  const [behandlung, setBehandlung] = useState<'loeschen' | 'deaktivieren'>(darfLoeschen ? 'loeschen' : 'deaktivieren');
  const [grund, setGrund] = useState('');
  const [fehler, setFehler] = useState('');
  const [laeuft, setLaeuft] = useState(false);

  useEffect(() => {
    api<Vergleich>(mandant, '/doubletten/vergleich', { method: 'POST',
      body: JSON.stringify({ ids: [kandidat.a.id, kandidat.b.id] }) })
      .then((x) => { setV(x); setZiel(x.ziel_vorschlag); setWerte(x.werte_vorschlag); })
      .catch((e: Error) => setFehler(e.message));
  }, [mandant, kandidat]);

  const quellen = v ? v.parteien.filter((p) => p.id !== ziel).map((p) => p.id) : [];
  useEffect(() => {
    if (!ziel || !quellen.length) return;
    api<Vorschau>(mandant, '/doubletten/vorschau', { method: 'POST', body: JSON.stringify({ ziel, quellen }) })
      .then(setVorschau).catch(() => undefined);
  }, [mandant, ziel, quellen.join(',')]);  // eslint-disable-line react-hooks/exhaustive-deps

  const vereinigen = async () => {
    if (v?.begruendung_pflicht && !grund.trim()) {
      setFehler('Bitte eine Begründung angeben (Aktionskatalog).');
      document.getElementById('grund-vereinigen')?.focus();
      return;
    }
    setLaeuft(true);
    setFehler('');
    try {
      const r = await schreiben<{ ziel: string; quellen: string[]; vertraege: string[] }>(mandant,
        '/doubletten/vereinigen', 'POST', { ziel, quellen, werte, behandlung }, { grund });
      erledigt(`${r.quellen.join(', ')} mit ${r.ziel} vereinigt`
        + (r.vertraege.length ? ` – Verträge übertragen: ${r.vertraege.join(', ')}.` : '.'));
    } catch (e) {
      setFehler(e instanceof BegruendungFehler ? 'Bitte eine Begründung angeben (Aktionskatalog).' : (e as Error).message);
    } finally {
      setLaeuft(false);
    }
  };
  const keineDoublette = async () => {
    setLaeuft(true);
    try {
      await schreiben(mandant, '/doubletten/keine', 'POST', { a: kandidat.a.id, b: kandidat.b.id });
      erledigt(`${kandidat.a.name} und ${kandidat.b.name} als „keine Doublette“ markiert.`);
    } catch (e) {
      setFehler((e as Error).message);
    } finally {
      setLaeuft(false);
    }
  };

  if (!v) return <section className="detail">{fehler ? <p className="warnung" role="alert">{fehler}</p>
    : <Laedt />}</section>;
  // wählbar: jeder vorkommende Wert (auch leer) und der Vorschlag (z. B. zusammengeführte Bemerkungen)
  const optionen = (feld: string) => [...new Set([werte[feld] ?? '', ...v.parteien.map((p) => String(p[feld] ?? ''))])];

  return (
    <section className="detail bearbeitung" aria-label="Vergleich">
      <div className="detail-kopf">
        <div><h2>Vergleich</h2><p className="leise">{prozent(kandidat.aehnlichkeit)} · {kandidat.gruende.join(', ')}</p></div>
        <button type="button" className="leise-knopf" onClick={schliessen} aria-label="Vergleich schließen"><Schliessen /></button>
      </div>
      <fieldset className="ziel-wahl">
        <legend>Welcher Pächter bleibt?</legend>
        {v.parteien.map((p) => (
          <label key={p.id}><input type="radio" name="ziel" checked={ziel === p.id} onChange={() => setZiel(p.id)} />{' '}
            <strong>{p.name}</strong> <span className="leise">{p.partei_nr} · {p.vertraege === 1 ? '1 Vertrag' : `${p.vertraege} Verträge`}
              {p.aktiv ? '' : ' · inaktiv'}</span>{' '}
            <button type="button" className="verweis-knopf" onClick={() => oeffne(p.id)}>ansehen</button></label>
        ))}
      </fieldset>
      <div className="tabelle-rahmen"><table className="tabelle klein statisch vergleich" aria-label="Angaben nach dem Vereinigen">
        <thead><tr><th scope="col">Angabe</th>{v.parteien.map((p) => <th key={p.id} scope="col">{p.partei_nr}</th>)}
          <th scope="col">übernehmen</th></tr></thead>
        <tbody>{v.felder.map((f) => {
          const unterschiedlich = new Set(v.parteien.map((p) => String(p[f.name] ?? '')).filter(Boolean)).size > 1;
          return (
            <tr key={f.name} className={unterschiedlich ? 'abweichend' : ''}>
              <th scope="row">{f.titel}</th>
              {v.parteien.map((p) => <td key={p.id}>{String(p[f.name] ?? '') || '–'}</td>)}
              <td>{optionen(f.name).length > 1 ? (
                <select aria-label={`${f.titel} übernehmen`} value={werte[f.name] ?? ''}
                  onChange={(e) => setWerte({ ...werte, [f.name]: e.target.value })}>
                  {optionen(f.name).map((o) => <option key={o} value={o}>{o || '(leer)'}</option>)}
                </select>) : (werte[f.name] || '–')}</td>
            </tr>);
        })}</tbody>
      </table></div>
      {vorschau && (
        <div className="hinweise vorschau-folgen">
          <strong>Beim Vereinigen</strong>
          <ul>
            <li>Verträge auf den bleibenden Pächter: {vorschau.vertraege.length
              ? vorschau.vertraege.map((x) => x.vertragsnummer).join(', ') : 'keine'}</li>
            <li>Bewirtschafter-Angaben an Pachtflächen: {vorschau.bewirtschafter}</li>
            <li>Einträge in Aufgabenlisten: {vorschau.aufgaben}</li>
            {vorschau.hinweise.map((h) => <li key={h} className="hinweis"><Warnung /> {h}</li>)}
          </ul>
        </div>
      )}
      <fieldset className="ziel-wahl">
        <legend>Der andere Pächter wird danach</legend>
        {darfLoeschen && <label><input type="radio" name="behandlung" checked={behandlung === 'loeschen'}
          onChange={() => setBehandlung('loeschen')} /> gelöscht (Vorgang bleibt mit Verweis)</label>}
        <label><input type="radio" name="behandlung" checked={behandlung === 'deaktivieren'}
          onChange={() => setBehandlung('deaktivieren')} /> deaktiviert</label>
      </fieldset>
      <div className={`begruendung${v.begruendung_pflicht ? ' pflicht' : ''}`}>
        <label htmlFor="grund-vereinigen">Begründung{v.begruendung_pflicht ? ' (vorgeschrieben)' : ' (optional)'}</label>
        <textarea id="grund-vereinigen" rows={2} value={grund} onChange={(e) => setGrund(e.target.value)}
          aria-required={v.begruendung_pflicht} />
      </div>
      {fehler && <p className="warnung" role="alert">{fehler}</p>}
      <div className="knoepfe">
        <button type="button" className="haupt-knopf" onClick={vereinigen} disabled={laeuft}>Vereinigen</button>
        <button type="button" className="leise-knopf" onClick={keineDoublette} disabled={laeuft}>Keine Doublette</button>
      </div>
    </section>
  );
}
