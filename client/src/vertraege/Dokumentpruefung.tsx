// Dokumentprüfung (Phase 2.8, #309): abgelegte Vertragsscans und sonstige Dokumente noch einmal lesen und mit ihrem
// Vertrag vergleichen. Das Ergebnis ist eine Prüfliste an einer Aufgabe – eine Arbeitsliste für alle (auch im
// Plugin): abhaken, Notiz, neu zuordnen, Art ändern, Pächter des Vertrags ändern, einzeln neu lesen.
// Adresse: /{mandant}/vertraege/dokumentpruefung[/{aufgabe}] bzw. …/dokumentpruefung/vertrag/{nummer}
import { useCallback, useEffect, useState } from 'react';
import { api, auftragVerfolgen } from '../anmeldung';
import { zeitpunkt } from '../format';
import { BegruendungFehler, schreiben } from '../bearbeiten/schreiben';
import type { Auftrag } from '../Auftraege';
import { DokumentVorschau } from '../dokumente/DokumentVorschau';
import { Begruendung } from './VertragAktionen';
import { Ladezustand } from '../zustand';
import { Hinweis, Neutral, Ok, Warnung } from '../symbole';

type Status = 'STIMMT' | 'ABWEICHUNG' | 'UNKLAR' | 'NICHT_PRUEFBAR';
type Befund = { dokument_id: number; titel: string; dateiname: string; art: string; art_text: string;
  version: number | null; ist_aktiv: boolean; vertragsnummer: string; paechter_name: string; status: Status;
  status_text: string; art_erkannt: string | null; paechter_erkannt: string; flurstueck_erkannt: string;
  abweichungen: string[]; hinweise: string[]; erledigt: boolean; notiz: string; verlauf: string[];
  vorschlag: { text: string; vertragsnummer: string | null; art: string | null; art_text: string | null;
    paechter_id: number | null; paechter_neu: boolean; paechter_name: string | null } | null };
type Liste = { aufgabe_id: number; titel: string; abgeschlossen: boolean; geprueft_am: string;
  umfang: { vertragsnummer: string } | null; gespeichert_am: string; gespeichert_von: string;
  zahlen: Record<Status, number>; offen: number; befunde: Befund[];
  entfallen: { dokument_id: number; titel: string; vertragsnummer: string }[] };
type Uebersicht = { aufgabe_id: number; titel: string; status: string; anzahl: number; offen: number;
  gespeichert_am: string; gespeichert_von: string; umfang: { vertragsnummer: string } | null };
type Kandidat = { id: number; aehnlichkeit: number; partei_nr: string; name: string; ort: string | null };

const ENDE = ['fertig', 'fehler', 'abgebrochen'];
const STATUS_KLASSE: Record<Status, string> = { STIMMT: 'erkannt', ABWEICHUNG: 'unsicher', UNKLAR: 'fehlt', NICHT_PRUEFBAR: 'fehlt' };
const STATUS_ZEICHEN: Record<Status, () => JSX.Element> = {
  STIMMT: () => <Ok />, ABWEICHUNG: () => <Warnung />, UNKLAR: () => <Hinweis />, NICHT_PRUEFBAR: () => <Neutral />,
};

type Props = { mandant: string; aufgabeId: number | null; vertrag: string | null; zeige: (id: number | null) => void;
  zurueck: () => void; oeffneVertrag: (nummer: string) => void };

export function Dokumentpruefung({ mandant, aufgabeId, vertrag, zeige, zurueck, oeffneVertrag }: Props) {
  return aufgabeId === null
    ? <Start mandant={mandant} vertrag={vertrag} zeige={zeige} zurueck={zurueck} />
    : <Pruefliste key={aufgabeId} mandant={mandant} aufgabeId={aufgabeId} zeige={zeige} oeffneVertrag={oeffneVertrag} />;
}

function Start({ mandant, vertrag, zeige, zurueck }: { mandant: string; vertrag: string | null;
  zeige: (id: number | null) => void; zurueck: () => void }) {
  const [listen, setListen] = useState<Uebersicht[] | null>(null);
  const [abgeschlossene, setAbgeschlossene] = useState(false);
  const [umfang, setUmfang] = useState(vertrag ?? '');
  const [auftrag, setAuftrag] = useState<Auftrag | null>(null);
  const [fehler, setFehler] = useState('');
  useEffect(() => {
    api<Uebersicht[]>(mandant, `/dokumentpruefung?abgeschlossene=${abgeschlossene}`).then(setListen)
      .catch((e: Error) => setFehler(e.message));
  }, [mandant, abgeschlossene]);

  const starten = async () => {
    setFehler('');
    try {
      const a = await schreiben<Auftrag>(mandant, '/dokumentpruefung', 'POST', { vertragsnummer: umfang.trim() || null });
      setAuftrag(a);
      let ende = a;
      await auftragVerfolgen<Auftrag>(mandant, a.id, (z) => { ende = z; setAuftrag(z); });
      const fertig = await api<Auftrag>(mandant, `/auftraege/${a.id}`).catch(() => ende);
      if (fertig.status === 'fertig') {
        const id = (fertig.ergebnis as { aufgabe_id: number | null }).aufgabe_id;
        if (id) zeige(id);
        else { setFehler('Keine Vertragsscans oder sonstigen Dokumente zu prüfen.'); setAuftrag(null); }
      } else {
        setFehler(fertig.status === 'fehler' ? fertig.fehler ?? 'Fehler' : 'Abgebrochen – es wurde keine Prüfliste angelegt.');
        setAuftrag(null);
      }
    } catch (e) {
      setFehler((e as Error).message);
      setAuftrag(null);
    }
  };
  const laeuft = auftrag && !ENDE.includes(auftrag.status);

  return (
    <div className="dokumentenordner">
      <div className="liste-kopf">
        <h1>Dokumentprüfung</h1>
        <div className="werkzeuge"><button className="leise-knopf" onClick={zurueck}>← Zur Vertragsliste</button></div>
        <p className="leise">Die abgelegten Vertragsscans und sonstigen Dokumente werden noch einmal gelesen und mit
          ihrem Vertrag verglichen: Stimmen Dokumentart, Pächter und Flurstück? Das Ergebnis wird eine Prüfliste an
          einer Aufgabe, an der alle weiterarbeiten können – auch im Plugin.</p>
        {fehler && <p className="warnung" role="alert">{fehler}</p>}
      </div>
      <section className="ordner-kasten" aria-labelledby="neue-pruefung">
        <h2 id="neue-pruefung">Neue Prüfung</h2>
        <div className="formular">
          <div className="feld"><label htmlFor="pruef-vertrag">Nur Vertrag (leer = alle Verträge)</label>
            <input id="pruef-vertrag" value={umfang} onChange={(e) => setUmfang(e.target.value)} autoComplete="off"
              disabled={Boolean(laeuft)} /></div>
        </div>
        {laeuft ? (
          <>
            <progress max={auftrag!.fortschritt_n || 1} value={auftrag!.fortschritt_n ? auftrag!.fortschritt_i : undefined}
              aria-label="Fortschritt" />
            <p className="leise" role="status" aria-live="polite">
              {auftrag!.status === 'wartend' ? 'wartet auf den Start …' : auftrag!.fortschritt_text}
              {auftrag!.fortschritt_n ? ` (${auftrag!.fortschritt_i} von ${auftrag!.fortschritt_n})` : ''}</p>
            <button type="button" className="leise-knopf" disabled={auftrag!.abbrechen}
              onClick={() => api(mandant, `/auftraege/${auftrag!.id}/abbrechen`, { method: 'POST' }).catch(() => undefined)}>
              Abbrechen</button>
          </>
        ) : (
          <button type="button" className="haupt-knopf" onClick={starten}>
            {umfang.trim() ? `Dokumente von ${umfang.trim()} prüfen` : 'Alle Verträge prüfen'}</button>)}
        <p className="feld-hinweis">Die Prüfung liest jedes PDF, bei Scans mit Texterkennung – bei vielen Dokumenten
          dauert das. Sie ändert nichts.</p>
      </section>
      <section aria-labelledby="prueflisten">
        <h2 id="prueflisten">Prüflisten</h2>
        <label className="zeile"><input type="checkbox" checked={abgeschlossene}
          onChange={(e) => setAbgeschlossene(e.target.checked)} /> auch abgeschlossene</label>
        {listen && !listen.length && <p className="leise">Keine Prüflisten.</p>}
        {listen && listen.length > 0 && (
          <div className="tabelle-rahmen">
            <table className="tabelle">
              <thead><tr><th>Aufgabe</th><th>Umfang</th><th className="rechts">Dokumente</th><th className="rechts">offen</th>
                <th>zuletzt gespeichert</th></tr></thead>
              <tbody>
                {listen.map((l) => (
                  <tr key={l.aufgabe_id}>
                    <td><button type="button" className="verweis-knopf" onClick={() => zeige(l.aufgabe_id)}>{l.titel}</button></td>
                    <td>{l.umfang ? `Vertrag ${l.umfang.vertragsnummer}` : 'alle Verträge'}</td>
                    <td className="rechts">{l.anzahl}</td><td className="rechts">{l.offen}</td>
                    <td>{zeitpunkt(l.gespeichert_am)} · {l.gespeichert_von}</td>
                  </tr>))}
              </tbody>
            </table>
          </div>)}
      </section>
    </div>
  );
}

function Pruefliste({ mandant, aufgabeId, zeige, oeffneVertrag }: { mandant: string; aufgabeId: number;
  zeige: (id: number | null) => void; oeffneVertrag: (nummer: string) => void }) {
  const [l, setL] = useState<Liste | null>(null);
  const [fehler, setFehler] = useState('');
  const [meldung, setMeldung] = useState('');
  const [filter, setFilter] = useState<'offen' | 'abweichung' | 'alle'>('offen');
  const [vorschau, setVorschau] = useState<Befund | null>(null);
  const [offen, setOffen] = useState<number | null>(null);  // Eintrag mit geöffneten Korrekturen
  const [laeuft, setLaeuft] = useState(false);

  const laden = useCallback(() => {
    api<Liste>(mandant, `/dokumentpruefung/${aufgabeId}`).then(setL).catch((e: Error) => setFehler(e.message));
  }, [mandant, aufgabeId]);
  useEffect(laden, [laden]);

  const aendern = async (pfad: string, methode: 'PATCH' | 'POST', daten: unknown, text: string, grund?: string) => {
    setLaeuft(true);
    setFehler('');
    setMeldung('');
    try {
      setL(await schreiben<Liste>(mandant, `/dokumentpruefung/${aufgabeId}/${pfad}`, methode, daten, { grund }));
      if (text) setMeldung(text);
      return true;
    } catch (e) {
      if (e instanceof BegruendungFehler) throw e;
      setFehler((e as Error).message);
      return false;
    } finally {
      setLaeuft(false);
    }
  };

  if (!l) return <div className="dokumentenordner"><Ladezustand fehler={fehler} /></div>;
  const sichtbar = l.befunde.filter((b) => filter === 'alle' || (filter === 'offen' ? !b.erledigt : b.status === 'ABWEICHUNG'));
  const darf = !l.abgeschlossen;

  return (
    <div className="dokumentenordner dokumentpruefung">
      <div className="liste-kopf">
        <h1>{l.titel}</h1>
        <div className="werkzeuge">
          <button className="leise-knopf" onClick={() => zeige(null)}>← Alle Prüflisten</button>
          <button className="leise-knopf" onClick={laden}>Neu bewerten</button>
        </div>
        <p className="leise">{l.umfang ? `Vertrag ${l.umfang.vertragsnummer}` : 'alle Verträge'} · geprüft
          {' '}{zeitpunkt(l.geprueft_am)} · zuletzt gespeichert {zeitpunkt(l.gespeichert_am)} ({l.gespeichert_von})
          {l.abgeschlossen ? ' · Aufgabe abgeschlossen – nur lesen' : ''}</p>
        <ul className="ordner-zahlen">
          <li><strong>{l.befunde.length}</strong> Dokumente</li>
          <li><strong>{l.offen}</strong> offen</li>
          <li><strong>{l.zahlen.ABWEICHUNG}</strong> mit Abweichung</li>
          <li><strong>{l.zahlen.UNKLAR}</strong> unklar</li>
          <li><strong>{l.zahlen.NICHT_PRUEFBAR}</strong> nicht prüfbar</li>
          <li><strong>{l.zahlen.STIMMT}</strong> stimmen</li>
        </ul>
        {meldung && <p className="erfolg" role="status">{meldung}</p>}
        {fehler && <p className="warnung" role="alert">{fehler}</p>}
        {l.entfallen.length > 0 && <p className="hinweis">{l.entfallen.length} Dokument(e) der Liste gibt es nicht mehr
          oder sie sind keine Vertragsscans/sonstigen Dokumente mehr.</p>}
        <div className="werkzeuge">
          <label htmlFor="pruef-filter">Zeigen</label>
          <select id="pruef-filter" value={filter} onChange={(e) => setFilter(e.target.value as typeof filter)}>
            <option value="offen">offene</option><option value="abweichung">mit Abweichung</option><option value="alle">alle</option>
          </select>
        </div>
      </div>
      {vorschau && <DokumentVorschau mandant={mandant} dokumentId={vorschau.dokument_id} titel={vorschau.titel}
        schliessen={() => setVorschau(null)} />}
      <div className="tabelle-rahmen" tabIndex={0} role="region" aria-label="Prüfliste">
        <table className="tabelle ordner-tabelle">
          <thead><tr><th>erledigt</th><th>Vertrag / Dokument</th><th>Befund</th><th>erkannt</th><th>Bearbeitung</th></tr></thead>
          <tbody>
            {sichtbar.map((b) => (
              <tr key={b.dokument_id} className={b.erledigt ? 'bleibt' : ''}>
                <td><input type="checkbox" checked={b.erledigt} disabled={!darf}
                  aria-label={`${b.titel} (${b.vertragsnummer}) erledigt`}
                  onChange={(e) => {
                    const erledigt = e.target.checked;  // sofort zeigen, die Antwort bestätigt (bzw. lädt neu)
                    setL((x) => x && { ...x, befunde: x.befunde.map((y) => (y.dokument_id === b.dokument_id ? { ...y, erledigt } : y)) });
                    aendern(String(b.dokument_id), 'PATCH', { erledigt }, '').then((ok) => { if (!ok) laden(); });
                  }} /></td>
                <td>
                  <button type="button" className="verweis-knopf" onClick={() => oeffneVertrag(b.vertragsnummer)}>{b.vertragsnummer}</button>
                  <span className="leise"> · {b.paechter_name}</span>
                  <div><button type="button" className="verweis-knopf" onClick={() => setVorschau(b)}>{b.titel}</button>
                    <span className="leise klein"> · {b.art_text}{b.version ? ` V${b.version}${b.ist_aktiv ? ' aktiv' : ''}` : ''}</span></div>
                </td>
                <td>
                  <span className={`sicherheit ${STATUS_KLASSE[b.status]}`}>{STATUS_ZEICHEN[b.status]()} {b.status_text}</span>
                  {b.abweichungen.map((x) => <div key={x} className="klein">{x}</div>)}
                  {b.hinweise.map((x) => <div key={x} className="leise klein">{x}</div>)}
                </td>
                <td className="klein">
                  {b.art_erkannt && <div>{b.art_erkannt}</div>}
                  {b.paechter_erkannt && <div>Pächter: {b.paechter_erkannt}</div>}
                  {b.flurstueck_erkannt && <div>Flurstück: {b.flurstueck_erkannt}</div>}
                </td>
                <td>
                  {b.vorschlag && <div className="hinweis klein">Vorschlag: {b.vorschlag.text}</div>}
                  {darf && (offen === b.dokument_id
                    ? <Korrektur b={b} mandant={mandant} aufgabeId={aufgabeId} laeuft={laeuft} aendern={aendern}
                      schliessen={() => setOffen(null)} />
                    : <button type="button" className="leise-knopf klein" onClick={() => setOffen(b.dokument_id)}
                      aria-label={`${b.titel} (${b.vertragsnummer}) bearbeiten`}>Bearbeiten …</button>)}
                  {b.notiz && offen !== b.dokument_id && <div className="klein">Notiz: {b.notiz}</div>}
                  {b.verlauf.length > 0 && (
                    <details className="klein"><summary>Verlauf ({b.verlauf.length})</summary>
                      <ul>{b.verlauf.map((v) => <li key={v}>{v}</li>)}</ul></details>)}
                </td>
              </tr>))}
            {!sichtbar.length && <tr><td colSpan={5} className="leise">Keine Einträge.</td></tr>}
          </tbody>
        </table>
      </div>
      <p className="leise">Die Aufgabe zur Prüfliste schließen Sie im Bereich <em>Aufgaben</em> ab.</p>
    </div>
  );
}

function Korrektur({ b, mandant, aufgabeId, laeuft, aendern, schliessen }: { b: Befund; mandant: string;
  aufgabeId: number; laeuft: boolean; schliessen: () => void;
  aendern: (pfad: string, methode: 'PATCH' | 'POST', daten: unknown, text: string, grund?: string) => Promise<boolean> }) {
  const [notiz, setNotiz] = useState(b.notiz);
  const [nummer, setNummer] = useState(b.vorschlag?.vertragsnummer ?? '');
  const [kandidaten, setKandidaten] = useState<Kandidat[] | null>(null);
  const [paechter, setPaechter] = useState<string>(b.vorschlag?.paechter_neu ? 'neu' : String(b.vorschlag?.paechter_id ?? ''));
  const [grund, setGrund] = useState('');
  const [grundPflicht, setGrundPflicht] = useState('');
  const id = b.dokument_id;
  useEffect(() => {
    api<Kandidat[]>(mandant, `/dokumentpruefung/${aufgabeId}/${id}/paechter`).then(setKandidaten).catch(() => setKandidaten([]));
  }, [mandant, aufgabeId, id]);

  const mitGrund = async (pfad: string, daten: unknown, text: string) => {
    try {
      if (await aendern(pfad, 'POST', daten, text, grund)) schliessen();
    } catch (e) {
      if (e instanceof BegruendungFehler) {
        setGrundPflicht(e.message);
        window.setTimeout(() => document.getElementById('grund-aktion')?.focus());
      }
    }
  };
  const andereArt = b.art === 'VERTRAG_SCAN' ? 'SONSTIGES' : 'VERTRAG_SCAN';

  return (
    <div className="korrektur" role="group" aria-label={`Bearbeiten: ${b.titel}`}>
      <div className="feld"><label htmlFor={`notiz-${id}`}>Notiz</label>
        <input id={`notiz-${id}`} value={notiz} onChange={(e) => setNotiz(e.target.value)} /></div>
      <button type="button" className="leise-knopf klein" disabled={laeuft || notiz === b.notiz}
        onClick={() => aendern(String(id), 'PATCH', { notiz }, 'Notiz gespeichert.')}>Notiz speichern</button>

      <div className="feld"><label htmlFor={`ziel-${id}`}>Anderem Vertrag zuordnen</label>
        <input id={`ziel-${id}`} value={nummer} onChange={(e) => setNummer(e.target.value)} placeholder="Vertragsnummer"
          autoComplete="off" /></div>
      <button type="button" className="leise-knopf klein" disabled={laeuft || !nummer.trim() || nummer.trim() === b.vertragsnummer}
        onClick={() => mitGrund(`${id}/zuordnen`, { vertragsnummer: nummer.trim() }, `${b.titel} → ${nummer.trim()} zugeordnet.`)}>
        Zuordnen</button>

      <button type="button" className="leise-knopf klein" disabled={laeuft}
        onClick={() => mitGrund(`${id}/art`, { art: andereArt }, 'Dokumentart geändert.')}>
        Als {andereArt === 'VERTRAG_SCAN' ? 'Pachtvertrag (Scan)' : 'sonstiges Dokument'} führen</button>

      <div className="feld"><label htmlFor={`paechter-${id}`}>Pächter des Vertrags {b.vertragsnummer} ändern</label>
        <select id={`paechter-${id}`} value={paechter} onChange={(e) => setPaechter(e.target.value)}>
          <option value="">– bitte wählen –</option>
          {b.vorschlag?.paechter_neu && <option value="neu">{b.vorschlag.paechter_name} (neu anlegen)</option>}
          {(kandidaten ?? []).map((k) => <option key={k.id} value={k.id}>
            {k.name} ({k.partei_nr}) – {Math.round(k.aehnlichkeit * 100)} % ähnlich</option>)}
        </select></div>
      <button type="button" className="leise-knopf klein" disabled={laeuft || !paechter}
        onClick={() => mitGrund(`${id}/paechter`, paechter === 'neu' ? { neu: true } : { paechter_id: Number(paechter) },
          `Pächter des Vertrags ${b.vertragsnummer} geändert.`)}>Pächter ändern</button>

      <Begruendung wert={grund} setze={setGrund} pflicht={grundPflicht} />
      <div className="knoepfe">
        <button type="button" className="leise-knopf klein" disabled={laeuft}
          onClick={() => mitGrund(`${id}/neu_lesen`, {}, 'Dokument erneut gelesen.')}>Erneut lesen</button>
        <button type="button" className="leise-knopf klein" onClick={schliessen}>Schließen</button>
      </div>
    </div>
  );
}
