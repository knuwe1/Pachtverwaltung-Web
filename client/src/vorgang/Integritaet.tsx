// Integritätsprüfung im Arbeitskorb der Prüfung (#312): letzte Prüfung der Kommune (gleich wer sie gestartet hat)
// mit Bericht, Stand der Versiegelung und „Jetzt prüfen“ als Hintergrundaufgabe.
import { useCallback, useEffect, useState } from 'react';
import { api, ereignisse } from '../anmeldung';
import { zeitpunkt } from '../format';
import type { Auftrag } from '../Auftraege';
import { Kritisch, Ok } from '../symbole';

type Befund = Record<string, unknown>;
type Stand = { unversiegelt: number; eintraege: number; letzte: { id: number; status: string; fehler: string | null;
  angelegt_akteur: string; angelegt_am: string; beendet_am: string | null; fortschritt_text: string | null;
  ergebnis: { ok: boolean; versiegelt: number; offen: number; befunde: Befund[]; befunde_anzahl: number;
    letzte_pruefsumme: string | null } | null } | null };

export function IntegritaetKasten({ mandant }: { mandant: string }) {
  const [s, setS] = useState<Stand | null>(null);
  const [laeuft, setLaeuft] = useState('');
  const [fehler, setFehler] = useState('');
  const laden = useCallback(() => {
    api<Stand>(mandant, '/integritaet').then(setS).catch((e: Error) => setFehler(e.message));
  }, [mandant]);
  useEffect(laden, [laden]);

  const pruefen = async () => {
    setFehler('');
    try {
      const a = await api<Auftrag>(mandant, '/auftraege', { method: 'POST',
        body: JSON.stringify({ art: 'integritaet_pruefen', parameter: { versiegeln: true } }) });
      setLaeuft('wartet auf den Start …');
      await ereignisse<Auftrag>(mandant, `/auftraege/${a.id}/verlauf`, (z) => setLaeuft(z.fortschritt_text || 'läuft …'));
    } catch (e) { setFehler((e as Error).message); } finally { setLaeuft(''); laden(); }
  };
  if (!s) return fehler ? <p className="warnung" role="alert">{fehler}</p> : null;
  const l = s.letzte;
  const e = l?.ergebnis;
  return (
    <section className="ordner-kasten integritaet" aria-labelledby="integritaet-titel">
      <h2 id="integritaet-titel">Integrität der Vorgänge</h2>
      {!l && <p>Noch keine Integritätsprüfung.</p>}
      {l && l.status === 'fertig' && e && (
        <p className={e.ok ? 'erfolg' : 'warnung'} role="status">
          {e.ok ? <><Ok /> Prüfsummenkette in Ordnung</> : <><Kritisch /> {e.befunde_anzahl} Befund(e)</>} – geprüft {zeitpunkt(l.beendet_am ?? l.angelegt_am)}
          {' '}von {l.angelegt_akteur}; {e.versiegelt.toLocaleString('de-DE')} Einträge versiegelt.</p>)}
      {l && l.status === 'fehler' && <p className="warnung">Letzte Prüfung fehlgeschlagen: {l.fehler}</p>}
      {l && ['wartend', 'laeuft'].includes(l.status) && <p className="leise">Eine Prüfung läuft gerade ({l.fortschritt_text || l.status}).</p>}
      <p className="leise">{s.unversiegelt ? `${s.unversiegelt.toLocaleString('de-DE')} neue Einträge sind noch nicht versiegelt.`
        : 'Alle Einträge sind versiegelt.'}</p>
      {e && !e.ok && e.befunde.length > 0 && (
        <details open><summary>Befunde ({e.befunde_anzahl})</summary>
          <ul className="befunde">{e.befunde.slice(0, 50).map((b, i) => (
            <li key={i}>{Object.entries(b).filter(([, v]) => v !== null && v !== '').map(([k, v]) => `${k}: ${String(v)}`).join(' · ')}</li>))}
          </ul></details>)}
      {fehler && <p className="warnung" role="alert">{fehler}</p>}
      <button type="button" className="leise-knopf" disabled={Boolean(laeuft)} onClick={pruefen}>
        {laeuft ? `Prüfung: ${laeuft}` : 'Jetzt prüfen und versiegeln'}</button>
    </section>
  );
}
