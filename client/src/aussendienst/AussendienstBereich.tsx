// Bereich „Außendienst“ (Phase 5, #397): für das Tablet vor Ort – große Karte mit eigenem Standort und die Verträge
// in der Nähe (um den Standort oder, ohne GPS, um die Kartenmitte). Auf schmalen Bildschirmen schalten „Karte“ und
// „Liste“ um, statt untereinander zu stehen. Aufträge und Pakete für die Arbeit ohne Netz (#398) unter
// /{mandant}/aussendienst/auftraege; ein geöffnetes Paket ersetzt die Seite. Adresse: /{mandant}/aussendienst
import { useEffect, useState } from 'react';
import { api } from '../anmeldung';
import { zahl } from '../format';
import { Karte } from '../karte/Karte';
import type { StandortZustand } from '../karte/standort';
import { ZeilenLink, adresse } from '../zeilenlink';
import { AuftraegeSeite } from './AuftraegeSeite';
import { EingangSeite } from './EingangSeite';
import { OfflineAnsicht } from './OfflineAnsicht';
import type { PaketMeta } from './speicher';

type Los = { id: number; los_bezeichnung: string; nutzungsart: string | null; entfernung_m: number };
type Vertrag = { vertrag_id: number; vertragsnummer: string; status: string; paechter_name: string | null;
  entfernung_m: number; lose: Los[] };
type Naehe = { punkt: [number, number]; radius: number; vertraege: Vertrag[]; begrenzt: boolean };

const RADIEN = [100, 250, 500, 1000, 2000];
const entfernung = (m: number) => (m < 1 ? 'hier' : m < 1000 ? `${zahl(m, 0)} m` : `${zahl(m / 1000, 1)} km`);

type Props = { mandant: string; rest: string[]; navigiere: (rest: string[]) => void; zuVertrag: (nummer: string) => void;
  rechte: string[]; zuAufgabe: (id: number) => void; gehe: (pfad: string[]) => void };

export function AussendienstBereich({ mandant, rest, navigiere, zuVertrag, rechte, zuAufgabe, gehe }: Props) {
  const [offen, setOffen] = useState<PaketMeta | null>(null);
  if (offen) return <OfflineAnsicht meta={offen} ohneNetz={!navigator.onLine} schliessen={() => setOffen(null)} />;
  const aussen = rechte.includes('aussendienst');
  // ohne das Recht „aussendienst“ (z. B. Fachadministration) gibt es nur den Eingang (#400)
  const seite = !aussen ? 'eingang' : rest[0] === 'auftraege' || rest[0] === 'eingang' ? rest[0] : 'naehe';
  const reiter: [string, string, string[]][] = [
    ...(aussen ? [['naehe', 'In der Nähe', []], ['auftraege', 'Aufträge und Pakete', ['auftraege']]] as [string, string, string[]][] : []),
    ['eingang', 'Eingang', ['eingang']]];
  return (
    <>
      <nav className="unternavigation" aria-label="Außendienst">
        {reiter.map(([id, titel, pfad]) => (
          <a key={id} href={adresse(mandant, 'aussendienst', ...pfad)} aria-current={seite === id ? 'page' : undefined}
            onClick={(e) => { e.preventDefault(); navigiere(pfad); }}>{titel}</a>))}
      </nav>
      {seite === 'auftraege' ? (
        <>
          <h1>Aufträge und Pakete</h1>
          <AuftraegeSeite mandant={mandant} oeffne={setOffen} />
        </>
      ) : seite === 'eingang' ? (
        <>
          <h1>Eingang</h1>
          <EingangSeite mandant={mandant} id={rest[0] === 'eingang' && rest[1] ? Number(rest[1]) : null}
            waehle={(id) => navigiere(id ? ['eingang', String(id)] : ['eingang'])} darf={rechte.includes('bearbeiten')}
            zuVertrag={zuVertrag} zuAufgabe={zuAufgabe} gehe={gehe} />
        </>
      ) : <InDerNaehe mandant={mandant} zuVertrag={zuVertrag} />}
    </>);
}

function InDerNaehe({ mandant, zuVertrag }: { mandant: string; zuVertrag: (nummer: string) => void }) {
  const [standort, setStandort] = useState<StandortZustand>({ punkt: null, genauigkeit: null, meldung: '' });
  const [mitte, setMitte] = useState<[number, number] | null>(null);
  const [radius, setRadius] = useState(250);
  const [naehe, setNaehe] = useState<Naehe | null>(null);
  const [fehler, setFehler] = useState('');
  const [ansicht, setAnsicht] = useState<'karte' | 'liste'>('karte');
  useEffect(() => { document.title = 'Außendienst – Pachtverwaltung'; }, []);

  // Bezugspunkt: eigener Standort, sonst die Kartenmitte; auf 10 m gerundet, damit kleine Bewegungen nicht ständig laden
  const punkt = standort.punkt ?? mitte;
  const bezug = standort.punkt ? 'Ihrem Standort' : 'der Kartenmitte';
  const schluessel = punkt ? `${Math.round(punkt[0] / 10)},${Math.round(punkt[1] / 10)},${radius}` : '';
  useEffect(() => {
    if (!punkt) return undefined;
    let aktuell = true;
    const t = window.setTimeout(() => {
      api<Naehe>(mandant, `/aussendienst/naehe?${new URLSearchParams({ x: punkt[0].toFixed(1), y: punkt[1].toFixed(1),
        radius: String(radius) })}`)
        .then((n) => { if (aktuell) { setNaehe(n); setFehler(''); } })
        .catch((e: Error) => { if (aktuell) setFehler(e.message); });
    }, 400);
    return () => { aktuell = false; window.clearTimeout(t); };
  }, [mandant, schluessel]);  // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <div className={`aussendienst zeigt-${ansicht}`}>
      <div className="aussendienst-kopf">
        <h1>Außendienst</h1>
        <p className="leise">Vor Ort: „Mein Standort“ in der Karte einschalten – die Liste zeigt die Verträge in der
          Nähe. Ohne Standort gilt die Kartenmitte.</p>
        <div className="knoepfe umschalter" role="group" aria-label="Ansicht">
          <button type="button" className="leise-knopf" aria-pressed={ansicht === 'karte'}
            onClick={() => setAnsicht('karte')}>Karte</button>
          <button type="button" className="leise-knopf" aria-pressed={ansicht === 'liste'}
            onClick={() => setAnsicht('liste')}>Liste{naehe ? ` (${naehe.vertraege.length})` : ''}</button>
        </div>
      </div>
      <div className="aussendienst-raster">
        <section className="aussendienst-liste" aria-labelledby="naehe-titel">
          <div className="werkzeuge">
            <h2 id="naehe-titel">Verträge in der Nähe</h2>
            <label>Umkreis{' '}
              <select value={radius} onChange={(e) => setRadius(Number(e.target.value))}>
                {RADIEN.map((r) => <option key={r} value={r}>{entfernung(r)}</option>)}
              </select></label>
          </div>
          <p className="leise" aria-live="polite">{!punkt ? 'Die Karte lädt …' : !naehe ? 'sucht …'
            : `${naehe.vertraege.length} Vertrag/Verträge im Umkreis von ${entfernung(naehe.radius)} um ${bezug}`
              + (naehe.begrenzt ? ' – nur die nächsten; bitte den Umkreis verkleinern' : '')}</p>
          {fehler && <p className="warnung" role="alert">{fehler}</p>}
          {naehe && naehe.vertraege.length > 0 && (
            <ul className="naehe-liste">
              {naehe.vertraege.map((v) => (
                <li key={v.vertrag_id}>
                  <div className="naehe-kopf">
                    <ZeilenLink href={adresse(mandant, 'vertraege', v.vertragsnummer)} oeffne={() => zuVertrag(v.vertragsnummer)}>
                      {v.vertragsnummer}</ZeilenLink>
                    <span className="naehe-entfernung">{entfernung(v.entfernung_m)}</span>
                  </div>
                  <div className="leise">{v.paechter_name ?? 'ohne Pächter'}</div>
                  <ul className="naehe-lose">{v.lose.map((lo) => (
                    <li key={lo.id}>{lo.los_bezeichnung}{lo.nutzungsart ? ` · ${lo.nutzungsart}` : ''}
                      {' '}<span className="leise">({entfernung(lo.entfernung_m)})</span></li>))}</ul>
                </li>))}
            </ul>)}
        </section>
        <div className="aussendienst-karte">
          <Karte mandant={mandant} gross standort onStandort={setStandort} onMitte={setMitte}
            onWaehle={zuVertrag} />
        </div>
      </div>
    </div>
  );
}
