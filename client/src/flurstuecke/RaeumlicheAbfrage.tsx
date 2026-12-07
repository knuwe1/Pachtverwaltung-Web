// Räumliche Abfrage ohne QGIS (Phase 4.7, #373): Pachtlose in, an oder nahe Gebieten – z. B. alle Pachtflächen in
// oder bis 500 m an Wasserschutzgebieten. Gebiet aus Datei (GeoJSON, GeoPackage, Shape als ZIP), Kartendienst (WFS),
// Zeichnung oder gespeichert; Bedingung wie im Plugin; Ergebnis als Liste und Karte, Export CSV/XLSX, als Aufgabe,
// als Filter der Vertragsliste und für die Kartenkopie. Adresse: /{mandant}/flurstuecke/abfrage
import { useEffect, useMemo, useRef, useState } from 'react';
import { api, datei as dateiLaden, speichern as dateiSpeichern } from '../anmeldung';
import { hochladen, schreiben } from '../bearbeiten/schreiben';
import { Eingabe, Feld } from '../bearbeiten/Bearbeitung';
import { Fehleruebersicht, MitFeldfehlern, useFeldpruefung, type Feldfehler } from '../bearbeiten/feldfehler';
import { useRechte } from '../rechte';
import { zahl } from '../format';
import { Laedt } from '../zustand';
import { Karte, type KartenGebiet, type KartenTeil } from '../karte/Karte';
import type { GeoJsonGeometrie } from '../karte/zeichnen';
import { VertragStatus } from '../badge';
import { aufgabeObjekteMerken, kartenkopieMerken, raumAbfrageMerken } from '../uebergabe';
import { ansichtenGeaendert } from '../ansicht';

type Code = { code: string; titel: string };
type GebietKurz = { id: number; name: string; beschreibung: string; quelle: string; teile: number; flaeche_ha: number | null };
type Vorgaben = { modi: Code[]; kbs: { code: number; titel: string }[]; wfs: { id: string; titel: string }[];
  gebiete: GebietKurz[]; darf_speichern: boolean; darf_exportieren: boolean };
type Ebene = { name: string; anzahl: number; felder: string[]; srid: number | null; typen: string[]; namensfeld: string };
type Geladen = { datei_id: number; ebenen: Ebene[]; quelle?: string; dateiname: string };
/** Anzeige eines Gebiets bzw. einer geladenen Ebene (#389): Teile und Objekte für die Kartenebene */
type TeilAnzeige = { nr: number; name: string; art: 'Fläche' | 'Linie' | 'Punkt'; flaeche_m2: number | null;
  laenge_m: number | null };
type Anzeige = { objekte: KartenGebiet['objekte']; teile: TeilAnzeige[]; bbox: number[] | null; vereinfacht: boolean;
  in_deutschland: boolean; anzahl: number; srid: number };
type Gebiet = { id: number; name: string; beschreibung: string; quelle: string; gespeichert: boolean; teile: number;
  flaeche_ha: number | null; typen: string[]; geometrie: GeoJsonGeometrie | null; bbox: number[] | null;
  liste?: TeilAnzeige[]; objekte?: KartenGebiet['objekte']; vereinfacht?: boolean };
type Treffer = { pacht_flaeche_id: number; vertrag_id: number; vertragsnummer: string; paechter_name: string | null;
  los_bezeichnung: string; nutzungsart: string | null; status: string; flaeche_m2: number; im_gebiet_m2: number;
  anteil: number; abstand_m: number; gebiete: string[]; geometrie?: GeoJsonGeometrie };
type Ergebnis = { kurz: string; text: string; treffer: Treffer[]; vertraege: number[]; vertragsnummern: string[];
  flaeche_ha: number; im_gebiet_ha: number; karte_vollstaendig: boolean;
  je_gebiet: { name: string; lose: number; vertraege: number; flaeche_ha: number }[] };
type Quelle = 'gespeichert' | 'datei' | 'wfs' | 'zeichnen';
type Bedingung = { modus: string; abstand_m: number | null; mindestanteil: number | null; nur_aktive: boolean };

const ZEILEN = 500;
const lose = (n: number) => `${n.toLocaleString('de-DE')} ${n === 1 ? 'Pachtlos' : 'Pachtlose'}`;
const vertraege = (n: number) => `${n.toLocaleString('de-DE')} ${n === 1 ? 'Vertrag' : 'Verträge'}`;

function pruefeBedingung(b: Bedingung): Feldfehler {
  const f: Feldfehler = {};
  if (b.modus === 'abstand' && (b.abstand_m === null || b.abstand_m < 0 || b.abstand_m > 50000)) {
    f.abstand_m = 'Bitte einen Abstand zwischen 0 und 50.000 m angeben.';
  }
  if (b.modus === 'schneidet' && b.mindestanteil !== null && (b.mindestanteil < 0 || b.mindestanteil > 100)) {
    f.mindestanteil = 'Der Mindestanteil liegt zwischen 0 und 100 %.';
  }
  return f;
}

type Props = { mandant: string; zurueck: () => void; zuVertrag: (nummer: string) => void;
  neueAufgabe?: () => void; zurVertragsliste?: () => void; kartenkopie?: () => void };

export function RaeumlicheAbfrage({ mandant, zurueck, zuVertrag, neueAufgabe, zurVertragsliste, kartenkopie }: Props) {
  const rechte = useRechte();
  const [vorgaben, setVorgaben] = useState<Vorgaben | null>(null);
  const [quelle, setQuelle] = useState<Quelle>('datei');
  const [geladen, setGeladen] = useState<Geladen | null>(null);
  const [ebene, setEbene] = useState('');
  const [namensfeld, setNamensfeld] = useState('');
  const [srid, setSrid] = useState<number | ''>('');
  const [wfsDienst, setWfsDienst] = useState('');
  const [wfsTypen, setWfsTypen] = useState<Code[] | null>(null);
  const [wfsTyp, setWfsTyp] = useState('');
  const [zeichnung, setZeichnung] = useState<GeoJsonGeometrie | null>(null);
  const [gebiet, setGebiet] = useState<Gebiet | null>(null);
  const [vorschau, setVorschau] = useState<Anzeige | null>(null);
  const [vorschauFehler, setVorschauFehler] = useState('');
  const [teilMarkiert, setTeilMarkiert] = useState<number | null>(null);
  const [bedingung, setBedingung] = useState<Bedingung>({ modus: 'schneidet', abstand_m: 500, mindestanteil: null,
    nur_aktive: false });
  const [ergebnis, setErgebnis] = useState<Ergebnis | null>(null);
  const [gewaehlt, setGewaehlt] = useState<number | null>(null);
  const [laeuft, setLaeuft] = useState('');
  const [fehler, setFehler] = useState('');
  const [meldung, setMeldung] = useState('');
  const [speichernOffen, setSpeichernOffen] = useState(false);
  const [gebietWerte, setGebietWerte] = useState<Record<string, unknown>>({ name: '', beschreibung: '' });
  const dateiFeld = useRef<HTMLInputElement>(null);
  const ergebnisKopf = useRef<HTMLHeadingElement>(null);
  const pruefung = useFeldpruefung(pruefeBedingung, bedingung);
  const pruefeName = useMemo(() => (w: Record<string, unknown>): Feldfehler => (
    { name: String(w.name ?? '').trim() ? '' : 'Bitte einen Namen für das Gebiet angeben.' }), []);
  const namePruefung = useFeldpruefung(pruefeName, gebietWerte);

  const vorgabenLaden = () => api<Vorgaben>(mandant, '/raum/vorgaben').then(setVorgaben)
    .catch((e: Error) => setFehler(e.message));
  useEffect(() => { vorgabenLaden(); }, [mandant]);  // eslint-disable-line react-hooks/exhaustive-deps

  const aktuelleEbene = geladen?.ebenen.find((e) => e.name === ebene) ?? geladen?.ebenen[0] ?? null;
  const neuesGebiet = (g: Gebiet) => {
    setGebiet(g); setErgebnis(null); setGewaehlt(null); setSpeichernOffen(false); setTeilMarkiert(null);
    setMeldung(`Gebiet „${g.name}“ übernommen: ${g.teile} Objekt(e)${g.flaeche_ha ? `, ${zahl(g.flaeche_ha, 2)} ha` : ''}.`);
  };
  const ausfuehren = async (was: string, f: () => Promise<void>) => {
    setFehler(''); setMeldung(''); setLaeuft(was);
    try { await f(); } catch (e) { setFehler((e as Error).message); } finally { setLaeuft(''); }
  };
  const geladenUebernehmen = (g: Omit<Geladen, 'dateiname'>, dateiname: string) => {
    setGeladen({ ...g, dateiname });
    const e = g.ebenen[0];
    setEbene(e.name); setNamensfeld(e.namensfeld); setSrid(e.srid ?? '');
  };

  const dateiWaehlen = (f: File | undefined) => f && ausfuehren('datei', async () => {
    geladenUebernehmen(await hochladen<Omit<Geladen, 'dateiname'>>(mandant, '/raum/datei', f, { dateiname: f.name }), f.name);
  });
  /** andere Ebene, anderes Namensfeld oder Koordinatensystem: wieder die Vorschau statt des übernommenen Gebiets */
  const auswahlGeaendert = () => { if (gebiet && !gebiet.gespeichert) { setGebiet(null); setErgebnis(null); } };
  const ebeneWechseln = (name: string) => {
    const e = geladen?.ebenen.find((x) => x.name === name);
    auswahlGeaendert();
    setEbene(name);
    if (e) { setNamensfeld(e.namensfeld); setSrid(e.srid ?? ''); }
  };
  const wfsDienstWaehlen = (id: string) => {
    setWfsDienst(id); setWfsTypen(null); setWfsTyp('');
    if (id) ausfuehren('wfs', async () => {
      const r = await api<{ typen: { name: string; titel: string }[] }>(mandant, `/raum/wfs/${encodeURIComponent(id)}`);
      setWfsTypen(r.typen.map((t) => ({ code: t.name, titel: t.titel })));
      if (r.typen.length === 1) setWfsTyp(r.typen[0].name);
    });
  };
  const wfsLaden = () => ausfuehren('wfs', async () => {
    const r = await schreiben<Omit<Geladen, 'dateiname'>>(mandant, `/raum/wfs/${encodeURIComponent(wfsDienst)}`, 'POST',
      { typ: wfsTyp });
    geladenUebernehmen(r, wfsTypen?.find((t) => t.code === wfsTyp)?.titel ?? wfsTyp);
  });
  // Vorschau der geladenen Ebene (#389): bei jeder Änderung der Auswahl neu, kurz verzögert
  const ebeneName = aktuelleEbene?.name ?? '';
  const kbs = srid || aktuelleEbene?.srid || null;
  useEffect(() => {
    setVorschau(null); setVorschauFehler('');
    if (!geladen || !(quelle === 'datei' || quelle === 'wfs')) return undefined;
    if (!kbs) { setVorschauFehler('Für die Vorschau bitte das Koordinatensystem wählen.'); return undefined; }
    const t = window.setTimeout(() => {
      schreiben<Anzeige>(mandant, '/raum/vorschau', 'POST', { datei_id: geladen.datei_id, ebene: ebeneName, namensfeld,
        srid: kbs }).then(setVorschau).catch((e: Error) => setVorschauFehler(e.message));
    }, 300);
    return () => window.clearTimeout(t);
  }, [mandant, geladen, quelle, ebeneName, namensfeld, kbs]);

  const ausGeladenem = () => geladen && ausfuehren('gebiet', async () => {
    neuesGebiet(await schreiben<Gebiet>(mandant, '/raum/gebiete', 'POST', { datei_id: geladen.datei_id,
      ebene: aktuelleEbene?.name ?? null, namensfeld, srid: srid || null,
      name: quelle === 'wfs' ? geladen.dateiname : '' }));
  });
  const ausZeichnung = () => zeichnung && ausfuehren('gebiet', async () => {
    neuesGebiet(await schreiben<Gebiet>(mandant, '/raum/gebiete', 'POST', { geometrie: zeichnung, name: 'Gezeichnetes Gebiet' }));
  });
  const gespeichertWaehlen = (id: string) => {
    if (!id) { setGebiet(null); setErgebnis(null); return; }
    ausfuehren('gebiet', async () => neuesGebiet(await api<Gebiet>(mandant, `/raum/gebiete/${id}`)));
  };

  const auswerten = () => {
    if (!gebiet || !pruefung.pruefe()) return;
    ausfuehren('auswerten', async () => {
      const e = await schreiben<Ergebnis>(mandant, '/raum/auswerten', 'POST', {
        gebiet: gebiet.id, modus: bedingung.modus, abstand_m: bedingung.modus === 'abstand' ? bedingung.abstand_m ?? 0 : 0,
        mindestanteil: bedingung.modus === 'schneidet' ? bedingung.mindestanteil ?? 0 : 0, nur_aktive: bedingung.nur_aktive });
      setErgebnis(e); setGewaehlt(null);
      window.setTimeout(() => ergebnisKopf.current?.focus());
    });
  };

  const gebietSpeichern = () => {
    if (!gebiet || !namePruefung.pruefe()) return;
    ausfuehren('speichern', async () => {
      const g = await schreiben<Gebiet>(mandant, `/raum/gebiete/${gebiet.id}`, 'PUT',
        { name: String(gebietWerte.name).trim(), beschreibung: String(gebietWerte.beschreibung ?? '') });
      setGebiet({ ...gebiet, name: g.name, beschreibung: g.beschreibung, gespeichert: true });
      setSpeichernOffen(false); vorgabenLaden(); ansichtenGeaendert();
      setMeldung(`Gebiet „${g.name}“ gespeichert – es steht allen für Abfragen und Ansichten zur Verfügung.`);
    });
  };
  const gebietLoeschen = () => gebiet && ausfuehren('speichern', async () => {
    await schreiben(mandant, `/raum/gebiete/${gebiet.id}`, 'DELETE', undefined);
    setMeldung(`Gebiet „${gebiet.name}“ gelöscht.`);
    setGebiet(null); setErgebnis(null); vorgabenLaden();
  });

  const exportieren = (format: 'csv' | 'xlsx') => ergebnis && ausfuehren('export', async () => {
    const d = await dateiLaden(mandant, `/raum/export?${new URLSearchParams({ raum: ergebnis.kurz, format })}`);
    dateiSpeichern(d.blob, d.name);
  });
  const alsAufgabe = (art: 'VERTRAG' | 'PACHTLOS') => {
    if (!ergebnis || !neueAufgabe) return;
    const ids = art === 'VERTRAG' ? ergebnis.vertraege : ergebnis.treffer.map((t) => t.pacht_flaeche_id);
    aufgabeObjekteMerken({ art, ids, text: art === 'VERTRAG' ? `${vertraege(ids.length)} mit Pachtlosen ${ergebnis.text}`
      : `${lose(ids.length)} ${ergebnis.text}` });
    neueAufgabe();
  };
  const inVertragsliste = () => {
    if (!ergebnis || !zurVertragsliste) return;
    raumAbfrageMerken({ raum: ergebnis.kurz, text: ergebnis.text });
    zurVertragsliste();
  };
  const fuerKartenkopie = () => {
    if (!ergebnis || !kartenkopie) return;
    kartenkopieMerken({ liste: { suche: '', status: '', filter: 'alle', raum: ergebnis.kurz },
      text: `Verträge mit Pachtlosen ${ergebnis.text}` });
    kartenkopie();
  };

  const teile: KartenTeil[] = useMemo(() => (ergebnis?.treffer ?? []).filter((t) => t.geometrie).map((t, i) => (
    { nr: i + 1, geometrie: t.geometrie as GeoJsonGeometrie, art: 'los', text: t.los_bezeichnung,
      markiert: t.pacht_flaeche_id === gewaehlt })), [ergebnis, gewaehlt]);

  if (!vorgaben) return fehler ? <p className="warnung" role="alert">{fehler}</p> : <Laedt />;
  const kannLaden = quelle === 'datei' || quelle === 'wfs';

  return (
    <section className="raum-abfrage" aria-labelledby="raum-titel">
      <div className="liste-kopf">
        <h1 id="raum-titel">Räumliche Abfrage</h1>
        <div className="werkzeuge">
          <button type="button" className="leise-knopf" onClick={zurueck}>← Zur Flurstückssuche</button>
        </div>
        <p className="leise">Welche Pachtflächen liegen in, an oder nahe einem Gebiet – z. B. in oder bis 500 m an
          Wasserschutzgebieten? Das Gebiet kann aus einer Datei, einem Kartendienst oder einer Zeichnung kommen.</p>
        <div aria-live="polite">
          {meldung && <p className="erfolg" role="status">{meldung}</p>}
          {laeuft && <p className="leise">{laeuft === 'auswerten' ? 'wertet aus …' : 'lädt …'}</p>}
        </div>
        {fehler && <p className="warnung" role="alert">{fehler}</p>}
      </div>

      <div className="tafel abstand">
        <h2>1. Gebiet</h2>
        <fieldset className="ziel-wahl">
          <legend>Woher kommt das Gebiet?</legend>
          {([['datei', 'Datei'], ['wfs', 'Kartendienst (WFS)'], ['zeichnen', 'Zeichnen'],
            ['gespeichert', 'Gespeichertes Gebiet']] as [Quelle, string][])
            .filter(([q]) => (q !== 'wfs' || vorgaben.wfs.length > 0) && (q !== 'gespeichert' || vorgaben.gebiete.length > 0))
            .map(([q, t]) => (
              <label key={q}>
                <input type="radio" name="raum-quelle" value={q} checked={quelle === q}
                  onChange={() => { setQuelle(q); setGeladen(null); setFehler(''); }} /> {t}
              </label>))}
        </fieldset>

        {quelle === 'datei' && (
          <div className="formular">
            <button type="button" className="leise-knopf" onClick={() => dateiFeld.current?.click()}
              disabled={laeuft !== ''}>Datei wählen …</button>
            <input ref={dateiFeld} type="file" hidden aria-label="Gebietsdatei"
              accept=".geojson,.json,.gpkg,.zip,application/geo+json,application/zip"
              onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ''; dateiWaehlen(f); }} />
            <span className="leise">GeoJSON, GeoPackage (.gpkg) oder Shape (alle Teile als .zip), höchstens 50 MB</span>
          </div>)}

        {quelle === 'wfs' && (
          <div className="formular">
            <div className="feld">
              <label htmlFor="raum-wfs">Kartendienst</label>
              <select id="raum-wfs" value={wfsDienst} onChange={(e) => wfsDienstWaehlen(e.target.value)}>
                <option value="">bitte wählen</option>
                {vorgaben.wfs.map((d) => <option key={d.id} value={d.id}>{d.titel}</option>)}
              </select>
            </div>
            {wfsTypen && (
              <div className="feld">
                <label htmlFor="raum-wfs-typ">Objektart</label>
                <select id="raum-wfs-typ" value={wfsTyp} onChange={(e) => setWfsTyp(e.target.value)}>
                  <option value="">bitte wählen</option>
                  {wfsTypen.map((t) => <option key={t.code} value={t.code}>{t.titel}</option>)}
                </select>
              </div>)}
            <button type="button" className="leise-knopf" disabled={!wfsTyp || laeuft !== ''} onClick={wfsLaden}>
              Objekte laden</button>
          </div>)}

        {kannLaden && geladen && aktuelleEbene && (
          <div className="formular">
            <p className="breit">„{geladen.dateiname}“: {aktuelleEbene.anzahl} Objekt(e)
              {aktuelleEbene.typen.length > 0 && ` (${aktuelleEbene.typen.join(', ')})`}</p>
            {geladen.ebenen.length > 1 && (
              <div className="feld">
                <label htmlFor="raum-ebene">Ebene</label>
                <select id="raum-ebene" value={aktuelleEbene.name} onChange={(e) => ebeneWechseln(e.target.value)}>
                  {geladen.ebenen.map((e) => <option key={e.name} value={e.name}>{e.name} ({e.anzahl})</option>)}
                </select>
              </div>)}
            <div className="feld">
              <label htmlFor="raum-namensfeld">Namensfeld</label>
              <select id="raum-namensfeld" value={namensfeld} onChange={(e) => { auswahlGeaendert(); setNamensfeld(e.target.value); }}
                aria-describedby="raum-namensfeld-hinweis">
                <option value="">ohne (Objekt 1, 2, …)</option>
                {aktuelleEbene.felder.map((f) => <option key={f} value={f}>{f}</option>)}
              </select>
              <span id="raum-namensfeld-hinweis" className="feld-hinweis">So heißen die Gebiete im Ergebnis.</span>
            </div>
            <div className="feld">
              <label htmlFor="raum-kbs">Koordinatensystem</label>
              <select id="raum-kbs" value={srid} onChange={(e) => { auswahlGeaendert(); setSrid(e.target.value ? Number(e.target.value) : ''); }}>
                <option value="">{aktuelleEbene.srid ? 'wie in der Datei' : 'bitte wählen'}</option>
                {aktuelleEbene.srid && !vorgaben.kbs.some((k) => k.code === aktuelleEbene.srid) && (
                  <option value={aktuelleEbene.srid}>EPSG:{aktuelleEbene.srid} (aus der Datei)</option>)}
                {vorgaben.kbs.map((k) => <option key={k.code} value={k.code}>{k.titel}</option>)}
              </select>
            </div>
            <button type="button" className="haupt-knopf" disabled={laeuft !== '' || (!srid && !aktuelleEbene.srid)}
              onClick={ausGeladenem}>Gebiet übernehmen</button>
          </div>)}
        {kannLaden && geladen && !gebiet && (
          <div className="raum-vorschau" aria-labelledby="raum-vorschau-titel">
            <h3 id="raum-vorschau-titel">Vorschau – noch nicht übernommen</h3>
            {vorschauFehler && <p className="hinweis" role="status">{vorschauFehler}</p>}
            {vorschau && (<>
              <p className={vorschau.in_deutschland ? 'leise' : 'warnung'} role="status">
                {vorschau.in_deutschland
                  ? `${vorschau.anzahl} Objekt(e) in EPSG:${vorschau.srid}${vorschau.vereinfacht ? ' – für die Anzeige vereinfacht' : ''}. Passt die Lage?`
                  : `Die Objekte liegen nicht in Deutschland (EPSG:${vorschau.srid}) – bitte das Koordinatensystem prüfen.`}</p>
              {vorschau.in_deutschland && <Karte mandant={mandant} gebiet={{ objekte: vorschau.objekte }}
                zoomAuf={vorschau.bbox} />}
            </>)}
            {!vorschau && !vorschauFehler && <Laedt />}
          </div>)}

        {quelle === 'zeichnen' && (
          <div>
            <p className="leise">Fläche in der Karte zeichnen: Punkte setzen, mit Doppelklick abschließen.</p>
            <Karte mandant={mandant} zeichnen={{ werkzeug: 'flaeche', geaendert: setZeichnung }} />
            <div className="knoepfe">
              <button type="button" className="haupt-knopf" disabled={!zeichnung || laeuft !== ''} onClick={ausZeichnung}>
                Gebiet übernehmen</button>
            </div>
          </div>)}

        {quelle === 'gespeichert' && (
          <div className="feld">
            <label htmlFor="raum-gespeichert">Gespeichertes Gebiet</label>
            <select id="raum-gespeichert" value={gebiet?.gespeichert ? gebiet.id : ''}
              onChange={(e) => gespeichertWaehlen(e.target.value)}>
              <option value="">bitte wählen</option>
              {vorgaben.gebiete.map((g) => <option key={g.id} value={g.id}>
                {g.name} ({g.teile} Objekt(e){g.flaeche_ha ? `, ${zahl(g.flaeche_ha, 2)} ha` : ''})</option>)}
            </select>
          </div>)}

        {gebiet && (
          <div className="raum-gebiet abstand">
            <p><strong>Gebiet: {gebiet.name}</strong> – {gebiet.teile} Objekt(e)
              {gebiet.typen.length > 0 && ` (${gebiet.typen.join(', ')})`}
              {gebiet.flaeche_ha ? `, ${zahl(gebiet.flaeche_ha, 2)} ha` : ''}
              {gebiet.gespeichert ? ' · gespeichert' : ''}</p>
            {gebiet.objekte && !ergebnis && (
              <div className="raum-gebiet-karte">
                <Karte mandant={mandant} gebiet={{ objekte: gebiet.objekte, markiert: teilMarkiert }}
                  zoomAuf={gebiet.bbox} />
                {gebiet.vereinfacht && <p className="leise">Für die Anzeige vereinfacht – die Auswertung rechnet mit den
                  vollständigen Geometrien.</p>}
              </div>)}
            {gebiet.liste && gebiet.liste.length > 0 && (
              <details className="raum-teile" open={gebiet.liste.length <= 12}>
                <summary>Teile des Gebiets ({gebiet.liste.length})</summary>
                <div className="tabelle-rahmen">
                  <table className="tabelle klein" aria-label="Teile des Gebiets">
                    <thead><tr><th>Nr.</th><th>Name</th><th>Art</th><th className="rechts">Fläche bzw. Länge</th>
                      <th><span className="sr-only">In der Karte</span></th></tr></thead>
                    <tbody>{gebiet.liste.slice(0, 200).map((t) => (
                      <tr key={t.nr} className={t.nr === teilMarkiert ? 'gewaehlt' : ''}>
                        <td>{t.nr}</td><td>{t.name}</td><td>{t.art}</td>
                        <td className="rechts">{t.flaeche_m2 !== null ? `${zahl(t.flaeche_m2 / 10000, 2)} ha`
                          : t.laenge_m !== null ? `${zahl(t.laenge_m, 0)} m` : '–'}</td>
                        <td><button type="button" className="leise-knopf klein" aria-pressed={t.nr === teilMarkiert}
                          aria-label={`${t.name} in der Karte hervorheben`}
                          onClick={() => setTeilMarkiert(t.nr === teilMarkiert ? null : t.nr)}>Zeigen</button></td>
                      </tr>))}</tbody>
                  </table>
                </div>
                {gebiet.liste.length > 200 && <p className="leise">Angezeigt: die ersten 200 von {gebiet.liste.length}.</p>}
              </details>)}
            {vorgaben.darf_speichern && !speichernOffen && (
              <div className="knoepfe">
                <button type="button" className="leise-knopf" onClick={() => {
                  setGebietWerte({ name: gebiet.gespeichert ? gebiet.name : '', beschreibung: gebiet.beschreibung });
                  setSpeichernOffen(true);
                }}>{gebiet.gespeichert ? 'Umbenennen …' : 'Für alle speichern …'}</button>
                {gebiet.gespeichert && <button type="button" className="leise-knopf" onClick={gebietLoeschen}>
                  Gespeichertes Gebiet löschen</button>}
              </div>)}
            {speichernOffen && (
              <form className="tafel" aria-label="Gebiet speichern" noValidate
                onSubmit={(e) => { e.preventDefault(); gebietSpeichern(); }}>
                <p className="leise">Gespeicherte Gebiete stehen allen für Abfragen und als Lage in Ansichten zur
                  Verfügung.</p>
                <Fehleruebersicht fehler={namePruefung.fehler} verweis={namePruefung.uebersicht} />
                <MitFeldfehlern fehler={namePruefung.fehler}>
                  <Feld name="name" titel="Name" pflicht werte={gebietWerte}
                    setze={(f, w) => setGebietWerte((a) => ({ ...a, [f]: w }))} />
                  <Feld name="beschreibung" titel="Beschreibung" breit werte={gebietWerte}
                    setze={(f, w) => setGebietWerte((a) => ({ ...a, [f]: w }))} />
                </MitFeldfehlern>
                <div className="knoepfe">
                  <button type="submit" className="haupt-knopf" disabled={laeuft !== ''}>Speichern</button>
                  <button type="button" className="leise-knopf" onClick={() => setSpeichernOffen(false)}>Abbrechen</button>
                </div>
              </form>)}
          </div>)}
      </div>

      <form className="tafel abstand" aria-labelledby="raum-bedingung" noValidate
        onSubmit={(e) => { e.preventDefault(); auswerten(); }}>
        <h2 id="raum-bedingung">2. Bedingung</h2>
        <Fehleruebersicht fehler={pruefung.fehler} verweis={pruefung.uebersicht} />
        <MitFeldfehlern fehler={pruefung.fehler}>
          <fieldset className="ziel-wahl">
            <legend>Pachtflächen, die …</legend>
            {vorgaben.modi.map((m) => (
              <label key={m.code}>
                <input type="radio" name="raum-modus" value={m.code} checked={bedingung.modus === m.code}
                  onChange={() => setBedingung({ ...bedingung, modus: m.code })} /> {m.titel}
              </label>))}
          </fieldset>
          <div className="formular">
            {bedingung.modus === 'abstand' && (
              <Eingabe name="abstand_m" titel="Abstand (m)" typ="number" min={0} max={50000} pflicht
                werte={bedingung} setze={(f, w) => setBedingung((b) => ({ ...b, [f]: w }))} />)}
            {bedingung.modus === 'schneidet' && (
              <Eingabe name="mindestanteil" titel="Mindestanteil im Gebiet (%)" typ="number" min={0} max={100}
                hinweis="leer = jede Berührung zählt" werte={bedingung}
                setze={(f, w) => setBedingung((b) => ({ ...b, [f]: w }))} />)}
          </div>
          <label>
            <input type="checkbox" checked={bedingung.nur_aktive}
              onChange={(e) => setBedingung({ ...bedingung, nur_aktive: e.target.checked })} /> nur aktive Verträge
          </label>
        </MitFeldfehlern>
        <div className="knoepfe">
          <button type="submit" className="haupt-knopf" disabled={!gebiet || laeuft !== ''}
            aria-describedby={!gebiet ? 'raum-ohne-gebiet' : undefined}>Auswerten</button>
          {!gebiet && <span id="raum-ohne-gebiet" className="leise">Zuerst ein Gebiet übernehmen.</span>}
        </div>
      </form>

      {ergebnis && (
        <div className="tafel abstand raum-ergebnis">
          <h2 id="raum-ergebnis" ref={ergebnisKopf} tabIndex={-1}>3. Ergebnis</h2>
          <p role="status">{ergebnis.treffer.length
            ? `${lose(ergebnis.treffer.length)} ${ergebnis.text} – aus ${ergebnis.vertraege.length.toLocaleString('de-DE')} ${ergebnis.vertraege.length === 1 ? 'Vertrag' : 'Verträgen'}, ` +
              `zusammen ${zahl(ergebnis.flaeche_ha, 2)} ha` +
              (bedingung.modus !== 'abstand' ? `, davon ${zahl(ergebnis.im_gebiet_ha, 2)} ha im Gebiet.` : '.')
            : `Keine Pachtlose ${ergebnis.text}.`}</p>
          {ergebnis.treffer.length > 0 && (<>
            <div className="werkzeuge" role="group" aria-label="Ergebnis verwenden">
              {vorgaben.darf_exportieren && (<>
                <button type="button" className="leise-knopf" onClick={() => exportieren('xlsx')}>Excel (XLSX)</button>
                <button type="button" className="leise-knopf" onClick={() => exportieren('csv')}>CSV</button></>)}
              {zurVertragsliste && <button type="button" className="leise-knopf" onClick={inVertragsliste}>
                In der Vertragsliste zeigen</button>}
              {neueAufgabe && rechte.includes('bearbeiten') && (<>
                <button type="button" className="leise-knopf" onClick={() => alsAufgabe('VERTRAG')}>Aufgabe für die Verträge …</button>
                <button type="button" className="leise-knopf" onClick={() => alsAufgabe('PACHTLOS')}>Aufgabe für die Lose …</button></>)}
              {kartenkopie && rechte.includes('drucken') && (
                <button type="button" className="leise-knopf" onClick={fuerKartenkopie}>Kartenkopie …</button>)}
            </div>

            {ergebnis.je_gebiet.length > 1 && (
              <div className="tabelle-rahmen">
                <table className="tabelle klein" aria-label="Je Gebiet">
                  <thead><tr><th>Gebiet</th><th className="rechts">Lose</th><th className="rechts">Verträge</th>
                    <th className="rechts">{bedingung.modus === 'abstand' ? 'Fläche der Lose (ha)' : 'im Gebiet (ha)'}</th></tr></thead>
                  <tbody>{ergebnis.je_gebiet.map((g) => (
                    <tr key={g.name}><td>{g.name}</td><td className="rechts">{g.lose}</td>
                      <td className="rechts">{g.vertraege}</td><td className="rechts">{zahl(g.flaeche_ha, 2)}</td></tr>))}
                  </tbody>
                </table>
              </div>)}

            <div className="raum-karte">
              <Karte mandant={mandant} teile={teile} zoomAuf={gebiet?.bbox ?? null}
                gebiet={gebiet?.objekte ? { objekte: gebiet.objekte, markiert: teilMarkiert } : null}
                vorschau={gebiet?.objekte ? null : gebiet?.geometrie ?? null} />
              <p className="raum-legende" aria-label="Legende">
                <span><i className="l-gebiet" aria-hidden="true" /> Gebiet</span>
                <span><i className="l-treffer" aria-hidden="true" /> gefundene Lose</span>
                <span><i className="l-gewaehlt" aria-hidden="true" /> gewähltes Los</span>
                {teilMarkiert !== null && <span><i className="l-teil" aria-hidden="true" /> hervorgehobener Teil</span>}</p>
              {!ergebnis.karte_vollstaendig && <p className="leise">Die Karte zeigt die ersten 3.000 Lose.</p>}
            </div>

            <div className="tabelle-rahmen">
              <table className="tabelle klein" aria-label="Pachtlose im Ergebnis">
                <thead><tr><th>Vertrag</th><th>Pächter</th><th>Los</th><th>Nutzungsart</th><th>Status</th>
                  <th className="rechts">Fläche (m²)</th><th className="rechts">im Gebiet (m²)</th>
                  <th className="rechts">Anteil (%)</th><th className="rechts">Abstand (m)</th><th>Gebiet(e)</th></tr></thead>
                <tbody>{ergebnis.treffer.slice(0, ZEILEN).map((t) => (
                  <tr key={t.pacht_flaeche_id} className={t.pacht_flaeche_id === gewaehlt ? 'gewaehlt' : ''}
                    aria-current={t.pacht_flaeche_id === gewaehlt ? 'true' : undefined}
                    onClick={() => setGewaehlt(t.pacht_flaeche_id)}>
                    <td><button type="button" className="verweis-knopf" onClick={(e) => { e.stopPropagation(); zuVertrag(t.vertragsnummer); }}>
                      {t.vertragsnummer}</button></td>
                    <td>{t.paechter_name}</td>
                    <td><button type="button" className="verweis-knopf" aria-pressed={t.pacht_flaeche_id === gewaehlt}
                      aria-label={`Los ${t.los_bezeichnung} in der Karte hervorheben`}
                      onClick={(e) => { e.stopPropagation(); setGewaehlt(t.pacht_flaeche_id); }}>{t.los_bezeichnung}</button></td>
                    <td>{t.nutzungsart}</td>
                    <td><VertragStatus status={t.status} /></td>
                    <td className="rechts">{zahl(t.flaeche_m2, 0)}</td>
                    <td className="rechts">{zahl(t.im_gebiet_m2, 0)}</td>
                    <td className="rechts">{zahl(t.anteil, 1)}</td>
                    <td className="rechts">{zahl(t.abstand_m, 1)}</td>
                    <td className="umbruch">{t.gebiete.join(', ')}</td>
                  </tr>))}</tbody>
              </table>
            </div>
            {ergebnis.treffer.length > ZEILEN && (
              <p className="leise">Angezeigt: die ersten {ZEILEN} von {ergebnis.treffer.length} – vollständig im Export.</p>)}
          </>)}
        </div>)}
    </section>
  );
}
