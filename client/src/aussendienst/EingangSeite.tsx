// Eingang im Büro (#400): übertragene Erfassungen aus dem Außendienst übernehmen oder verwerfen. Nichts ändert den
// Bestand ungeprüft: Feststellung → Vermerk in der Vorgangsakte, neue Aufgabe oder zur Kenntnis (Fotos wahlweise als
// Dokumente an den Vertrag); Notiz → Vorgangsakte; „Aufgabe vor Ort erledigt“ → erledigen; Flächenvorschlag → die
// normale Bearbeitung des Loses mit dem Vorschlag als Entwurf (bzw. „Flurstück aufteilen“ für eine neue Fläche).
// Konflikte (Los inzwischen geändert, beendet, Vertrag nicht mehr aktiv …) stehen oben; die Karte vergleicht
// Paketstand, heute und Vorschlag. Adresse: /{mandant}/aussendienst/eingang[/{id}]
import { useEffect, useMemo, useRef, useState, type FormEvent } from 'react';
import { api, token } from '../anmeldung';
import { schreiben } from '../bearbeiten/schreiben';
import { zahl, zeitpunkt } from '../format';
import { Karte, type KartenGebiet } from '../karte/Karte';
import type { GeoJsonGeometrie } from '../karte/zeichnen';
import { Laedt } from '../zustand';
import { aussendienstVorschlagMerken } from '../uebergabe';

type Foto = { id: number; aufgenommen_am: string | null; groesse: number };
export type Eintrag = { id: number; art: 'feststellung' | 'flaeche' | 'aufgabe_objekt' | 'aufgabe' | 'notiz';
  kategorie: string; text: string; status: string; hinweis: string | null; ergebnis: string | null; erfasst_am: string;
  erfasst_name: string; geraet: string; erledigt_am: string | null; erledigt_von: string | null;
  vertrag_id: number | null; vertragsnummer: string | null; los_id: number | null; los_bezeichnung: string | null;
  los_aktiv: boolean | null; aufgabe_id: number | null; aufgabe_titel: string | null; objekt_bezeichnung: string | null;
  auftrag_id: number; auftrag_titel: string; genauigkeit_m: number | null; fotos_erwartet: number; fotos: Foto[];
  geometrie: GeoJsonGeometrie | null; geometrie_paket: GeoJsonGeometrie | null; flaeche_m2: number | null };
type Detail = Eintrag & { konflikte: string[]; geometrie_heute: GeoJsonGeometrie | null;
  flurstuecke: { gml_id: string; nr: string }[] };

export const ART_TEXT: Record<Eintrag['art'], string> = { feststellung: 'Feststellung', flaeche: 'Flächenvorschlag',
  aufgabe_objekt: 'Aufgabeneintrag abgehakt', aufgabe: 'Aufgabe vor Ort erledigt', notiz: 'Notiz' };

/** Fotos mit Anmeldung laden und als Bild-Adressen bereitstellen */
function useFotos(mandant: string, fotos: Foto[]): Record<number, string> {
  const [urls, setUrls] = useState<Record<number, string>>({});
  const ids = fotos.map((f) => f.id).join(',');
  useEffect(() => {
    let aktiv = true;
    const erzeugt: string[] = [];
    void (async () => {
      const neu: Record<number, string> = {};
      for (const f of fotos) {
        const r = await fetch(`/api/m/${mandant}/aussendienst/fotos/${f.id}`, { headers: { Authorization: `Bearer ${await token(mandant)}` } });
        if (r.ok) { neu[f.id] = URL.createObjectURL(await r.blob()); erzeugt.push(neu[f.id]); }
      }
      if (aktiv) setUrls(neu);
    })();
    return () => { aktiv = false; erzeugt.forEach((u) => URL.revokeObjectURL(u)); };
  }, [mandant, ids]);  // eslint-disable-line react-hooks/exhaustive-deps
  return urls;
}

type Props = { mandant: string; id: number | null; waehle: (id: number | null) => void; darf: boolean;
  zuVertrag: (nr: string) => void; zuAufgabe: (id: number) => void; gehe: (pfad: string[]) => void };

export function EingangSeite({ mandant, id, waehle, darf, zuVertrag, zuAufgabe, gehe }: Props) {
  const [status, setStatus] = useState<'neu' | 'erledigt'>('neu');
  const [liste, setListe] = useState<Eintrag[] | null>(null);
  const [stand, setStand] = useState(0);
  const [fehler, setFehler] = useState('');
  useEffect(() => {
    api<Eintrag[]>(mandant, `/aussendienst/eingang?status=${status}`).then(setListe).catch((e: Error) => setFehler(e.message));
  }, [mandant, status, stand]);
  useEffect(() => { document.title = 'Eingang – Außendienst – Pachtverwaltung'; }, []);
  if (!liste) return fehler ? <p className="warnung" role="alert">{fehler}</p> : <Laedt />;
  return (
    <div className="liste-detail mit-detail eingang">
      <section className="liste" aria-labelledby="eingang-titel">
        <div className="werkzeuge">
          <h2 id="eingang-titel">Eingang aus dem Außendienst</h2>
          <div className="knoepfe" role="group" aria-label="Erfassungen">
            <button type="button" className="leise-knopf" aria-pressed={status === 'neu'} onClick={() => setStatus('neu')}>offen</button>
            <button type="button" className="leise-knopf" aria-pressed={status === 'erledigt'} onClick={() => setStatus('erledigt')}>erledigt</button>
          </div>
        </div>
        <p className="leise" aria-live="polite">{liste.length} Erfassung(en){status === 'neu' ? ' zu bearbeiten' : ''}</p>
        {fehler && <p className="warnung" role="alert">{fehler}</p>}
        <ul className="eingang-liste">{liste.map((e) => (
          <li key={e.id} className={e.id === id ? 'gewaehlt' : ''}>
            <button type="button" className="verweis-knopf" aria-current={e.id === id ? 'true' : undefined}
              onClick={() => waehle(e.id)}>{ART_TEXT[e.art]}{e.kategorie ? ` (${e.kategorie})` : ''}
              {e.vertragsnummer ? ` · ${e.vertragsnummer}` : ''}</button>
            <div className="leise">{e.erfasst_name} · {zeitpunkt(e.erfasst_am)} · {e.auftrag_titel}</div>
            {e.text && <div className="eingang-text">{e.text}</div>}
            {e.hinweis && <div className="hinweis">Hinweis: {e.hinweis}</div>}
            {e.status !== 'neu' && <div className="leise">{e.status === 'verworfen' ? 'verworfen' : 'übernommen'}: {e.ergebnis}</div>}
          </li>))}</ul>
      </section>
      {id ? <Erfassung key={`${id}-${stand}`} mandant={mandant} id={id} darf={darf} zuVertrag={zuVertrag} zuAufgabe={zuAufgabe}
        gehe={gehe} geaendert={() => setStand((x) => x + 1)} schliessen={() => waehle(null)} />
        : <p className="leise">Links eine Erfassung wählen.</p>}
    </div>
  );
}

function Erfassung({ mandant, id, darf, zuVertrag, zuAufgabe, gehe, geaendert, schliessen }: { mandant: string; id: number;
  darf: boolean; zuVertrag: (nr: string) => void; zuAufgabe: (id: number) => void; gehe: (pfad: string[]) => void;
  geaendert: () => void; schliessen: () => void }) {
  const [e, setE] = useState<Detail | null>(null);
  const [fehler, setFehler] = useState('');
  const [aktion, setAktion] = useState('');
  const [titel, setTitel] = useState('');
  const [fotosVertrag, setFotosVertrag] = useState<number[]>([]);
  const [grund, setGrund] = useState('');
  const [verwerfen, setVerwerfen] = useState(false);
  const [laeuft, setLaeuft] = useState(false);
  const kopf = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    api<Detail>(mandant, `/aussendienst/erfassungen/${id}`).then((x) => {
      setE(x);
      setAktion({ feststellung: x.vertrag_id ? 'vorgang' : 'aufgabe', notiz: 'vorgang', aufgabe: 'erledigen',
        aufgabe_objekt: 'abhaken', flaeche: '' }[x.art]);
      setTitel((x.kategorie ? `${x.kategorie}: ` : '') + x.text.slice(0, 80));
    }).catch((x: Error) => setFehler(x.message));
  }, [mandant, id]);
  useEffect(() => { kopf.current?.focus(); }, [e?.id]);
  const fotoUrls = useFotos(mandant, e?.fotos ?? []);
  const gebiet = useMemo<KartenGebiet | null>(() => {
    if (!e) return null;
    const f = (nr: number, name: string, art: string, g: GeoJsonGeometrie | null) => (g ? [{ type: 'Feature', geometry: g,
      properties: { nr, name, art } }] : []);
    const objekte = [...f(1, 'Paketstand', 'Fläche', e.geometrie_paket), ...f(2, 'heute', 'Fläche', e.geometrie_heute),
      ...(e.art !== 'flaeche' ? f(3, 'Ort', 'Punkt', e.geometrie) : [])];
    return objekte.length ? { objekte: { type: 'FeatureCollection', features: objekte }, markiert: 2 } : null;
  }, [e]);
  const ausdehnung = useMemo(() => {
    const g = [e?.geometrie, e?.geometrie_heute, e?.geometrie_paket].filter(Boolean) as GeoJsonGeometrie[];
    const pkt = g.flatMap((x) => JSON.stringify(x.coordinates).match(/-?\d+(\.\d+)?,-?\d+(\.\d+)?/g) ?? [])
      .map((p) => p.split(',').map(Number));
    if (!pkt.length) return null;
    const xs = pkt.map((p) => p[0]), ys = pkt.map((p) => p[1]);
    const rand = 40;
    return [Math.min(...xs) - rand, Math.min(...ys) - rand, Math.max(...xs) + rand, Math.max(...ys) + rand];
  }, [e]);

  if (!e) return <section className="detail">{fehler ? <p className="warnung" role="alert">{fehler}</p> : <Laedt />}</section>;
  const offen = e.status === 'neu';
  const fertig = () => { geaendert(); };
  const senden = async (ev: FormEvent) => {
    ev.preventDefault();
    setLaeuft(true);
    setFehler('');
    try {
      if (verwerfen) {
        if (!grund.trim()) { setFehler('Bitte einen Grund für das Verwerfen angeben.'); document.getElementById('ein-grund')?.focus(); return; }
        await schreiben(mandant, `/aussendienst/erfassungen/${e.id}/verwerfen`, 'POST', { grund });
      } else {
        await schreiben(mandant, `/aussendienst/erfassungen/${e.id}/uebernehmen`, 'POST', { aktion,
          daten: { grund, titel, fotos_zum_vertrag: fotosVertrag } });
      }
      fertig();
    } catch (x) {
      setFehler((x as Error).message);
    } finally {
      setLaeuft(false);
    }
  };
  const flaecheBearbeiten = () => {
    aussendienstVorschlagMerken({ erfassungId: e.id, geometrie: e.geometrie!, grund: `Außendienst (${e.erfasst_name}): ${e.text || 'Flächenvorschlag'}` });
    if (e.los_id && e.los_aktiv && e.vertragsnummer) gehe(['vertraege', e.vertragsnummer, 'pachtflaeche', String(e.los_id)]);
    else if (e.vertragsnummer) gehe(['vertraege', e.vertragsnummer, 'aufteilen', e.flurstuecke.map((f) => f.gml_id).join(',')]);
    else gehe(['flurstuecke', 'aufteilen', e.flurstuecke.map((f) => f.gml_id).join(',')]);
  };
  const optionen: [string, string][] = {
    feststellung: [['vorgang', 'als Vermerk in die Vorgangsakte des Vertrags'], ['aufgabe', 'als neue Aufgabe'],
      ['kenntnis', 'nur zur Kenntnis']],
    notiz: [['vorgang', 'als Vermerk in die Vorgangsakte des Vertrags'], ['kenntnis', 'nur zur Kenntnis']],
    aufgabe: [['erledigen', 'Aufgabe erledigen'], ['kenntnis', 'nur zur Kenntnis']],
    aufgabe_objekt: [['abhaken', 'Eintrag trotzdem abhaken'], ['kenntnis', 'nur zur Kenntnis']],
    flaeche: [] as [string, string][],
  }[e.art] as [string, string][];

  return (
    <section className="detail eingang-detail" aria-labelledby="erf-titel">
      <div className="detail-kopf">
        <div><h2 id="erf-titel" ref={kopf} tabIndex={-1}>{ART_TEXT[e.art]}{e.kategorie ? ` (${e.kategorie})` : ''}</h2>
          <p className="leise">{e.erfasst_name} · {zeitpunkt(e.erfasst_am)} · {e.geraet || 'Gerät unbekannt'} · Auftrag
            „{e.auftrag_titel}“</p></div>
        <button type="button" className="leise-knopf" onClick={schliessen}>Schließen</button>
      </div>
      {e.konflikte.length > 0 && (
        <ul className="hinweise" aria-label="Hinweise">{e.konflikte.map((k) => <li key={k}>{k}</li>)}</ul>)}
      <dl className="felder">
        {e.text && <><dt>Text</dt><dd>{e.text}</dd></>}
        {e.vertragsnummer && <><dt>Vertrag</dt><dd><button type="button" className="verweis-knopf"
          onClick={() => zuVertrag(e.vertragsnummer!)}>{e.vertragsnummer}</button>
          {e.los_bezeichnung ? ` · ${e.los_bezeichnung}` : ''}</dd></>}
        {e.aufgabe_titel && <><dt>Aufgabe</dt><dd><button type="button" className="verweis-knopf"
          onClick={() => zuAufgabe(e.aufgabe_id!)}>{e.aufgabe_titel}</button>{e.objekt_bezeichnung ? ` · ${e.objekt_bezeichnung}` : ''}</dd></>}
        {e.flaeche_m2 ? <><dt>Fläche</dt><dd>{zahl(e.flaeche_m2, 0)} m²</dd></> : null}
        {e.genauigkeit_m ? <><dt>Genauigkeit des Orts</dt><dd>±{zahl(e.genauigkeit_m, 0)} m</dd></> : null}
        {!offen && <><dt>{e.status === 'verworfen' ? 'Verworfen' : 'Übernommen'}</dt>
          <dd>{e.ergebnis} ({e.erledigt_von}, {zeitpunkt(e.erledigt_am)})</dd></>}
      </dl>
      {(e.fotos.length > 0 || e.fotos_erwartet > 0) && (
        <>
          <h3>Fotos</h3>
          {e.fotos.length < e.fotos_erwartet && <p className="hinweis">{e.fotos_erwartet - e.fotos.length} Foto(s) sind noch
            nicht angekommen – das Gerät überträgt sie beim nächsten Abgleich.</p>}
          <ul className="foto-liste gross">{e.fotos.map((f, i) => (
            <li key={f.id}>{fotoUrls[f.id] ? <a href={fotoUrls[f.id]} target="_blank" rel="noopener noreferrer">
              <img src={fotoUrls[f.id]} alt={`Foto ${i + 1}${f.aufgenommen_am ? ` vom ${zeitpunkt(f.aufgenommen_am)}` : ''}`} /></a>
              : <span className="leise">lädt …</span>}
              {offen && darf && e.vertrag_id && e.art === 'feststellung' && (
                <label><input type="checkbox" checked={fotosVertrag.includes(f.id)} onChange={(ev) => setFotosVertrag((l) =>
                  (ev.target.checked ? [...l, f.id] : l.filter((x) => x !== f.id)))} /> Foto {i + 1} auch an den Vertrag</label>)}
            </li>))}</ul>
        </>)}
      {(gebiet || e.geometrie) && (
        <div className="eingang-karte">
          <Karte mandant={mandant} gebiet={gebiet} vorschau={e.art === 'flaeche' ? e.geometrie : null} zoomAuf={ausdehnung} />
          <p className="leise">{e.art === 'flaeche' ? 'Blau gestrichelt: Vorschlag · beschriftet: Umriss zum Paketstand und heute.'
            : 'Beschriftet: Ort der Erfassung.'}</p>
        </div>)}
      {offen && !darf && <p className="leise">Übernehmen darf die Sachbearbeitung.</p>}
      {offen && darf && (
        <form className="tafel" onSubmit={(ev) => void senden(ev)} noValidate aria-label="Übernehmen oder verwerfen">
          {e.art === 'flaeche' && !verwerfen ? (
            <>
              <p>Der Vorschlag ändert den Bestand nicht von selbst. {e.los_id && e.los_aktiv
                ? 'Die Bearbeitung des Loses öffnet sich mit dem Vorschlag als Entwurf – mit Prüfung (Fläche, Pachtzins, Überlappung) und Grund.'
                : 'Als neue Fläche: „Flurstück aufteilen“ öffnet sich mit dem Vorschlag als Ausschnitt.'}</p>
              <div className="knoepfe">
                <button type="button" className="haupt-knopf" disabled={!e.geometrie || (!e.los_aktiv && !e.flurstuecke.length)}
                  onClick={flaecheBearbeiten}>{e.los_id && e.los_aktiv ? `Umriss von ${e.los_bezeichnung} bearbeiten …` : 'Als neue Fläche aufteilen …'}</button>
                <button type="button" className="leise-knopf" onClick={() => setVerwerfen(true)}>Verwerfen …</button>
              </div>
            </>
          ) : (
            <>
              {!verwerfen && (
                <fieldset className="auswahl-gruppe"><legend>Übernehmen</legend>
                  {optionen.map(([k, t]) => (
                    <label key={k}><input type="radio" name="ein-aktion" checked={aktion === k}
                      disabled={k === 'vorgang' && !e.vertrag_id} onChange={() => setAktion(k)} /> {t}</label>))}
                  {aktion === 'aufgabe' && (
                    <div className="feld"><label htmlFor="ein-titel">Titel der Aufgabe</label>
                      <input id="ein-titel" value={titel} maxLength={200} onChange={(ev) => setTitel(ev.target.value)} /></div>)}
                </fieldset>)}
              <div className="feld"><label htmlFor="ein-grund">{verwerfen ? 'Grund für das Verwerfen *' : 'Grund bzw. Bemerkung'}</label>
                <textarea id="ein-grund" rows={2} value={grund} onChange={(ev) => setGrund(ev.target.value)}
                  aria-invalid={Boolean(fehler) && verwerfen && !grund.trim()} aria-describedby={fehler ? 'ein-fehler' : undefined} /></div>
              <div className="knoepfe">
                <button type="submit" className={verwerfen ? 'haupt-knopf gefahr' : 'haupt-knopf'} disabled={laeuft}>
                  {verwerfen ? 'Verwerfen' : 'Übernehmen'}</button>
                <button type="button" className="leise-knopf" onClick={() => { setVerwerfen(!verwerfen); setFehler(''); }}>
                  {verwerfen ? 'Doch übernehmen' : 'Verwerfen …'}</button>
              </div>
            </>)}
          {fehler && <p id="ein-fehler" className="warnung" role="alert">{fehler}</p>}
        </form>)}
    </section>
  );
}

/** Arbeitskorb auf der Startseite: neue Erfassungen aus dem Außendienst (#400) */
export function EingangKasten({ mandant, oeffne }: { mandant: string; oeffne: () => void }) {
  const [n, setN] = useState<number | null>(null);
  useEffect(() => {
    api<{ neu: number }>(mandant, '/aussendienst/eingang/anzahl').then((x) => setN(x.neu)).catch(() => setN(null));
  }, [mandant]);
  if (!n) return null;
  return (
    <section className="ordner-kasten" aria-labelledby="ein-kasten-titel">
      <h2 id="ein-kasten-titel">Außendienst</h2>
      <p>{n} neue Erfassung(en) aus dem Außendienst – übernehmen oder verwerfen.</p>
      <button type="button" className="leise-knopf" onClick={oeffne}>Zum Eingang</button>
    </section>
  );
}
