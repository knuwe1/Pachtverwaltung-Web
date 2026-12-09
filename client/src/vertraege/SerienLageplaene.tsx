// Serien-Lagepläne (#342): die Lagepläne vieler Verträge als Hintergrundaufgabe – Auswahl aus der gefilterten
// Vertragsliste, einer Ansicht oder bestimmten Verträgen; Ergebnis als ZIP (ein PDF je Vertrag) und/oder am Vertrag
// abgelegt. Fortschritt live, Abbrechen jederzeit; abgebrochen wird nichts abgelegt. Der Prüflauf zeigt vorab, welche
// Verträge gelingen würden, und stellt aus ihnen auf Wunsch die Auswahl für den eigentlichen Lauf zusammen.
// Ein gestarteter Lauf steht in der Adresse (…/serien-lageplaene/<Auftrag>): Wer die Seite verlässt, kommt über die
// Meldung auf der Startseite („Zum Ergebnis“) wieder hierher – mit Fortschritt bzw. Ergebnis und dessen Aktionen.
import { useEffect, useMemo, useRef, useState } from 'react';
import { api, auftragVerfolgen, datei, speichern } from '../anmeldung';
import { schreiben } from '../bearbeiten/schreiben';
import { serieAbholen, type SerieAuswahl } from '../uebergabe';
import { Ladezustand } from '../zustand';

type Vorgaben = { ansichten: { id: number; name: string; anwendbar: boolean }[];
  ersteller: { id: number; text: string }[]; ersteller_id: number | null; ersteller_ersatz: string };
type Pruefung = { anzahl: number; vertraege: string[]; beschreibung: string; ohne_pachtflaechen: string[]; max: number };
type Auftrag = { id: number; status: string; fortschritt_i: number | null; fortschritt_n: number | null;
  fortschritt_text: string | null; fehler: string | null; ergebnis: Ergebnis | null;
  parameter?: { ansicht?: number | null; vertraege?: string[] | null; liste?: unknown; ersteller_id?: number | null;
    ebenen?: boolean; zip?: boolean; ablegen?: boolean; pruefen?: boolean } };
const ENDE = ['fertig', 'fehler', 'abgebrochen'];
type Ergebnis = { anzahl: number; erstellt: number; blaetter: number; abgelegt: boolean; beschreibung: string;
  pruefung?: boolean; vertraege_ok?: string[];
  fehler: { vertrag: string; text: string }[]; hinweise: string[]; datei_id?: number; dateiname?: string; groesse?: number };

const nummernAus = (text: string) => [...new Set(text.split(/[;,\n]/).map((x) => x.trim()).filter(Boolean))];
const mb = (b: number) => `${(b / 1024 / 1024).toFixed(1).replace('.', ',')} MB`;

export function SerienLageplaene({ mandant, rechte, auftragId, zeige, zurueck, oeffneVertrag }: { mandant: string;
  rechte: string[]; auftragId: number | null; zeige: (id: number | null) => void; zurueck: () => void;
  oeffneVertrag: (nr: string) => void }) {
  const [herkunft] = useState<SerieAuswahl | null>(() => serieAbholen());
  const [v, setV] = useState<Vorgaben | null>(null);
  const [liste, setListe] = useState(herkunft?.liste ?? null);
  const [ansicht, setAnsicht] = useState<number | ''>('');
  const [vertraege, setVertraege] = useState('');
  const [ersteller, setErsteller] = useState<number | null>(null);
  const [ebenen, setEbenen] = useState(true);
  const [alsZip, setAlsZip] = useState(true);
  const [ablegen, setAblegen] = useState(false);
  const [pruefung, setPruefung] = useState<Pruefung | null>(null);
  const [fehler, setFehler] = useState('');
  const [auftrag, setAuftrag] = useState<Auftrag | null>(null);
  const laeuft = auftrag !== null && ['wartend', 'laeuft'].includes(auftrag.status);
  const darfAblegen = rechte.includes('bearbeiten');
  /** Beim Öffnen über die Meldung die Einstellungen des Auftrags übernehmen – nur einmal, nicht nach eigenem Start */
  const einstellungenUebernehmen = useRef(auftragId !== null && !herkunft);

  useEffect(() => {
    api<Vorgaben>(mandant, '/kartenkopie').then((x) => { setV(x); setErsteller(x.ersteller_id); })
      .catch((e: Error) => setFehler(e.message));
  }, [mandant]);

  const auswahl = useMemo(() => ({ liste, ansicht: ansicht || null,
    vertraege: !liste && nummernAus(vertraege).length ? nummernAus(vertraege) : null }), [liste, ansicht, vertraege]);

  useEffect(() => {
    let aktiv = true;
    const t = window.setTimeout(() => {
      schreiben<Pruefung>(mandant, '/serien-lageplaene/pruefen', 'POST', { daten: auswahl })
        .then((p) => { if (aktiv) { setPruefung(p); setFehler(''); } })
        .catch((e: Error) => { if (aktiv) { setPruefung(null); setFehler(e.message); } });
    }, 400);
    return () => { aktiv = false; window.clearTimeout(t); };
  }, [mandant, auswahl]);

  // Auftrag aus der Adresse laden und – solange er läuft – live verfolgen
  useEffect(() => {
    if (auftragId === null) { setAuftrag(null); return undefined; }
    const abbruch = new AbortController();
    api<Auftrag>(mandant, `/auftraege/${auftragId}`).then((a) => {
      setAuftrag(a);
      const p = a.parameter;
      if (einstellungenUebernehmen.current && p) {
        einstellungenUebernehmen.current = false;
        if (!p.liste) { setListe(null); setAnsicht(p.ansicht ?? ''); setVertraege((p.vertraege ?? []).join('; ')); }
        if (p.ersteller_id !== undefined) setErsteller(p.ersteller_id ?? null);
        if (!p.pruefen) { setEbenen(p.ebenen ?? true); setAlsZip(p.zip ?? true); setAblegen(Boolean(p.ablegen)); }
      }
      if (!ENDE.includes(a.status)) {
        auftragVerfolgen<Auftrag>(mandant, a.id, (z) => setAuftrag((alt) => ({ ...alt, ...z })), abbruch.signal)
          .then(() => api<Auftrag>(mandant, `/auftraege/${a.id}`).then(setAuftrag))
          .catch((e: Error) => { if (e.name !== 'AbortError') setFehler(e.message); });
      }
    }).catch((e: Error) => setFehler(e.message));
    return () => abbruch.abort();
  }, [mandant, auftragId]);

  const starten = async (pruefen = false) => {
    setFehler('');
    try {
      const a = await schreiben<Auftrag>(mandant, '/serien-lageplaene', 'POST', { daten: {
        ...auswahl, ersteller_id: ersteller, ebenen, zip: alsZip, ablegen: darfAblegen && ablegen, pruefen } });
      setAuftrag(a);
      zeige(a.id);  // Adresse mit dem Auftrag: lädt und verfolgt ihn (auch nach Verlassen der Seite wieder erreichbar)
    } catch (e) { setFehler((e as Error).message); }
  };
  const abbrechen = () => auftrag && schreiben(mandant, `/auftraege/${auftrag.id}/abbrechen`, 'POST', undefined)
    .catch((e: Error) => setFehler(e.message));
  const zip = async () => {
    if (!auftrag) return;
    try { const d = await datei(mandant, `/serien-lageplaene/${auftrag.id}.zip`); speichern(d.blob, d.name); }
    catch (e) { setFehler((e as Error).message); }
  };

  /** Auswahl für den eigentlichen Lauf: genau die Verträge, die im Prüflauf gelungen wären */
  const ausPruefung = (ok: string[]) => {
    setListe(null);
    setVertraege(ok.join('; '));
    setAuftrag(null);
    zeige(null);
    window.setTimeout(() => document.getElementById('sl-vertraege')?.focus(), 0);
  };

  if (!v) return <div className="serie"><Ladezustand fehler={fehler} /></div>;
  const n = pruefung?.anzahl ?? 0;
  const erg = auftrag?.status === 'fertig' ? auftrag.ergebnis : null;
  const prozent = auftrag?.fortschritt_n ? Math.round(100 * (auftrag.fortschritt_i ?? 0) / auftrag.fortschritt_n) : 0;
  return (
    <div className="serie">
      <div className="kartenkopie-kopf">
        <h1>Serien-Lagepläne</h1>
        <button type="button" className="leise-knopf" onClick={zurueck}>Zurück zur Vertragsliste</button>
      </div>
      <p className="leise">Erzeugt den Lageplan jedes Vertrags der Auswahl – wie im Reiter „Lageplan“, mit den Einstellungen
        aus den Stammdaten. Das läuft im Hintergrund; Sie können währenddessen weiterarbeiten. Der <strong>Prüflauf</strong>
        zeigt vorab, für welche Verträge ein Lageplan entstünde – ohne etwas abzulegen.</p>
      {fehler && <p className="warnung" role="alert">{fehler}</p>}

      <form className="kartenkopie-einstellungen serie-formular" aria-label="Serien-Lagepläne" onSubmit={(e) => { e.preventDefault(); starten(); }}>
        <fieldset className="auswahl-gruppe" disabled={laeuft}><legend>Verträge</legend>
          {liste ? (
            <p className="kartenkopie-liste">{herkunft?.text}{' '}
              <button type="button" className="leise-knopf klein" onClick={() => setListe(null)}>Liste nicht verwenden</button></p>
          ) : (
            <>
              <div className="feld"><label htmlFor="sl-ansicht">Ansicht</label>
                <select id="sl-ansicht" value={ansicht} onChange={(e) => setAnsicht(e.target.value ? Number(e.target.value) : '')}>
                  <option value="">alle Verträge mit aktiven Pachtflächen</option>
                  {v.ansichten.filter((a) => a.anwendbar).map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
                </select></div>
              <div className="feld"><label htmlFor="sl-vertraege">Nur diese Verträge (optional, mit „;“ getrennt)</label>
                <input id="sl-vertraege" value={vertraege} onChange={(e) => setVertraege(e.target.value)}
                  placeholder="z. B. PV-2024-001; PV-2025-002" /></div>
            </>)}
          <p aria-live="polite" className={n > (pruefung?.max ?? 0) ? 'warnung' : 'leise'}>
            {pruefung ? `${n} Vertr${n === 1 ? 'ag' : 'äge'}${n ? `: ${pruefung.vertraege.join(', ')}${n > pruefung.vertraege.length ? ' …' : ''}` : ''}` : ''}
            {pruefung?.ohne_pachtflaechen.length ? ` · ohne aktive Pachtflächen: ${pruefung.ohne_pachtflaechen.join(', ')}` : ''}</p>
        </fieldset>

        <fieldset className="auswahl-gruppe" disabled={laeuft}><legend>Lageplan</legend>
          <div className="feld"><label htmlFor="sl-ersteller">Ersteller im Schriftfeld</label>
            <select id="sl-ersteller" value={ersteller ?? ''} onChange={(e) => setErsteller(Number(e.target.value) || null)}>
              <option value="">{v.ersteller_ersatz} (Anmeldung)</option>
              {v.ersteller.map((x) => <option key={x.id} value={x.id}>{x.text}</option>)}
            </select></div>
          <label><input type="checkbox" checked={ebenen} onChange={(e) => setEbenen(e.target.checked)} />
            {' '}Kartenebenen aus den Stammdaten drucken (z. B. Luftbild)</label>
        </fieldset>

        <fieldset className="auswahl-gruppe" disabled={laeuft}><legend>Ergebnis</legend>
          <label><input type="checkbox" checked={alsZip} onChange={(e) => setAlsZip(e.target.checked)} />
            {' '}Als ZIP herunterladen (ein PDF je Vertrag)</label>
          {darfAblegen && (
            <label><input type="checkbox" checked={ablegen} onChange={(e) => setAblegen(e.target.checked)} />
              {' '}Am jeweiligen Vertrag ablegen – ersetzt dort den vorhandenen Lageplan</label>)}
        </fieldset>

        <div className="knoepfe">
          <button type="submit" className="haupt-knopf" disabled={laeuft || !n || n > (pruefung?.max ?? 0) || !(alsZip || ablegen)}>
            {n ? `${n} Lagepl${n === 1 ? 'an' : 'äne'} erzeugen` : 'Lagepläne erzeugen'}</button>
          <button type="button" className="leise-knopf" disabled={laeuft || !n || n > (pruefung?.max ?? 0)}
            onClick={() => starten(true)}>Prüflauf</button>
          {laeuft && <button type="button" className="leise-knopf" onClick={abbrechen}>Abbrechen</button>}
        </div>
      </form>

      {auftrag && (
        <section className="serie-stand" aria-label="Stand">
          {laeuft && (
            <>
              <progress max={100} value={prozent} aria-label="Fortschritt" />
              <p role="status">{auftrag.status === 'wartend' ? 'Wartet auf den Start …' : auftrag.fortschritt_text}</p>
            </>)}
          {auftrag.status === 'abgebrochen' && <p className="hinweis" role="status">Abgebrochen – es wurde nichts abgelegt.</p>}
          {auftrag.status === 'fehler' && <p className="warnung" role="alert">{auftrag.fehler}</p>}
          {erg?.pruefung && (
            <div role="status">
              <p className={erg.fehler.length ? 'hinweis' : 'erfolg'}>Prüflauf: {erg.erstellt} von {erg.anzahl}
                {' '}{erg.anzahl === 1 ? 'Lageplan würde' : 'Lageplänen würden'} erzeugt. Es wurde nichts abgelegt.</p>
              {erg.fehler.length > 0 && (
                <>
                  <p className="warnung">Ohne Lageplan blieben:</p>
                  <ul>{erg.fehler.map((f) => (
                    <li key={f.vertrag}><button type="button" className="leise-knopf klein" onClick={() => oeffneVertrag(f.vertrag)}>
                      {f.vertrag}</button>: {f.text}</li>))}</ul>
                </>)}
              {(erg.vertraege_ok?.length ?? 0) > 0 && (
                <p><button type="button" className="haupt-knopf" onClick={() => ausPruefung(erg.vertraege_ok ?? [])}>
                  Lauf mit {erg.vertraege_ok?.length === 1 ? 'dem funktionierenden Vertrag'
                    : `den ${erg.vertraege_ok?.length} funktionierenden Verträgen`} vorbereiten</button>{' '}
                  <span className="leise">übernimmt sie unter „Nur diese Verträge“; danach „Lagepläne erzeugen“</span></p>)}
            </div>)}
          {erg && !erg.pruefung && (
            <div role="status">
              <p className="erfolg">{erg.erstellt} von {erg.anzahl} Lageplänen erzeugt ({erg.blaetter === 1 ? '1 Blatt' : `${erg.blaetter} Blätter`})
                {erg.abgelegt ? ', am jeweiligen Vertrag abgelegt' : ''}.</p>
              {erg.datei_id && (
                <p><button type="button" className="haupt-knopf" onClick={zip}>ZIP herunterladen</button>{' '}
                  <span className="leise">{erg.dateiname}{erg.groesse ? `, ${mb(erg.groesse)}` : ''} – liegt 7 Tage bereit</span></p>)}
              {erg.hinweise.map((h) => <p key={h} className="hinweis">{h}</p>)}
              {erg.fehler.length > 0 && (
                <>
                  <p className="warnung">Ohne Lageplan:</p>
                  <ul>{erg.fehler.map((f) => (
                    <li key={f.vertrag}><button type="button" className="leise-knopf klein" onClick={() => oeffneVertrag(f.vertrag)}>
                      {f.vertrag}</button>: {f.text}</li>))}</ul>
                </>)}
            </div>)}
        </section>)}
    </div>
  );
}
