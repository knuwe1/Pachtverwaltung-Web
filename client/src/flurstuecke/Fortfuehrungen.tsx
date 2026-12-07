// ALKIS-Fortführungen als Arbeitsliste (Phase 4.4, #370): Pachtlose auf untergegangenen bzw. fortgeführten
// Flurstücken mit den räumlich ermittelten Nachfolgern. Übernehmen (einzeln oder gesammelt) historisiert die alten
// Flurstücksbezüge und bildet neue aus dem aktuellen ALKIS – wie „Übernehmen & historisieren“ im Plugin; zurückstellen
// mit Vermerk und Wiedervorlage. Karte im Detail: altes Flurstück (orange), Nachfolger (violett), Pachtlos (blau
// gestrichelt). Adresse: /{mandant}/flurstuecke/fortfuehrungen[/{pacht_flaeche_id}]
import { useCallback, useEffect, useMemo, useState } from 'react';
import { api } from '../anmeldung';
import { datum, zahl } from '../format';
import { Karte, type KartenTeil } from '../karte/Karte';
import type { GeoJsonGeometrie } from '../karte/zeichnen';
import { useLive } from '../live';
import { schreiben } from '../bearbeiten/schreiben';
import { Eingabe, Feld } from '../bearbeiten/Bearbeitung';
import { Fehleruebersicht, MitFeldfehlern, useFeldpruefung, type Feldfehler } from '../bearbeiten/feldfehler';
import { Badge } from '../badge';
import { Laedt } from '../zustand';
import { Schliessen } from '../symbole';
import { useDetailFokus } from '../fokus';
import { ZeilenLink, adresse } from '../zeilenlink';

type Flst = { alt: string; flur: number | null; kennzeichen: string; untergegangen_am: string | null; nachfolger: string;
  alt_m2: number };
export type Fall = { pacht_flaeche_id: number; los: string; vertragsnummer: string; paechter: string;
  flurstuecke: Flst[]; alt_m2: number; neu_m2: number; differenz_m2: number; status: 'offen' | 'zurueckgestellt';
  vermerk: string | null; wiedervorlage: string | null; zurueckgestellt_von: string | null; faellig: boolean;
  ohne_nachfolger: boolean };
export type FallListe = { faelle: Fall[]; offen: number; zurueckgestellt: number; wiedervorlage_faellig: number;
  vertraege: number };
type Detail = Fall & { los_geometrie: GeoJsonGeometrie; alt_geometrien: { nr: string; geometrie: GeoJsonGeometrie }[];
  neu_flurstuecke: { nr: string; geometrie: GeoJsonGeometrie; schnitt_m2: number }[]; ausdehnung: number[] };
type Historie = { id: number; vertragsnummer: string; los_bezeichnung: string; alt_flurstuecke_text: string | null;
  neu_flurstuecke_text: string | null; differenz_flaeche_m2: number | null; bearbeiter: string; bemerkung: string | null;
  ausgefuehrt_am_fmt: string };
type Ergebnis = { ergebnisse: { pacht_flaeche_id: number; ok: boolean; text?: string; alt?: string; neu?: string;
  differenz_m2?: number }[]; ok: number };
type Werte = { vermerk: string; wiedervorlage: string | null };

const differenz = (m2: number) => `${m2 > 0 ? '+' : ''}${zahl(m2, 1)}`;
const altText = (f: Fall) => f.flurstuecke.map((x) => x.alt).join(', ');

function pruefeZurueckstellen(w: Werte): Feldfehler {
  return { vermerk: w.vermerk.trim() ? '' : 'Bitte angeben, warum die Fortführung zurückgestellt wird.' };
}

type Props = { mandant: string; darf: boolean; gewaehlt: number | null; waehle: (id: number | null) => void;
  zurueck: () => void; zuVertrag: (nummer: string) => void };

export function Fortfuehrungen({ mandant, darf, gewaehlt, waehle, zurueck, zuVertrag }: Props) {
  const [ansicht, setAnsicht] = useState<'offen' | 'zurueckgestellt'>('offen');
  const [liste, setListe] = useState<FallListe | null>(null);
  const [haken, setHaken] = useState<Set<number>>(new Set());
  const [dialog, setDialog] = useState<'' | 'uebernehmen' | 'zurueckstellen'>('');
  const [werte, setWerte] = useState<Werte>({ vermerk: '', wiedervorlage: null });
  const [laeuft, setLaeuft] = useState(false);
  const [meldung, setMeldung] = useState('');
  const [fehler, setFehler] = useState('');
  const [bericht, setBericht] = useState<string[]>([]);
  const [historie, setHistorie] = useState<Historie[] | null>(null);
  const [stand, setStand] = useState(0);
  const pruefFn = useMemo(() => (dialog === 'zurueckstellen' ? pruefeZurueckstellen : undefined), [dialog]);
  const feldpruefung = useFeldpruefung(pruefFn, werte);

  const laden = useCallback(() => {
    api<FallListe>(mandant, `/fortfuehrungen?status=${ansicht}`).then((l) => {
      setListe(l);
      setHaken((alt) => new Set(l.faelle.map((f) => f.pacht_flaeche_id).filter((id) => alt.has(id))));
    }).catch((e: Error) => setFehler(e.message));
    api<Historie[]>(mandant, '/fortfuehrungen/historie').then(setHistorie).catch(() => setHistorie([]));
    setStand((s) => s + 1);
  }, [mandant, ansicht]);
  useEffect(laden, [laden]);
  useLive(() => laden(), 1500);

  const faelle = liste?.faelle ?? [];
  const markiert = faelle.filter((f) => haken.has(f.pacht_flaeche_id));
  const alleMarkiert = faelle.length > 0 && markiert.length === faelle.length;
  const setze = (f: string, w: unknown) => setWerte((alt) => ({ ...alt, [f]: w }));
  const oeffneDialog = (art: 'uebernehmen' | 'zurueckstellen') => {
    setWerte({ vermerk: '', wiedervorlage: null }); setDialog(art); setMeldung(''); setFehler('');
  };

  const ausfuehren = async () => {
    if (!feldpruefung.pruefe()) return;
    setLaeuft(true);
    setFehler('');
    const ids = markiert.map((f) => f.pacht_flaeche_id);
    try {
      if (dialog === 'uebernehmen') {
        const r = await schreiben<Ergebnis>(mandant, '/fortfuehrungen/uebernehmen', 'POST',
          { ids, vermerk: werte.vermerk.trim() || null });
        const name = new Map(faelle.map((f) => [f.pacht_flaeche_id, `${f.vertragsnummer} · ${f.los}`]));
        setBericht((alt) => [...alt, ...r.ergebnisse.map((e) => `${name.get(e.pacht_flaeche_id) ?? e.pacht_flaeche_id}: `
          + (e.ok ? `${e.alt} → ${e.neu} (${differenz(e.differenz_m2 ?? 0)} m²)` : `nicht übernommen – ${e.text}`))]);
        const falsch = r.ergebnisse.length - r.ok;
        setMeldung(`${r.ok} Fortführung(en) übernommen${falsch ? `, ${falsch} nicht (siehe Bericht)` : ''}.`);
      } else {
        await schreiben(mandant, '/fortfuehrungen/zurueckstellen', 'POST',
          { ids, vermerk: werte.vermerk.trim(), wiedervorlage: werte.wiedervorlage || null });
        setMeldung(`${ids.length} Fortführung(en) zurückgestellt.`);
      }
      setDialog('');
      setHaken(new Set());
      if (gewaehlt && ids.includes(gewaehlt)) waehle(null);
      laden();
    } catch (e) {
      setFehler((e as Error).message);
    } finally {
      setLaeuft(false);
    }
  };

  const wiederOeffnen = async (ids: number[]) => {
    setFehler('');
    try {
      await schreiben(mandant, '/fortfuehrungen/oeffnen', 'POST', { ids });
      setMeldung(`${ids.length} Fortführung(en) wieder geöffnet.`);
      setHaken(new Set());
      laden();
    } catch (e) { setFehler((e as Error).message); }
  };

  return (
    <div className={`liste-detail flurstuecke${gewaehlt ? ' mit-detail' : ''}`}>
      <section className="liste" aria-label="ALKIS-Fortführungen">
        <div className="liste-kopf">
          <h1>ALKIS-Fortführungen</h1>
          <div className="werkzeuge">
            <button type="button" className="leise-knopf" onClick={zurueck}>← Zur Flurstückssuche</button>
            <div className="knoepfe" role="group" aria-label="Ansicht">
              <button type="button" className="leise-knopf" aria-pressed={ansicht === 'offen'} onClick={() => { setAnsicht('offen'); setHaken(new Set()); }}>
                Offen{liste ? ` (${liste.offen})` : ''}</button>
              <button type="button" className="leise-knopf" aria-pressed={ansicht === 'zurueckgestellt'}
                onClick={() => { setAnsicht('zurueckgestellt'); setHaken(new Set()); }}>
                Zurückgestellt{liste ? ` (${liste.zurueckgestellt})` : ''}</button>
            </div>
          </div>
          <p className="leise">Pachtlose auf Flurstücken, die das Kataster fortgeführt hat (z. B. geteilt oder
            verschmolzen). <strong>Übernehmen</strong> ersetzt die alten Flurstücksbezüge durch die Nachfolger aus dem
            aktuellen ALKIS; die alten bleiben als Historie erhalten, die Geometrie des Loses ändert sich nicht.</p>
          <p className="leise" aria-live="polite">
            {!liste ? 'lädt …' : ansicht === 'offen'
              ? (liste.offen ? `${liste.offen} offene Fortführung(en) in ${liste.vertraege} Vertrag/Verträgen` : 'Keine offenen Fortführungen.')
              : (liste.zurueckgestellt ? `${liste.zurueckgestellt} zurückgestellt` : 'Nichts zurückgestellt.')}
            {liste && liste.wiedervorlage_faellig > 0 && ` · ${liste.wiedervorlage_faellig} Wiedervorlage(n) fällig`}</p>
          {meldung && <p className="erfolg" role="status">{meldung}</p>}
          {fehler && <p className="warnung" role="alert">{fehler}</p>}
        </div>

        {liste === null ? <Laedt /> : faelle.length > 0 && (
          <div className="tabelle-rahmen">
            <table className="tabelle klein" aria-label={ansicht === 'offen' ? 'Offene Fortführungen' : 'Zurückgestellte Fortführungen'}>
              <thead><tr>
                {darf && <th><input type="checkbox" checked={alleMarkiert} aria-label="Alle wählen"
                  onChange={(e) => setHaken(new Set(e.target.checked ? faelle.map((f) => f.pacht_flaeche_id) : []))} /></th>}
                <th>Vertrag · Los</th><th>Pächter</th><th>Flurstück bisher</th><th>Nachfolger (Anteil am Los)</th>
                <th className="rechts">Differenz (m²)</th>
                {ansicht === 'zurueckgestellt' && <><th>Vermerk</th><th>Wiedervorlage</th></>}</tr></thead>
              <tbody>{faelle.map((f) => (
                <tr key={f.pacht_flaeche_id} aria-current={f.pacht_flaeche_id === gewaehlt ? 'true' : undefined}
                  className={f.pacht_flaeche_id === gewaehlt ? 'gewaehlt' : ''} onClick={() => waehle(f.pacht_flaeche_id)}>
                  {darf && <td onClick={(e) => e.stopPropagation()}><input type="checkbox" checked={haken.has(f.pacht_flaeche_id)}
                    aria-label={`${f.vertragsnummer} ${f.los} wählen`}
                    onChange={(e) => setHaken((h) => {
                      const n = new Set(h);
                      if (e.target.checked) n.add(f.pacht_flaeche_id); else n.delete(f.pacht_flaeche_id);
                      return n;
                    })} /></td>}
                  <td><ZeilenLink href={adresse(mandant, 'flurstuecke', 'fortfuehrungen', String(f.pacht_flaeche_id))}
                    oeffne={() => waehle(f.pacht_flaeche_id)}>{f.vertragsnummer}</ZeilenLink>
                    <br /><span className="leise">{f.los}</span></td>
                  <td>{f.paechter}</td>
                  <td>{altText(f)}</td>
                  <td className="umbruch">{f.ohne_nachfolger
                    ? <Badge art="warnung">kein Nachfolger gefunden</Badge>
                    : f.flurstuecke.map((x) => x.nachfolger).join('; ')}</td>
                  <td className="rechts">{differenz(f.differenz_m2)}</td>
                  {ansicht === 'zurueckgestellt' && <><td className="umbruch">{f.vermerk}</td>
                    <td>{f.wiedervorlage ? <span className={f.faellig ? 'warnung' : ''}>{datum(f.wiedervorlage)}
                      {f.faellig ? ' (fällig)' : ''}</span> : '–'}</td></>}
                </tr>))}</tbody>
            </table>
          </div>
        )}

        {darf && faelle.length > 0 && !dialog && (
          <div className="werkzeuge abstand">
            {ansicht === 'offen' ? (<>
              <button type="button" className="haupt-knopf" disabled={!markiert.length}
                onClick={() => oeffneDialog('uebernehmen')}>Markierte übernehmen …</button>
              <button type="button" className="leise-knopf" disabled={!markiert.length}
                onClick={() => oeffneDialog('zurueckstellen')}>Markierte zurückstellen …</button>
            </>) : (
              <button type="button" className="leise-knopf" disabled={!markiert.length}
                onClick={() => wiederOeffnen(markiert.map((f) => f.pacht_flaeche_id))}>Markierte wieder öffnen</button>)}
            <span className="leise">{markiert.length} markiert</span>
          </div>
        )}

        {dialog && (
          <form className="tafel abstand" aria-labelledby="ff-dialog" noValidate
            onSubmit={(e) => { e.preventDefault(); ausfuehren(); }}>
            <h2 id="ff-dialog">{dialog === 'uebernehmen' ? 'Fortführungen übernehmen' : 'Fortführungen zurückstellen'}</h2>
            <p>{markiert.length} Fortführung(en): {markiert.map((f) => `${f.vertragsnummer} · ${f.los}`).join('; ')}</p>
            {dialog === 'uebernehmen' && markiert.some((f) => f.ohne_nachfolger) && (
              <p className="hinweis">Für mindestens ein Los wurde kein Nachfolger gefunden – es hätte danach keinen
                Flurstücksbezug mehr. Bitte die Geometrie des Loses prüfen.</p>)}
            <Fehleruebersicht fehler={feldpruefung.fehler} verweis={feldpruefung.uebersicht} />
            <MitFeldfehlern fehler={feldpruefung.fehler}>
              <div className="felder">
                <Feld name="vermerk" titel={dialog === 'uebernehmen' ? 'Vermerk (Revisionslog)' : 'Vermerk'}
                  pflicht={dialog === 'zurueckstellen'} breit werte={werte} setze={setze} />
                {dialog === 'zurueckstellen' && <Eingabe name="wiedervorlage" titel="Wiedervorlage am" typ="date"
                  werte={werte} setze={setze} />}
              </div>
            </MitFeldfehlern>
            {dialog === 'uebernehmen' && <p className="leise">Ohne Vermerk: „Katasterfortführung übernommen“.</p>}
            <div className="werkzeuge">
              <button type="submit" className="haupt-knopf" disabled={laeuft || !markiert.length}>
                {dialog === 'uebernehmen' ? 'Übernehmen' : 'Zurückstellen'}</button>
              <button type="button" className="leise-knopf" onClick={() => setDialog('')}>Abbrechen</button>
            </div>
          </form>
        )}

        {bericht.length > 0 && (
          <details className="abstand"><summary>Bericht der Übernahmen ({bericht.length})</summary>
            <ul>{bericht.map((z, i) => <li key={i}>{z}</li>)}</ul></details>)}

        <details className="abstand">
          <summary>Revisionslog der Fortführungen{historie ? ` (${historie.length})` : ''}</summary>
          {historie && !historie.length && <p className="leise">Noch keine Fortführung übernommen.</p>}
          {historie && historie.length > 0 && (
            <div className="tabelle-rahmen">
              <table className="tabelle klein statisch" aria-label="Revisionslog der Fortführungen">
                <thead><tr><th>Zeitpunkt</th><th>Vertrag · Los</th><th>bisher</th><th>neu</th>
                  <th className="rechts">Differenz (m²)</th><th>Bearbeiter</th><th>Vermerk</th></tr></thead>
                <tbody>{historie.slice(0, 50).map((h) => (
                  <tr key={h.id}><td>{h.ausgefuehrt_am_fmt}</td>
                    <td><button type="button" className="verweis-knopf" onClick={() => zuVertrag(h.vertragsnummer)}>
                      {h.vertragsnummer}</button> · {h.los_bezeichnung}</td>
                    <td>{h.alt_flurstuecke_text}</td><td>{h.neu_flurstuecke_text}</td>
                    <td className="rechts">{h.differenz_flaeche_m2 == null ? '' : differenz(h.differenz_flaeche_m2)}</td>
                    <td>{h.bearbeiter}</td><td className="umbruch">{h.bemerkung}</td></tr>))}</tbody>
              </table>
            </div>)}
        </details>
      </section>
      {gewaehlt ? <FallDetail key={`${gewaehlt}-${stand}`} mandant={mandant} id={gewaehlt} darf={darf}
        schliessen={() => waehle(null)} zuVertrag={zuVertrag}
        uebernehmen={() => { setHaken(new Set([gewaehlt])); oeffneDialog('uebernehmen'); }} /> : (
        <div className="rechte-spalte"><Karte mandant={mandant} gross /></div>)}
    </div>
  );
}

function FallDetail({ mandant, id, darf, schliessen, zuVertrag, uebernehmen }: { mandant: string; id: number; darf: boolean;
  schliessen: () => void; zuVertrag: (nummer: string) => void; uebernehmen: () => void }) {
  const [d, setD] = useState<Detail | null>(null);
  const [fehler, setFehler] = useState('');
  const titel = useDetailFokus(d?.pacht_flaeche_id);
  useEffect(() => {
    api<Detail>(mandant, `/fortfuehrungen/${id}`).then(setD).catch((e: Error) => setFehler(e.message));
  }, [mandant, id]);
  const teile: KartenTeil[] = d ? [
    ...d.alt_geometrien.map((a, i) => ({ nr: i + 1, geometrie: a.geometrie, art: 'offen' as const, text: `bisher ${a.nr}` })),
    ...d.neu_flurstuecke.map((n, i) => ({ nr: d.alt_geometrien.length + i + 1, geometrie: n.geometrie, art: 'neu' as const,
      text: `neu ${n.nr}` }))] : [];
  return (
    <section className="detail" aria-labelledby="ff-titel">
      <div className="detail-kopf">
        <div><h2 id="ff-titel" ref={titel} tabIndex={-1}>{d ? `${d.vertragsnummer} · ${d.los}` : 'Fortführung'}</h2>
          {d && <p className="leise">Fortführung {d.status === 'offen' ? 'offen' : 'zurückgestellt'}</p>}</div>
        <div className="detail-aktionen">
          <button type="button" className="leise-knopf" onClick={schliessen} aria-label="Detail schließen"><Schliessen /></button>
        </div>
      </div>
      {fehler && <p className="warnung" role="alert">{fehler}</p>}
      {!d && !fehler && <Laedt />}
      {d && (<>
        <dl>
          <dt>Vertrag</dt><dd><button type="button" className="verweis-knopf" onClick={() => zuVertrag(d.vertragsnummer)}>
            {d.vertragsnummer}</button> · {d.paechter}</dd>
          <dt>Status</dt><dd>{d.status === 'offen' ? 'offen' : `zurückgestellt von ${d.zurueckgestellt_von}: ${d.vermerk}`
            + (d.wiedervorlage ? ` (Wiedervorlage ${datum(d.wiedervorlage)})` : '')}</dd>
          <dt>Fläche bisher</dt><dd>{zahl(d.alt_m2, 1)} m²</dd>
          <dt>Fläche neu</dt><dd>{zahl(d.neu_m2, 1)} m² ({differenz(d.differenz_m2)} m²)</dd>
        </dl>
        <div className="tabelle-rahmen">
          <table className="tabelle klein statisch" aria-label="Flurstücke der Fortführung">
            <thead><tr><th>bisher</th><th>Flur</th><th className="rechts">Anteil (m²)</th>
              <th>Nachfolger (Anteil am Los)</th></tr></thead>
            <tbody>{d.flurstuecke.map((x) => (
              <tr key={x.kennzeichen}><td>{x.alt}</td><td>{x.flur ?? ''}</td>
                <td className="rechts">{zahl(x.alt_m2, 1)}</td><td className="umbruch">{x.nachfolger}</td></tr>))}</tbody>
          </table>
        </div>
        <p className="leise">Karte: bisheriges Flurstück orange, Nachfolger violett, Pachtlos blau gestrichelt.</p>
        {darf && d.status === 'offen' && (
          <p><button type="button" className="haupt-knopf" onClick={uebernehmen}>Diese Fortführung übernehmen …</button></p>)}
        <Karte mandant={mandant} teile={teile} vorschau={d.los_geometrie} zoomAuf={d.ausdehnung} />
      </>)}
    </section>
  );
}

/** Hinweis auf der Startseite: offene Fortführungen und fällige Wiedervorlagen (nur wenn es etwas zu tun gibt). */
export function FortfuehrungenKasten({ mandant, oeffne }: { mandant: string; oeffne: () => void }) {
  const [l, setL] = useState<FallListe | null>(null);
  useEffect(() => {
    api<FallListe>(mandant, '/fortfuehrungen?status=alle').then(setL).catch(() => setL(null));
  }, [mandant]);
  if (!l || (!l.offen && !l.wiedervorlage_faellig)) return null;
  return (
    <section className="ordner-kasten" aria-labelledby="ff-kasten-titel">
      <h2 id="ff-kasten-titel">ALKIS-Fortführungen</h2>
      <p>{l.offen ? `${l.offen} offene Fortführung(en) in ${l.vertraege} Vertrag/Verträgen.` : ''}
        {l.wiedervorlage_faellig ? ` ${l.wiedervorlage_faellig} Wiedervorlage(n) fällig.` : ''}</p>
      <button type="button" className="leise-knopf" onClick={oeffne}>Zur Arbeitsliste</button>
    </section>
  );
}
