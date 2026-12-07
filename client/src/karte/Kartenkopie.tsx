// Kartenkopie im Web (#341): die Pachtflächen und/oder Flurstücke einer Auswahl auf einer Karte – rot umrandet,
// einzeln oder zusammengefasst –, DIN A4 oder A3, Ausrichtung und Maßstab automatisch, Textblock aus den Stammdaten.
// Auswahl aus einer Ansicht (wie in der Karte), dem Kartenausschnitt oder Verträgen (z. B. der gefilterten
// Vertragsliste). Live-Vorschau; PDF, PNG und SVG zum Herunterladen.
import { EbenenWahl, type EbeneAngebot } from './EbenenWahl';
import { useEffect, useMemo, useState } from 'react';
import { api, datei, speichern } from '../anmeldung';
import { schreiben } from '../bearbeiten/schreiben';
import { kartenkopieAbholen, type KartenkopieAuswahl } from '../uebergabe';
import { Ladezustand } from '../zustand';

type Vorgaben = { ansichten: { id: number; name: string; anwendbar: boolean }[]; papier: string; umriss: string;
  png_dpi: number; titel: string; papiere: string[]; umrisse: { code: string; text: string }[];
  ersteller: { id: number; text: string }[]; ersteller_id: number | null; ersteller_ersatz: string;
  max_los_beschriftung: string; ebenen_vorgabe?: string[]; ebenen_verfuegbar?: EbeneAngebot[] };
type Info = { inhalt: string; anzahl: number; gruppen: number; format: string; massstab_text: string; filter: string;
  ebenen: string[]; los_beschriftet: boolean };

const nummernAus = (text: string) => [...new Set(text.split(/[;,\n]/).map((x) => x.trim()).filter(Boolean))];

export function Kartenkopie({ mandant, zurueck }: { mandant: string; zurueck: () => void }) {
  const [herkunft] = useState<KartenkopieAuswahl | null>(() => kartenkopieAbholen());
  const [v, setV] = useState<Vorgaben | null>(null);
  const [ansicht, setAnsicht] = useState<number | ''>(herkunft?.ansicht ?? '');
  const [nurAusschnitt, setNurAusschnitt] = useState(Boolean(herkunft?.bbox));
  const [liste, setListe] = useState(herkunft?.liste ?? null);
  const [vertraege, setVertraege] = useState('');
  const [pacht, setPacht] = useState(true);
  const [flst, setFlst] = useState(false);
  const [umriss, setUmriss] = useState('');
  const [papier, setPapier] = useState('');
  const [ausrichtung, setAusrichtung] = useState('auto');
  const [beschriften, setBeschriften] = useState(true);
  const [ebenen, setEbenen] = useState<string[] | null>(null);  // null: Vorgabe aus den Stammdaten
  const [titel, setTitel] = useState('');
  const [ersteller, setErsteller] = useState<number | null>(null);
  const [info, setInfo] = useState<Info | null>(null);
  const [bild, setBild] = useState('');
  const [hinweise, setHinweise] = useState<string[]>([]);
  const [fehler, setFehler] = useState('');
  const [laedt, setLaedt] = useState(false);
  const [laeuft, setLaeuft] = useState('');

  useEffect(() => {
    api<Vorgaben>(mandant, '/kartenkopie').then((x) => {
      setV(x); setUmriss(x.umriss); setPapier(x.papier); setTitel(x.titel); setErsteller(x.ersteller_id);
      setEbenen(x.ebenen_verfuegbar?.length ? x.ebenen_vorgabe ?? [] : null);
    }).catch((e: Error) => setFehler(e.message));
  }, [mandant]);

  const anfrage = useMemo(() => (v ? {
    ansicht: ansicht || null, bbox: nurAusschnitt ? herkunft?.bbox ?? null : null, liste,
    vertraege: !liste && nummernAus(vertraege).length ? nummernAus(vertraege) : null,
    pachtflaechen: pacht, flurstuecke: flst, umriss, papier, ausrichtung, titel, ersteller_id: ersteller, beschriften, ebenen: ebenen ?? true,
  } : null), [v, ansicht, nurAusschnitt, herkunft, liste, vertraege, pacht, flst, umriss, papier, ausrichtung, titel,
    ersteller, beschriften, ebenen]);

  // Planung und Vorschau nach kurzer Pause
  useEffect(() => {
    if (!anfrage) return undefined;
    let aktiv = true;
    let url = '';
    const t = window.setTimeout(async () => {
      if (!pacht && !flst) { setInfo(null); setBild(''); setFehler('Bitte Pachtflächen und/oder Flurstücke wählen.'); return; }
      setLaedt(true);
      try {
        const i = await schreiben<Info>(mandant, '/kartenkopie/planen', 'POST', { daten: anfrage });
        if (!aktiv) return;
        setInfo(i); setFehler('');
        const d = await datei(mandant, '/kartenkopie/vorschau.png', { daten: anfrage });
        if (!aktiv) return;
        url = URL.createObjectURL(d.blob);
        setBild(url); setHinweise(d.hinweise);
      } catch (e) {
        if (aktiv) { setFehler((e as Error).message); setInfo(null); setBild(''); }
      } finally {
        if (aktiv) setLaedt(false);
      }
    }, 400);
    return () => { aktiv = false; window.clearTimeout(t); if (url) URL.revokeObjectURL(url); };
  }, [mandant, anfrage, pacht, flst]);

  const herunterladen = async (format: string) => {
    if (!anfrage) return;
    setLaeuft(format); setFehler('');
    try {
      const d = await datei(mandant, `/kartenkopie/kartenkopie.${format}`, { daten: anfrage });
      setHinweise(d.hinweise);
      speichern(d.blob, d.name);
    } catch (e) { setFehler((e as Error).message); } finally { setLaeuft(''); }
  };

  if (!v) return <div className="kartenkopie"><Ladezustand fehler={fehler} /></div>;
  const zusammenMoeglich = Boolean(info && info.gruppen < info.anzahl);
  return (
    <div className="kartenkopie">
      <div className="kartenkopie-kopf">
        <h1>Kartenkopie</h1>
        <button type="button" className="leise-knopf" onClick={zurueck}>Zurück zur Karte</button>
      </div>
      <div className="kartenkopie-raster">
        <form className="kartenkopie-einstellungen" aria-label="Einstellungen der Kartenkopie" onSubmit={(e) => e.preventDefault()}>
          <fieldset className="auswahl-gruppe"><legend>Auswahl</legend>
            <div className="feld"><label htmlFor="kk-ansicht">Ansicht</label>
              <select id="kk-ansicht" value={ansicht} onChange={(e) => setAnsicht(e.target.value ? Number(e.target.value) : '')}>
                <option value="">alle (ohne Ansicht)</option>
                {v.ansichten.filter((a) => a.anwendbar).map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
              </select></div>
            {herkunft?.bbox && (
              <label><input type="checkbox" checked={nurAusschnitt} onChange={(e) => setNurAusschnitt(e.target.checked)} />
                {' '}nur im Kartenausschnitt</label>)}
            {liste ? (
              <p className="kartenkopie-liste">{herkunft?.text}{' '}
                <button type="button" className="leise-knopf klein" onClick={() => setListe(null)}>Liste nicht verwenden</button></p>
            ) : (
              <div className="feld"><label htmlFor="kk-vertraege">Nur diese Verträge (optional, mit „;“ getrennt)</label>
                <input id="kk-vertraege" value={vertraege} onChange={(e) => setVertraege(e.target.value)}
                  placeholder="z. B. PV-2024-001; PV-2025-002" /></div>)}
            <div className="kartenkopie-zeile" role="group" aria-label="Darstellen">
              <label><input type="checkbox" checked={pacht} onChange={(e) => setPacht(e.target.checked)} /> Pachtflächen</label>
              <label><input type="checkbox" checked={flst} onChange={(e) => setFlst(e.target.checked)} /> Flurstücke</label>
            </div>
            <p className="leise" aria-live="polite">{info ? info.inhalt : ''}</p>
          </fieldset>

          <fieldset className="auswahl-gruppe"><legend>Darstellung</legend>
            <span className="leise klein">Rot umranden:</span>
            {v.umrisse.map((u) => (
              <label key={u.code}><input type="radio" name="kk-umriss" checked={umriss === u.code}
                disabled={u.code === 'zusammen' && !zusammenMoeglich} onChange={() => setUmriss(u.code)} />{' '}{u.text}</label>))}
            {info && info.anzahl > 1 && <p className="leise klein">{zusammenMoeglich
              ? `${info.anzahl} Objekte bilden ${info.gruppen} zusammenhängende Gruppe(n).` : 'Keine Objekte liegen direkt aneinander.'}</p>}
            <div className="kartenkopie-zeile" role="radiogroup" aria-label="Papier">
              {v.papiere.map((p) => (
                <label key={p}><input type="radio" name="kk-papier" checked={papier === p} onChange={() => setPapier(p)} /> DIN {p}</label>))}
            </div>
            <div className="feld"><label htmlFor="kk-ausrichtung">Ausrichtung</label>
              <select id="kk-ausrichtung" value={ausrichtung} onChange={(e) => setAusrichtung(e.target.value)}>
                <option value="auto">automatisch (größter Maßstab)</option>
                <option value="hoch">Hochformat</option>
                <option value="quer">Querformat</option>
              </select></div>
            <label><input type="checkbox" checked={beschriften} onChange={(e) => setBeschriften(e.target.checked)} />
              {' '}Pachtflächen beschriften (bis {v.max_los_beschriftung})</label>
            {ebenen && <EbenenWahl id="kk-ebenen" verfuegbar={v.ebenen_verfuegbar ?? []} auswahl={ebenen}
              setAuswahl={setEbenen} />}
          </fieldset>

          <fieldset className="auswahl-gruppe"><legend>Textblock unten rechts</legend>
            <div className="feld"><label htmlFor="kk-titel">Titel</label>
              <input id="kk-titel" value={titel} onChange={(e) => setTitel(e.target.value)} aria-describedby="kk-titel-hilfe" />
              <span id="kk-titel-hilfe" className="leise klein">Platzhalter wie {'{datum}'} oder {'{filter}'} sind möglich.</span></div>
            <div className="feld"><label htmlFor="kk-ersteller">Ersteller</label>
              <select id="kk-ersteller" value={ersteller ?? ''} onChange={(e) => setErsteller(Number(e.target.value) || null)}>
                <option value="">{v.ersteller_ersatz} (Anmeldung)</option>
                {v.ersteller.map((x) => <option key={x.id} value={x.id}>{x.text}</option>)}
              </select></div>
            <p className="leise klein">Welche Angaben der Textblock enthält, legt die Fachadministration unter
              Verwaltung → Kartenkopie fest.</p>
          </fieldset>

          <div className="knoepfe">
            <button type="button" className="haupt-knopf" disabled={!info || Boolean(laeuft)} onClick={() => herunterladen('pdf')}>
              {laeuft === 'pdf' ? 'PDF wird erstellt …' : 'Als PDF herunterladen'}</button>
            <button type="button" className="leise-knopf" disabled={!info || Boolean(laeuft)} onClick={() => herunterladen('png')}>
              PNG ({v.png_dpi} dpi)</button>
            <button type="button" className="leise-knopf" disabled={!info || Boolean(laeuft)} onClick={() => herunterladen('svg')}>
              SVG</button>
          </div>
        </form>

        <section className="kartenkopie-vorschau" aria-label="Vorschau">
          {fehler && <p className="warnung" role="alert">{fehler}</p>}
          {hinweise.map((h) => <p key={h} className="hinweis" role="status">{h}</p>)}
          {info && <p className="kartenkopie-blatt">→ {info.format}, Maßstab {info.massstab_text}
            {!info.los_beschriftet && beschriften ? ' · Pachtflächen in diesem Maßstab ohne Beschriftung' : ''}</p>}
          {bild ? <img src={bild} alt={`Vorschau der Kartenkopie: ${info?.inhalt ?? ''}, ${info?.format ?? ''}`}
            className={laedt ? 'veraltet' : ''} />
            : <p className="leise">{laedt ? 'Vorschau wird erstellt …' : ''}</p>}
        </section>
      </div>
    </div>
  );
}
