// Pächter anlegen und entfernen (Phase 2.2, #303): Formular „Neuer Pächter“ mit Nummernvorschlag und
// Doubletten-Hinweis; Deaktivieren, Reaktivieren, Löschen – auch mehrere – mit Anzeige der Bezüge vorher (#259).
import { useEffect, useRef, useState, type FormEvent } from 'react';
import { api } from '../anmeldung';
import { Feld } from '../bearbeiten/Bearbeitung';
import { BegruendungFehler, schreiben, type Werte } from '../bearbeiten/schreiben';
import { Fehleruebersicht, MitFeldfehlern, useFeldpruefung, type Feldfehler } from '../bearbeiten/feldfehler';
import { useUngespeichert, verwerfenErlaubt } from '../ungespeichert';
import { Schliessen } from '../symbole';
import { PflichtHinweis } from '../bearbeiten/pflicht';

/** Prüfung vor dem Anlegen – Fehler je Feld (#359). */
function pruefePaechter(w: Werte): Feldfehler {
  return { nachname_oder_firma: String(w.nachname_oder_firma ?? '').trim() ? '' : 'Bitte Name bzw. Firma angeben.',
    partei_nr: String(w.partei_nr ?? '').trim() ? '' : 'Bitte eine Pächternummer angeben.' };
}

type Aehnlich = { id: number; name: string; partei_nr: string; ort: string | null; aktiv: boolean;
  aehnlichkeit: number; gruende: string[] };

export function NeuerPaechter({ mandant, bank, angelegt, abbrechen, oeffne }: { mandant: string; bank: boolean;
  angelegt: (id: number) => void; abbrechen: () => void; oeffne: (id: number) => void }) {
  const [werte, setWerte] = useState<Werte>({ rolle: 'PAECHTER' });
  const [rollen, setRollen] = useState<{ code: string; titel: string }[]>([]);
  const [aehnliche, setAehnliche] = useState<Aehnlich[] | null>(null);
  const [grund, setGrund] = useState('');
  const [grundPflicht, setGrundPflicht] = useState('');
  const [fehler, setFehler] = useState('');
  const [laeuft, setLaeuft] = useState(false);
  const formular = useRef<HTMLFormElement>(null);
  const [beruehrt, setBeruehrt] = useState(false);
  const pruefung = useFeldpruefung(pruefePaechter, werte);
  const freigeben = useUngespeichert(beruehrt);
  const setze = (f: string, w: unknown) => { setWerte((x) => ({ ...x, [f]: w })); setAehnliche(null); setBeruehrt(true); };
  const schliessen = () => { if (verwerfenErlaubt(beruehrt)) { freigeben(); abbrechen(); } };

  useEffect(() => {
    api<{ partei_nr: string; rollen: { code: string; titel: string }[] }>(mandant, '/paechter-neu')
      .then((v) => { setRollen(v.rollen); setWerte((x) => ({ partei_nr: v.partei_nr, ...x })); })
      .catch((e: Error) => setFehler(e.message));
    window.setTimeout(() => formular.current?.querySelector<HTMLElement>('#feld-nachname_oder_firma')?.focus());
  }, [mandant]);

  const speichern = async (ev: FormEvent) => {
    ev.preventDefault();
    setFehler('');
    if (!pruefung.pruefe()) return;
    setLaeuft(true);
    try {
      // erst nach möglichen Doubletten fragen; bestätigt die Person, wird angelegt
      if (aehnliche === null) {
        const r = await api<{ aehnliche: Aehnlich[] }>(mandant, '/paechter-pruefen',
          { method: 'POST', body: JSON.stringify({ daten: werte }) });
        if (r.aehnliche.length) { setAehnliche(r.aehnliche); return; }
      }
      const r = await schreiben<{ id: number }>(mandant, '/paechter', 'POST', { daten: werte }, { grund });
      freigeben();
      angelegt(r.id);
    } catch (e) {
      if (e instanceof BegruendungFehler) setGrundPflicht(e.message);
      else setFehler((e as Error).message);
    } finally {
      setLaeuft(false);
    }
  };

  return (
    <section className="detail bearbeitung" aria-label="Neuer Pächter">
      <div className="detail-kopf">
        <div><h2>Neuer Pächter</h2></div>
        <button type="button" className="leise-knopf" onClick={schliessen} aria-label="Anlegen abbrechen"><Schliessen /></button>
      </div>
      <PflichtHinweis />
      <form ref={formular} onSubmit={speichern} noValidate>
        <Fehleruebersicht fehler={pruefung.fehler} verweis={pruefung.uebersicht} />
        <MitFeldfehlern fehler={pruefung.fehler}>
        <div className="formular">
          <Feld name="partei_nr" titel="Pächternummer" werte={werte} setze={setze} pflicht />
          <div className="feld">
            <label htmlFor="feld-rolle">Rolle</label>
            <select id="feld-rolle" value={String(werte.rolle ?? 'PAECHTER')} onChange={(e) => setze('rolle', e.target.value)}>
              {rollen.map((r) => <option key={r.code} value={r.code}>{r.titel}</option>)}
            </select>
          </div>
          <Feld name="anrede" titel="Anrede" werte={werte} setze={setze} />
          <Feld name="nachname_oder_firma" titel="Name bzw. Firma" werte={werte} setze={setze} pflicht breit />
          <Feld name="vorname" titel="Vorname" werte={werte} setze={setze} />
          <Feld name="strasse_hausnr" titel="Straße und Hausnummer" werte={werte} setze={setze} breit />
          <Feld name="plz" titel="PLZ" werte={werte} setze={setze} />
          <Feld name="ort" titel="Ort" werte={werte} setze={setze} />
          <Feld name="telefon" titel="Telefon" werte={werte} setze={setze} typ="tel" />
          <Feld name="email" titel="E-Mail" werte={werte} setze={setze} typ="email" />
          <Feld name="betriebsnummer_lw" titel="Betriebsnummer" werte={werte} setze={setze} />
          {bank && <>
            <Feld name="iban" titel="IBAN" werte={werte} setze={setze} breit />
            <Feld name="kassenzeichen_hkr" titel="Kassenzeichen" werte={werte} setze={setze} />
          </>}
        </div>
        </MitFeldfehlern>
        {aehnliche && aehnliche.length > 0 && (
          <div className="hinweise doubletten" role="alert">
            <p><strong>Gibt es diesen Pächter schon?</strong> Ähnliche Einträge:</p>
            <ul>{aehnliche.map((a) => (
              <li key={a.id}><button type="button" className="verweis-knopf" onClick={() => oeffne(a.id)}>
                {a.name}</button> ({a.partei_nr}{a.ort ? `, ${a.ort}` : ''}{a.aktiv ? '' : ', inaktiv'}) –{' '}
                {Math.round(a.aehnlichkeit * 100)} %: {a.gruende.join(', ')}</li>))}</ul>
            <p>Wenn es ein anderer Pächter ist: <strong>Trotzdem anlegen</strong>.</p>
          </div>
        )}
        <div className={`begruendung${grundPflicht ? ' pflicht' : ''}`}>
          <label htmlFor="begruendung">Begründung{grundPflicht ? ' (vorgeschrieben)' : ' (optional)'}</label>
          {grundPflicht && <p className="hinweis">{grundPflicht}</p>}
          <textarea id="begruendung" rows={2} value={grund} onChange={(e) => setGrund(e.target.value)} />
        </div>
        {fehler && <p className="warnung" role="alert">{fehler}</p>}
        <div className="knoepfe">
          <button type="submit" className="haupt-knopf" disabled={laeuft}>
            {laeuft ? 'Prüft …' : aehnliche?.length ? 'Trotzdem anlegen' : 'Anlegen'}</button>
          <button type="button" className="leise-knopf" onClick={schliessen}>Abbrechen</button>
        </div>
      </form>
    </section>
  );
}

type Bezug = { id: number; name: string; partei_nr: string | null; aktiv: boolean; vertraege: string[];
  bewirtschafter: string[]; aufgaben: string[] };
export type Entfernen = 'deaktivieren' | 'reaktivieren' | 'loeschen';
const TEXT: Record<Entfernen, { titel: string; knopf: string; erklaerung: string }> = {
  deaktivieren: { titel: 'Pächter deaktivieren', knopf: 'deaktivieren',
    erklaerung: 'Deaktivierte Pächter erscheinen nur noch im Filter „inaktive“ und lassen sich jederzeit reaktivieren.' },
  reaktivieren: { titel: 'Pächter reaktivieren', knopf: 'reaktivieren', erklaerung: 'Die Pächter werden wieder aktiv.' },
  loeschen: { titel: 'Pächter löschen', knopf: 'löschen',
    erklaerung: 'Gelöscht wird endgültig. Der Vorgang des Pächters bleibt mit allen Angaben erhalten und wird mit der '
      + 'Begründung abgeschlossen. Bewirtschafter-Angaben werden geleert, Einträge in Aufgabenlisten entfallen mit '
      + 'einer Notiz an der Aufgabe.' },
};

export function PaechterEntfernen({ mandant, aktion, ids, fertig, abbrechen }: { mandant: string; aktion: Entfernen;
  ids: number[]; fertig: (meldung: string) => void; abbrechen: () => void }) {
  const [bezuege, setBezuege] = useState<Bezug[] | null>(null);
  const [grund, setGrund] = useState('');
  const [grundPflicht, setGrundPflicht] = useState('');
  const [fehler, setFehler] = useState('');
  const [laeuft, setLaeuft] = useState(false);
  const t = TEXT[aktion];

  useEffect(() => {
    api<Bezug[]>(mandant, '/paechter-bezuege', { method: 'POST', body: JSON.stringify({ ids }) })
      .then(setBezuege).catch((e: Error) => setFehler(e.message));
  }, [mandant, ids]);

  // Pächter mit Vertrag bleiben; beim Reaktivieren nur die inaktiven
  const betroffen = (bezuege ?? []).filter((b) => (aktion === 'reaktivieren' ? !b.aktiv : !b.vertraege.length));
  const bleiben = (bezuege ?? []).filter((b) => !betroffen.includes(b));

  const ausfuehren = async () => {
    if (grundPflicht && !grund.trim()) { setFehler('Bitte eine Begründung angeben.'); return; }
    setLaeuft(true);
    setFehler('');
    try {
      await schreiben(mandant, `/paechter-entfernen/${aktion}`, 'POST', { ids: betroffen.map((b) => b.id) }, { grund });
      fertig(`${betroffen.length} Pächter ${aktion === 'loeschen' ? 'gelöscht' : aktion === 'deaktivieren'
        ? 'deaktiviert' : 'reaktiviert'}.`);
    } catch (e) {
      if (e instanceof BegruendungFehler) {
        setGrundPflicht(e.message);
        window.setTimeout(() => document.getElementById('begruendung-entfernen')?.focus());
      } else setFehler((e as Error).message);
    } finally {
      setLaeuft(false);
    }
  };

  return (
    <section className="detail bearbeitung" aria-label={t.titel}>
      <div className="detail-kopf">
        <div><h2>{t.titel}</h2><p className="leise">{t.erklaerung}</p></div>
        <button type="button" className="leise-knopf" onClick={abbrechen} aria-label="Schließen"><Schliessen /></button>
      </div>
      <PflichtHinweis />
      {!bezuege && !fehler && <p className="leise">prüft Bezüge …</p>}
      {bezuege && (
        <>
          <h3>{betroffen.length ? `${betroffen.length} Pächter ${t.knopf}` : 'Keiner der gewählten Pächter kann ' + t.knopf + ' werden.'}</h3>
          {betroffen.length > 0 && (
            <table className="tabelle klein statisch" aria-label="Betroffene Pächter">
              <thead><tr><th scope="col">Pächter</th><th scope="col">Bezüge</th></tr></thead>
              <tbody>{betroffen.map((b) => (
                <tr key={b.id}><td>{b.name} <span className="leise">{b.partei_nr}</span></td>
                  <td>{[b.bewirtschafter.length && `Bewirtschafter: ${b.bewirtschafter.join(', ')}`,
                    b.aufgaben.length && `Aufgabenlisten: ${b.aufgaben.join(', ')}`].filter(Boolean).join(' · ') || '–'}</td></tr>))}</tbody>
            </table>
          )}
          {bleiben.length > 0 && aktion !== 'reaktivieren' && (
            <div className="hinweise"><strong>Bleiben bestehen</strong> (noch Verträgen zugeordnet):
              <ul>{bleiben.map((b) => <li key={b.id}>{b.name}: {b.vertraege.join(', ')}</li>)}</ul></div>
          )}
          {betroffen.length > 0 && (
            <div className={`begruendung${grundPflicht ? ' pflicht' : ''}`}>
              <label htmlFor="begruendung-entfernen">Begründung{grundPflicht ? ' (vorgeschrieben)' : ' (optional)'}</label>
              {grundPflicht && <p className="hinweis">{grundPflicht}</p>}
              <textarea id="begruendung-entfernen" rows={2} value={grund} onChange={(e) => setGrund(e.target.value)} />
            </div>
          )}
        </>
      )}
      {fehler && <p className="warnung" role="alert">{fehler}</p>}
      <div className="knoepfe">
        {betroffen.length > 0 && (
          <button type="button" className={`haupt-knopf${aktion === 'loeschen' ? ' gefahr' : ''}`} onClick={ausfuehren}
            disabled={laeuft}>{laeuft ? 'Läuft …' : `${betroffen.length} Pächter ${t.knopf}`}</button>)}
        <button type="button" className="leise-knopf" onClick={abbrechen}>Abbrechen</button>
      </div>
    </section>
  );
}
