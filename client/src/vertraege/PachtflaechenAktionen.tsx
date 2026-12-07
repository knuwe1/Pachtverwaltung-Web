// Pachtflächen-Aktionen (Phase 3.4, #336) – über den Fachdienst des Plugins (core/pachtflaeche_status.py):
// beenden, wieder aktivieren, endgültig löschen (mehrere Lose eines Vertrags), verschmelzen und einem anderen Vertrag
// zuordnen (Korrektur oder Weiterverpachten zum Datum). Jede Aktion zeigt vorher die Folgen und verlangt einen Grund.
// Adressen: /vertraege/{nr}/pachtflaechen-aktion/{aktion}/{ids} und /vertraege/{nr}/pachtflaeche/{id}/vertrag
import { useEffect, useState, type FormEvent, type ReactNode } from 'react';
import { api } from '../anmeldung';
import { betrag, datum, zahl } from '../format';
import { BegruendungFehler, schreiben } from '../bearbeiten/schreiben';
import { Schliessen, Warnung } from '../symbole';
import { PflichtHinweis } from '../bearbeiten/pflicht';

export type StatusAktion = 'beenden' | 'reaktivieren' | 'loeschen';
export const AKTION_TITEL: Record<StatusAktion | 'verschmelzen', { titel: string; knopf: string; erklaerung: string }> = {
  beenden: { titel: 'Pachtflächen beenden', knopf: 'Beenden',
    erklaerung: 'Die Lose bleiben erhalten, zählen aber zum Datum nirgends mehr mit. Die Fläche ist danach unverpachtet.' },
  reaktivieren: { titel: 'Pachtflächen wieder aktivieren', knopf: 'Wieder aktivieren',
    erklaerung: 'Beendete Lose zählen wieder mit.' },
  loeschen: { titel: 'Pachtflächen endgültig löschen', knopf: 'Endgültig löschen',
    erklaerung: 'Nur für Fehleingaben: Die Lose verschwinden. Umriss und Grund bleiben im Protokoll des Vertrags.' },
  verschmelzen: { titel: 'Pachtlose verschmelzen', knopf: 'Verschmelzen',
    erklaerung: 'Aus aneinandergrenzenden Losen desselben Vertrags wird eines. Es behält Nutzungsart, Preis und Auflagen '
      + 'des führenden Loses; die anderen werden gelöscht.' },
};

type Los = { pacht_flaeche_id: number; los_bezeichnung: string; flaeche_gis_m2: number; pachtzins_berechnet_eur: number;
  aktiv: boolean; beendet_am: string | null };
type StatusVorschau = { lose: Los[]; vertrag: { vertragsnummer: string; pachtzins_pauschal_eur: number | null };
  pachtzins_berechnet: boolean; pauschal: boolean; betrag_bezeichnung: string; flaeche_vorher_m2: number;
  flaeche_nachher_m2: number; pacht_lose_vorher_eur: number; pacht_lose_nachher_eur: number; keine_aktive_mehr: boolean };
type VerschmelzenVorschau = { lose: { id: number; los_bezeichnung: string; nutzungsart: string | null;
  flaeche_gis_m2: number; preis_pro_einheit_eur: number }[]; flaeche_m2: number; flurstuecke: string[] };

const heute = () => new Date().toISOString().slice(0, 10);

/** Rahmen: Kopf, Fehler, Grund (Pflicht), Knöpfe. */
function Rahmen({ titel, untertitel, kinder, grund, setGrund, fehler, laeuft, knopf, gefaehrlich, abbrechen, absenden,
  bereit = true }: { titel: string; untertitel: string; kinder: ReactNode; grund: string; setGrund: (s: string) => void;
  fehler: string; laeuft: boolean; knopf: string; gefaehrlich?: boolean; abbrechen: () => void;
  absenden: () => void; bereit?: boolean }) {
  useEffect(() => { document.title = `${titel} – Pachtverwaltung`; }, [titel]);
  const senden = (e: FormEvent) => { e.preventDefault(); absenden(); };
  return (
    <section className="detail bearbeitung aktion-seite" aria-labelledby="aktion-titel">
      <div className="detail-kopf">
        <div><h1 id="aktion-titel">{titel}</h1><p className="leise">{untertitel}</p></div>
        <button type="button" className="leise-knopf" onClick={abbrechen} aria-label={`${knopf} abbrechen`}><Schliessen /></button>
      </div>
      <PflichtHinweis />
      <form onSubmit={senden} noValidate>
        {kinder}
        <div className="begruendung pflicht">
          <label htmlFor="begruendung">Grund *</label>
          <textarea id="begruendung" rows={2} value={grund} onChange={(e) => setGrund(e.target.value)} aria-required />
        </div>
        {fehler && <p className="warnung" role="alert">{fehler}</p>}
        <div className="knoepfe">
          <button type="submit" className={gefaehrlich ? 'haupt-knopf gefahr' : 'haupt-knopf'} disabled={laeuft || !bereit}>
            {laeuft ? 'Läuft …' : knopf}</button>
          <button type="button" className="leise-knopf" onClick={abbrechen}>Abbrechen</button>
        </div>
      </form>
    </section>
  );
}

function grundPruefen(grund: string, setFehler: (s: string) => void): boolean {
  if (grund.trim()) return true;
  setFehler('Bitte einen Grund angeben.');
  document.getElementById('begruendung')?.focus();
  return false;
}

function fehlerText(e: unknown): string {
  return e instanceof BegruendungFehler ? 'Bitte einen Grund angeben.' : (e as Error).message;
}

/** Betrag am Vertrag: leer = unverändert, ohne Pachtzinsberechnung 0 = keine Angabe. */
export function BetragFeld({ id, bezeichnung, bisher, wert, setze, berechnet }: { id: string; bezeichnung: string;
  bisher: number | null; wert: string; setze: (s: string) => void; berechnet: boolean }) {
  return (
    <div className="feld">
      <label htmlFor={id}>Neue {bezeichnung} (€)</label>
      <input id={id} inputMode="decimal" value={wert} onChange={(e) => setze(e.target.value)} aria-describedby={`${id}-h`} />
      <p id={`${id}-h`} className="leise">bisher {bisher === null ? 'keine Angabe' : betrag(bisher)}
        {berechnet ? '' : ' – 0 bedeutet „keine Angabe“'}; leer lassen = unverändert</p>
    </div>
  );
}
export const alsZahl = (s: string) => (s.trim() === '' ? null : Number(s.replace(/\./g, '').replace(',', '.')));

export function PachtflaechenStatus({ mandant, nummer, aktion, ids, fertig, abbrechen }: { mandant: string;
  nummer: string; aktion: StatusAktion; ids: number[]; fertig: () => void; abbrechen: () => void }) {
  const t = AKTION_TITEL[aktion];
  const [v, setV] = useState<StatusVorschau | null>(null);
  const [beendetAm, setBeendetAm] = useState(heute());
  const [pacht, setPacht] = useState('');
  const [grund, setGrund] = useState('');
  const [fehler, setFehler] = useState('');
  const [laeuft, setLaeuft] = useState(false);
  useEffect(() => {
    api<StatusVorschau>(mandant, '/pachtflaechen/status/vorschau', { method: 'POST', body: JSON.stringify({ ids, aktion }) })
      .then(setV).catch((e: Error) => setFehler(e.message));
  }, [mandant, aktion, ids.join(',')]);  // eslint-disable-line react-hooks/exhaustive-deps

  const absenden = async () => {
    if (!grundPruefen(grund, setFehler)) return;
    const neu = v?.pauschal ? alsZahl(pacht) : null;
    if (neu !== null && (Number.isNaN(neu) || neu < 0)) { setFehler('Der Betrag muss eine Zahl ab 0 sein.'); return; }
    setLaeuft(true);
    setFehler('');
    try {
      await schreiben(mandant, '/pachtflaechen/status', 'POST', { ids, aktion,
        ...(aktion === 'beenden' ? { beendet_am: beendetAm } : {}), ...(neu !== null ? { neue_pauschalpacht: neu } : {}) },
      { grund });
      fertig();
    } catch (e) { setFehler(fehlerText(e)); } finally { setLaeuft(false); }
  };

  return (
    <Rahmen titel={t.titel} untertitel={`Vertrag ${nummer}`} knopf={t.knopf} gefaehrlich={aktion === 'loeschen'}
      grund={grund} setGrund={setGrund} fehler={fehler} laeuft={laeuft} abbrechen={abbrechen} absenden={absenden}
      bereit={Boolean(v)} kinder={v && (
        <>
          <p>{t.erklaerung}</p>
          <table className="tabelle klein" aria-label="Betroffene Lose">
            <thead><tr><th scope="col">Los</th><th scope="col" className="rechts">Fläche</th>
              <th scope="col" className="rechts">Pachtzins</th><th scope="col">Stand</th></tr></thead>
            <tbody>{v.lose.map((lo) => (
              <tr key={lo.pacht_flaeche_id}><td>{lo.los_bezeichnung}</td><td className="rechts">{zahl(lo.flaeche_gis_m2, 0)} m²</td>
                <td className="rechts">{betrag(lo.pachtzins_berechnet_eur)}</td>
                <td>{lo.aktiv ? 'aktiv' : `beendet ${datum(lo.beendet_am)}`}</td></tr>))}</tbody>
          </table>
          <dl className="felder abstand">
            <dt>Fläche des Vertrags</dt><dd>{zahl(v.flaeche_vorher_m2, 0)} m² → {zahl(v.flaeche_nachher_m2, 0)} m²</dd>
            {v.pachtzins_berechnet && <><dt>Pachtzins der Lose</dt>
              <dd>{betrag(v.pacht_lose_vorher_eur)} → {betrag(v.pacht_lose_nachher_eur)}</dd></>}
          </dl>
          {v.keine_aktive_mehr && (
            <p className="hinweis" role="status"><Warnung /> Der Vertrag hat danach keine aktive Pachtfläche mehr.</p>)}
          <div className="formular">
            {aktion === 'beenden' && (
              <div className="feld"><label htmlFor="beendet-am">Beendet zum *</label>
                <input id="beendet-am" type="date" value={beendetAm} onChange={(e) => setBeendetAm(e.target.value)} /></div>)}
            {v.pauschal && (
              <BetragFeld id="neue-pacht" bezeichnung={v.betrag_bezeichnung} bisher={v.vertrag.pachtzins_pauschal_eur}
                wert={pacht} setze={setPacht} berechnet={v.pachtzins_berechnet} />)}
          </div>
        </>)} />
  );
}

export function PachtflaechenVerschmelzen({ mandant, nummer, ids, fertig, abbrechen }: { mandant: string; nummer: string;
  ids: number[]; fertig: () => void; abbrechen: () => void }) {
  const t = AKTION_TITEL.verschmelzen;
  const [v, setV] = useState<VerschmelzenVorschau | null>(null);
  const [fuehrend, setFuehrend] = useState<number | null>(null);
  const [name, setName] = useState('');
  const [grund, setGrund] = useState('');
  const [fehler, setFehler] = useState('');
  const [laeuft, setLaeuft] = useState(false);
  useEffect(() => {
    api<VerschmelzenVorschau>(mandant, '/pachtflaechen/verschmelzen/vorschau', { method: 'POST', body: JSON.stringify({ ids }) })
      .then((x) => { setV(x); setFuehrend(x.lose[0].id); setName(x.lose[0].los_bezeichnung); })
      .catch((e: Error) => setFehler(e.message));
  }, [mandant, ids.join(',')]);  // eslint-disable-line react-hooks/exhaustive-deps

  const absenden = async () => {
    if (!grundPruefen(grund, setFehler) || !fuehrend) return;
    setLaeuft(true);
    setFehler('');
    try {
      await schreiben(mandant, '/pachtflaechen/verschmelzen', 'POST', { ids, fuehrend_id: fuehrend,
        los_bezeichnung: name }, { grund });
      fertig();
    } catch (e) { setFehler(fehlerText(e)); } finally { setLaeuft(false); }
  };

  return (
    <Rahmen titel={t.titel} untertitel={`Vertrag ${nummer}`} knopf={t.knopf} grund={grund} setGrund={setGrund}
      fehler={fehler} laeuft={laeuft} abbrechen={abbrechen} absenden={absenden} bereit={Boolean(v)} kinder={v && (
        <>
          <p>{t.erklaerung}</p>
          <fieldset className="teile">
            <legend>Führendes Los</legend>
            {v.lose.map((lo) => (
              <label key={lo.id}><input type="radio" name="fuehrend" checked={fuehrend === lo.id}
                onChange={() => { setFuehrend(lo.id); setName(lo.los_bezeichnung); }} />
                {' '}{lo.los_bezeichnung} – {zahl(lo.flaeche_gis_m2, 0)} m², {lo.nutzungsart ?? ''},
                {' '}{zahl(lo.preis_pro_einheit_eur, 2)} €/ha</label>))}
          </fieldset>
          <div className="formular">
            <div className="feld breit"><label htmlFor="v-name">Bezeichnung des Loses danach *</label>
              <input id="v-name" value={name} maxLength={100} onChange={(e) => setName(e.target.value)} /></div>
          </div>
          <p>Fläche danach: {zahl(v.flaeche_m2, 0)} m² auf {v.flurstuecke.length} Flurstück(en).</p>
        </>)} />
  );
}

type Wechsel = { los: { los_bezeichnung: string; vertragsnummer: string; flaeche_gis_m2: number };
  pachtzins_berechnet: boolean; betrag_bezeichnung: string;
  vertraege: { vertragsnummer: string; paechter_name: string | null; pachtzins_pauschal_eur: number | null;
    jahrespacht_eur: number | null; anpassbar: boolean }[] };
type VertragTreffer = { vertragsnummer: string; paechter_name: string | null; status: string };

export function PachtflaecheUmhaengen({ mandant, nummer, id, fertig, abbrechen }: { mandant: string; nummer: string;
  id: number; fertig: (ziel: string) => void; abbrechen: () => void }) {
  const [suche, setSuche] = useState('');
  const [treffer, setTreffer] = useState<VertragTreffer[]>([]);
  const [ziel, setZiel] = useState('');
  const [w, setW] = useState<Wechsel | null>(null);
  const [art, setArt] = useState<'weiter' | 'korrektur'>('weiter');
  const [zum, setZum] = useState(heute());
  const [betraege, setBetraege] = useState<Record<string, string>>({});
  const [grund, setGrund] = useState('');
  const [fehler, setFehler] = useState('');
  const [laeuft, setLaeuft] = useState(false);
  useEffect(() => {
    const t = window.setTimeout(() => {
      api<{ eintraege: VertragTreffer[] }>(mandant, `/vertraege?${new URLSearchParams({ suche: suche.trim(), groesse: '20' })}`)
        .then((r) => setTreffer(r.eintraege.filter((x) => x.vertragsnummer !== nummer))).catch(() => undefined);
    }, 250);
    return () => window.clearTimeout(t);
  }, [mandant, suche, nummer]);
  useEffect(() => {
    if (!ziel) { setW(null); return; }
    api<Wechsel>(mandant, `/pachtflaechen/${id}/vertrag-wechsel?ziel=${encodeURIComponent(ziel)}`)
      .then((x) => { setW(x); setFehler(''); setBetraege({}); })
      .catch((e: Error) => { setW(null); setFehler(e.message); });
  }, [mandant, id, ziel]);

  const absenden = async () => {
    if (!ziel) { setFehler('Bitte den neuen Vertrag wählen.'); return; }
    if (!grundPruefen(grund, setFehler)) return;
    const pachtNeu: Record<string, number> = {};
    for (const [nr, s] of Object.entries(betraege)) {
      const z = alsZahl(s);
      if (z === null) continue;
      if (Number.isNaN(z) || z < 0) { setFehler('Der Betrag muss eine Zahl ab 0 sein.'); return; }
      pachtNeu[nr] = z;
    }
    setLaeuft(true);
    setFehler('');
    try {
      await schreiben(mandant, `/pachtflaechen/${id}/vertrag-wechsel`, 'POST', { ziel,
        ...(art === 'weiter' ? { weiterverpachten_zum: zum } : {}), pacht_neu: pachtNeu }, { grund });
      fertig(ziel);
    } catch (e) { setFehler(fehlerText(e)); } finally { setLaeuft(false); }
  };

  return (
    <Rahmen titel="Anderem Vertrag zuordnen" untertitel={w ? `${w.los.los_bezeichnung} · bisher Vertrag ${nummer}` : `bisher Vertrag ${nummer}`}
      knopf="Zuordnen" grund={grund} setGrund={setGrund} fehler={fehler} laeuft={laeuft} abbrechen={abbrechen}
      absenden={absenden} kinder={(
        <>
          <div className="formular">
            <div className="feld"><label htmlFor="z-suche">Vertrag suchen</label>
              <input id="z-suche" type="search" value={suche} onChange={(e) => setSuche(e.target.value)}
                placeholder="Nummer oder Pächter" /></div>
            <div className="feld"><label htmlFor="z-vertrag">Neuer Vertrag *</label>
              <select id="z-vertrag" value={ziel} onChange={(e) => setZiel(e.target.value)}>
                <option value="">– bitte wählen –</option>
                {treffer.map((x) => <option key={x.vertragsnummer} value={x.vertragsnummer}>
                  {x.vertragsnummer} – {x.paechter_name ?? ''}</option>)}
              </select></div>
          </div>
          <fieldset className="teile">
            <legend>Art</legend>
            <label><input type="radio" name="art" checked={art === 'weiter'} onChange={() => setArt('weiter')} />
              {' '}Weiterverpachten zum Datum – im bisherigen Vertrag beendet, im neuen als neues Los</label>
            {art === 'weiter' && (
              <div className="feld eingerueckt"><label htmlFor="z-datum">Weiterverpachtet zum *</label>
                <input id="z-datum" type="date" value={zum} onChange={(e) => setZum(e.target.value)} /></div>)}
            <label><input type="radio" name="art" checked={art === 'korrektur'} onChange={() => setArt('korrektur')} />
              {' '}Fehlzuordnung korrigieren – das Los gehört schon immer zum neuen Vertrag</label>
          </fieldset>
          {w && w.vertraege.some((x) => x.anpassbar) && (
            <div className="formular">
              {w.vertraege.filter((x) => x.anpassbar).map((x) => (
                <BetragFeld key={x.vertragsnummer} id={`betrag-${x.vertragsnummer}`}
                  bezeichnung={`${w.betrag_bezeichnung} ${x.vertragsnummer}`} bisher={x.pachtzins_pauschal_eur}
                  wert={betraege[x.vertragsnummer] ?? ''} berechnet={w.pachtzins_berechnet}
                  setze={(s) => setBetraege((b) => ({ ...b, [x.vertragsnummer]: s }))} />))}
            </div>)}
        </>)} />
  );
}
