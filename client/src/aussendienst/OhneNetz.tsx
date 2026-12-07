// Start ohne Netz (#398): Ist der Server nicht erreichbar und liegen Außendienst-Pakete auf dem Gerät, zeigt die App
// nur diese – ohne Anmeldung (die PIN bzw. die Geräteverwaltung schützt die Daten). Alles andere braucht Netz.
import { useEffect, useState } from 'react';
import { zeitpunkt } from '../format';
import { OfflineAnsicht } from './OfflineAnsicht';
import * as speicher from './speicher';

export function OhneNetz({ erneut }: { erneut: () => void }) {
  const [liste, setListe] = useState<speicher.PaketMeta[] | null>(null);
  const [offen, setOffen] = useState<speicher.PaketMeta | null>(null);
  const [meldung, setMeldung] = useState('');
  const laden = () => speicher.abgelaufeneLoeschen()
    .then((weg) => { if (weg.length) setMeldung(`Abgelaufen und gelöscht: ${weg.join(', ')}.`); })
    .then(() => speicher.pakete()).then((l) => setListe(l.filter((p) => p.vollstaendig)));
  useEffect(() => { void laden(); document.title = 'Ohne Netz – Pachtverwaltung'; }, []);
  if (offen) return <main className="inhalt ohne-netz-rahmen" id="inhalt"><OfflineAnsicht meta={offen} ohneNetz
    schliessen={() => { setOffen(null); void laden(); }} /></main>;
  return (
    <main className="inhalt ohne-netz-rahmen" id="inhalt">
      <h1>Pachtverwaltung ohne Netz</h1>
      <p className="ohne-netz-hinweis ohne-netz" role="status"><strong>Ohne Netz</strong> – der Server ist nicht
        erreichbar. Verfügbar sind nur die Außendienst-Pakete auf diesem Gerät; alles andere braucht Netz.</p>
      {meldung && <p className="hinweis" role="status">{meldung}</p>}
      {liste === null ? <p>Pakete werden gelesen …</p> : !liste.length ? <p>Auf diesem Gerät ist kein Paket.</p> : (
        <ul className="geraet-pakete">{liste.map((p) => (
          <li key={p.id}>
            <div><strong>{p.titel}</strong><br /><span className="leise">{p.abgelaufen ? 'abgelaufen – nur noch die Erfassungen'
              : `Stand ${zeitpunkt(p.stand)} · gültig bis ${zeitpunkt(p.gueltig_bis)}`}</span></div>
            <button type="button" className="haupt-knopf" onClick={() => setOffen(p)}
              aria-label={`Paket ${p.titel} öffnen`}>Öffnen</button>
          </li>))}</ul>)}
      <p><button type="button" className="leise-knopf" onClick={erneut}>Erneut mit dem Server verbinden</button></p>
    </main>);
}
