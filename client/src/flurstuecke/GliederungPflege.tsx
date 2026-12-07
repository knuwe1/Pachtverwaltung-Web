// Gliederung eines Flurstücks pflegen (Phase 3.5, #337) – wie der Dialog im Plugin (gliederung_dialog.py):
// Teilflächen umbenennen, eine unverpachtete Teilfläche als neues Pachtlos einem Vertrag zuordnen, benachbarte
// Teilflächen zusammenlegen (ein verpachtetes Los wächst dabei, Grund ist dann Pflicht). Markierte Teilflächen sind in
// der Karte hervorgehoben.
import { useEffect, useState, type FormEvent, type ReactNode } from 'react';
import { api } from '../anmeldung';
import { zahl } from '../format';
import { BegruendungFehler, schreiben } from '../bearbeiten/schreiben';
import { alsZahl } from '../vertraege/PachtflaechenAktionen';
import { useVertragsvorschlaege, type Uebersicht } from './FlurstueckAufteilen';

export type TeilflaecheZeile = { id: number; bezeichnung: string; bemerkung?: string | null; flaeche_m2: number;
  anteil_prozent: number; status: string; los_bezeichnung: string | null; vertragsnummer: string | null };

const STATUS: Record<string, string> = { VERPACHTET: 'verpachtet', FREI: 'frei', UNVERPACHTET: 'frei' };
type Aktion = 'umbenennen' | 'zuordnen' | 'zusammenlegen' | null;

type Props = { mandant: string; gmlId: string; teilflaechen: TeilflaecheZeile[]; darf: boolean;
  auswahl: number[]; setAuswahl: (ids: number[]) => void; geaendert: () => void };

export function GliederungPflege({ mandant, gmlId, teilflaechen, darf, auswahl, setAuswahl, geaendert }: Props) {
  const [aktion, setAktion] = useState<Aktion>(null);
  const [meldung, setMeldung] = useState('');
  const gewaehlt = teilflaechen.filter((t) => auswahl.includes(t.id));
  const eine = gewaehlt.length === 1 ? gewaehlt[0] : null;
  useEffect(() => { setAktion(null); }, [auswahl.join(',')]);  // eslint-disable-line react-hooks/exhaustive-deps

  const umschalten = (id: number) => setAuswahl(auswahl.includes(id) ? auswahl.filter((x) => x !== id) : [...auswahl, id]);
  const fertig = (text: string) => { setAktion(null); setAuswahl([]); setMeldung(text); geaendert(); };

  return (
    <>
      <table className="tabelle klein" aria-label="Gliederung des Flurstücks">
        <thead><tr>{darf && <th scope="col"><span className="sr-only">Auswahl</span></th>}<th scope="col">Teil</th>
          <th scope="col">Status</th><th scope="col">Los</th><th scope="col" className="rechts">Fläche</th></tr></thead>
        <tbody>{teilflaechen.map((t) => (
          <tr key={t.id} className={auswahl.includes(t.id) ? 'gewaehlt' : ''}>
            {darf && <td><input type="checkbox" checked={auswahl.includes(t.id)} onChange={() => umschalten(t.id)}
              aria-label={`${t.bezeichnung} auswählen`} /></td>}
            <td>{t.bezeichnung}{t.bemerkung ? <span className="leise"> – {t.bemerkung}</span> : null}</td>
            <td>{STATUS[t.status] ?? t.status}</td>
            <td>{t.vertragsnummer ? `${t.vertragsnummer} · ${t.los_bezeichnung ?? ''}` : '–'}</td>
            <td className="rechts">{zahl(t.flaeche_m2, 0)} m² ({zahl(t.anteil_prozent, 1)} %)</td></tr>))}</tbody>
      </table>
      {darf && (
        <div className="knoepfe" role="toolbar" aria-label="Aktionen für die gewählten Teilflächen">
          <button type="button" className="leise-knopf" disabled={!eine} aria-pressed={aktion === 'umbenennen'}
            onClick={() => setAktion('umbenennen')}>Umbenennen …</button>
          <button type="button" className="leise-knopf" disabled={!eine || eine.status === 'VERPACHTET'}
            aria-pressed={aktion === 'zuordnen'}
            aria-describedby={eine?.status === 'VERPACHTET' ? 'tf-schon-verpachtet' : undefined}
            onClick={() => setAktion('zuordnen')}>Vertrag zuordnen …</button>
          <button type="button" className="leise-knopf" disabled={gewaehlt.length < 2} aria-pressed={aktion === 'zusammenlegen'}
            onClick={() => setAktion('zusammenlegen')}>Zusammenlegen …</button>
        </div>)}
      {darf && eine?.status === 'VERPACHTET' && (  /* Begründung sichtbar statt nur im title (#361) */
        <p className="grund-deaktiviert" id="tf-schon-verpachtet">Vertrag zuordnen: Die Teilfläche ist bereits verpachtet.</p>)}
      {meldung && !aktion && <p className="erfolg" role="status">{meldung}</p>}
      {aktion === 'umbenennen' && eine && (
        <Umbenennen mandant={mandant} t={eine} abbrechen={() => setAktion(null)} fertig={fertig} />)}
      {aktion === 'zuordnen' && eine && (
        <Zuordnen mandant={mandant} gmlId={gmlId} t={eine} abbrechen={() => setAktion(null)} fertig={fertig} />)}
      {aktion === 'zusammenlegen' && (
        <Zusammenlegen mandant={mandant} ids={gewaehlt.map((t) => t.id)} abbrechen={() => setAktion(null)} fertig={fertig} />)}
    </>
  );
}

function Tafel({ titel, kinder, fehler, laeuft, knopf, absenden, abbrechen }: { titel: string; kinder: ReactNode;
  fehler: string; laeuft: boolean; knopf: string; absenden: () => void; abbrechen: () => void }) {
  const senden = (e: FormEvent) => { e.preventDefault(); absenden(); };
  return (
    <form className="tafel" onSubmit={senden} aria-label={titel} noValidate>
      <h4>{titel}</h4>
      {kinder}
      {fehler && <p className="warnung" role="alert">{fehler}</p>}
      <div className="knoepfe">
        <button type="submit" className="haupt-knopf" disabled={laeuft}>{laeuft ? 'Läuft …' : knopf}</button>
        <button type="button" className="leise-knopf" onClick={abbrechen}>Abbrechen</button>
      </div>
    </form>
  );
}

function Umbenennen({ mandant, t, abbrechen, fertig }: { mandant: string; t: TeilflaecheZeile; abbrechen: () => void;
  fertig: (text: string) => void }) {
  const [name, setName] = useState(t.bezeichnung);
  const [bemerkung, setBemerkung] = useState(t.bemerkung ?? '');
  const [fehler, setFehler] = useState('');
  const [laeuft, setLaeuft] = useState(false);
  const absenden = async () => {
    if (!name.trim()) { setFehler('Bitte eine Bezeichnung angeben.'); return; }
    setLaeuft(true);
    try {
      await schreiben(mandant, `/teilflaechen/${t.id}`, 'PATCH', { bezeichnung: name, bemerkung });
      fertig(`Teilfläche heißt jetzt „${name.trim()}“.`);
    } catch (e) { setFehler((e as Error).message); } finally { setLaeuft(false); }
  };
  return (
    <Tafel titel={`${t.bezeichnung} umbenennen`} knopf="Umbenennen" fehler={fehler} laeuft={laeuft} absenden={absenden}
      abbrechen={abbrechen} kinder={(
        <div className="formular">
          <div className="feld"><label htmlFor="tf-name">Bezeichnung *</label>
            <input id="tf-name" value={name} maxLength={100} onChange={(e) => setName(e.target.value)} /></div>
          <div className="feld breit"><label htmlFor="tf-bemerkung">Bemerkung</label>
            <input id="tf-bemerkung" value={bemerkung} onChange={(e) => setBemerkung(e.target.value)} /></div>
        </div>)} />
  );
}

function Zuordnen({ mandant, gmlId, t, abbrechen, fertig }: { mandant: string; gmlId: string; t: TeilflaecheZeile;
  abbrechen: () => void; fertig: (text: string) => void }) {
  const [u, setU] = useState<Uebersicht | null>(null);
  const [vertrag, setVertrag] = useState('');
  const [los, setLos] = useState(t.bezeichnung);
  const [nutzung, setNutzung] = useState('');
  const [preis, setPreis] = useState('');
  const [fehler, setFehler] = useState('');
  const [laeuft, setLaeuft] = useState(false);
  const vorschlaege = useVertragsvorschlaege(mandant, vertrag);
  useEffect(() => {
    api<Uebersicht>(mandant, `/gliederung?${new URLSearchParams({ gml_ids: gmlId })}`).then((x) => {
      setU(x);
      const n = x.nutzungsarten.find((a) => a.code === x.nutzungsart_vorschlag) ?? x.nutzungsarten[0];
      if (n) { setNutzung(n.code); setPreis(String(n.standard_preis_ha).replace('.', ',')); }
    }).catch((e: Error) => setFehler(e.message));
  }, [mandant, gmlId]);
  const absenden = async () => {
    if (!vertrag.trim()) { setFehler('Bitte den Vertrag angeben.'); return; }
    const p = alsZahl(preis);
    setLaeuft(true);
    try {
      await schreiben(mandant, `/teilflaechen/${t.id}/zuordnen`, 'POST', { vertragsnummer: vertrag.trim(),
        los_bezeichnung: los, vorlage: { nutzungsart_code: nutzung, ...(u?.pachtzins_berechnet && p !== null
          ? { preis_pro_einheit_eur: p } : {}) } });
      fertig(`${t.bezeichnung} ist jetzt ein Pachtlos in Vertrag ${vertrag.trim()}.`);
    } catch (e) { setFehler((e as Error).message); } finally { setLaeuft(false); }
  };
  return (
    <Tafel titel={`${t.bezeichnung} einem Vertrag zuordnen`} knopf="Zuordnen" fehler={fehler} laeuft={laeuft}
      absenden={absenden} abbrechen={abbrechen} kinder={(
        <div className="formular">
          <datalist id="tf-vertraege">{vorschlaege.map((x) => (
            <option key={x.vertragsnummer} value={x.vertragsnummer}>{x.paechter_name ?? ''}</option>))}</datalist>
          <div className="feld"><label htmlFor="tf-vertrag">Vertrag *</label>
            <input id="tf-vertrag" list="tf-vertraege" value={vertrag} onChange={(e) => setVertrag(e.target.value)}
              placeholder="Vertragsnummer oder Pächter" /></div>
          <div className="feld"><label htmlFor="tf-los">Los-Bezeichnung</label>
            <input id="tf-los" value={los} maxLength={100} onChange={(e) => setLos(e.target.value)} /></div>
          <div className="feld"><label htmlFor="tf-nutzung">Nutzungsart</label>
            <select id="tf-nutzung" value={nutzung} onChange={(e) => {
              setNutzung(e.target.value);
              const n = u?.nutzungsarten.find((a) => a.code === e.target.value);
              if (n) setPreis(String(n.standard_preis_ha).replace('.', ','));
            }}>{u?.nutzungsarten.map((n) => <option key={n.code} value={n.code}>{n.bezeichnung}</option>)}</select></div>
          {u?.pachtzins_berechnet && (
            <div className="feld"><label htmlFor="tf-preis">Hektarpreis (€/ha)</label>
              <input id="tf-preis" inputMode="decimal" value={preis} onChange={(e) => setPreis(e.target.value)} /></div>)}
        </div>)} />
  );
}

type ZusammenVorschau = { bleibt: { id: number; bezeichnung: string }; flaeche_m2: number;
  los: { los_bezeichnung: string; vertragsnummer: string; vorher_m2: number; nachher_m2: number } | null };

function Zusammenlegen({ mandant, ids, abbrechen, fertig }: { mandant: string; ids: number[]; abbrechen: () => void;
  fertig: (text: string) => void }) {
  const [v, setV] = useState<ZusammenVorschau | null>(null);
  const [grund, setGrund] = useState('');
  const [fehler, setFehler] = useState('');
  const [laeuft, setLaeuft] = useState(false);
  useEffect(() => {
    api<ZusammenVorschau>(mandant, '/teilflaechen/zusammenlegen/vorschau', { method: 'POST', body: JSON.stringify({ ids }) })
      .then((x) => { setV(x); setFehler(''); }).catch((e: Error) => { setV(null); setFehler(e.message); });
  }, [mandant, ids.join(',')]);  // eslint-disable-line react-hooks/exhaustive-deps
  const absenden = async () => {
    if (!v) return;
    if (v.los && !grund.trim()) {
      setFehler('Bitte einen Grund angeben – das Pachtlos wird größer.');
      document.getElementById('tf-grund')?.focus();
      return;
    }
    setLaeuft(true);
    try {
      await schreiben(mandant, '/teilflaechen/zusammenlegen', 'POST', { ids }, { grund });
      fertig(`Teilflächen zu „${v.bleibt.bezeichnung}“ zusammengelegt.`);
    } catch (e) {
      setFehler(e instanceof BegruendungFehler ? 'Bitte einen Grund angeben – das Pachtlos wird größer.' : (e as Error).message);
    } finally { setLaeuft(false); }
  };
  return (
    <Tafel titel={`${ids.length} Teilflächen zusammenlegen`} knopf="Zusammenlegen" fehler={fehler} laeuft={laeuft || !v}
      absenden={absenden} abbrechen={abbrechen} kinder={v && (
        <>
          <p>Es bleibt „{v.bleibt.bezeichnung}“ mit {zahl(v.flaeche_m2, 0)} m².</p>
          {v.los && <p>Das Pachtlos {v.los.los_bezeichnung} (Vertrag {v.los.vertragsnummer}) wächst von
            {' '}{zahl(v.los.vorher_m2, 0)} m² auf {zahl(v.los.nachher_m2, 0)} m².</p>}
          <div className={`begruendung${v.los ? ' pflicht' : ''}`}>
            <label htmlFor="tf-grund">Grund{v.los ? ' *' : ''}</label>
            <textarea id="tf-grund" rows={2} value={grund} onChange={(e) => setGrund(e.target.value)} aria-required={Boolean(v.los)} />
          </div>
        </>)} />
  );
}
