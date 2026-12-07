// Dokumentenordner (Phase 2.8, #309): einen Ordner voller PDFs (hochgeladen oder Eingangsordner der Kommune am Server)
// prüfen lassen – Dokumentart, Flurstück und Pächter erkennen – und die eindeutigen automatisch ablegen: neuer
// Vertrag aus einem Pachtvertrag oder Ablage am vorhandenen Vertrag. Erst prüfen (Simulation), dann ausführen.
// Adresse: /{mandant}/vertraege/ordner[/{auftrag}] – Prüfung und Ergebnis überstehen das Neuladen der Seite.
import { useCallback, useEffect, useRef, useState, type DragEvent } from 'react';
import { anmelden, api, auftragVerfolgen, speichern, token } from '../anmeldung';
import { zeitpunkt } from '../format';
import { schreiben } from '../bearbeiten/schreiben';
import type { Auftrag } from '../Auftraege';
import { Begruendung } from './VertragAktionen';

type Vorgaben = { eingangsordner: boolean; eingangsordner_name: string | null; max_mb: number; max_dateien: number;
  ocr: boolean; zielordner: string; automatisch: { takt_minuten: number; letzter: { status: string;
    zahlen: Record<string, number> | null; fehler: string | null; angelegt_am: string } | null } | null };
type Dok = { relativ: string; art: string | null; flurstueck: string; paechter: string; aktion: 'ZUORDNEN' | 'NEUER_VERTRAG' | 'BLEIBT';
  aktion_text: string; vertragsnummer: string | null; gruende: string[]; hinweise: string[]; datei_id: number | null;
  erledigt?: boolean; fehler?: string | null };
type Zahlen = Record<'pdf' | 'uebersprungen' | 'klassifiziert' | 'zuordnen' | 'neue_vertraege' | 'neue_paechter' |
  'bleiben' | 'erledigt' | 'fehler', number>;
type Ergebnis = { plan_id?: number; quelle: 'eingang' | 'hochgeladen'; stapel: string | null; zahlen: Zahlen;
  dokumente: Dok[]; uebersprungen?: string[]; zusammenfassung?: string[]; protokoll?: string; ocr_verfuegbar?: boolean };
type Datei = { datei: File; relativ: string };

const ENDE = ['fertig', 'fehler', 'abgebrochen'];

/** Ordner, die per Ziehen und Ablegen kommen, samt Unterordnern auflösen. */
async function ausEintrag(e: FileSystemEntry, pfad: string, aus: Datei[]): Promise<void> {
  if (e.isFile) {
    const datei = await new Promise<File>((ok, nein) => (e as FileSystemFileEntry).file(ok, nein));
    aus.push({ datei, relativ: pfad + e.name });
    return;
  }
  const leser = (e as FileSystemDirectoryEntry).createReader();
  for (;;) {
    const teil = await new Promise<FileSystemEntry[]>((ok, nein) => leser.readEntries(ok, nein));
    if (!teil.length) return;
    for (const k of teil) await ausEintrag(k, `${pfad}${e.name}/`, aus);
  }
}

async function senden<T>(mandant: string, pfad: string, rumpf: Blob, art: string): Promise<T> {
  const r = await fetch(`/api/m/${mandant}${pfad}`, { method: 'POST', body: rumpf,
    headers: { Authorization: `Bearer ${await token(mandant)}`, 'Content-Type': art } });
  if (r.status === 401) { await anmelden(mandant); throw new Error('Anmeldung erforderlich'); }
  const antwort = await r.json().catch(() => ({}));
  if (r.status === 413 && !antwort.detail) throw new Error('Die Datei ist zu groß für den Server.');
  if (!r.ok) throw new Error(antwort.detail ?? `Fehler ${r.status}`);
  return antwort as T;
}

type Props = { mandant: string; auftragId: number | null; zeige: (id: number | null) => void;
  oeffneVertrag: (nummer: string) => void; oeffneScan: (dateiId: number) => void; zurueck: () => void };

export function Dokumentenordner({ mandant, auftragId, zeige, oeffneVertrag, oeffneScan, zurueck }: Props) {
  const [v, setV] = useState<Vorgaben | null>(null);
  const [auftrag, setAuftrag] = useState<Auftrag | null>(null);
  const [laden, setLaden] = useState('');  // Fortschritt beim Hochladen
  const [fehler, setFehler] = useState('');
  const [ziehen, setZiehen] = useState(false);
  const [filter, setFilter] = useState<'alle' | 'ablegen' | 'bleiben'>('alle');
  const [grund, setGrund] = useState('');
  const ordnerWahl = useRef<HTMLInputElement>(null);
  const zipWahl = useRef<HTMLInputElement>(null);

  useEffect(() => { api<Vorgaben>(mandant, '/dokumentenordner').then(setV).catch((e: Error) => setFehler(e.message)); }, [mandant]);

  // Auftrag laden und – solange er läuft – live verfolgen
  useEffect(() => {
    setAuftrag(null);
    if (auftragId === null) return undefined;
    const abbruch = new AbortController();
    api<Auftrag>(mandant, `/auftraege/${auftragId}`).then((a) => {
      setAuftrag(a);
      if (!ENDE.includes(a.status)) {
        auftragVerfolgen<Auftrag>(mandant, a.id, setAuftrag, abbruch.signal)
          .then(() => api<Auftrag>(mandant, `/auftraege/${a.id}`).then(setAuftrag))
          .catch((e: Error) => { if (e.name !== 'AbortError') setFehler(e.message); });
      }
    }).catch((e: Error) => setFehler(e.message));
    return () => abbruch.abort();
  }, [mandant, auftragId]);

  const starten = useCallback(async (pfad: string, daten: unknown, optionen: { grund?: string } = {}) => {
    setFehler('');
    try {
      const a = await schreiben<Auftrag>(mandant, pfad, 'POST', daten, optionen);
      zeige(a.id);
    } catch (e) { setFehler((e as Error).message); }
  }, [mandant, zeige]);

  const hochladen = async (dateien: Datei[]) => {
    if (!v) return;
    setFehler('');
    const pdf = dateien.filter((d) => d.relativ.toLowerCase().endsWith('.pdf'));
    const andere = dateien.filter((d) => !pdf.includes(d)).map((d) => d.relativ);
    if (!pdf.length) { setFehler('Im gewählten Ordner ist keine PDF-Datei.'); return; }
    if (pdf.length > v.max_dateien) { setFehler(`Höchstens ${v.max_dateien} Dateien je Durchgang.`); return; }
    try {
      const { stapel } = await api<{ stapel: string }>(mandant, '/dokumentenordner/stapel', { method: 'POST' });
      const zuGross: string[] = [];
      for (let i = 0; i < pdf.length; i += 1) {
        const d = pdf[i];
        setLaden(`lädt hoch … ${i + 1} von ${pdf.length}: ${d.relativ}`);
        if (d.datei.size > v.max_mb * 1024 * 1024) { zuGross.push(`${d.relativ} (größer als ${v.max_mb} MB)`); continue; }
        await senden(mandant, `/dokumentenordner/stapel/${stapel}/datei?${new URLSearchParams({
          relativ: d.relativ, geaendert: String(d.datei.lastModified) })}`, d.datei, 'application/pdf');
      }
      setLaden('');
      await starten('/dokumentenordner/pruefen', { stapel, uebersprungen: [...andere, ...zuGross] });
    } catch (e) {
      setLaden('');
      setFehler((e as Error).message);
    }
  };

  const zipHochladen = async (zip: File) => {
    setFehler('');
    try {
      const { stapel } = await api<{ stapel: string }>(mandant, '/dokumentenordner/stapel', { method: 'POST' });
      setLaden(`${zip.name} wird hochgeladen und entpackt …`);
      const r = await senden<{ pdf: number; uebersprungen: string[] }>(mandant, `/dokumentenordner/stapel/${stapel}/zip`,
        zip, 'application/zip');
      setLaden('');
      if (!r.pdf) { setFehler('Im ZIP-Archiv ist keine PDF-Datei.'); return; }
      await starten('/dokumentenordner/pruefen', { stapel, uebersprungen: r.uebersprungen });
    } catch (e) {
      setLaden('');
      setFehler((e as Error).message);
    }
  };

  const fallen = async (e: DragEvent) => {
    e.preventDefault();
    setZiehen(false);
    const eintraege = Array.from(e.dataTransfer.items).map((i) => i.webkitGetAsEntry()).filter((x): x is FileSystemEntry => !!x);
    if (eintraege.length === 1 && eintraege[0].isFile && eintraege[0].name.toLowerCase().endsWith('.zip')) {
      zipHochladen(e.dataTransfer.files[0]);
      return;
    }
    const dateien: Datei[] = [];
    for (const x of eintraege) await ausEintrag(x, '', dateien);
    hochladen(dateien);
  };

  const abbrechen = async () => {
    if (!auftrag) return;
    await api(mandant, `/auftraege/${auftrag.id}/abbrechen`, { method: 'POST' }).catch((e: Error) => setFehler(e.message));
  };
  const verwerfen = async (stapel: string | null) => {
    if (stapel) await schreiben(mandant, `/dokumentenordner/stapel/${stapel}`, 'DELETE', undefined).catch(() => undefined);
    zeige(null);
  };
  const einzeln = async (d: Dok) => {
    if (!d.datei_id) return;
    try {
      await schreiben(mandant, `/dokumentenordner/datei/${d.datei_id}/vertragsscan`, 'POST', undefined);
      oeffneScan(d.datei_id);
    } catch (e) { setFehler((e as Error).message); }
  };

  const e = auftrag?.status === 'fertig' ? auftrag.ergebnis as unknown as Ergebnis : null;
  const ausgefuehrt = auftrag?.art === 'dokumentenordner_ausfuehren';
  const laeuft = auftrag && !ENDE.includes(auftrag.status);
  const sichtbar = (e?.dokumente ?? []).filter((d) => filter === 'alle' || (filter === 'bleiben') === (d.aktion === 'BLEIBT'));

  return (
    <div className="dokumentenordner">
      <div className="liste-kopf">
        <h1>Dokumentenordner</h1>
        <div className="werkzeuge">
          <button className="leise-knopf" onClick={zurueck}>← Zur Vertragsliste</button>
          {auftragId !== null && !laeuft && <button className="leise-knopf" onClick={() => zeige(null)}>Neuer Durchgang</button>}
        </div>
        <p className="leise">Ein Ordner voller PDF-Dokumente wird geprüft: Ist es ein Pachtvertrag oder ein sonstiges
          Dokument, welches Flurstück, welcher Pächter? Eindeutige Dokumente werden abgelegt – erst nach Ihrer Durchsicht.</p>
        {fehler && <p className="warnung" role="alert">{fehler}</p>}
      </div>

      {auftragId === null && v && (
        <div className="ordner-quellen">
          <section className="ordner-kasten" aria-labelledby="quelle-hochladen">
            <h2 id="quelle-hochladen">Ordner hochladen</h2>
            <div className={`ablagezone${ziehen ? ' aktiv' : ''}`} onDragOver={(x) => { x.preventDefault(); setZiehen(true); }}
              onDragLeave={() => setZiehen(false)} onDrop={fallen}>
              <span>Ordner oder ZIP-Datei hierher ziehen oder</span>{' '}
              <button type="button" className="leise-knopf" disabled={Boolean(laden)} onClick={() => ordnerWahl.current?.click()}>
                Ordner wählen …</button>
              <button type="button" className="leise-knopf" disabled={Boolean(laden)} onClick={() => zipWahl.current?.click()}>
                ZIP wählen …</button>
              {/* webkitdirectory: Ordner samt Unterordnern (alle gängigen Browser) */}
              <input ref={ordnerWahl} type="file" hidden aria-label="Ordner wählen" multiple
                {...{ webkitdirectory: '', directory: '' }}
                onChange={(x) => {
                  const liste = Array.from(x.target.files ?? []).map((datei) => ({ datei, relativ: datei.webkitRelativePath || datei.name }));
                  x.target.value = '';
                  hochladen(liste);
                }} />
              <input ref={zipWahl} type="file" hidden accept=".zip,application/zip" aria-label="ZIP-Datei wählen"
                onChange={(x) => { const f = x.target.files?.[0]; x.target.value = ''; if (f) zipHochladen(f); }} />
            </div>
            <p className="feld-hinweis">Nur PDF-Dateien werden geprüft, höchstens {v.max_dateien} je Durchgang und je
              {' '}{v.max_mb} MB. Abgelegte Dateien werden danach aus der Zwischenablage gelöscht.</p>
            <p className="leise" role="status" aria-live="polite">{laden}</p>
          </section>
          {v.eingangsordner && (
            <section className="ordner-kasten" aria-labelledby="quelle-eingang">
              <h2 id="quelle-eingang">Eingangsordner am Server</h2>
              <p>Ordner <strong>{v.eingangsordner_name}</strong> Ihrer Kommune, z. B. vom Scanner befüllt. Abgelegte
                Dateien kommen nach „{v.zielordner}“, alle anderen bleiben liegen.</p>
              {v.automatisch && (
                <p className="leise">Wird alle {v.automatisch.takt_minuten} Minuten automatisch verarbeitet, wenn neue
                  Dateien da sind (nur eindeutige Dokumente).{v.automatisch.letzter && <> Zuletzt {zeitpunkt(v.automatisch.letzter.angelegt_am)}:
                  {' '}{v.automatisch.letzter.status === 'fertig' && v.automatisch.letzter.zahlen
                    ? `${v.automatisch.letzter.zahlen.erledigt ?? 0} abgelegt, ${v.automatisch.letzter.zahlen.bleiben ?? 0} liegen geblieben.`
                    : v.automatisch.letzter.status === 'fehler' ? `Fehler – ${v.automatisch.letzter.fehler}` : 'läuft.'}</>}</p>)}
              <button type="button" className="haupt-knopf" onClick={() => starten('/dokumentenordner/pruefen', { eingang: true })}>
                Eingangsordner jetzt prüfen</button>
            </section>)}
          {!v.ocr && <p className="hinweis">Die Texterkennung ist auf dem Server nicht eingerichtet – Scans ohne Textebene
            bleiben liegen.</p>}
        </div>
      )}

      {auftrag && laeuft && (
        <section className="ordner-kasten" aria-label="Fortschritt">
          <h2>{auftrag.art === 'dokumentenordner_pruefen' ? 'Dokumente werden geprüft …' : 'Dokumente werden abgelegt …'}</h2>
          <progress max={auftrag.fortschritt_n || 1} value={auftrag.fortschritt_n ? auftrag.fortschritt_i : undefined}
            aria-label="Fortschritt" />
          <p className="leise" role="status" aria-live="polite">
            {auftrag.status === 'wartend' ? 'wartet auf den Start …' : auftrag.fortschritt_text}
            {auftrag.fortschritt_n ? ` (${auftrag.fortschritt_i} von ${auftrag.fortschritt_n})` : ''}</p>
          <button type="button" className="leise-knopf" onClick={abbrechen} disabled={auftrag.abbrechen}>
            {auftrag.abbrechen ? 'wird abgebrochen …' : 'Abbrechen'}</button>
        </section>)}

      {auftrag && (auftrag.status === 'fehler' || auftrag.status === 'abgebrochen') && (
        <p className="warnung" role="alert">{auftrag.status === 'fehler' ? auftrag.fehler
          : 'Abgebrochen – es wurde nichts geändert.'}</p>)}

      {e && (
        <section aria-label={ausgefuehrt ? 'Ergebnis' : 'Prüfergebnis'}>
          <h2>{ausgefuehrt ? 'Ergebnis' : 'Prüfergebnis – noch ist nichts geändert'}</h2>
          <ul className="ordner-zahlen">
            <li><strong>{e.zahlen.pdf}</strong> PDF geprüft</li>
            {ausgefuehrt ? <li><strong>{e.zahlen.erledigt}</strong> abgelegt</li>
              : <li><strong>{e.zahlen.klassifiziert}</strong> zum Ablegen</li>}
            <li><strong>{e.zahlen.neue_vertraege}</strong> neue Verträge{e.zahlen.neue_paechter ? ` (${e.zahlen.neue_paechter} neue Pächter)` : ''}</li>
            <li><strong>{e.zahlen.bleiben}</strong> bleiben liegen</li>
            {ausgefuehrt && e.zahlen.fehler > 0 && <li className="warnung"><strong>{e.zahlen.fehler}</strong> mit Fehler</li>}
          </ul>
          {(e.uebersprungen?.length ?? 0) > 0 && (
            <details><summary>{e.uebersprungen!.length} Datei(en) übersprungen (kein PDF bzw. zu groß)</summary>
              <ul>{e.uebersprungen!.map((u) => <li key={u}>{u}</li>)}</ul></details>)}
          <div className="werkzeuge">
            <label htmlFor="ordner-filter">Zeigen</label>
            <select id="ordner-filter" value={filter} onChange={(x) => setFilter(x.target.value as typeof filter)}>
              <option value="alle">alle Dokumente</option>
              <option value="ablegen">{ausgefuehrt ? 'abgelegte' : 'abzulegende'}</option>
              <option value="bleiben">liegenbleibende</option>
            </select>
          </div>
          <div className="tabelle-rahmen" tabIndex={0} role="region" aria-label="Dokumente">
            <table className="tabelle ordner-tabelle">
              <thead><tr><th>Datei</th><th>Art</th><th>Flurstück</th><th>Pächter</th><th>Ergebnis</th></tr></thead>
              <tbody>
                {sichtbar.map((d) => (
                  <tr key={d.relativ} className={d.aktion === 'BLEIBT' ? 'bleibt' : ''}>
                    <td>{d.relativ}</td><td>{d.art ?? '–'}</td><td>{d.flurstueck || '–'}</td><td>{d.paechter || '–'}</td>
                    <td>
                      {d.aktion === 'BLEIBT' ? <span className="leise">bleibt liegen</span>
                        : ausgefuehrt && !d.erledigt ? <span className="warnung">nicht abgelegt</span>
                          : <>{ausgefuehrt ? '✓ ' : ''}{d.aktion === 'NEUER_VERTRAG' ? 'neuer Vertrag ' : 'ablegen bei '}
                            {ausgefuehrt && d.vertragsnummer
                              ? <button type="button" className="verweis-knopf" onClick={() => oeffneVertrag(d.vertragsnummer!)}>{d.vertragsnummer}</button>
                              : d.vertragsnummer}</>}
                      {d.fehler && <div className="warnung">{d.fehler}</div>}
                      {d.gruende.map((g) => <div key={g} className="leise klein">{g}</div>)}
                      {d.hinweise.map((h) => <div key={h} className="hinweis klein">{h}</div>)}
                      {ausgefuehrt && d.aktion === 'BLEIBT' && d.datei_id && (
                        <button type="button" className="leise-knopf klein" onClick={() => einzeln(d)}>
                          Im Vertragsscan prüfen</button>)}
                    </td>
                  </tr>))}
                {!sichtbar.length && <tr><td colSpan={5} className="leise">Keine Dokumente.</td></tr>}
              </tbody>
            </table>
          </div>

          {!ausgefuehrt && (
            <>
              <Begruendung wert={grund} setze={setGrund} pflicht="" />
              <div className="knoepfe">
                <button type="button" className="haupt-knopf" disabled={!e.zahlen.klassifiziert}
                  onClick={() => starten('/dokumentenordner/ausfuehren', { plan_id: e.plan_id }, { grund })}>
                  {e.zahlen.klassifiziert} Dokument(e) ablegen</button>
                <button type="button" className="leise-knopf" onClick={() => verwerfen(e.stapel)}>Verwerfen</button>
              </div>
            </>)}
          {ausgefuehrt && (
            <div className="knoepfe">
              {e.protokoll && <button type="button" className="leise-knopf"
                onClick={() => speichern(new Blob([e.protokoll!], { type: 'text/plain;charset=utf-8' }), 'Protokoll Dokumentenordner.txt')}>
                Protokoll speichern</button>}
              {e.stapel && e.zahlen.bleiben > 0 && (
                <button type="button" className="leise-knopf" onClick={() => verwerfen(e.stapel)}>
                  Liegengebliebene verwerfen</button>)}
            </div>)}
        </section>)}
    </div>
  );
}
