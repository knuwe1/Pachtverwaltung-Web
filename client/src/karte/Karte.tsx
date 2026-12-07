// Karte (Phase 1.3, #285): OpenLayers in EPSG:25832, Vektorkacheln der API (mit Zugriffstoken), Hintergrund
// basemap.de (WMTS, gleiches Kachelgitter), Ansichten; Pachtflächen anklickbar, gewählter Vertrag rot umrandet.
// Im Bereich „Flurstücke & Karte“ (#286) werden stattdessen Flurstücke gewählt und rot umrandet.
// Mit `zeichnen` (#333) liegt die Zeichenebene darüber: Fläche oder Linie mit Fangen, Rückgängig und Wiederholen.
// Mit `teile` (#337) zeigt sie nummerierte Teile, etwa beim Aufteilen eines Flurstücks, gefärbt nach Zuordnung.
import { useAnsicht } from '../ansicht';
import { useEffect, useRef, useState } from 'react';
import 'ol/ol.css';
import OlMap from 'ol/Map';
import View from 'ol/View';
import VectorTileLayer from 'ol/layer/VectorTile';
import VectorTileSource from 'ol/source/VectorTile';
import TileLayer from 'ol/layer/Tile';
import WMTS, { optionsFromCapabilities } from 'ol/source/WMTS';
import TileWMS from 'ol/source/TileWMS';
import TileArcGISRest from 'ol/source/TileArcGISRest';
import WMTSCapabilities from 'ol/format/WMTSCapabilities';
import MVT from 'ol/format/MVT';
import TileGrid from 'ol/tilegrid/TileGrid';
import ScaleLine from 'ol/control/ScaleLine';
import Zoom from 'ol/control/Zoom';
import Attribution from 'ol/control/Attribution';
import { Circle as CircleStyle, Fill, Stroke, Style, Text } from 'ol/style';
import VectorLayer from 'ol/layer/Vector';
import VectorSource from 'ol/source/Vector';
import GeoJSON from 'ol/format/GeoJSON';
import Feature from 'ol/Feature';
import type { FeatureLike } from 'ol/Feature';
import type VectorTile from 'ol/VectorTile';
import { register } from 'ol/proj/proj4';
import { get as getProjection } from 'ol/proj';
import proj4 from 'proj4';
import { api, token } from '../anmeldung';
import { betrifft, useLive } from '../live';
import { Zeichenebene, type GeoJsonGeometrie, type Werkzeug } from './zeichnen';
import { OhneZeiger, punktMeldung } from './OhneZeiger';
import { Standort, type StandortZustand } from './standort';

proj4.defs('EPSG:25832', '+proj=utm +zone=32 +ellps=GRS80 +towgs84=0,0,0,0,0,0,0 +units=m +no_defs');
register(proj4);
const PROJ = getProjection('EPSG:25832')!;
/** Zoom-Animation: keine bei „weniger Bewegung“ (prefers-reduced-motion, #343). */
const dauer = () => (window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ? 0 : 300);

type Hintergrund = { id: string; titel: string; typ: 'wmts' | 'wms' | 'arcgis'; url: string; layer?: string;
  matrixset?: string; format?: string; quelle?: string; art?: 'hintergrund' | 'ueberlagerung' };
type KartenEinstellung = { kachelgitter: { ursprung: [number, number]; aufloesungen: number[]; kachelgroesse: number };
  ausdehnung: number[] | null; hintergrund: Hintergrund[] };

type Props = {
  mandant: string; gross?: boolean;
  /** gewählter Vertrag (rot umrandet, Karte zoomt hin); Klick auf eine Pachtfläche meldet die Vertragsnummer */
  gewaehlt?: string; onWaehle?: (vertragsnummer: string) => void;
  /** gewähltes Flurstück (gml_id, rot umrandet); ist onFlurstueck gesetzt, wählt ein Klick Flurstücke statt Verträge;
   * `zusatz`: Klick mit Strg, Umschalt bzw. Cmd (Mehrfachauswahl, #390) */
  flurstueck?: string; onFlurstueck?: (gmlId: string, zusatz: boolean) => void;
  /** Ausschnitt, auf den die Karte zoomt (z. B. das gewählte Flurstück) */
  zoomAuf?: number[] | null;
  /** Zeichnen statt Wählen: Werkzeug, Rückmeldung nach jedem Schritt, optional Ausgangsgeometrie */
  zeichnen?: { werkzeug: Werkzeug; geaendert: (g: GeoJsonGeometrie | null) => void; start?: GeoJsonGeometrie | null;
    /** anderer Schlüssel = Zeichenebene neu beginnen (z. B. anderes Werkzeug mit derselben Geometrieart) */
    schluessel?: string };
  /** weitere markierte Flurstücke (gml_id, blau), z. B. die Auswahl im Assistenten „Pachtfläche anlegen“ */
  markiert?: string[];
  /** Vorschau einer Geometrie (blau gestrichelt), z. B. die künftige Pachtfläche */
  vorschau?: GeoJsonGeometrie | null;
  /** nummerierte Teile (z. B. beim Aufteilen), gefärbt nach Zuordnung; ein markiertes Teil ist hervorgehoben */
  teile?: KartenTeil[];
  /** Knopf „Kartenkopie“ in den Werkzeugen: meldet die gewählte Ansicht und den sichtbaren Ausschnitt (#341) */
  onKartenkopie?: (ansicht: number | null, bbox: number[]) => void;
  /** Kartenthema der Statistik (#374): Flächen nach Klasse eingefärbt (statt der Pachtflächen-Ebene) */
  thema?: KartenThema | null;
  /** Gebiet (#389, räumliche Abfrage, Ansichten): Teile mit Name und Art; ein markierter Teil ist hervorgehoben */
  gebiet?: KartenGebiet | null;
  /** Knopf „Mein Standort“ (#397); Standard: bei großen Karten. `onStandort` meldet jede neue Position */
  standort?: boolean; onStandort?: (z: StandortZustand) => void;
  /** Kartenmitte nach jeder Bewegung (EPSG:25832), z. B. für „Verträge in der Nähe“ ohne GPS */
  onMitte?: (mitte: [number, number]) => void;
  /** sichtbarer Ausschnitt nach jeder Bewegung [x0, y0, x1, y1], z. B. als Gebiet eines Außendienst-Pakets (#398) */
  onAusschnitt?: (bbox: [number, number, number, number]) => void;
};

/** Gebiet als eigene Ebene: Objekte (GeoJSON, EPSG:25832, Merkmale nr, name, art) und der hervorgehobene Teil */
export type KartenGebiet = { objekte: { type: string; features: unknown[] }; markiert?: number | null };
const GEBIET = 'rgb(108,52,131)';
const GEBIET_MARKIERT = 'rgb(211,84,0)';

/** Kartenthema: Code, Farbe je Klasse (aus der Legende), Deckkraft */
export type KartenThema = { code: string; klassen: { klasse: string; farbe: string }[]; deckkraft: number };

/** Zuordnung eines Teils: vorhandenes Los, neues Los, unverpachtet oder noch offen */
export type KartenTeil = { nr: number; geometrie: GeoJsonGeometrie; art: 'los' | 'neu' | 'frei' | 'offen';
  markiert?: boolean; /** Beschriftung, sonst „Teil nr“ */ text?: string };
const TEIL_FARBE: Record<KartenTeil['art'], string> = { los: 'rgba(39,174,96,0.35)', neu: 'rgba(142,68,173,0.35)',
  frei: 'rgba(255,255,255,0.45)', offen: 'rgba(243,156,18,0.45)' };

const ROT = 'rgb(220,20,20)';
const BLAU = '#0b6bcb';
const FLST_TREFFER = new Fill({ color: 'rgba(255,255,255,0.01)' });
const halo = new Stroke({ color: 'rgba(255,255,255,0.9)', width: 3 });

/** Kachelquelle eines Kartendienstes im Kachelgitter der Karte (WMS, ArcGIS-REST sofort, WMTS nach der Beschreibung). */
async function dienstQuelle(def: Hintergrund) {
  if (def.typ === 'wms') {
    return new TileWMS({ url: def.url, params: { LAYERS: def.layer, TILED: true, ...(def.format ? { FORMAT: def.format } : {}) },
      projection: PROJ, attributions: def.quelle });
  }
  if (def.typ === 'arcgis') {  // ArcGIS-REST-MapServer: Bilder über „export“, vom Dienst nach EPSG:25832 projiziert
    return new TileArcGISRest({ url: def.url, projection: PROJ, attributions: def.quelle,
      params: { FORMAT: def.format ?? 'png', ...(def.layer ? { LAYERS: def.layer } : {}) } });
  }
  const xml = await (await fetch(def.url)).text();
  const opt = optionsFromCapabilities(new WMTSCapabilities().read(xml),
    { layer: def.layer ?? '', matrixSet: def.matrixset ?? 'DE_EPSG_25832_ADV' });
  return opt ? new WMTS({ ...opt, attributions: def.quelle }) : null;
}

/** Überlagerungen (#423): je Kommune gemerkt in diesem Browser – Kennung → Deckkraft. */
function ueberlagerungLesen(mandant: string): Record<string, number> {
  try {
    const x: unknown = JSON.parse(window.localStorage.getItem(`pacht-ueberlagerung-${mandant}`) ?? '{}');
    return x && typeof x === 'object' ? Object.fromEntries(Object.entries(x as Record<string, unknown>)
      .filter(([, v]) => typeof v === 'number').map(([k, v]) => [k, Math.min(1, Math.max(0.1, v as number))])) : {};
  } catch { return {}; }
}

export function Karte({ mandant, gewaehlt, onWaehle, gross, flurstueck, onFlurstueck, zoomAuf, zeichnen, markiert,
  vorschau, teile, onKartenkopie, thema, gebiet, standort, onStandort, onMitte, onAusschnitt }: Props) {
  const mitStandort = standort ?? Boolean(gross);
  const standortRef = useRef<Standort | null>(null);
  const [standortAn, setStandortAn] = useState(false);
  const [folgen, setFolgen] = useState(false);
  const [standortZ, setStandortZ] = useState<StandortZustand>({ punkt: null, genauigkeit: null, meldung: '' });
  const onStandortRef = useRef(onStandort);
  onStandortRef.current = onStandort;
  const onMitteRef = useRef(onMitte);
  onMitteRef.current = onMitte;
  const onAusschnittRef = useRef(onAusschnitt);
  onAusschnittRef.current = onAusschnitt;
  const ziel = useRef<HTMLDivElement>(null);
  const karte = useRef<OlMap | null>(null);
  const [bereit, setBereit] = useState(false);  // Karte aufgebaut – vorher hätte „Kartenkopie …“ keinen Ausschnitt
  const pachtLayer = useRef<VectorTileLayer | null>(null);
  const quellen = useRef<VectorTileSource[]>([]);
  const gewaehltRef = useRef(gewaehlt);
  const waehleRef = useRef(onWaehle);
  const flstRef = useRef(flurstueck);
  const flstWaehleRef = useRef(onFlurstueck);
  const flstLayerRef = useRef<VectorTileLayer | null>(null);
  const markiertRef = useRef<Set<string>>(new Set(markiert));
  const vorschauQuelle = useRef(new VectorSource());
  const teileQuelle = useRef(new VectorSource());
  const gebietQuelle = useRef(new VectorSource());
  const gebietMarkiert = useRef<number | null>(null);
  const gebietEbene = useRef<VectorLayer | null>(null);
  const hgLayer = useRef<TileLayer | null>(null);
  const [einst, setEinst] = useState<KartenEinstellung | null>(null);
  // persönliche Ansicht (#372): gilt auch für Vertrags- und Pächterliste
  const { ansichten, meine: ansicht, waehlen: setAnsicht } = useAnsicht(mandant);
  const [hintergrund, setHintergrund] = useState('basemap_grau');
  const [ueber, setUeber] = useState<Record<string, number>>(() => ueberlagerungLesen(mandant));
  const ueberLayer = useRef(new Map<string, TileLayer>());
  const [hinweis, setHinweis] = useState('');
  const zeichenebene = useRef<Zeichenebene | null>(null);
  const zeichnenRef = useRef(zeichnen);
  zeichnenRef.current = zeichnen;
  const [stift, setStift] = useState({ rueckgaengig: false, wiederholen: false, zeichnet: false });
  const [fangen, setFangen] = useState(true);
  const [zeichenHinweis, setZeichenHinweis] = useState('');
  // ohne Zeiger zeichnen (#388): Stand der Zeichenebene (Stützpunktliste neu lesen), Meldung, Fadenkreuz
  const [zeichenStand, setZeichenStand] = useState(0);
  const [ohneZeigerMeldung, setOhneZeigerMeldung] = useState('');
  const [ohneZeigerOffen, setOhneZeigerOffen] = useState(false);
  const [kartenFokus, setKartenFokus] = useState(false);
  const [version, setVersion] = useState(0);  // Live-Meldung → Kacheln neu laden (Parameter umgeht den Browser-Cache)
  useLive((e) => { if (betrifft(e, 'VERTRAG') || betrifft(e, 'FLURSTUECK')) setVersion((v) => v + 1); }, 800);
  waehleRef.current = onWaehle;
  flstWaehleRef.current = onFlurstueck;

  useEffect(() => {
    api<KartenEinstellung>(mandant, '/karte').then(setEinst).catch((e: Error) => setHinweis(e.message));
  }, [mandant]);

  // Karte einmal aufbauen, sobald Kachelgitter und Ausdehnung bekannt sind
  useEffect(() => {
    if (!einst || !ziel.current) return;
    const grid = new TileGrid({ origin: einst.kachelgitter.ursprung, resolutions: einst.kachelgitter.aufloesungen,
      tileSize: einst.kachelgitter.kachelgroesse });
    const format = new MVT({ layerName: 'layer' });  // Name der MVT-Ebene als Merkmal „layer“
    const quelle = (ebene: string) => new VectorTileSource({
      format, tileGrid: grid, projection: PROJ, url: `/api/m/${mandant}/kacheln/${ebene}/{z}/{x}/{y}.mvt`,
      tileLoadFunction: (tile, url) => {
        const vt = tile as VectorTile<FeatureLike>;
        vt.setLoader(async (extent, _res, projection) => {
          try {
            const r = await fetch(url, { headers: { Authorization: `Bearer ${await token(mandant)}` } });
            if (!r.ok) throw new Error(String(r.status));
            const daten = await r.arrayBuffer();
            vt.setFeatures(daten.byteLength ? format.readFeatures(daten, { extent, featureProjection: projection }) : []);
          } catch {
            vt.setFeatures([]);
          }
        });
      },
    });
    const flst = quelle('flurstuecke');
    const pacht = quelle('pachtflaechen');
    quellen.current = [flst, pacht];
    // Beschriftungen kommen als eigener Punkt je Fläche (*_beschriftung), damit sie nicht je Kachel doppelt erscheinen
    const flstLayer = new VectorTileLayer({ source: flst, declutter: true,
      style: (f, res) => f.get('layer') === 'flurstuecke_beschriftung'
        ? (res < 0.6 ? new Style({ text: new Text({ text: String(f.get('nr') ?? ''), font: '11px system-ui',
            fill: new Fill({ color: '#444' }), stroke: halo }) }) : undefined)
        : f.get('gml_id') === flstRef.current
          ? new Style({ stroke: new Stroke({ color: ROT, width: 3 }), fill: new Fill({ color: 'rgba(220,20,20,0.12)' }),
              zIndex: 10 })
          : markiertRef.current.has(String(f.get('gml_id')))
            ? new Style({ stroke: new Stroke({ color: BLAU, width: 3 }), fill: new Fill({ color: 'rgba(11,107,203,0.18)' }),
                zIndex: 9 })
          // fast unsichtbare Füllung: ein Klick ins Innere trifft das Flurstück (ohne Füllung nur die Grenze)
          : new Style({ stroke: new Stroke({ color: '#7d848b', width: 0.8 }), fill: FLST_TREFFER }) });
    flstLayerRef.current = flstLayer;
    const pachtLyr = new VectorTileLayer({ source: pacht, declutter: true,
      style: (f, res) => {
        const nr = f.get('vertragsnummer');
        const aktiv = f.get('status') === 'AKTIV';
        const teil = f.get('teil');
        const sel = nr === gewaehltRef.current;
        if (f.get('layer') === 'pachtflaechen_beschriftung') {
          return res < 1.2 ? new Style({ text: new Text({ text: String(f.get('los') ?? ''), font: '600 11px system-ui',
            fill: new Fill({ color: sel ? '#8b0000' : '#0f4623' }), stroke: halo }), zIndex: sel ? 11 : 2 }) : undefined;
        }
        return new Style({
          fill: new Fill({ color: sel ? 'rgba(220,20,20,0.18)' : !aktiv ? 'rgba(150,150,150,0.3)'
            : teil ? 'rgba(243,156,18,0.38)' : 'rgba(39,174,96,0.35)' }),
          stroke: new Stroke({ color: sel ? ROT : teil ? '#d35400' : '#145a32', width: sel ? 3 : 1.2,
            lineDash: teil && !sel ? [6, 4] : undefined }),
          zIndex: sel ? 10 : 1,
        });
      } });
    pachtLayer.current = pachtLyr;
    const hg = new TileLayer({ zIndex: -2 });
    hgLayer.current = hg;
    const view = new View({ projection: PROJ, resolutions: einst.kachelgitter.aufloesungen, constrainResolution: false });
    const vorschauLyr = new VectorLayer({ source: vorschauQuelle.current, zIndex: 40, style: new Style({
      stroke: new Stroke({ color: BLAU, width: 3, lineDash: [8, 5] }), fill: new Fill({ color: 'rgba(11,107,203,0.12)' }) }) });
    const teileLyr = new VectorLayer({ source: teileQuelle.current, zIndex: 30, style: (f) => {
      const markiertTeil = Boolean(f.get('markiert'));
      return new Style({
        fill: new Fill({ color: markiertTeil ? 'rgba(11,107,203,0.35)' : TEIL_FARBE[f.get('art') as KartenTeil['art']] }),
        stroke: new Stroke({ color: markiertTeil ? BLAU : '#333', width: markiertTeil ? 3 : 1.5 }),
        text: new Text({ text: String(f.get('text') ?? `Teil ${f.get('nr')}`), font: '600 12px system-ui', fill: new Fill({ color: '#111' }),
          stroke: halo, overflow: true }),
        zIndex: markiertTeil ? 2 : 1,
      });
    } });
    // Gebiet (#389): Flächen lila, Linien und Punkte; beschriftet mit dem Namen; der markierte Teil orange
    const gebietLyr = new VectorLayer({ source: gebietQuelle.current, zIndex: 25, declutter: true, style: (f, res) => {
      const markiertTeil = f.get('nr') === gebietMarkiert.current;
      const farbe = markiertTeil ? GEBIET_MARKIERT : GEBIET;
      const art = f.get('art');
      const text = res < 20 || markiertTeil ? new Text({ text: String(f.get('name') ?? ''), font: '600 12px system-ui',
        fill: new Fill({ color: markiertTeil ? '#7a3000' : '#3c1a4a' }), stroke: halo, overflow: art !== 'Fläche',
        offsetY: art === 'Punkt' ? -14 : 0 }) : undefined;
      if (art === 'Punkt') {
        return new Style({ image: new CircleStyle({ radius: markiertTeil ? 8 : 6, fill: new Fill({ color: farbe }),
          stroke: new Stroke({ color: '#fff', width: 2 }) }), text, zIndex: markiertTeil ? 2 : 1 });
      }
      if (art === 'Linie') {
        return new Style({ stroke: new Stroke({ color: farbe, width: markiertTeil ? 5 : 4 }), text, zIndex: markiertTeil ? 2 : 1 });
      }
      return new Style({ fill: new Fill({ color: markiertTeil ? 'rgba(211,84,0,0.25)' : 'rgba(108,52,131,0.14)' }),
        stroke: new Stroke({ color: farbe, width: markiertTeil ? 3.5 : 2 }), text, zIndex: markiertTeil ? 2 : 1 });
    } });
    gebietEbene.current = gebietLyr;
    const m = new OlMap({ target: ziel.current, layers: [hg, flstLayer, pachtLyr, gebietLyr, teileLyr, vorschauLyr], view,
      controls: [new Zoom({ zoomInTipLabel: 'Hineinzoomen', zoomOutTipLabel: 'Herauszoomen' }), new ScaleLine(),
        new Attribution({ collapsible: false })] });
    if (einst.ausdehnung) view.fit(einst.ausdehnung, { padding: [20, 20, 20, 20] });
    m.on('singleclick', (e) => {
      if (zeichnenRef.current) return;  // beim Zeichnen wählt ein Klick nichts aus
      if (flstWaehleRef.current) {  // Flurstück wählen (Bereich „Flurstücke & Karte“)
        m.forEachFeatureAtPixel(e.pixel, (f) => {
          const id = f.get('gml_id');
          const t = e.originalEvent as MouseEvent;
          if (id) flstWaehleRef.current?.(String(id), Boolean(t.ctrlKey || t.shiftKey || t.metaKey));
          return Boolean(id);
        }, { layerFilter: (l) => l === flstLayer });
        return;
      }
      m.forEachFeatureAtPixel(e.pixel, (f) => {
        const nr = f.get('vertragsnummer');
        if (nr) waehleRef.current?.(String(nr));
        return true;
      }, { layerFilter: (l) => l === pachtLyr });
    });
    m.on('pointermove', (e) => {
      if (zeichnenRef.current) { m.getTargetElement().style.cursor = 'crosshair'; return; }
      const treffer = m.hasFeatureAtPixel(e.pixel,
        { layerFilter: (l) => l === (flstWaehleRef.current ? flstLayer : pachtLyr) });
      m.getTargetElement().style.cursor = treffer ? 'pointer' : '';
    });
    karte.current = m;
    m.on('moveend', () => {
      const c = m.getView().getCenter();
      if (c) onMitteRef.current?.([c[0], c[1]]);
      const groesse = m.getSize();
      if (groesse && onAusschnittRef.current) {
        const [x0, y0, x1, y1] = m.getView().calculateExtent(groesse);
        onAusschnittRef.current([x0, y0, x1, y1]);
      }
    });
    setBereit(true);
    (window as unknown as { __pachtKarte?: OlMap }).__pachtKarte = m;  // für die Oberflächentests (Fangen)
    return () => { m.setTarget(undefined); karte.current = null; ueberLayer.current.clear(); setBereit(false); };
  }, [einst, mandant]);

  // eigener Standort (#397): je Karte ein Baustein, eingeschaltet nur auf Wunsch
  useEffect(() => {
    if (!bereit || !karte.current || !mitStandort) return undefined;
    const s = new Standort(karte.current, (z) => { setStandortZ(z); onStandortRef.current?.(z); });
    standortRef.current = s;
    return () => { s.entfernen(); standortRef.current = null; setStandortAn(false); setFolgen(false); };
  }, [bereit, mitStandort]);
  const standortSchalten = (an: boolean) => {
    setStandortAn(an);
    if (!an) setFolgen(false);
    standortRef.current?.einschalten(an);
  };

  // Zeichenebene ein- und ausschalten (neu bei anderem Werkzeug)
  const werkzeug = zeichnen?.werkzeug;
  const zeichenSchluessel = zeichnen?.schluessel ?? '';
  useEffect(() => {
    if (!werkzeug || !karte.current) return undefined;
    const z = new Zeichenebene(karte.current, { mandant, werkzeug,
      geaendert: (g) => zeichnenRef.current?.geaendert(g), hinweis: setZeichenHinweis,
      zustand: (zst) => { setStift(zst); setZeichenStand((v) => v + 1); } });
    z.setzen(zeichnenRef.current?.start ?? null);
    zeichenebene.current = z;
    setZeichenStand((v) => v + 1);
    return () => { z.entfernen(); zeichenebene.current = null; setZeichenHinweis(''); setOhneZeigerMeldung(''); };
  }, [werkzeug, zeichenSchluessel, mandant, einst]);
  useEffect(() => { zeichenebene.current?.fangen(fangen); }, [fangen, werkzeug, zeichenSchluessel]);

  // Hintergrund wechseln
  useEffect(() => {
    const hg = hgLayer.current;
    const def = einst?.hintergrund.find((h) => h.id === hintergrund);
    if (!hg) return;
    if (!def) { hg.setSource(null); return; }
    let aktuell = true;
    dienstQuelle(def).then((q) => {
      if (!aktuell) return;  // kommt die Beschreibung nach einem weiteren Wechsel an, bleibt der neue Hintergrund
      hg.setSource(q);
      setHinweis('');
    }).catch(() => aktuell && setHinweis('Hintergrundkarte nicht erreichbar – Flurstücke und Pachtflächen werden trotzdem gezeigt.'));
    return () => { aktuell = false; };
  }, [hintergrund, einst]);

  // Überlagerungen (#423): über dem Hintergrund, unter Flurstücken und Pachtflächen
  useEffect(() => {
    try { window.localStorage.setItem(`pacht-ueberlagerung-${mandant}`, JSON.stringify(ueber)); } catch { /* ohne Speicher */ }
    const k = karte.current;
    if (!k || !einst) return;
    const vorhanden = ueberLayer.current;
    vorhanden.forEach((l, id) => {
      if (!(id in ueber)) { k.removeLayer(l); vorhanden.delete(id); }
    });
    Object.entries(ueber).forEach(([id, deckkraft]) => {
      const def = einst.hintergrund.find((h) => h.id === id && h.art === 'ueberlagerung');
      if (!def) return;
      const da = vorhanden.get(id);
      if (da) { da.setOpacity(deckkraft); return; }
      const l = new TileLayer({ zIndex: -1, opacity: deckkraft });
      vorhanden.set(id, l);
      k.addLayer(l);
      dienstQuelle(def).then((q) => { if (vorhanden.get(id) === l) l.setSource(q); })
        .catch(() => setHinweis(`Überlagerung „${def.titel}“ nicht erreichbar.`));
    });
  }, [ueber, einst, bereit, mandant]);

  // Ansicht anwenden bzw. nach einer Änderung: Kacheln neu laden
  useEffect(() => {
    quellen.current.forEach((q, i) => {
      const ebene = i === 0 ? 'flurstuecke' : 'pachtflaechen';
      const p = new URLSearchParams();
      if (ansicht) p.set('ansicht', String(ansicht));
      if (version) p.set('stand', String(version));
      q.setUrl(`/api/m/${mandant}/kacheln/${ebene}/{z}/{x}/{y}.mvt${p.toString() ? `?${p}` : ''}`);
    });
  }, [ansicht, mandant, einst, version]);

  // gewählten Vertrag hervorheben und hinzoomen
  useEffect(() => {
    gewaehltRef.current = gewaehlt;
    pachtLayer.current?.changed();
    if (!gewaehlt || !karte.current) return;
    api<{ ausdehnung: number[] | null }>(mandant, `/vertraege/${encodeURIComponent(gewaehlt)}/ausdehnung`)
      .then((r) => r.ausdehnung && karte.current?.getView().fit(r.ausdehnung,
        { padding: [40, 40, 40, 40], maxZoom: 17, duration: dauer() }))
      .catch(() => undefined);
  }, [gewaehlt, mandant, einst]);

  // Kartenthema der Statistik (#374): eigene Kachelebene unter Auswahl und Vorschau, Farbe je Klasse
  const themaSchluessel = thema ? `${thema.code}|${thema.klassen.map((k) => `${k.klasse}=${k.farbe}`).join(';')}` : '';
  useEffect(() => {
    const m = karte.current;
    if (!m || !einst || !thema) { pachtLayer.current?.setVisible(true); return; }
    const grid = new TileGrid({ origin: einst.kachelgitter.ursprung, resolutions: einst.kachelgitter.aufloesungen,
      tileSize: einst.kachelgitter.kachelgroesse });
    const format = new MVT();
    const farben = new Map(thema.klassen.map((k) => [k.klasse, k.farbe]));
    const stile = new Map<string, Style>();
    const quelle = new VectorTileSource({
      format, tileGrid: grid, projection: PROJ,
      url: `/api/m/${mandant}/statistik/themen/${encodeURIComponent(thema.code)}/kacheln/{z}/{x}/{y}.mvt`,
      tileLoadFunction: (tile, url) => {
        const vt = tile as VectorTile<FeatureLike>;
        vt.setLoader(async (extent, _res, projection) => {
          try {
            const r = await fetch(url, { headers: { Authorization: `Bearer ${await token(mandant)}` } });
            if (!r.ok) throw new Error(String(r.status));
            const daten = await r.arrayBuffer();
            vt.setFeatures(daten.byteLength ? format.readFeatures(daten, { extent, featureProjection: projection }) : []);
          } catch {
            vt.setFeatures([]);
          }
        });
      },
    });
    const ebene = new VectorTileLayer({ source: quelle, zIndex: 5, opacity: thema.deckkraft, style: (f) => {
      const klasse = String(f.get('klasse') ?? '(ohne)');
      let stil = stile.get(klasse);
      if (!stil) {
        stil = new Style({ fill: new Fill({ color: farben.get(klasse) ?? '#bdbdbd' }),
          stroke: new Stroke({ color: '#555', width: 0.6 }) });
        stile.set(klasse, stil);
      }
      return stil;
    } });
    pachtLayer.current?.setVisible(false);
    m.addLayer(ebene);
    return () => { m.removeLayer(ebene); pachtLayer.current?.setVisible(true); };
  }, [themaSchluessel, einst, mandant]);  // eslint-disable-line react-hooks/exhaustive-deps

  // markierte Flurstücke und Vorschau
  const markiertSchluessel = (markiert ?? []).join(',');
  useEffect(() => {
    markiertRef.current = new Set(markiert ?? []);
    flstLayerRef.current?.changed();
  }, [markiertSchluessel, einst]);  // eslint-disable-line react-hooks/exhaustive-deps
  const vorschauSchluessel = JSON.stringify(vorschau ?? null);
  useEffect(() => {
    const q = vorschauQuelle.current;
    q.clear();
    if (vorschau) q.addFeature(new Feature(new GeoJSON().readGeometry(vorschau)));
  }, [vorschauSchluessel]);  // eslint-disable-line react-hooks/exhaustive-deps

  // Gebiet (#389)
  const gebietObjekte = gebiet?.objekte ?? null;
  useEffect(() => {
    const q = gebietQuelle.current;
    q.clear();
    if (gebietObjekte) q.addFeatures(new GeoJSON().readFeatures(gebietObjekte));
  }, [gebietObjekte, einst]);
  useEffect(() => {
    gebietMarkiert.current = gebiet?.markiert ?? null;
    gebietEbene.current?.changed();
  }, [gebiet?.markiert, einst]);

  const teileSchluessel = JSON.stringify(teile ?? null);
  useEffect(() => {
    const q = teileQuelle.current;
    q.clear();
    (teile ?? []).forEach((t) => {
      const f = new Feature(new GeoJSON().readGeometry(t.geometrie));
      f.setProperties({ nr: t.nr, art: t.art, markiert: Boolean(t.markiert), text: t.text });
      q.addFeature(f);
    });
  }, [teileSchluessel]);  // eslint-disable-line react-hooks/exhaustive-deps

  // gewähltes Flurstück hervorheben
  useEffect(() => {
    flstRef.current = flurstueck;
    flstLayerRef.current?.changed();
  }, [flurstueck, einst]);

  useEffect(() => {
    if (zoomAuf && karte.current) {
      karte.current.getView().fit(zoomAuf, { padding: [60, 60, 60, 60], maxZoom: 17, duration: dauer() });
    }
  }, [zoomAuf, einst]);

  return (
    <section className={`karte${gross ? ' gross' : ''}`} aria-label="Karte">
      <div className="karte-werkzeuge">
        <select aria-label="Ansicht" value={ansicht ?? ''} onChange={(e) => setAnsicht(e.target.value ? Number(e.target.value) : null)}>
          <option value="">Ansicht: alle Flurstücke</option>
          {ansichten.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
        </select>
        <select aria-label="Hintergrund" value={hintergrund} onChange={(e) => setHintergrund(e.target.value)}>
          <option value="">ohne Hintergrund</option>
          {einst?.hintergrund.filter((h) => h.art !== 'ueberlagerung')
            .map((h) => <option key={h.id} value={h.id}>{h.titel}</option>)}
        </select>
        {einst && einst.hintergrund.some((h) => h.art === 'ueberlagerung') && (
          <details className="karte-ebenen">
            <summary>Überlagerungen{Object.keys(ueber).length ? ` (${Object.keys(ueber).length})` : ''}</summary>
            <div className="karte-ebenen-liste" role="group" aria-label="Überlagerungen">
              {einst.hintergrund.filter((h) => h.art === 'ueberlagerung').map((h) => {
                const an = h.id in ueber;
                return (
                  <div key={h.id} className="karte-ebene">
                    <label><input type="checkbox" checked={an} onChange={(e) => setUeber((alt) => {
                      const neu = { ...alt };
                      if (e.target.checked) neu[h.id] = 0.7; else delete neu[h.id];
                      return neu;
                    })} /> {h.titel}</label>
                    {an && (
                      <input type="range" min={10} max={100} step={10} value={Math.round(ueber[h.id] * 100)}
                        aria-label={`Deckkraft ${h.titel}`} aria-valuetext={`${Math.round(ueber[h.id] * 100)} %`}
                        onChange={(e) => setUeber((alt) => ({ ...alt, [h.id]: Number(e.target.value) / 100 }))} />)}
                  </div>);
              })}
            </div>
          </details>)}
        {onKartenkopie && (
          <button type="button" className="leise-knopf klein" disabled={!bereit} onClick={() => {
            const k = karte.current;
            if (k) onKartenkopie(ansicht || null, k.getView().calculateExtent(k.getSize()));
          }}>Kartenkopie …</button>)}
        {mitStandort && (
          <span className="standort-werkzeuge">
            <button type="button" className="leise-knopf klein" aria-pressed={standortAn} disabled={!bereit}
              onClick={() => standortSchalten(!standortAn)}>Mein Standort</button>
            {standortAn && <>
              <button type="button" className="leise-knopf klein" disabled={!standortZ.punkt}
                onClick={() => standortRef.current?.zentrieren()}>Zum Standort</button>
              <label className="klein"><input type="checkbox" checked={folgen} onChange={(e) => {
                setFolgen(e.target.checked); standortRef.current?.setzeFolgen(e.target.checked); }} /> Folgen</label>
            </>}
            <span className={standortZ.meldung && !standortZ.meldung.endsWith('…') ? 'hinweis' : 'leise'} aria-live="polite">
              {standortZ.meldung || (standortAn && standortZ.punkt
                ? `Standort auf ±${Math.max(1, Math.round(standortZ.genauigkeit ?? 0))} m genau` : '')}</span>
          </span>)}
        {!thema && (
          <span className="legende" aria-hidden="true">
            <i className="ganz" /> ganz verpachtet <i className="teil" /> Teilfläche <i className="gewaehlt" /> gewählt
          </span>)}
      </div>
      {zeichnen && (
        <div className="karte-werkzeuge zeichnen-leiste" role="toolbar" aria-label="Zeichnen">
          <button type="button" className="leise-knopf klein" disabled={!stift.rueckgaengig}
            onClick={() => zeichenebene.current?.rueckgaengig()} title="Strg+Z">Rückgängig</button>
          <button type="button" className="leise-knopf klein" disabled={!stift.wiederholen}
            onClick={() => zeichenebene.current?.wiederholen()} title="Strg+Y">Wiederholen</button>
          <button type="button" className="leise-knopf klein" onClick={() => zeichenebene.current?.neu()}>
            Neu beginnen</button>
          <label className="klein"><input type="checkbox" checked={fangen} onChange={(e) => setFangen(e.target.checked)} />
            {' '}Fangen</label>
          <span className="leise" aria-live="polite">{zeichenHinweis || (stift.zeichnet
            ? `Klicken (oder Enter im Fadenkreuz) setzt einen Punkt, Doppelklick (oder Umschalt+Enter) beendet${zeichnen.werkzeug === 'flaeche' ? ' die Fläche' : ' die Linie'}; `
              + 'Rücktaste nimmt den letzten Punkt, Esc bricht ab.'
            : zeichnen.werkzeug === 'linien' ? 'Schnittlinien Punkt für Punkt zeichnen, Doppelklick beendet eine Linie; '
              + 'endet sie an ihrem Anfang, entsteht ein Ausschnitt. Rückgängig nimmt die letzte Linie.'
            : stift.rueckgaengig ? 'Stützpunkte ziehen; Klick auf eine Kante setzt einen Punkt, Alt+Klick löscht ihn.'
              : `${zeichnen.werkzeug === 'flaeche' ? 'Fläche' : 'Linie'} Punkt für Punkt zeichnen.`)}</span>
        </div>)}
      {zeichnen && (
        <OhneZeiger ebene={zeichenebene.current} karte={karte.current} werkzeug={zeichnen.werkzeug} stand={zeichenStand}
          zeichnet={stift.zeichnet} meldung={ohneZeigerMeldung} melden={setOhneZeigerMeldung}
          offen={ohneZeigerOffen} setOffen={setOhneZeigerOffen} />)}
      {hinweis && <p className="leise">{hinweis}</p>}
      {/* Rolle und Beschreibung der Kartenfläche (#361): eine Region „Karte“ mit Bedienhinweis; die Inhalte stehen
          zusätzlich in Liste und Detail – die Karte ist nie der einzige Weg */}
      <div className="karte-rahmen">
        <div ref={ziel} className="karte-flaeche" tabIndex={0} role="region" aria-roledescription="Karte"
          aria-describedby="karte-bedienung"
          aria-label={zeichnen ? 'Kartenausschnitt zum Zeichnen' : onFlurstueck ? 'Kartenausschnitt; Flurstück anklicken, um es zu öffnen'
            : 'Kartenausschnitt; Pachtflächen anklicken, um den Vertrag zu öffnen'}
          onFocus={() => setKartenFokus(true)} onBlur={() => setKartenFokus(false)}
          onKeyDown={(e) => {
            // ohne Zeiger zeichnen (#388): Enter setzt einen Punkt im Fadenkreuz, Umschalt+Enter schließt ab
            const z = zeichenebene.current;
            if (!zeichnen || e.key !== 'Enter' || e.target !== e.currentTarget) return;
            e.preventDefault();
            if (!z) { setOhneZeigerMeldung('Die Karte lädt noch – bitte gleich noch einmal.'); return; }
            if (e.shiftKey) {
              setOhneZeigerMeldung(z.abschliessen() || `${zeichnen.werkzeug === 'flaeche' ? 'Fläche' : 'Linie'} abgeschlossen.`);
            } else {
              const mitte = karte.current?.getView().getCenter();
              if (mitte) setOhneZeigerMeldung(punktMeldung(z.punktSetzen(mitte), zeichnen.werkzeug));
            }
          }} />
        {zeichnen && (kartenFokus || ohneZeigerOffen) && <div className="fadenkreuz" aria-hidden="true" />}
      </div>
      <p id="karte-bedienung" className="sr-only">Mit den Pfeiltasten verschieben, mit Plus und Minus zoomen.
        {zeichnen ? ' Enter setzt einen Punkt im Fadenkreuz in der Kartenmitte, Umschalt+Enter schließt ab.'
          : ' Alles in der Karte steht auch in der Liste daneben.'}</p>
    </section>
  );
}
