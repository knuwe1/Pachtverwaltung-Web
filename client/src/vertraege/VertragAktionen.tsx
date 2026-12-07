// Verträge kopieren, vervielfältigen, zusammenführen (Phase 2.5, #306) – Seitenbereiche aus dem Vertragsdetail.
// Adressen: …/vertraege/{nummer}/kopieren, …/{nummer}/zusammenfuehren
import { useEffect, useState } from 'react';
import { api } from '../anmeldung';
import { datum, zahl } from '../format';
import { BegruendungFehler, schreiben } from '../bearbeiten/schreiben';
import { STATUS_TEXT } from './VertraegeBereich';
import { Laedt } from '../zustand';
import { allePaechter } from '../paechter/auswahl';
import { Schliessen } from '../symbole';
import { PflichtHinweis } from '../bearbeiten/pflicht';

type PaechterKurz = { id: number; name: string; partei_nr: string };
type Vorgaben = { ursprung: { vertragsnummer: string; paechter_id: number; paechter_name: string;
  pachtbeginn: string | null; lose: number; hat_vertragstext: boolean };
  felder: { code: string; titel: string; hinweis: string; gewaehlt: boolean }[];
  flaechen: { code: string; titel: string }[]; status: string[];
  dokumente: { code: string; bezeichnung: string; anzahl: number }[]; nummern: string[]; max: number };

function usePaechter(mandant: string) {
  const [liste, setListe] = useState<PaechterKurz[]>([]);
  useEffect(() => {
    allePaechter(mandant, 'aktiv').then(setListe).catch(() => undefined);  // Auswahl optional, Fehler zeigt das Speichern
  }, [mandant]);
  return liste;
}

export function Begruendung({ wert, setze, pflicht }: { wert: string; setze: (s: string) => void; pflicht: string }) {
  return (
    <div className={`begruendung${pflicht ? ' pflicht' : ''}`}>
      <label htmlFor="grund-aktion">Begründung{pflicht ? ' (vorgeschrieben)' : ' (optional)'}</label>
      {pflicht && <p className="hinweis">{pflicht}</p>}
      <textarea id="grund-aktion" rows={2} value={wert} onChange={(e) => setze(e.target.value)} aria-required={Boolean(pflicht)} />
    </div>
  );
}

export function VertragKopieren({ mandant, nummer, fertig, abbrechen }: { mandant: string; nummer: string;
  fertig: (nummern: string[]) => void; abbrechen: () => void }) {
  const paechter = usePaechter(mandant);
  const [anzahl, setAnzahl] = useState(1);
  const [v, setV] = useState<Vorgaben | null>(null);
  const [neue, setNeue] = useState<{ vertragsnummer: string; paechter_id: number | null }[]>([]);
  const [felder, setFelder] = useState<string[]>([]);
  const [flaechen, setFlaechen] = useState('OHNE');
  const [status, setStatus] = useState('ENTWURF');
  const [beginn, setBeginn] = useState('');
  const [pruefen, setPruefen] = useState(true);
  const [dokumente, setDokumente] = useState<string[]>([]);
  const [grund, setGrund] = useState('');
  const [grundPflicht, setGrundPflicht] = useState('');
  const [fehler, setFehler] = useState('');
  const [laeuft, setLaeuft] = useState(false);
  const mehrere = anzahl > 1;

  useEffect(() => {
    // Antworten können sich überholen (Anzahl 2, dann 3): nur die zur aktuellen Anzahl übernehmen (Web #1)
    let aktuell = true;
    api<Vorgaben>(mandant, `/vertrag-kopie?${new URLSearchParams({ nummer, anzahl: String(anzahl) })}`).then((x) => {
      if (!aktuell) return;
      setV(x);
      setNeue((alt) => x.nummern.map((n, i) => ({ vertragsnummer: alt[i]?.vertragsnummer ?? n,
        paechter_id: alt[i]?.paechter_id ?? (i === 0 ? x.ursprung.paechter_id : null) })));
      setFelder((alt) => (alt.length ? alt : x.felder.filter((f) => f.gewaehlt).map((f) => f.code)));
    }).catch((e: Error) => { if (aktuell) setFehler(e.message); });
    return () => { aktuell = false; };
  }, [mandant, nummer, anzahl]);

  if (!v) return <section className="detail">{fehler ? <p className="warnung" role="alert">{fehler}</p> : <Laedt />}</section>;
  const umhaengen = !mehrere && flaechen === 'UMGEHAENGT';
  const beginnNoetig = umhaengen || !felder.includes('laufzeit');
  const umschalten = (liste: string[], code: string) => (liste.includes(code) ? liste.filter((x) => x !== code) : [...liste, code]);

  const ausfuehren = async () => {
    if (neue.some((n) => !n.vertragsnummer.trim() || !n.paechter_id)) {
      setFehler('Bitte für jeden neuen Vertrag Nummer und Pächter angeben.');
      return;
    }
    if (umhaengen && !beginn) { setFehler('Bitte den Tag des Wechsels angeben.'); return; }
    setLaeuft(true);
    setFehler('');
    try {
      const r = await schreiben<{ vertragsnummern: string[] }>(mandant, '/vertrag-kopie', 'POST', {
        nummer, neue, felder, flaechen: mehrere ? 'OHNE' : flaechen, status, pachtbeginn: beginn || null, pruefen,
        dokument_arten: mehrere ? [] : dokumente }, { grund });
      fertig(r.vertragsnummern);
    } catch (e) {
      if (e instanceof BegruendungFehler) {
        setGrundPflicht(e.message);
        window.setTimeout(() => document.getElementById('grund-aktion')?.focus());
      } else setFehler((e as Error).message);
    } finally {
      setLaeuft(false);
    }
  };

  return (
    <section className="detail bearbeitung" aria-label={`Vertrag ${nummer} kopieren`}>
      <div className="detail-kopf">
        <div><h2>{nummer} kopieren</h2>
          <p className="leise">{v.ursprung.paechter_name} · {v.ursprung.lose} Pachtlos(e)</p></div>
        <button type="button" className="leise-knopf" onClick={abbrechen} aria-label="Schließen"><Schliessen /></button>
      </div>
      <PflichtHinweis />
      <fieldset className="ziel-wahl">
        <legend>Was soll entstehen?</legend>
        <label><input type="radio" name="art" checked={!mehrere} onChange={() => setAnzahl(1)} /> ein neuer Vertrag (Kopie,
          z. B. Folgevertrag)</label>
        <label><input type="radio" name="art" checked={mehrere} onChange={() => setAnzahl(Math.max(2, anzahl))} /> mehrere
          neue Verträge (Vervielfältigung, ohne Pachtflächen)</label>
        {mehrere && (
          <label className="feld-inline">Anzahl{' '}
            <input type="number" min={2} max={v.max} value={anzahl} aria-label="Anzahl neuer Verträge"
              onChange={(e) => setAnzahl(Math.max(2, Math.min(v.max, Number(e.target.value) || 2)))} /></label>)}
      </fieldset>
      <div className="tabelle-rahmen">
        <table className="tabelle klein statisch" aria-label="Neue Verträge">
          <thead><tr><th scope="col">Vertragsnummer</th><th scope="col">Pächter</th></tr></thead>
          <tbody>{neue.map((n, i) => (
            <tr key={i}>
              <td><input aria-label={`Vertragsnummer ${i + 1}`} value={n.vertragsnummer}
                onChange={(e) => setNeue(neue.map((x, j) => (j === i ? { ...x, vertragsnummer: e.target.value } : x)))} /></td>
              <td><select aria-label={`Pächter ${i + 1}`} value={n.paechter_id ?? ''}
                onChange={(e) => setNeue(neue.map((x, j) => (j === i ? { ...x, paechter_id: Number(e.target.value) || null } : x)))}>
                <option value="">bitte wählen</option>
                {paechter.map((p) => <option key={p.id} value={p.id}>{p.name} ({p.partei_nr})</option>)}
              </select></td>
            </tr>))}</tbody>
        </table>
      </div>
      {!mehrere && (
        <fieldset className="ziel-wahl">
          <legend>Pachtflächen</legend>
          {v.flaechen.map((f) => (
            <label key={f.code}><input type="radio" name="flaechen" checked={flaechen === f.code}
              disabled={f.code !== 'OHNE' && !v.ursprung.lose} onChange={() => setFlaechen(f.code)} /> {f.titel}</label>))}
        </fieldset>
      )}
      <div className="formular">
        <div className="feld">
          <label htmlFor="kopie-beginn">{umhaengen ? 'Tag des Wechsels *' : 'Pachtbeginn'}</label>
          <input id="kopie-beginn" type="date" value={beginn} onChange={(e) => setBeginn(e.target.value)}
            aria-required={umhaengen} disabled={!beginnNoetig} aria-describedby="kopie-beginn-hinweis" />
          <span id="kopie-beginn-hinweis" className="feld-hinweis">{umhaengen
            ? 'die Lose des Ursprungs enden an diesem Tag, der Ursprung am Vortag'
            : beginnNoetig ? 'leer = heute' : 'wird mit der Laufzeit übernommen'}</span>
        </div>
        <div className="feld">
          <label htmlFor="kopie-status">Status</label>
          <select id="kopie-status" value={status} onChange={(e) => setStatus(e.target.value)}>
            {v.status.map((s) => <option key={s} value={s}>{STATUS_TEXT[s] ?? s}</option>)}
          </select>
        </div>
      </div>
      <fieldset className="ziel-wahl">
        <legend>Übernehmen aus {nummer}</legend>
        {v.felder.map((f) => (
          <label key={f.code} title={f.hinweis || undefined}><input type="checkbox" checked={felder.includes(f.code)}
            onChange={() => setFelder(umschalten(felder, f.code))} /> {f.titel}</label>))}
      </fieldset>
      {!mehrere && v.dokumente.length > 0 && (
        <fieldset className="ziel-wahl">
          <legend>Dokumente übertragen (wechseln mit allen Versionen zum neuen Vertrag)</legend>
          {v.dokumente.map((d) => (
            <label key={d.code}><input type="checkbox" checked={dokumente.includes(d.code)}
              onChange={() => setDokumente(umschalten(dokumente, d.code))} /> {d.bezeichnung} ({d.anzahl})</label>))}
        </fieldset>
      )}
      <label className="zeile"><input type="checkbox" checked={pruefen} onChange={(e) => setPruefen(e.target.checked)} />{' '}
        Kennzeichen „Klon – noch zu prüfen“ setzen</label>
      <Begruendung wert={grund} setze={setGrund} pflicht={grundPflicht} />
      {fehler && <p className="warnung" role="alert">{fehler}</p>}
      <div className="knoepfe">
        <button type="button" className="haupt-knopf" onClick={ausfuehren} disabled={laeuft}>
          {laeuft ? 'Läuft …' : mehrere ? `${neue.length} Verträge anlegen` : 'Kopie anlegen'}</button>
        <button type="button" className="leise-knopf" onClick={abbrechen}>Abbrechen</button>
      </div>
    </section>
  );
}

type Kandidat = { id: number; vertragsnummer: string; status: string; pachtbeginn: string | null;
  pachtende: string | null; lose: number; flaeche_m2: number; dokumente: number };

export function VertragZusammenfuehren({ mandant, nummer, fertig, abbrechen }: { mandant: string; nummer: string;
  fertig: (ziel: string, text: string) => void; abbrechen: () => void }) {
  const [kandidaten, setKandidaten] = useState<Kandidat[] | null>(null);
  const [ziel, setZiel] = useState(nummer);
  const [quellen, setQuellen] = useState<string[]>([]);
  const [pruefung, setPruefung] = useState<{ fehler: string[]; warnungen: string[];
    pauschal: { titel: string; wert: number | null }[] } | null>(null);
  const [pauschal, setPauschal] = useState(0);
  const [grund, setGrund] = useState('');
  const [grundPflicht, setGrundPflicht] = useState('');
  const [fehler, setFehler] = useState('');
  const [laeuft, setLaeuft] = useState(false);

  useEffect(() => {
    api<{ kandidaten: Kandidat[] }>(mandant, `/vertrag-zusammenfuehren?${new URLSearchParams({ nummer })}`)
      .then((r) => setKandidaten(r.kandidaten)).catch((e: Error) => setFehler(e.message));
  }, [mandant, nummer]);
  const auswahl = quellen.filter((q) => q !== ziel);
  useEffect(() => {
    setPruefung(null);
    if (!auswahl.length) return;
    api<NonNullable<typeof pruefung>>(mandant, '/vertrag-zusammenfuehren/pruefen', { method: 'POST',
      body: JSON.stringify({ ziel, quellen: auswahl }) }).then((p) => { setPruefung(p); setPauschal(0); })
      .catch((e: Error) => setFehler(e.message));
  }, [mandant, ziel, auswahl.join('|')]);  // eslint-disable-line react-hooks/exhaustive-deps

  const ausfuehren = async () => {
    setLaeuft(true);
    setFehler('');
    try {
      const r = await schreiben<{ ziel: string; geloescht: string[]; pachtflaechen: number; dokumente: number }>(
        mandant, '/vertrag-zusammenfuehren', 'POST',
        { ziel, quellen: auswahl, pauschalpacht: pruefung?.pauschal[pauschal]?.wert ?? null }, { grund });
      fertig(r.ziel, `${r.geloescht.join(', ')} in ${r.ziel} zusammengeführt: ${r.pachtflaechen} Pachtfläche(n), `
        + `${r.dokumente} Dokument(e) übernommen.`);
    } catch (e) {
      if (e instanceof BegruendungFehler) {
        setGrundPflicht(e.message);
        window.setTimeout(() => document.getElementById('grund-aktion')?.focus());
      } else setFehler((e as Error).message);
    } finally {
      setLaeuft(false);
    }
  };

  return (
    <section className="detail bearbeitung" aria-label="Verträge zusammenführen">
      <div className="detail-kopf">
        <div><h2>Verträge zusammenführen</h2>
          <p className="leise">Verträge desselben Pächters werden in einen Zielvertrag überführt; die übrigen werden
            danach gelöscht.</p></div>
        <button type="button" className="leise-knopf" onClick={abbrechen} aria-label="Schließen"><Schliessen /></button>
      </div>
      <PflichtHinweis />
      {!kandidaten && !fehler && <Laedt />}
      {kandidaten && (
        <div className="tabelle-rahmen">
          <table className="tabelle klein statisch" aria-label="Verträge des Pächters">
            <thead><tr><th scope="col">Ziel</th><th scope="col">übernehmen</th><th scope="col">Vertrag</th>
              <th scope="col">Laufzeit</th><th scope="col" className="rechts">Lose</th><th scope="col" className="rechts">Fläche</th></tr></thead>
            <tbody>{kandidaten.map((k) => (
              <tr key={k.id}>
                <td><input type="radio" name="ziel" aria-label={`${k.vertragsnummer} als Ziel`} checked={ziel === k.vertragsnummer}
                  onChange={() => setZiel(k.vertragsnummer)} /></td>
                <td><input type="checkbox" aria-label={`${k.vertragsnummer} übernehmen`} disabled={ziel === k.vertragsnummer}
                  checked={auswahl.includes(k.vertragsnummer)}
                  onChange={(e) => setQuellen(e.target.checked ? [...quellen, k.vertragsnummer] : quellen.filter((q) => q !== k.vertragsnummer))} /></td>
                <td>{k.vertragsnummer} <span className="leise">{STATUS_TEXT[k.status] ?? k.status}</span></td>
                <td>{datum(k.pachtbeginn)} – {datum(k.pachtende) || 'unbefristet'}</td>
                <td className="rechts">{k.lose}</td><td className="rechts">{zahl(k.flaeche_m2 / 10000, 2)} ha</td>
              </tr>))}</tbody>
          </table>
        </div>
      )}
      {kandidaten && kandidaten.length < 2 && <p className="leise">Der Pächter hat keinen weiteren Vertrag.</p>}
      {pruefung && (
        <>
          {pruefung.fehler.length > 0 && <div className="hinweise" role="alert"><strong>Nicht möglich:</strong>
            <ul className="loeschen-liste">{pruefung.fehler.map((f) => <li key={f}>{f}</li>)}</ul></div>}
          {pruefung.warnungen.length > 0 && <div className="hinweise"><strong>Bitte beachten:</strong>
            <ul className="loeschen-liste">{pruefung.warnungen.map((f) => <li key={f}>{f}</li>)}</ul></div>}
          {!pruefung.fehler.length && (
            <div className="feld">
              <label htmlFor="pauschal">Pauschal- bzw. Jahrespacht des Zielvertrags</label>
              <select id="pauschal" value={pauschal} onChange={(e) => setPauschal(Number(e.target.value))}>
                {pruefung.pauschal.map((o, i) => <option key={o.titel} value={i}>{o.titel}</option>)}
              </select>
            </div>
          )}
          <Begruendung wert={grund} setze={setGrund} pflicht={grundPflicht} />
        </>
      )}
      {fehler && <p className="warnung" role="alert">{fehler}</p>}
      <div className="knoepfe">
        <button type="button" className="haupt-knopf gefahr" onClick={ausfuehren}
          disabled={laeuft || !pruefung || pruefung.fehler.length > 0}>
          {auswahl.length ? `${auswahl.length} Vertrag/Verträge in ${ziel} zusammenführen` : 'Zusammenführen'}</button>
        <button type="button" className="leise-knopf" onClick={abbrechen}>Abbrechen</button>
      </div>
    </section>
  );
}
