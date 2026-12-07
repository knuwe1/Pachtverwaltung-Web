// Erfassen im Außendienst (#399) – mit und ohne Netz, alles verschlüsselt auf dem Gerät, übertragen wird später (#400):
// Feststellung (Kategorie, Text, Bezug, Ort, Fotos), Flächenvorschlag (gezeichnet), Notiz am Vertrag, Einträge von
// Aufgaben abhaken bzw. Aufgabe als erledigt melden. Fotos werden auf dem Gerät verkleinert (JPEG, längste Kante je
// Kommune, Standard 2.048 px); dabei fallen eingebettete Metadaten (EXIF mit GPS und Gerät) weg.
import { useEffect, useRef, useState, type FormEvent } from 'react';
import { datum, zahl, zeitpunkt } from '../format';
import type { GeoJsonGeometrie } from '../karte/zeichnen';
import * as speicher from './speicher';

export type ErfassenVorgaben = { kategorien: string[]; fotos_je_auftrag: number; fotos_je_feststellung: number;
  foto_kante_px: number };
export const VORGABEN_STANDARD: ErfassenVorgaben = { kategorien: ['Bewirtschaftung', 'Grenze/Fläche', 'Schaden',
  'Auflagen', 'Sonstiges'], fotos_je_auftrag: 50, fotos_je_feststellung: 10, foto_kante_px: 2048 };
export type Ort = { standort: [number, number] | null; genauigkeit: number | null; mitte: [number, number] | null };
type VertragKurz = { id: number; vertragsnummer: string; lose: { id: number; los_bezeichnung: string }[] };

export const ART_TEXT: Record<speicher.Erfassung['art'], string> = { feststellung: 'Feststellung', flaeche: 'Flächenvorschlag',
  aufgabe_objekt: 'Aufgabe abgehakt', aufgabe: 'Aufgabe erledigt', notiz: 'Notiz' };
const koordinaten = (p: [number, number]) => `${zahl(p[0], 1)} / ${zahl(p[1], 1)}`;
const neueId = () => crypto.randomUUID();

/** Foto lesen: direkt aus der Datei (ohne Blob-Adresse, die manche Browser ohne Netz nicht laden, #401), sonst als Bild. */
async function bildLesen(datei: Blob): Promise<{ bild: CanvasImageSource; breite: number; hoehe: number; fertig: () => void }> {
  if ('createImageBitmap' in window) {
    try {
      const b = await createImageBitmap(datei, { imageOrientation: 'from-image' });
      return { bild: b, breite: b.width, hoehe: b.height, fertig: () => b.close() };
    } catch { /* weiter mit dem Bild */ }
  }
  const url = URL.createObjectURL(datei);
  const bild = new Image();
  bild.src = url;
  try {
    await bild.decode();
  } catch {
    URL.revokeObjectURL(url);
    throw new Error('Das Foto ließ sich nicht lesen – bitte noch einmal aufnehmen oder ein anderes wählen.');
  }
  return { bild, breite: bild.naturalWidth, hoehe: bild.naturalHeight, fertig: () => URL.revokeObjectURL(url) };
}

/** Foto auf dem Gerät verkleinern; das Neuzeichnen entfernt eingebettete Metadaten (EXIF). JPEG, wo der Browser
 * es nicht erzeugen kann PNG (der Server nimmt beides an). */
export async function verkleinern(datei: Blob, kante: number): Promise<Blob> {
  const { bild, breite, hoehe, fertig } = await bildLesen(datei);
  try {
    const f = Math.min(1, kante / Math.max(breite, hoehe));
    const c = document.createElement('canvas');
    c.width = Math.max(1, Math.round(breite * f));
    c.height = Math.max(1, Math.round(hoehe * f));
    c.getContext('2d')!.drawImage(bild, 0, 0, c.width, c.height);
    return await new Promise<Blob>((ok, fehler) => c.toBlob((b) => (b ? ok(b) : fehler(new Error('Das Foto ließ sich nicht verkleinern.'))),
      'image/jpeg', 0.82));
  } finally {
    fertig();
  }
}

type NeuesFoto = { foto: speicher.Foto; blob?: Blob; url: string };

/** Fotos einer Erfassung: aufnehmen bzw. auswählen, Vorschau, entfernen; die Obergrenzen der Kommune gelten. */
function FotoWahl({ fotos, setFotos, max, frei, kante, ort }: {
  fotos: NeuesFoto[]; setFotos: (f: NeuesFoto[]) => void; max: number; frei: number; kante: number; ort: [number, number] | null }) {
  const [fehler, setFehler] = useState('');
  const [laeuft, setLaeuft] = useState(false);
  const eingabe = useRef<HTMLInputElement>(null);
  const grenze = Math.min(max, fotos.length + frei);
  const dazu = async (dateien: FileList | null) => {
    if (!dateien?.length) return;
    setFehler('');
    const platz = grenze - fotos.length;
    if (dateien.length > platz) setFehler(platz <= 0 ? 'Keine weiteren Fotos möglich.' : `Nur noch ${platz} Foto(s) möglich – die übrigen bleiben weg.`);
    setLaeuft(true);
    const neu: NeuesFoto[] = [];
    try {
      for (const d of [...dateien].slice(0, Math.max(0, platz))) {
        const blob = await verkleinern(d, kante);
        neu.push({ foto: { id: neueId(), aufgenommen_am: new Date().toISOString(), punkt: ort, groesse: blob.size, typ: blob.type },
          blob, url: URL.createObjectURL(blob) });
      }
    } catch (e) {
      setFehler((e as Error).message);
    } finally {
      setLaeuft(false);
      if (eingabe.current) eingabe.current.value = '';
    }
    setFotos([...fotos, ...neu]);
  };
  return (
    <fieldset className="foto-wahl">
      <legend>Fotos ({fotos.length} von höchstens {grenze})</legend>
      <label className="leise-knopf foto-knopf" aria-disabled={fotos.length >= grenze}>
        <input ref={eingabe} type="file" accept="image/*" capture="environment" multiple className="sr-only"
          disabled={fotos.length >= grenze || laeuft} onChange={(e) => void dazu(e.target.files)} />
        {laeuft ? 'Fotos werden verkleinert …' : 'Foto aufnehmen oder auswählen'}</label>
      {fehler && <p className="hinweis" role="status">{fehler}</p>}
      {fotos.length > 0 && (
        <ul className="foto-liste">{fotos.map((f, i) => (
          <li key={f.foto.id}><img src={f.url} alt={`Foto ${i + 1}`} />
            <button type="button" className="leise-knopf klein" aria-label={`Foto ${i + 1} entfernen`}
              onClick={() => { URL.revokeObjectURL(f.url); setFotos(fotos.filter((x) => x !== f)); }}>Entfernen</button></li>))}</ul>)}
    </fieldset>);
}

/** vorhandene Fotos einer Erfassung als Vorschau laden */
function useFotos(paketId: number, schluessel: CryptoKey, e: speicher.Erfassung | null): [NeuesFoto[], (f: NeuesFoto[]) => void] {
  const [fotos, setFotos] = useState<NeuesFoto[]>([]);
  useEffect(() => {
    let aktiv = true;
    void Promise.all((e?.fotos ?? []).map(async (foto) => {
      const b = await speicher.fotoLesen(paketId, foto.id, schluessel);
      return { foto, url: b ? URL.createObjectURL(b) : '' };
    })).then((l) => { if (aktiv) setFotos(l); });
    return () => { aktiv = false; };
  }, [paketId, schluessel, e?.id]);  // eslint-disable-line react-hooks/exhaustive-deps
  return [fotos, setFotos];
}

/** Fotos speichern bzw. entfernte löschen; liefert die Liste für die Erfassung. */
async function fotosSichern(paketId: number, schluessel: CryptoKey, alt: speicher.Foto[], neu: NeuesFoto[]): Promise<speicher.Foto[]> {
  for (const f of neu) if (f.blob) await speicher.fotoSpeichern(paketId, schluessel, f.foto.id, f.blob);
  for (const f of alt) if (!neu.some((x) => x.foto.id === f.id)) await speicher.fotoLoeschen(paketId, f.id);
  return neu.map((f) => f.foto);
}

type FormProps = { paketId: number; schluessel: CryptoKey; vorgaben: ErfassenVorgaben; vertraege: VertragKurz[];
  flurstuecke: { gml_id: string; nr: string }[]; fotosImAuftrag: number; ort: Ort; vorlage: speicher.Erfassung | null;
  vertragId: number | null; fertig: (e: speicher.Erfassung | null) => void };

export function FeststellungForm({ paketId, schluessel, vorgaben, vertraege, flurstuecke, fotosImAuftrag, ort, vorlage,
  vertragId, fertig }: FormProps) {
  const [kategorie, setKategorie] = useState(vorlage?.kategorie ?? vorgaben.kategorien[0] ?? '');
  const [text, setText] = useState(vorlage?.text ?? '');
  const [vertrag, setVertrag] = useState(String(vorlage?.vertrag_id ?? vertragId ?? ''));
  const [los, setLos] = useState(String(vorlage?.los_id ?? ''));
  const [gml, setGml] = useState(vorlage?.gml_id ?? '');
  const [ortWahl, setOrtWahl] = useState<'standort' | 'mitte' | 'ohne' | 'bisher'>(vorlage?.punkt ? 'bisher' : ort.standort ? 'standort' : 'mitte');
  const [fotos, setFotos] = useFotos(paketId, schluessel, vorlage);
  const [fehler, setFehler] = useState('');
  const titel = useRef<HTMLHeadingElement>(null);
  useEffect(() => { titel.current?.focus(); }, []);
  const v = vertraege.find((x) => String(x.id) === vertrag);
  const punkt = ortWahl === 'standort' ? ort.standort : ortWahl === 'mitte' ? ort.mitte : ortWahl === 'bisher' ? vorlage?.punkt ?? null : null;
  const frei = vorgaben.fotos_je_auftrag - fotosImAuftrag + (vorlage?.fotos.length ?? 0) - fotos.length;
  const speichern = async (ev: FormEvent) => {
    ev.preventDefault();
    if (!text.trim()) { setFehler('Bitte beschreiben, was festgestellt wurde.'); document.getElementById('fs-text')?.focus(); return; }
    const jetzt = new Date().toISOString();
    const e: speicher.Erfassung = { id: vorlage?.id ?? neueId(), art: 'feststellung', erstellt_am: vorlage?.erstellt_am ?? jetzt,
      geaendert_am: jetzt, text: text.trim(), kategorie, vertrag_id: v?.id ?? null, los_id: los ? Number(los) : null,
      gml_id: gml || null, punkt, genauigkeit: ortWahl === 'standort' ? ort.genauigkeit : null,
      fotos: await fotosSichern(paketId, schluessel, vorlage?.fotos ?? [], fotos.map((f) => (punkt && !f.foto.punkt
        ? { ...f, foto: { ...f.foto, punkt } } : f))) };
    await speicher.erfassungSpeichern(paketId, schluessel, e);
    fertig(e);
  };
  return (
    <form className="detail erfassen" onSubmit={(ev) => void speichern(ev)} noValidate aria-labelledby="fs-titel">
      <h2 id="fs-titel" ref={titel} tabIndex={-1}>{vorlage ? 'Feststellung ändern' : 'Feststellung erfassen'}</h2>
      <div className="formular">
        <div className="feld"><label htmlFor="fs-kategorie">Kategorie</label>
          <select id="fs-kategorie" value={kategorie} onChange={(e) => setKategorie(e.target.value)}>
            {vorgaben.kategorien.map((k) => <option key={k}>{k}</option>)}</select></div>
        <div className="feld breit"><label htmlFor="fs-text">Was wurde festgestellt? *</label>
          <textarea id="fs-text" rows={4} value={text} onChange={(e) => setText(e.target.value)}
            aria-invalid={Boolean(fehler)} aria-describedby={fehler ? 'fs-fehler' : undefined} /></div>
        <div className="feld"><label htmlFor="fs-vertrag">Vertrag</label>
          <select id="fs-vertrag" value={vertrag} onChange={(e) => { setVertrag(e.target.value); setLos(''); }}>
            <option value="">– keiner –</option>
            {vertraege.map((x) => <option key={x.id} value={x.id}>{x.vertragsnummer}</option>)}</select></div>
        <div className="feld"><label htmlFor="fs-los">Los</label>
          <select id="fs-los" value={los} disabled={!v} onChange={(e) => setLos(e.target.value)}>
            <option value="">– keins –</option>
            {v?.lose.map((lo) => <option key={lo.id} value={lo.id}>{lo.los_bezeichnung}</option>)}</select></div>
        <div className="feld"><label htmlFor="fs-flurstueck">Flurstück</label>
          <select id="fs-flurstueck" value={gml} onChange={(e) => setGml(e.target.value)}>
            <option value="">– keins –</option>
            {flurstuecke.map((f) => <option key={f.gml_id} value={f.gml_id}>{f.nr}</option>)}</select></div>
      </div>
      <fieldset className="auswahl-gruppe"><legend>Ort</legend>
        {vorlage?.punkt && <label><input type="radio" name="fs-ort" checked={ortWahl === 'bisher'} onChange={() => setOrtWahl('bisher')} />
          {' '}wie bisher ({koordinaten(vorlage.punkt)})</label>}
        <label><input type="radio" name="fs-ort" checked={ortWahl === 'standort'} disabled={!ort.standort}
          onChange={() => setOrtWahl('standort')} />{' '}mein Standort{ort.standort
            ? ` (±${Math.max(1, Math.round(ort.genauigkeit ?? 0))} m)` : ' – in der Karte „Mein Standort“ einschalten'}</label>
        <label><input type="radio" name="fs-ort" checked={ortWahl === 'mitte'} disabled={!ort.mitte}
          onChange={() => setOrtWahl('mitte')} />{' '}Kartenmitte (Fadenkreuz){ort.mitte ? ` – ${koordinaten(ort.mitte)}` : ''}</label>
        <label><input type="radio" name="fs-ort" checked={ortWahl === 'ohne'} onChange={() => setOrtWahl('ohne')} />{' '}ohne Ort</label>
      </fieldset>
      <FotoWahl fotos={fotos} setFotos={setFotos}
        max={vorgaben.fotos_je_feststellung} frei={Math.max(0, frei)} kante={vorgaben.foto_kante_px} ort={punkt} />
      {fehler && <p id="fs-fehler" className="warnung" role="alert">{fehler}</p>}
      <div className="knoepfe">
        <button type="submit" className="haupt-knopf">Auf dem Gerät speichern</button>
        <button type="button" className="leise-knopf" onClick={() => fertig(null)}>Abbrechen</button>
      </div>
    </form>);
}

export function FlaecheForm({ paketId, schluessel, vertraege, vorlage, vertragId, geometrie, flaeche, losUmriss, fertig }: {
  paketId: number; schluessel: CryptoKey; vertraege: VertragKurz[]; vorlage: speicher.Erfassung | null; vertragId: number | null;
  geometrie: GeoJsonGeometrie | null; flaeche: number | null;
  /** Umriss eines Loses im Paket (Paketstand) – geht für den Vergleich im Büro mit */
  losUmriss: (losId: number) => GeoJsonGeometrie | null; fertig: (e: speicher.Erfassung | null) => void }) {
  const [vertrag, setVertrag] = useState(String(vorlage?.vertrag_id ?? vertragId ?? ''));
  const [los, setLos] = useState(String(vorlage?.los_id ?? ''));
  const [text, setText] = useState(vorlage?.text ?? '');
  const [fehler, setFehler] = useState('');
  const titel = useRef<HTMLHeadingElement>(null);
  useEffect(() => { titel.current?.focus(); }, []);
  const v = vertraege.find((x) => String(x.id) === vertrag);
  const speichern = async (ev: FormEvent) => {
    ev.preventDefault();
    if (!geometrie) { setFehler('Bitte zuerst die Fläche in der Karte zeichnen und abschließen.'); return; }
    const jetzt = new Date().toISOString();
    const e: speicher.Erfassung = { id: vorlage?.id ?? neueId(), art: 'flaeche', erstellt_am: vorlage?.erstellt_am ?? jetzt,
      geaendert_am: jetzt, text: text.trim(), vertrag_id: v?.id ?? null, los_id: los ? Number(los) : null,
      geometrie, flaeche_m2: flaeche, geometrie_paket: los ? losUmriss(Number(los)) : null, fotos: [] };
    await speicher.erfassungSpeichern(paketId, schluessel, e);
    fertig(e);
  };
  return (
    <form className="detail erfassen" onSubmit={(ev) => void speichern(ev)} noValidate aria-labelledby="fl-titel">
      <h2 id="fl-titel" ref={titel} tabIndex={-1}>{vorlage ? 'Flächenvorschlag ändern' : 'Fläche vorschlagen'}</h2>
      <p className="leise">In der Karte die Fläche zeichnen (z. B. die tatsächlich bewirtschaftete Grenze); Punkte rasten an
        Flurstücken und Pachtflächen ein. Ohne Zeiger: Karte fokussieren, Enter setzt einen Punkt im Fadenkreuz, oder
        „Ohne Zeiger zeichnen“ unter der Karte.</p>
      <p role="status" aria-live="polite">{geometrie ? `Gezeichnet: ${zahl(flaeche ?? 0, 0)} m²` : 'Noch keine Fläche gezeichnet.'}</p>
      <div className="formular">
        <div className="feld"><label htmlFor="fl-vertrag">Vertrag</label>
          <select id="fl-vertrag" value={vertrag} onChange={(e) => { setVertrag(e.target.value); setLos(''); }}>
            <option value="">– neue Fläche, kein Vertrag –</option>
            {vertraege.map((x) => <option key={x.id} value={x.id}>{x.vertragsnummer}</option>)}</select></div>
        <div className="feld"><label htmlFor="fl-los">Los</label>
          <select id="fl-los" value={los} disabled={!v} onChange={(e) => setLos(e.target.value)}>
            <option value="">– neue Fläche –</option>
            {v?.lose.map((lo) => <option key={lo.id} value={lo.id}>{lo.los_bezeichnung}</option>)}</select></div>
        <div className="feld breit"><label htmlFor="fl-text">Bemerkung</label>
          <textarea id="fl-text" rows={3} value={text} onChange={(e) => setText(e.target.value)} /></div>
      </div>
      {fehler && <p className="warnung" role="alert">{fehler}</p>}
      <div className="knoepfe">
        <button type="submit" className="haupt-knopf">Auf dem Gerät speichern</button>
        <button type="button" className="leise-knopf" onClick={() => fertig(null)}>Abbrechen</button>
      </div>
    </form>);
}

export function NotizForm({ paketId, schluessel, vertragId, vorlage, fertig }: { paketId: number; schluessel: CryptoKey;
  vertragId: number; vorlage: speicher.Erfassung | null; fertig: (e: speicher.Erfassung | null) => void }) {
  const [text, setText] = useState(vorlage?.text ?? '');
  const [fehler, setFehler] = useState('');
  const speichern = async (ev: FormEvent) => {
    ev.preventDefault();
    if (!text.trim()) { setFehler('Bitte einen Text eingeben.'); document.getElementById('notiz-text')?.focus(); return; }
    const jetzt = new Date().toISOString();
    const e: speicher.Erfassung = { id: vorlage?.id ?? neueId(), art: 'notiz', erstellt_am: vorlage?.erstellt_am ?? jetzt,
      geaendert_am: jetzt, text: text.trim(), vertrag_id: vertragId, fotos: [] };
    await speicher.erfassungSpeichern(paketId, schluessel, e);
    fertig(e);
  };
  return (
    <form className="tafel" onSubmit={(ev) => void speichern(ev)} noValidate aria-label="Notiz zum Vertrag">
      <label htmlFor="notiz-text">Notiz zum Vertrag *</label>
      <textarea id="notiz-text" rows={3} value={text} autoFocus onChange={(e) => setText(e.target.value)}
        aria-invalid={Boolean(fehler)} aria-describedby={fehler ? 'notiz-fehler' : undefined} />
      {fehler && <p id="notiz-fehler" className="warnung" role="alert">{fehler}</p>}
      <div className="knoepfe">
        <button type="submit" className="haupt-knopf">Notiz speichern</button>
        <button type="button" className="leise-knopf" onClick={() => fertig(null)}>Abbrechen</button>
      </div>
    </form>);
}

type Aufgabe = { id: number; titel: string; faellig_am: string | null; beschreibung: string | null;
  objekte: { id: number; bezeichnung: string; erledigt: boolean; vertrag_id: number | null }[] };

/** Offene Aufgaben eines Vertrags: Einträge abhaken (mit Notiz), Aufgabe als erledigt melden. */
export function AufgabenAbhaken({ paketId, schluessel, vertragId, aufgaben, erfassungen, geaendert }: { paketId: number;
  schluessel: CryptoKey; vertragId: number; aufgaben: Aufgabe[]; erfassungen: speicher.Erfassung[];
  geaendert: () => void }) {
  // sofort anzeigen, im Hintergrund speichern (Schlüssel: o<id> bzw. a<id>)
  const [lokal, setLokal] = useState<Record<string, boolean>>({});
  const zuObjekt = (id: number) => erfassungen.find((e) => e.art === 'aufgabe_objekt' && e.objekt_id === id);
  const zuAufgabe = (id: number) => erfassungen.find((e) => e.art === 'aufgabe' && e.aufgabe_id === id);
  const setzen = async (vorhanden: speicher.Erfassung | undefined, neu: Omit<speicher.Erfassung, 'id' | 'erstellt_am' | 'geaendert_am' | 'fotos'>, an: boolean) => {
    const k = neu.art === 'aufgabe' ? `a${neu.aufgabe_id}` : `o${neu.objekt_id}`;
    setLokal((x) => ({ ...x, [k]: an }));
    // zurück auf den Stand im Paket: die Erfassung entfällt
    if (!an && vorhanden) await speicher.erfassungLoeschen(paketId, vorhanden);
    else {
      const jetzt = new Date().toISOString();
      await speicher.erfassungSpeichern(paketId, schluessel, { ...neu, id: vorhanden?.id ?? neueId(),
        erstellt_am: vorhanden?.erstellt_am ?? jetzt, geaendert_am: jetzt, fotos: [], text: vorhanden?.text ?? neu.text });
    }
    geaendert();
  };
  const notiz = async (e: speicher.Erfassung, text: string) => {
    if (text === e.text) return;
    await speicher.erfassungSpeichern(paketId, schluessel, { ...e, text, geaendert_am: new Date().toISOString() });
    geaendert();
  };
  if (!aufgaben.length) return <p className="leise">Keine.</p>;
  return (
    <ul className="offline-aufgaben">{aufgaben.map((a) => {
      const erledigt = zuAufgabe(a.id);
      const eigene = a.objekte.filter((o) => o.vertrag_id === vertragId);
      return (
        <li key={a.id}>
          <strong>{a.titel}</strong>{a.faellig_am ? ` · fällig ${datum(a.faellig_am)}` : ''}
          {a.beschreibung && <p className="leise">{a.beschreibung}</p>}
          {eigene.length > 0 && (
            <ul className="abhaken">{eigene.map((o) => {
              const e = zuObjekt(o.id);
              const an = lokal[`o${o.id}`] ?? (e ? Boolean(e.erledigt) : o.erledigt);
              return (
                <li key={o.id}>
                  <label><input type="checkbox" checked={an} disabled={o.erledigt}
                    onChange={(ev) => void setzen(e, { art: 'aufgabe_objekt', aufgabe_id: a.id, objekt_id: o.id, vertrag_id: vertragId,
                      erledigt: true, text: '' }, ev.target.checked)} />
                    {' '}{o.bezeichnung}{o.erledigt ? ' (schon erledigt)' : ''}</label>
                  {e && <input className="notiz-feld" aria-label={`Notiz zu ${o.bezeichnung}`} defaultValue={e.text}
                    placeholder="Notiz (optional)" onBlur={(ev) => void notiz(e, ev.target.value.trim())} />}
                </li>);
            })}</ul>)}
          <label className="zeile"><input type="checkbox" checked={lokal[`a${a.id}`] ?? Boolean(erledigt)}
            onChange={(ev) => void setzen(erledigt, { art: 'aufgabe', aufgabe_id: a.id, vertrag_id: vertragId, erledigt: true,
              text: '' }, ev.target.checked)} />{' '}Aufgabe „{a.titel}“ vor Ort erledigt</label>
        </li>);
    })}</ul>);
}

/** Liste der Erfassungen auf dem Gerät (noch nicht übertragen): ändern, löschen. */
export function ErfassungenListe({ paketId, erfassungen, vertraege, aendern, geaendert, nurLesen }: { paketId: number;
  erfassungen: speicher.Erfassung[]; vertraege: { id: number; vertragsnummer: string }[];
  aendern?: (e: speicher.Erfassung) => void; geaendert: () => void; nurLesen?: boolean }) {
  const [fragen, setFragen] = useState<string | null>(null);
  if (!erfassungen.length) return <p className="leise">Noch nichts erfasst.</p>;
  return (
    <ul className="erfassungen-liste">{erfassungen.map((e) => {
      const v = vertraege.find((x) => x.id === e.vertrag_id);
      const name = `${ART_TEXT[e.art]}${e.kategorie ? ` (${e.kategorie})` : ''}`;
      return (
        <li key={e.id}>
          <div><strong>{name}</strong>{v ? ` · ${v.vertragsnummer}` : ''}
            <span className="leise"> · {zeitpunkt(e.geaendert_am)}</span></div>
          {e.text && <p>{e.text}</p>}
          <p className="leise">{[e.fotos.length ? `${e.fotos.length} Foto(s)` : '', e.flaeche_m2 ? `${zahl(e.flaeche_m2, 0)} m²` : '',
            e.punkt ? `Ort ${koordinaten(e.punkt)}` : ''].filter(Boolean).join(' · ')}</p>
          {!nurLesen && (fragen === e.id ? (
            <div className="knoepfe" role="group" aria-label={`${name} löschen?`}>
              <span>Wirklich löschen?</span>
              <button type="button" className="haupt-knopf gefahr" onClick={() => void speicher.erfassungLoeschen(paketId, e)
                .then(() => { setFragen(null); geaendert(); })}>Löschen</button>
              <button type="button" className="leise-knopf" onClick={() => setFragen(null)}>Behalten</button>
            </div>
          ) : (
            <div className="knoepfe">
              {aendern && ['feststellung', 'flaeche'].includes(e.art) && (
                <button type="button" className="leise-knopf klein" onClick={() => aendern(e)} aria-label={`${name} ändern`}>Ändern</button>)}
              <button type="button" className="leise-knopf klein" onClick={() => setFragen(e.id)} aria-label={`${name} löschen`}>Löschen</button>
            </div>))}
        </li>);
    })}</ul>);
}
