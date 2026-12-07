// Dokumente hochladen und Angaben ändern (Phase 2.7, #308). Ziehen und Ablegen oder Dateiauswahl; je Datei Art,
// Bezeichnung, Datum, Bemerkung. Scans werden als neue Version gespeichert (wahlweise aktiv).
import { useEffect, useRef, useState, type DragEvent } from 'react';
import { api } from '../anmeldung';
import { Bearbeitung, Eingabe, Feld, Textbereich } from '../bearbeiten/Bearbeitung';
import { hochladen } from '../bearbeiten/schreiben';
import { Ladefehler, Ladezustand } from '../zustand';
import { Schliessen } from '../symbole';

type Art = { code: string; bezeichnung: string; versioniert: boolean; einzeln: boolean; endungen: string[] };
type Vorgaben = { arten: Art[]; max_mb: number; vorschlaege: string[] };
type Eintrag = { datei: File; art: string; bezeichnung: string; datum: string; bemerkung: string; aktiv: boolean;
  zustand: 'wartet' | 'laedt' | 'fertig' | 'fehler'; meldung: string };

const heute = () => new Date().toISOString().slice(0, 10);
const endung = (name: string) => (name.includes('.') ? name.split('.').pop()!.toLowerCase() : '');

export function DokumentHochladen({ mandant, nummer, fertig }: { mandant: string; nummer: string;
  fertig: (anzahl: number) => void }) {
  const [v, setV] = useState<Vorgaben | null>(null);
  const [liste, setListe] = useState<Eintrag[]>([]);
  const [ziehen, setZiehen] = useState(false);
  const [laeuft, setLaeuft] = useState(false);
  const auswahl = useRef<HTMLInputElement>(null);
  const [ladefehler, setLadefehler] = useState('');
  useEffect(() => {
    api<Vorgaben>(mandant, '/dokument-vorgaben').then(setV).catch((e: Error) => setLadefehler(e.message));
  }, [mandant]);

  const aufnehmen = (dateien: FileList | File[]) => {
    const neu = Array.from(dateien).map((datei): Eintrag => {
      const scan = /scan|vertrag/i.test(datei.name) && ['pdf', 'tif', 'tiff', 'png', 'jpg', 'jpeg'].includes(endung(datei.name));
      return { datei, art: scan ? 'VERTRAG_SCAN' : 'SONSTIGES', bezeichnung: datei.name.replace(/\.[^.]+$/, ''),
        datum: heute(), bemerkung: '', aktiv: true, zustand: 'wartet', meldung: '' };
    });
    setListe((l) => [...l, ...neu]);
  };
  const setze = (i: number, teil: Partial<Eintrag>) => setListe((l) => l.map((e, j) => (j === i ? { ...e, ...teil } : e)));
  const pruefen = (e: Eintrag): string => {
    const art = v?.arten.find((a) => a.code === e.art);
    if (art && !art.endungen.includes(endung(e.datei.name))) return `Dateityp .${endung(e.datei.name)} hier nicht zugelassen (${art.endungen.join(', ')}).`;
    if (v && e.datei.size > v.max_mb * 1024 * 1024) return `größer als ${v.max_mb} MB`;
    if (e.art === 'SONSTIGES' && !e.bezeichnung.trim()) return 'Bitte eine Bezeichnung angeben.';
    return '';
  };

  const alleHochladen = async () => {
    setLaeuft(true);
    let ok = 0;
    for (let i = 0; i < liste.length; i += 1) {
      const e = liste[i];
      if (e.zustand === 'fertig') continue;
      const fehler = pruefen(e);
      if (fehler) { setze(i, { zustand: 'fehler', meldung: fehler }); continue; }
      setze(i, { zustand: 'laedt', meldung: '' });
      try {
        const r = await hochladen<{ id: number; pruefhinweise?: string[] }>(mandant,
          `/vertraege/${encodeURIComponent(nummer)}/dokumente`, e.datei, {
            art: e.art, dateiname: e.datei.name, bezeichnung: e.bezeichnung, datum: e.datum, bemerkung: e.bemerkung,
            aktiv: String(e.aktiv) });
        // Hinweise der Dateiprüfung (#45), z. B. aktive Inhalte im PDF: gespeichert, aber sichtbar gemeldet
        setze(i, { zustand: 'fertig', meldung: (r.pruefhinweise ?? []).join(' ') });
        ok += 1;
      } catch (x) {
        setze(i, { zustand: 'fehler', meldung: (x as Error).message });
      }
    }
    setLaeuft(false);
    if (ok) fertig(ok);
  };

  const fallen = (e: DragEvent) => {
    e.preventDefault();
    setZiehen(false);
    if (e.dataTransfer.files.length) aufnehmen(e.dataTransfer.files);
  };

  return (
    <div className="hochladen">
      <div className={`ablagezone${ziehen ? ' aktiv' : ''}`} onDragOver={(e) => { e.preventDefault(); setZiehen(true); }}
        onDragLeave={() => setZiehen(false)} onDrop={fallen}>
        <span>Dateien hierher ziehen oder</span>{' '}
        <button type="button" className="leise-knopf" onClick={() => auswahl.current?.click()}>Dateien wählen …</button>
        <input ref={auswahl} type="file" multiple hidden aria-label="Dateien zum Hochladen wählen"
          onChange={(e) => { if (e.target.files) aufnehmen(e.target.files); e.target.value = ''; }} />
        {v && <span className="feld-hinweis">höchstens {v.max_mb} MB je Datei</span>}
      </div>
      {ladefehler && <Ladefehler text={ladefehler} />}
      {liste.length > 0 && v && (
        <>
          <ul className="hochladen-liste">
            {liste.map((e, i) => (
              <li key={`${e.datei.name}-${i}`} className={`hochladen-eintrag ${e.zustand}`}>
                <div className="hochladen-kopf"><strong>{e.datei.name}</strong>
                  <span className="leise">{Math.max(1, Math.round(e.datei.size / 1024)).toLocaleString('de-DE')} KB</span>
                  <span role="status" className={e.zustand === 'fehler' || (e.zustand === 'fertig' && e.meldung)
                    ? 'warnung' : 'leise'}>
                    {e.zustand === 'laedt' ? 'lädt hoch …'
                      : e.zustand === 'fertig' ? `✓ gespeichert${e.meldung ? ` – ${e.meldung}` : ''}` : e.meldung}</span>
                  {e.zustand !== 'laedt' && e.zustand !== 'fertig' && (
                    <button type="button" className="leise-knopf klein" aria-label={`${e.datei.name} entfernen`}
                      onClick={() => setListe((l) => l.filter((_, j) => j !== i))}><Schliessen /></button>)}
                </div>
                {e.zustand !== 'fertig' && (
                  <div className="formular">
                    <div className="feld"><label htmlFor={`art-${i}`}>Art</label>
                      <select id={`art-${i}`} value={e.art} onChange={(x) => setze(i, { art: x.target.value })}>
                        {v.arten.map((a) => <option key={a.code} value={a.code}>{a.bezeichnung}</option>)}
                      </select></div>
                    <div className="feld breit"><label htmlFor={`bez-${i}`}>Bezeichnung{e.art === 'SONSTIGES' ? ' *' : ''}</label>
                      <input id={`bez-${i}`} value={e.bezeichnung} list="dok-vorschlaege"
                        onChange={(x) => setze(i, { bezeichnung: x.target.value })} /></div>
                    <div className="feld"><label htmlFor={`dat-${i}`}>Datum</label>
                      <input id={`dat-${i}`} type="date" value={e.datum} onChange={(x) => setze(i, { datum: x.target.value })} /></div>
                    <div className="feld breit"><label htmlFor={`bem-${i}`}>Bemerkung</label>
                      <input id={`bem-${i}`} value={e.bemerkung} onChange={(x) => setze(i, { bemerkung: x.target.value })} /></div>
                    {e.art === 'VERTRAG_SCAN' && (
                      <label className="zeile"><input type="checkbox" checked={e.aktiv} onChange={(x) => setze(i, { aktiv: x.target.checked })} />{' '}
                        als aktive Version</label>)}
                  </div>)}
              </li>))}
          </ul>
          <datalist id="dok-vorschlaege">{v.vorschlaege.map((s) => <option key={s} value={s} />)}</datalist>
          <div className="knoepfe">
            <button type="button" className="haupt-knopf" onClick={alleHochladen}
              disabled={laeuft || !liste.some((e) => e.zustand !== 'fertig')}>
              {laeuft ? 'lädt hoch …' : `${liste.filter((e) => e.zustand !== 'fertig').length} hochladen`}</button>
            <button type="button" className="leise-knopf" onClick={() => setListe([])} disabled={laeuft}>Liste leeren</button>
          </div>
        </>
      )}
    </div>
  );
}

const ANGABEN = [{ name: 'titel', titel: 'Bezeichnung' }, { name: 'dokument_datum', titel: 'Datum' },
  { name: 'bemerkung', titel: 'Bemerkung' }];

export function DokumentAngaben({ mandant, id, fertig }: { mandant: string; id: number; fertig: () => void }) {
  const [a, setA] = useState<{ titel: string; dokument_datum: string | null; bemerkung: string | null; version: string } | null>(null);
  const [ladefehler, setLadefehler] = useState('');
  useEffect(() => {
    api<NonNullable<typeof a>>(mandant, `/dokumente/${id}/angaben`).then(setA).catch((e: Error) => setLadefehler(e.message));
  }, [mandant, id]);
  if (!a) return <Ladezustand fehler={ladefehler} />;
  return (
    <Bearbeitung mandant={mandant} objekt={{ art: 'DOKUMENT', schluessel: String(id) }} titel={a.titel}
      ausgang={{ titel: a.titel, dokument_datum: a.dokument_datum, bemerkung: a.bemerkung }} version={a.version}
      felder={ANGABEN} pfad={`/dokumente/${id}`} gespeichert={fertig} abbrechen={fertig}
      pruefen={(w) => ({ titel: String(w.titel ?? '').trim() ? '' : 'Bitte eine Bezeichnung angeben.',
        dokument_datum: w.dokument_datum ? '' : 'Bitte das Datum angeben.' })}>
      {(w, setze) => (
        <>
          <Feld name="titel" titel="Bezeichnung" werte={w} setze={setze} pflicht breit />
          <Eingabe name="dokument_datum" titel="Datum" werte={w} setze={setze} typ="date" pflicht />
          <Textbereich name="bemerkung" titel="Bemerkung" werte={w} setze={setze} zeilen={2} />
        </>
      )}
    </Bearbeitung>
  );
}
