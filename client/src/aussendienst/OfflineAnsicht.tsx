// Ansicht eines Außendienst-Pakets – mit und ohne Netz (#398): PIN (wenn die Kommune ohne Geräteverwaltung arbeitet),
// dann Karte, Verträge nach Entfernung (Standort bzw. Kartenmitte) und Vertragsdetail mit Pächter, Losen, offenen
// Aufgaben und Dokumenten. Erfassen (#399): Feststellungen mit Fotos, Flächenvorschläge, Notizen, Aufgaben abhaken –
// verschlüsselt auf dem Gerät bis zum Abgleich. Ist das Paket abgelaufen, bleiben nur die Erfassungen sichtbar.
import { useEffect, useMemo, useRef, useState, type FormEvent } from 'react';
import GeoJSON from 'ol/format/GeoJSON';
import type Feature from 'ol/Feature';
import type { Geometry } from 'ol/geom';
import { betrag, datum, zahl, zeitpunkt } from '../format';
import type { StandortZustand } from '../karte/standort';
import type { GeoJsonGeometrie } from '../karte/zeichnen';
import { OfflineKarte, type Kachelgitter, type OfflineGeo } from './OfflineKarte';
import { AufgabenAbhaken, ErfassungenListe, FeststellungForm, FlaecheForm, NotizForm, VORGABEN_STANDARD,
  type ErfassenVorgaben } from './Erfassen';
import * as speicher from './speicher';
import { angemeldet } from '../anmeldung';
import { uebertragen, uebertragungText } from './laden';

type Paechter = { anrede: string | null; nachname_oder_firma: string; vorname: string | null; strasse_hausnr: string | null;
  plz: string | null; ort: string | null; telefon: string | null; email: string | null; betriebsnummer_lw: string | null };
type Los = { id: number; los_bezeichnung: string; nutzungsart: string | null; flaeche_m2: number;
  pachtzins_berechnet_eur: number | null; auflagen: string | null; flurstuecke: { nr: string; flur: number | null;
    anteil_prozent: number }[] };
type Dokument = { id: number; art: string; titel: string; dateiname: string; mime_type: string; groesse_bytes: number;
  blatt_nr: number | null; dokument_datum: string | null };
type Vertrag = { id: number; vertragsnummer: string; status: string; vertragsart: string | null; pachtbeginn: string | null;
  pachtende: string | null; kuendigungsfrist_monate: number | null; zahlungsweise: string | null;
  pachtzins_pauschal_eur: number | null; aktenzeichen: string | null; besondere_vereinbarungen: string | null;
  paechter: Paechter | null; lose: Los[]; dokumente: Dokument[] };
type Aufgabe = { id: number; titel: string; beschreibung: string | null; status: string; faellig_am: string | null;
  vertrag_id: number | null; objekte: { id: number; bezeichnung: string; erledigt: boolean; vertrag_id: number | null }[] };
type Kopf = { auftrag: { titel: string; termin: string | null; zustaendig_name: string }; stand: string; gueltig_bis: string;
  hintergrund: { titel: string; quelle: string } | null; kachelgitter: Kachelgitter; erfassen?: ErfassenVorgaben };
type Geladen = { schluessel: CryptoKey; kopf: Kopf; daten: { vertraege: Vertrag[]; aufgaben: Aufgabe[] }; geo: OfflineGeo };
type Modus = { art: 'feststellung' | 'flaeche'; vorlage: speicher.Erfassung | null } | null;

const ART: Record<string, string> = { LAGEPLAN: 'Lageplan', VERTRAG_SCAN: 'Vertragsscan', VERTRAGSTEXT: 'Vertragstext',
  SONSTIGES: 'Dokument' };
const entfernung = (m: number) => (m < 1 ? 'hier' : m < 1000 ? `${zahl(m, 0)} m` : `${zahl(m / 1000, 1)} km`);
const name = (p: Paechter | null) => (p ? [p.nachname_oder_firma, p.vorname].filter(Boolean).join(', ') : 'ohne Pächter');

type Props = { meta: speicher.PaketMeta; schliessen: () => void; ohneNetz: boolean };

export function OfflineAnsicht({ meta, schliessen, ohneNetz }: Props) {
  const [g, setG] = useState<Geladen | null>(null);
  const [nurErfassungen, setNurErfassungen] = useState<CryptoKey | null>(null);
  const [pin, setPin] = useState('');
  const [fehler, setFehler] = useState('');
  const [laedt, setLaedt] = useState(false);
  const pinFeld = useRef<HTMLInputElement>(null);

  const oeffnen = async (ev?: FormEvent) => {
    ev?.preventDefault();
    setLaedt(true);
    setFehler('');
    try {
      const o = await speicher.oeffnen(meta.id, meta.sicherheit === 'pin' ? pin : null);
      if ('fehler' in o) {
        setFehler(o.fehler);
        setPin('');
        if (o.geloescht) window.setTimeout(schliessen, 4000); else pinFeld.current?.focus();
        return;
      }
      if (o.nurErfassungen) { setNurErfassungen(o.schluessel); return; }
      const lies = <T,>(n: string) => speicher.jsonLesen<T>(meta.id, n, o.schluessel);
      const [kopf, daten, pachtflaechen, flurstuecke, gebiet] = await Promise.all([lies<Kopf>('kopf.json'),
        lies<Geladen['daten']>('daten.json'), lies<object>('pachtflaechen.geojson'), lies<object>('flurstuecke.geojson'),
        lies<object>('gebiet.geojson')]);
      if (!kopf || !daten || !pachtflaechen || !flurstuecke || !gebiet) throw new Error('Das Paket ist unvollständig.');
      setG({ schluessel: o.schluessel, kopf, daten, geo: { pachtflaechen, flurstuecke, gebiet } });
    } catch (e) {
      setFehler((e as Error).message);
    } finally {
      setLaedt(false);
    }
  };
  useEffect(() => {
    if (meta.sicherheit === 'mdm') void oeffnen(); else pinFeld.current?.focus();
  }, [meta.id]);  // eslint-disable-line react-hooks/exhaustive-deps

  const hinweis = (
    <p className={`ohne-netz-hinweis${ohneNetz ? ' ohne-netz' : ''}`} role="status">
      <strong>{ohneNetz ? 'Ohne Netz' : 'Paket auf diesem Gerät'}</strong> – Stand {zeitpunkt(meta.stand)},
      gültig bis {zeitpunkt(meta.gueltig_bis)}. Nur ansehen; Änderungen am Bestand gehen nur mit Netz im Büro.</p>);

  if (nurErfassungen) return <NurErfassungen meta={meta} schluessel={nurErfassungen} hinweis={hinweis} schliessen={schliessen} />;
  if (!g) {
    return (
      <section className="offline-oeffnen" aria-labelledby="paket-titel">
        {hinweis}
        <h1 id="paket-titel">{meta.titel}</h1>
        <p className="leise">{meta.termin ? `Termin ${datum(meta.termin)} · ` : ''}{meta.zustaendig}</p>
        {meta.sicherheit === 'pin' ? (
          <form onSubmit={oeffnen} className="pin-form" noValidate>
            <label htmlFor="paket-pin">PIN des Pakets</label>
            <input id="paket-pin" ref={pinFeld} type="password" inputMode="numeric" autoComplete="off" value={pin}
              onChange={(e) => setPin(e.target.value.replace(/\D/g, ''))} aria-invalid={Boolean(fehler)}
              aria-describedby={fehler ? 'pin-fehler' : undefined} />
            <div className="knoepfe">
              <button type="submit" className="haupt-knopf" disabled={laedt || !pin}>{laedt ? 'Öffnet …' : 'Öffnen'}</button>
              <button type="button" className="leise-knopf" onClick={schliessen}>Zurück</button>
            </div>
          </form>) : laedt && <p role="status">Paket wird geöffnet …</p>}
        {fehler && <p id="pin-fehler" className="warnung" role="alert">{fehler}</p>}
      </section>);
  }
  return <Paketansicht meta={meta} g={g} hinweis={hinweis} schliessen={schliessen} />;
}

function Paketansicht({ meta, g, hinweis, schliessen }: { meta: speicher.PaketMeta; g: Geladen; hinweis: JSX.Element;
  schliessen: () => void }) {
  const [ansicht, setAnsicht] = useState<'karte' | 'liste'>('liste');
  const [gewaehlt, setGewaehlt] = useState<number | null>(null);
  const [standort, setStandort] = useState<StandortZustand>({ punkt: null, genauigkeit: null, meldung: '' });
  const [mitte, setMitte] = useState<[number, number] | null>(null);
  const flaechen = useMemo(() => new GeoJSON().readFeatures(g.geo.pachtflaechen) as Feature<Geometry>[], [g]);
  const punkt = standort.punkt ?? mitte;
  const liste = useMemo(() => {
    const abstand = new Map<number, number>();
    if (punkt) {
      for (const f of flaechen) {
        const geo = f.getGeometry();
        if (!geo) continue;
        const nah = geo.getClosestPoint(punkt);
        const n = geo.intersectsCoordinate(punkt) ? 0 : Math.hypot(nah[0] - punkt[0], nah[1] - punkt[1]);
        const v = Number(f.get('vertrag_id'));
        abstand.set(v, Math.min(abstand.get(v) ?? Infinity, n));
      }
    }
    return [...g.daten.vertraege].map((v) => ({ v, m: abstand.get(v.id) ?? null }))
      .sort((a, b) => (a.m ?? Infinity) - (b.m ?? Infinity) || a.v.vertragsnummer.localeCompare(b.v.vertragsnummer, 'de'));
  }, [flaechen, g, punkt?.[0], punkt?.[1]]);  // eslint-disable-line react-hooks/exhaustive-deps
  const vertrag = g.daten.vertraege.find((v) => v.id === gewaehlt) ?? null;
  const vorgaben = g.kopf.erfassen ?? VORGABEN_STANDARD;
  const [erfassungen, setErfassungen] = useState<speicher.Erfassung[]>([]);
  const [stand, setStand] = useState(0);
  const [modus, setModus] = useState<Modus>(null);
  const [notiz, setNotiz] = useState(false);
  const [zeichnung, setZeichnung] = useState<GeoJsonGeometrie | null>(null);
  const [meldung, setMeldung] = useState('');
  useEffect(() => { void speicher.erfassungen(meta.id, g.schluessel).then(setErfassungen); }, [meta.id, g.schluessel, stand]);
  const neuLaden = () => setStand((x) => x + 1);
  const flurstuecke = useMemo(() => (new GeoJSON().readFeatures(g.geo.flurstuecke) as Feature<Geometry>[])
    .map((f) => ({ gml_id: String(f.get('gml_id')), nr: String(f.get('nr')) }))
    .sort((a, b) => a.nr.localeCompare(b.nr, 'de', { numeric: true })), [g]);
  const flaeche = useMemo(() => (zeichnung ? (new GeoJSON().readGeometry(zeichnung) as unknown as { getArea: () => number }).getArea() : null), [zeichnung]);
  const fotosImAuftrag = erfassungen.reduce((n, e) => n + e.fotos.length, 0);
  const starten = (art: 'feststellung' | 'flaeche', vorlage: speicher.Erfassung | null = null) => {
    setMeldung(''); setNotiz(false);
    setZeichnung(art === 'flaeche' ? (vorlage?.geometrie ?? null) as GeoJsonGeometrie | null : null);
    setModus({ art, vorlage });
    if (art === 'flaeche') setAnsicht('karte');
  };
  const fertig = (e: speicher.Erfassung | null) => {
    if (e) { setMeldung(`${e.art === 'flaeche' ? 'Flächenvorschlag' : 'Feststellung'} auf dem Gerät gespeichert.`); neuLaden(); }
    setModus(null); setZeichnung(null); setAnsicht('liste');
  };
  const vertraegeKurz = g.daten.vertraege.map((v) => ({ id: v.id, vertragsnummer: v.vertragsnummer, lose: v.lose }));
  const losUmriss = (losId: number) => {
    const f = flaechen.find((x) => Number(x.get('id')) === losId);
    return f?.getGeometry() ? new GeoJSON().writeGeometryObject(f.getGeometry()!) as unknown as GeoJsonGeometrie : null;
  };
  // Übertragen (#400): automatisch beim Öffnen und wenn das Netz wiederkommt – nur angemeldet (sonst über den Knopf)
  const [uebertraegt, setUebertraegt] = useState(false);
  const senden = async (auto: boolean) => {
    if (uebertraegt || !navigator.onLine) { if (!auto) setMeldung('Ohne Netz – bitte später übertragen.'); return; }
    if (auto && !(await angemeldet(meta.mandant).catch(() => null))) return;
    setUebertraegt(true);
    const u = await uebertragen(meta.mandant, meta.id, g.schluessel);
    setUebertraegt(false);
    const t = uebertragungText(u);
    if (t || !auto) setMeldung(t || 'Nichts zu übertragen.');
    neuLaden();
  };
  useEffect(() => {
    void senden(true);
    const online = () => { void senden(true); };
    window.addEventListener('online', online);
    return () => window.removeEventListener('online', online);
  }, [meta.id]);  // eslint-disable-line react-hooks/exhaustive-deps
  const detailTitel = useRef<HTMLHeadingElement>(null);
  useEffect(() => { if (vertrag) detailTitel.current?.focus(); }, [vertrag?.id]);  // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { document.title = `${meta.titel} – Außendienst – Pachtverwaltung`; }, [meta.titel]);

  return (
    <div className={`aussendienst offline zeigt-${ansicht}`}>
      {hinweis}
      <div className="aussendienst-kopf">
        <h1>{meta.titel}</h1>
        <p className="leise">{g.daten.vertraege.length} Vertrag/Verträge{meta.termin ? ` · Termin ${datum(meta.termin)}` : ''}</p>
        <div className="knoepfe umschalter" role="group" aria-label="Ansicht">
          <button type="button" className="leise-knopf" aria-pressed={ansicht === 'karte'} onClick={() => setAnsicht('karte')}>Karte</button>
          <button type="button" className="leise-knopf" aria-pressed={ansicht === 'liste'} onClick={() => setAnsicht('liste')}>Liste</button>
        </div>
        <button type="button" className="leise-knopf" onClick={schliessen}>Paket schließen</button>
      </div>
      <div className="knoepfe erfassen-leiste" role="toolbar" aria-label="Erfassen">
        <button type="button" className="haupt-knopf" disabled={Boolean(modus)} onClick={() => starten('feststellung')}>
          Feststellung …</button>
        <button type="button" className="leise-knopf" disabled={Boolean(modus)} onClick={() => starten('flaeche')}>
          Fläche vorschlagen …</button>
        <span className={erfassungen.length ? 'badge badge-hinweis' : 'leise'} role="status">
          {erfassungen.length} Erfassung(en) noch nicht übertragen</span>
        {erfassungen.length > 0 && (
          <button type="button" className="leise-knopf" disabled={uebertraegt || Boolean(modus)} onClick={() => void senden(false)}>
            {uebertraegt ? 'Überträgt …' : 'Jetzt übertragen'}</button>)}
      </div>
      {meldung && <p className="erfolg" role="status">{meldung}</p>}
      <div className="aussendienst-raster">
        <section className="aussendienst-liste" aria-labelledby="paket-liste-titel">
          {modus?.art === 'feststellung' ? (
            <FeststellungForm paketId={meta.id} schluessel={g.schluessel} vorgaben={vorgaben} vertraege={vertraegeKurz}
              flurstuecke={flurstuecke} fotosImAuftrag={fotosImAuftrag} vorlage={modus.vorlage} vertragId={gewaehlt}
              ort={{ standort: standort.punkt, genauigkeit: standort.genauigkeit, mitte }} fertig={fertig} />
          ) : modus?.art === 'flaeche' ? (
            <FlaecheForm paketId={meta.id} schluessel={g.schluessel} vertraege={vertraegeKurz} vorlage={modus.vorlage}
              vertragId={gewaehlt} geometrie={zeichnung} flaeche={flaeche} losUmriss={losUmriss} fertig={fertig} />
          ) : vertrag ? (
            <VertragOffline v={vertrag} aufgaben={g.daten.aufgaben} paketId={meta.id} schluessel={g.schluessel}
              titelRef={detailTitel} zurueck={() => setGewaehlt(null)}>
              <h3>Erfassungen zu diesem Vertrag</h3>
              <ErfassungenListe paketId={meta.id} erfassungen={erfassungen.filter((e) => e.vertrag_id === vertrag.id
                && e.art !== 'aufgabe_objekt' && e.art !== 'aufgabe')}
                vertraege={vertraegeKurz} aendern={(e) => starten(e.art === 'flaeche' ? 'flaeche' : 'feststellung', e)} geaendert={neuLaden} />
              {notiz ? <NotizForm paketId={meta.id} schluessel={g.schluessel} vertragId={vertrag.id} vorlage={null}
                fertig={(e) => { setNotiz(false); if (e) { setMeldung('Notiz auf dem Gerät gespeichert.'); neuLaden(); } }} />
                : <p><button type="button" className="leise-knopf" onClick={() => setNotiz(true)}>Notiz …</button></p>}
              <h3>Offene Aufgaben</h3>
              <AufgabenAbhaken paketId={meta.id} schluessel={g.schluessel} vertragId={vertrag.id} erfassungen={erfassungen}
                aufgaben={g.daten.aufgaben.filter((a) => a.vertrag_id === vertrag.id || a.objekte.some((o) => o.vertrag_id === vertrag.id))}
                geaendert={neuLaden} />
            </VertragOffline>
          ) : (
            <>
              <h2 id="paket-liste-titel">Verträge im Paket</h2>
              <p className="leise" aria-live="polite">{punkt ? `nach Entfernung von ${standort.punkt ? 'Ihrem Standort' : 'der Kartenmitte'}` : ''}</p>
              <ul className="naehe-liste">
                {liste.map(({ v, m }) => (
                  <li key={v.id}>
                    <div className="naehe-kopf">
                      <button type="button" className="verweis-knopf" onClick={() => { setGewaehlt(v.id); setAnsicht('liste'); }}>
                        {v.vertragsnummer}</button>
                      {m !== null && <span className="naehe-entfernung">{entfernung(m)}</span>}
                    </div>
                    <div className="leise">{name(v.paechter)}</div>
                    <ul className="naehe-lose">{v.lose.map((lo) => <li key={lo.id}>{lo.los_bezeichnung}
                      {lo.nutzungsart ? ` · ${lo.nutzungsart}` : ''}</li>)}</ul>
                  </li>))}
              </ul>
              <h2 id="erfassungen-titel">Erfasst auf diesem Gerät</h2>
              <ErfassungenListe paketId={meta.id} erfassungen={erfassungen} vertraege={vertraegeKurz}
                aendern={(e) => starten(e.art === 'flaeche' ? 'flaeche' : 'feststellung', e)} geaendert={neuLaden} />
            </>)}
        </section>
        <div className="aussendienst-karte">
          {modus && (/* schmal (Hochformat) zeigt Karte oder Formular – zurück zum Formular, die Zeichnung bleibt (#401) */
            <div className="formular-zurueck knoepfe">
              <button type="button" className="haupt-knopf" onClick={() => setAnsicht('liste')}>
                {modus.art === 'flaeche' ? 'Weiter zu den Angaben' : 'Zurück zum Formular'}</button>
            </div>)}
          <OfflineKarte paketId={meta.id} schluessel={g.schluessel} gitter={g.kopf.hintergrund ? g.kopf.kachelgitter : null}
            quelle={g.kopf.hintergrund?.quelle ?? ''} geo={g.geo} gewaehlt={gewaehlt}
            waehle={(id) => setGewaehlt(id)} onStandort={setStandort} onMitte={setMitte} erfassungen={erfassungen}
            zeichnen={modus?.art === 'flaeche' ? { geaendert: setZeichnung, start: zeichnung } : null}
            fadenkreuz={modus?.art === 'feststellung'} />
        </div>
      </div>
    </div>
  );
}

function VertragOffline({ v, paketId, schluessel, titelRef, zurueck, children }: { v: Vertrag; aufgaben: Aufgabe[];
  paketId: number; schluessel: CryptoKey; titelRef: React.RefObject<HTMLHeadingElement>; zurueck: () => void;
  children?: React.ReactNode }) {
  const [fehler, setFehler] = useState('');
  const p = v.paechter;
  const dokument = async (d: Dokument) => {
    setFehler('');
    const t = await speicher.teilLesen(paketId, `d/${d.id}`, schluessel).catch(() => null);
    if (!t) { setFehler('Das Dokument ist nicht im Paket.'); return; }
    const url = URL.createObjectURL(new Blob([t.daten], { type: t.typ || d.mime_type }));
    const a = document.createElement('a');
    a.href = url;
    a.target = '_blank';
    a.rel = 'noopener';
    a.download = d.dateiname;
    document.body.appendChild(a);
    a.click();
    a.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
  };
  return (
    <section className="detail" aria-labelledby="offline-vertrag">
      <div className="detail-kopf">
        <div><h2 id="offline-vertrag" ref={titelRef} tabIndex={-1}>Vertrag {v.vertragsnummer}</h2>
          <p className="leise">{name(p)} · {v.status}</p></div>
        <button type="button" className="leise-knopf" onClick={zurueck}>Zur Liste</button>
      </div>
      <dl className="felder">
        <dt>Pächter</dt><dd>{name(p)}{p?.strasse_hausnr ? <><br />{p.strasse_hausnr}</> : null}
          {p?.ort ? <><br />{[p.plz, p.ort].filter(Boolean).join(' ')}</> : null}</dd>
        {p?.telefon && <><dt>Telefon</dt><dd><a href={`tel:${p.telefon.replace(/[^\d+]/g, '')}`}>{p.telefon}</a></dd></>}
        {p?.email && <><dt>E-Mail</dt><dd><a href={`mailto:${p.email}`}>{p.email}</a></dd></>}
        {p?.betriebsnummer_lw && <><dt>Betriebsnummer</dt><dd>{p.betriebsnummer_lw}</dd></>}
        <dt>Laufzeit</dt><dd>{datum(v.pachtbeginn) || '–'} bis {datum(v.pachtende) || 'unbefristet'}</dd>
        {v.pachtzins_pauschal_eur !== null && <><dt>Pacht</dt><dd>{betrag(v.pachtzins_pauschal_eur)}</dd></>}
        {v.aktenzeichen && <><dt>Aktenzeichen</dt><dd>{v.aktenzeichen}</dd></>}
      </dl>
      {v.besondere_vereinbarungen && <><h3>Besondere Vereinbarungen</h3><p className="vereinbarungen">{v.besondere_vereinbarungen}</p></>}
      <h3>Pachtflächen</h3>
      <table className="tabelle klein">
        <thead><tr><th scope="col">Los</th><th scope="col">Nutzung</th><th scope="col" className="rechts">Fläche</th>
          <th scope="col">Flurstücke</th></tr></thead>
        <tbody>{v.lose.map((lo) => (
          <tr key={lo.id}><td>{lo.los_bezeichnung}{lo.auflagen ? <><br /><span className="leise">Auflagen: {lo.auflagen}</span></> : null}</td>
            <td>{lo.nutzungsart ?? ''}</td><td className="rechts">{zahl(lo.flaeche_m2, 0)} m²</td>
            <td>{lo.flurstuecke.map((f) => `${f.nr}${f.anteil_prozent < 99.5 ? ` (${zahl(f.anteil_prozent, 0)} %)` : ''}`).join(', ')}</td></tr>))}</tbody>
      </table>
      {children}
      <h3>Dokumente</h3>
      {!v.dokumente.length ? <p className="leise">Keine im Paket.</p> : (
        <ul className="offline-dokumente">{v.dokumente.map((d) => (
          <li key={d.id}><button type="button" className="leise-knopf" onClick={() => void dokument(d)}>
            {ART[d.art] ?? d.art}: {d.titel || d.dateiname}{d.blatt_nr ? ` (Blatt ${d.blatt_nr})` : ''}</button></li>))}</ul>)}
      {fehler && <p className="warnung" role="alert">{fehler}</p>}
    </section>);
}

/** Abgelaufenes Paket mit nicht übertragenen Erfassungen: nur diese, bis zum Abgleich (#399). */
function NurErfassungen({ meta, schluessel, hinweis, schliessen }: { meta: speicher.PaketMeta; schluessel: CryptoKey;
  hinweis: JSX.Element; schliessen: () => void }) {
  const [liste, setListe] = useState<speicher.Erfassung[]>([]);
  const [stand, setStand] = useState(0);
  const [meldung, setMeldung] = useState('');
  const [laeuft, setLaeuft] = useState(false);
  useEffect(() => { void speicher.erfassungen(meta.id, schluessel).then(setListe); }, [meta.id, schluessel, stand]);
  const senden = async () => {
    if (!navigator.onLine) { setMeldung('Ohne Netz – bitte später übertragen.'); return; }
    setLaeuft(true);
    setMeldung(uebertragungText(await uebertragen(meta.mandant, meta.id, schluessel)) || 'Nichts zu übertragen.');
    setLaeuft(false);
    setStand((x) => x + 1);
  };
  return (
    <section aria-labelledby="nur-titel">
      {hinweis}
      <h1 id="nur-titel">{meta.titel}</h1>
      <p className="hinweis" role="status">Das Paket ist abgelaufen; ansehen geht nicht mehr. Die {liste.length} Erfassung(en)
        bleiben auf dem Gerät, bis sie mit Netz übertragen sind (höchstens {speicher.ERFASSUNG_FRIST_TAGE} Tage).</p>
      <ErfassungenListe paketId={meta.id} erfassungen={liste} vertraege={[]} geaendert={() => undefined} nurLesen />
      {meldung && <p role="status">{meldung}</p>}
      <div className="knoepfe">
        {liste.length > 0 && <button type="button" className="haupt-knopf" disabled={laeuft} onClick={() => void senden()}>
          {laeuft ? 'Überträgt …' : 'Jetzt übertragen'}</button>}
        <button type="button" className="leise-knopf" onClick={schliessen}>Zurück</button>
      </div>
    </section>);
}
