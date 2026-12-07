// Lageplan ohne QGIS (#339): Reiter am Vertrag – Vorschau der Blätter, PDF, Ersteller im Schriftfeld, Ablage am Vertrag
// (ersetzt den vorhandenen Lageplan wie im Plugin). Inhalt, Übersichtsfenster, Logo und Kartenebenen (Luftbild,
// Hintergrund; #340) kommen aus den Stammdaten; die Kartenebenen lassen sich je Druck wählen (#423). Antwortet ein
// Kartendienst nicht, entsteht der Plan ohne diese Ebene und der Reiter sagt es.
import { useEffect, useState } from 'react';
import { datei, speichern } from '../anmeldung';
import { datum } from '../format';
import { schreiben } from '../bearbeiten/schreiben';
import { DokumentVorschau } from '../dokumente/DokumentVorschau';
import { EbenenWahl, type EbeneAngebot } from '../karte/EbenenWahl';

type Blatt = { nr: number; format: string; massstab: number; massstab_text: string; eintraege: string[] };
type Abgelegt = { id: number; titel: string; blatt_nr: number | null; blatt_anzahl: number | null; erstellt_am: string;
  ersteller: string | null };
export type LageplanStand = { inhalt: string; inhalt_text: string; logo: boolean; uebersicht: boolean; ebenen: string[];
  ebenen_vorgabe?: string[]; ebenen_verfuegbar?: EbeneAngebot[];
  hinweise: string[]; blaetter: Blatt[];
  ersteller: { id: number; text: string }[]; ersteller_id: number | null; ersteller_ersatz: string; vorhanden: Abgelegt[] };

const pfad = (nummer: string) => `/vertraege/${encodeURIComponent(nummer)}/lageplan`;

export function LageplanReiter({ mandant, nummer, stand, rechte, neu }: { mandant: string; nummer: string;
  stand: LageplanStand; rechte: string[]; neu: () => void }) {
  const [ersteller, setErsteller] = useState<number | null>(stand.ersteller_id);
  const [bilder, setBilder] = useState<Record<number, string>>({});
  const [ansehen, setAnsehen] = useState<Abgelegt | null>(null);
  const [fragen, setFragen] = useState(false);
  const [laeuft, setLaeuft] = useState(false);
  const [meldung, setMeldung] = useState('');
  const [fehler, setFehler] = useState('');
  const [auswahl, setAuswahl] = useState<string[]>(stand.ebenen_vorgabe ?? []);
  const waehlbar = (stand.ebenen_verfuegbar ?? []).length > 0;
  const [hinweise, setHinweise] = useState<string[]>([]);
  const parameter = new URLSearchParams();
  if (ersteller) parameter.set('ersteller_id', String(ersteller));
  if (waehlbar) parameter.set('auswahl', auswahl.join(','));
  const abfrage = parameter.toString() ? `?${parameter}` : '';
  const hinweisDazu = (neu: string[]) => setHinweise((alt) => [...alt, ...neu.filter((h) => !alt.includes(h))]);
  const n = stand.blaetter.length;

  // Vorschau je Blatt als Bild (mit dem gewählten Ersteller)
  useEffect(() => {
    let aktiv = true;
    const adressen: string[] = [];
    setBilder({});
    setHinweise([]);
    Promise.all(stand.blaetter.map((b) => datei(mandant, `${pfad(nummer)}/blatt/${b.nr}.png${abfrage}`).then((d) => {
      if (aktiv) hinweisDazu(d.hinweise);
      const url = URL.createObjectURL(d.blob);
      adressen.push(url);
      if (aktiv) setBilder((x) => ({ ...x, [b.nr]: url }));
    }))).catch((e: Error) => aktiv && setFehler(e.message));
    return () => { aktiv = false; adressen.forEach((a) => URL.revokeObjectURL(a)); };
  }, [mandant, nummer, stand, abfrage]);

  const pdf = async () => {
    setFehler('');
    try { const d = await datei(mandant, `${pfad(nummer)}.pdf${abfrage}`); hinweisDazu(d.hinweise); speichern(d.blob, d.name); }
    catch (e) { setFehler((e as Error).message); }
  };
  const ablegen = async () => {
    setLaeuft(true); setFehler(''); setMeldung('');
    try {
      const r = await schreiben<{ blaetter: number; hinweise: string[] }>(mandant, pfad(nummer), 'POST',
        { ersteller_id: ersteller, ebenen: waehlbar ? auswahl : true });
      setFragen(false);
      hinweisDazu(r.hinweise);
      setMeldung(`Lageplan abgelegt (${r.blaetter === 1 ? '1 Blatt' : `${r.blaetter} Blätter`}). Er steht auch unter Dokumente.`);
      neu();
    } catch (e) { setFehler((e as Error).message); } finally { setLaeuft(false); }
  };

  return (
    <div className="lageplan-reiter">
      {meldung && <p className="erfolg" role="status">{meldung}</p>}
      {fehler && <p className="warnung" role="alert">{fehler}</p>}
      {[...stand.hinweise, ...hinweise.filter((h) => !stand.hinweise.includes(h))].map((h) => (
        <p key={h} className="hinweis" role="status">{h}</p>))}
      <p className="leise">{stand.inhalt_text}{stand.uebersicht ? ' · mit Übersichtsfenster' : ''}
        {stand.logo ? ' · mit Logo' : ''}{stand.ebenen.length ? ` · Kartenebenen: ${stand.ebenen.join(', ')}` : ''}
        {' '}– einstellbar in den Stammdaten.</p>
      <EbenenWahl id="lp-ebenen" verfuegbar={stand.ebenen_verfuegbar ?? []} auswahl={auswahl} setAuswahl={setAuswahl} />
      {stand.ersteller.length > 0 ? (
        <div className="feld schmal">
          <label htmlFor="lageplan-ersteller">Ersteller im Schriftfeld</label>
          <select id="lageplan-ersteller" value={ersteller ?? ''}
            onChange={(e) => setErsteller(Number(e.target.value) || null)}>
            {stand.ersteller_id === null && <option value="">{stand.ersteller_ersatz} (Anmeldung)</option>}
            {stand.ersteller.map((x) => <option key={x.id} value={x.id}>{x.text}</option>)}
          </select>
        </div>
      ) : <p className="leise">Ersteller im Schriftfeld: {stand.ersteller_ersatz} (aus der Anmeldung; Ersteller lassen
        sich in den Stammdaten anlegen).</p>}
      <div className="knoepfe">
        <button type="button" className="leise-knopf" onClick={pdf}>Als PDF herunterladen</button>
        {rechte.includes('bearbeiten') && (
          <button type="button" className="haupt-knopf" disabled={laeuft}
            onClick={() => (stand.vorhanden.length ? setFragen(true) : ablegen())}>Am Vertrag ablegen</button>)}
      </div>
      {fragen && (
        <div className="rueckfrage" role="group" aria-label="Lageplan ersetzen">
          <p>Am Vertrag liegt schon ein Lageplan ({stand.vorhanden.length === 1 ? '1 Blatt' : `${stand.vorhanden.length} Blätter`},
            {' '}{datum(stand.vorhanden[0].erstellt_am)}). Der neue ersetzt ihn.</p>
          <div className="knoepfe">
            <button type="button" className="haupt-knopf" disabled={laeuft} onClick={ablegen}>Ersetzen</button>
            <button type="button" className="leise-knopf" onClick={() => setFragen(false)}>Abbrechen</button>
          </div>
        </div>)}

      {stand.blaetter.map((b) => {
        const titel = `Blatt ${b.nr} von ${n}: DIN A4 ${b.format === 'hoch' ? 'hoch' : 'quer'}, Maßstab ${b.massstab_text}`;
        return (
          <figure key={b.nr} className="lageplan-blatt">
            <figcaption>{titel} – {b.eintraege.join(', ')}</figcaption>
            {bilder[b.nr]
              ? <img src={bilder[b.nr]} alt={`Vorschau des Lageplans ${nummer}, ${titel}`} />
              : <p className="leise">Vorschau wird erstellt …</p>}
          </figure>
        );
      })}

      <h3>Abgelegter Lageplan</h3>
      {!stand.vorhanden.length ? <p className="leise">Noch keiner abgelegt.</p> : (
        <ul className="liste-schlicht">
          {stand.vorhanden.map((d) => (
            <li key={d.id}>
              {d.titel} · {datum(d.erstellt_am)}{d.ersteller ? ` · ${d.ersteller}` : ''}{' '}
              <button type="button" className="leise-knopf klein" onClick={() => setAnsehen(d)}
                aria-label={`${d.titel} ansehen`}>Ansehen</button>
            </li>))}
        </ul>)}
      {ansehen && <DokumentVorschau mandant={mandant} dokumentId={ansehen.id} titel={ansehen.titel}
        schliessen={() => setAnsehen(null)} />}
    </div>
  );
}
