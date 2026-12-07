// Karte ohne Netz (#398): Grundkarte aus den Kacheln des Pakets (AdV-Gitter, EPSG:25832), Flurstücke, Pachtflächen
// und Paketgebiet aus dem GeoJSON des Pakets, eigener Standort wie online. Ein Tipp auf eine Pachtfläche wählt den
// Vertrag; Liste und Detail daneben sind der Weg ohne Zeiger. Erfassen (#399): Flächenvorschlag zeichnen (Fangen an
// Flurstücken und Pachtflächen des Pakets, auch ohne Zeiger wie #388), Fadenkreuz für die Kartenmitte, eigene
// Erfassungen als Ebene (Punkte und Flächenvorschläge).
import { useEffect, useRef, useState } from 'react';
import 'ol/ol.css';
import OlMap from 'ol/Map';
import View from 'ol/View';
import TileLayer from 'ol/layer/Tile';
import TileImage from 'ol/source/TileImage';
import TileGrid from 'ol/tilegrid/TileGrid';
import VectorLayer from 'ol/layer/Vector';
import VectorSource from 'ol/source/Vector';
import GeoJSON from 'ol/format/GeoJSON';
import ScaleLine from 'ol/control/ScaleLine';
import Zoom from 'ol/control/Zoom';
import Attribution from 'ol/control/Attribution';
import { Circle as CircleStyle, Fill, Stroke, Style, Text } from 'ol/style';
import Feature from 'ol/Feature';
import Point from 'ol/geom/Point';
import type ImageTile from 'ol/ImageTile';
import type { FeatureLike } from 'ol/Feature';
import { register } from 'ol/proj/proj4';
import proj4 from 'proj4';
import { Standort, type StandortZustand } from '../karte/standort';
import { Zeichenebene, type GeoJsonGeometrie } from '../karte/zeichnen';
import { OhneZeiger, punktMeldung } from '../karte/OhneZeiger';
import { teilLesen, type Erfassung } from './speicher';

proj4.defs('EPSG:25832', '+proj=utm +zone=32 +ellps=GRS80 +towgs84=0,0,0,0,0,0,0 +units=m +no_defs');
register(proj4);

export type Kachelgitter = { ursprung: [number, number]; groesse: number; aufloesungen: number[]; stufen: number[] };
export type OfflineGeo = { pachtflaechen: object; flurstuecke: object; gebiet: object };
/** Auflösungen des AdV-Kachelgitters (m/Pixel), feiner als die feinste Kachelstufe zum Heranzoomen */
const AUFLOESUNGEN = Array.from({ length: 21 }, (_, z) => 17471320.750897426 * 0.00028 / 2 ** z);
const LEER = 'data:image/gif;base64,R0lGODlhAQABAAAAACH5BAEKAAEALAAAAAABAAEAAAICTAEAOw==';

type Props = { paketId: number; schluessel: CryptoKey; gitter: Kachelgitter | null; quelle: string; geo: OfflineGeo;
  gewaehlt: number | null; waehle: (vertragId: number) => void;
  onStandort: (z: StandortZustand) => void; onMitte: (m: [number, number]) => void;
  /** Flächenvorschlag zeichnen (#399): Rückmeldung nach jedem Schritt, optional Ausgangsgeometrie */
  zeichnen?: { geaendert: (g: GeoJsonGeometrie | null) => void; start?: GeoJsonGeometrie | null } | null;
  /** Fadenkreuz in der Kartenmitte zeigen (Ort einer Feststellung ohne GPS) */
  fadenkreuz?: boolean;
  /** eigene Erfassungen als Ebene */
  erfassungen?: Erfassung[] };

const ERFASSUNG_STIL = (f: FeatureLike) => (f.getGeometry()?.getType() === 'Point'
  ? new Style({ image: new CircleStyle({ radius: 7, fill: new Fill({ color: '#7c3aed' }),
    stroke: new Stroke({ color: '#ffffff', width: 2 }) }) })
  : new Style({ fill: new Fill({ color: 'rgba(124, 58, 237, 0.15)' }),
    stroke: new Stroke({ color: '#7c3aed', width: 2, lineDash: [6, 4] }) }));

export function OfflineKarte({ paketId, schluessel, gitter, quelle, geo, gewaehlt, waehle, onStandort, onMitte, zeichnen,
  fadenkreuz, erfassungen }: Props) {
  const erfassungsQuelle = useRef(new VectorSource());
  const zeichenebene = useRef<Zeichenebene | null>(null);
  const zeichnenRef = useRef(zeichnen);
  zeichnenRef.current = zeichnen;
  const [bereit, setBereit] = useState(false);
  const [stift, setStift] = useState({ rueckgaengig: false, wiederholen: false, zeichnet: false });
  const [zeichenStand, setZeichenStand] = useState(0);
  const [zeichenHinweis, setZeichenHinweis] = useState('');
  const [meldung, setMeldung] = useState('');
  const [ohneZeigerOffen, setOhneZeigerOffen] = useState(false);
  const [kartenFokus, setKartenFokus] = useState(false);
  const ziel = useRef<HTMLDivElement>(null);
  const karte = useRef<OlMap | null>(null);
  const flaechen = useRef<VectorLayer<VectorSource> | null>(null);
  const standort = useRef<Standort | null>(null);
  const gewaehltRef = useRef(gewaehlt);
  const waehleRef = useRef(waehle);
  waehleRef.current = waehle;
  const [standortAn, setStandortAn] = useState(false);
  const [zustand, setZustand] = useState<StandortZustand>({ punkt: null, genauigkeit: null, meldung: '' });
  const meldeRef = useRef(onStandort);
  meldeRef.current = onStandort;
  const mitteRef = useRef(onMitte);
  mitteRef.current = onMitte;

  useEffect(() => {
    if (!ziel.current) return undefined;
    const format = new GeoJSON({ dataProjection: 'EPSG:25832', featureProjection: 'EPSG:25832' });
    const gebiet = new VectorSource({ features: format.readFeatures(geo.gebiet) });
    const ebenen = [];
    if (gitter) {
      const raster = new TileGrid({ origin: gitter.ursprung, resolutions: gitter.aufloesungen, tileSize: gitter.groesse });
      ebenen.push(new TileLayer({ source: new TileImage({ projection: 'EPSG:25832', tileGrid: raster,
        attributions: quelle ? [quelle] : undefined,
        tileUrlFunction: ([z, x, y]) => `k/${gitter.stufen[z]}/${x}/${y}`,
        tileLoadFunction: (tile, name) => {
          const bild = (tile as ImageTile).getImage() as HTMLImageElement;
          teilLesen(paketId, name, schluessel).then((t) => {
            if (!t) { bild.src = LEER; return; }
            const url = URL.createObjectURL(new Blob([t.daten], { type: t.typ }));
            bild.onload = () => URL.revokeObjectURL(url);
            bild.src = url;
          }).catch(() => { bild.src = LEER; });
        } }) }));
    }
    ebenen.push(new VectorLayer({ source: gebiet, style: new Style({ stroke: new Stroke({ color: '#1e293b', width: 2,
      lineDash: [8, 6] }) }) }));
    ebenen.push(new VectorLayer({ source: new VectorSource({ features: format.readFeatures(geo.flurstuecke) }),
      maxResolution: 8, style: (f: FeatureLike, res: number) => new Style({ stroke: new Stroke({ color: '#64748b', width: 1 }),
        text: res < 1.5 ? new Text({ text: String(f.get('nr') ?? ''), font: '12px system-ui, sans-serif',
          fill: new Fill({ color: '#334155' }), stroke: new Stroke({ color: '#ffffff', width: 3 }) }) : undefined }) }));
    const fl = new VectorLayer({ source: new VectorSource({ features: format.readFeatures(geo.pachtflaechen) }),
      style: (f: FeatureLike) => {
        const an = f.get('vertrag_id') === gewaehltRef.current;
        return new Style({ fill: new Fill({ color: an ? 'rgba(15, 118, 110, 0.35)' : 'rgba(220, 38, 38, 0.12)' }),
          stroke: new Stroke({ color: an ? '#0f766e' : '#b91c1c', width: an ? 3 : 2 }),
          text: new Text({ text: String(f.get('vertragsnummer') ?? ''), font: '600 12px system-ui, sans-serif',
            fill: new Fill({ color: '#111827' }), stroke: new Stroke({ color: '#ffffff', width: 3 }), overflow: false }) });
      } });
    flaechen.current = fl;
    ebenen.push(fl);
    ebenen.push(new VectorLayer({ source: erfassungsQuelle.current, style: ERFASSUNG_STIL, zIndex: 30 }));
    const m = new OlMap({ target: ziel.current, layers: ebenen, view: new View({ projection: 'EPSG:25832', resolutions: AUFLOESUNGEN,
      extent: gebiet.getExtent(), constrainOnlyCenter: true }),
      controls: [new Zoom({ zoomInTipLabel: 'Hineinzoomen', zoomOutTipLabel: 'Herauszoomen' }), new ScaleLine(),
        new Attribution({ collapsible: false })] });
    m.getView().fit(gebiet.getExtent(), { padding: [20, 20, 20, 20] });
    m.on('singleclick', (e) => {
      if (zeichnenRef.current) return;  // beim Zeichnen wählt ein Tipp nichts aus
      m.forEachFeatureAtPixel(e.pixel, (f) => { waehleRef.current(Number(f.get('vertrag_id'))); return true; },
        { layerFilter: (l) => l === fl });
    });
    m.on('moveend', () => { const c = m.getView().getCenter(); if (c) mitteRef.current([c[0], c[1]]); });
    karte.current = m;
    standort.current = new Standort(m, (z) => { setZustand(z); meldeRef.current(z); });
    (window as unknown as { __pachtKarte?: OlMap }).__pachtKarte = m;  // für die Oberflächentests
    setBereit(true);
    return () => { standort.current?.entfernen(); m.setTarget(undefined); karte.current = null; setBereit(false); };
  }, [paketId, schluessel, gitter, quelle, geo]);

  useEffect(() => {
    gewaehltRef.current = gewaehlt;
    flaechen.current?.changed();
    const f = flaechen.current?.getSource()?.getFeatures().filter((x) => x.get('vertrag_id') === gewaehlt);
    if (f?.length && karte.current) {
      const e = f.reduce((a, x) => { const g = x.getGeometry()!.getExtent(); return [Math.min(a[0], g[0]),
        Math.min(a[1], g[1]), Math.max(a[2], g[2]), Math.max(a[3], g[3])]; }, [Infinity, Infinity, -Infinity, -Infinity]);
      karte.current.getView().fit(e, { padding: [40, 40, 40, 40], maxZoom: 13, duration: 0 });
    }
  }, [gewaehlt]);

  // eigene Erfassungen als Ebene
  useEffect(() => {
    const q = erfassungsQuelle.current;
    q.clear();
    const format = new GeoJSON();
    for (const e of erfassungen ?? []) {
      if (e.art === 'flaeche' && e.geometrie) q.addFeature(new Feature(format.readGeometry(e.geometrie)));
      else if (e.punkt) q.addFeature(new Feature(new Point(e.punkt)));
    }
  }, [erfassungen]);

  // Zeichenebene für den Flächenvorschlag; Fangen an den Objekten des Pakets
  const zeichnet = Boolean(zeichnen);
  useEffect(() => {
    if (!zeichnet || !bereit || !karte.current) return undefined;
    const z = new Zeichenebene(karte.current, { mandant: '', werkzeug: 'flaeche',
      fangObjekte: [geo.pachtflaechen, geo.flurstuecke], geaendert: (g) => zeichnenRef.current?.geaendert(g),
      hinweis: setZeichenHinweis, zustand: (zst) => { setStift(zst); setZeichenStand((v) => v + 1); } });
    z.setzen(zeichnenRef.current?.start ?? null);
    zeichenebene.current = z;
    setZeichenStand((v) => v + 1);
    return () => { z.entfernen(); zeichenebene.current = null; setZeichenHinweis(''); setMeldung(''); };
  }, [zeichnet, bereit, geo]);

  return (
    <div className="karte gross">
      <div className="karte-werkzeuge">
        <span className="standort-werkzeuge">
          <button type="button" className="leise-knopf klein" aria-pressed={standortAn}
            onClick={() => { const an = !standortAn; setStandortAn(an); standort.current?.einschalten(an); }}>
            Mein Standort</button>
          {standortAn && <button type="button" className="leise-knopf klein" disabled={!zustand.punkt}
            onClick={() => standort.current?.zentrieren()}>Zum Standort</button>}
          <span className={zustand.meldung && !zustand.meldung.endsWith('…') ? 'hinweis' : 'leise'} aria-live="polite">
            {zustand.meldung || (standortAn && zustand.punkt
              ? `Standort auf ±${Math.max(1, Math.round(zustand.genauigkeit ?? 0))} m genau` : '')}</span>
        </span>
        {!gitter && <span className="leise">ohne Hintergrundkarte gepackt</span>}
      </div>
      {zeichnen && (
        <div className="karte-werkzeuge zeichnen-leiste" role="toolbar" aria-label="Zeichnen">
          <button type="button" className="leise-knopf klein" disabled={!stift.rueckgaengig}
            onClick={() => zeichenebene.current?.rueckgaengig()}>Rückgängig</button>
          <button type="button" className="leise-knopf klein" disabled={!stift.wiederholen}
            onClick={() => zeichenebene.current?.wiederholen()}>Wiederholen</button>
          <button type="button" className="leise-knopf klein" onClick={() => zeichenebene.current?.neu()}>Neu beginnen</button>
          <span className="leise" aria-live="polite">{zeichenHinweis || (stift.zeichnet
            ? 'Tippen (oder Enter im Fadenkreuz) setzt einen Punkt, Doppeltippen (oder Umschalt+Enter) beendet die Fläche.'
            : stift.rueckgaengig ? 'Stützpunkte ziehen, um die Fläche anzupassen.' : 'Fläche Punkt für Punkt zeichnen.')}</span>
        </div>)}
      {zeichnen && (
        <OhneZeiger ebene={zeichenebene.current} karte={karte.current} werkzeug="flaeche" stand={zeichenStand}
          zeichnet={stift.zeichnet} meldung={meldung} melden={setMeldung} offen={ohneZeigerOffen} setOffen={setOhneZeigerOffen} />)}
      <div className="karte-rahmen">
        <div ref={ziel} className="karte-flaeche" tabIndex={0} role="region" aria-roledescription="Karte"
          aria-label={zeichnen ? 'Karte des Pakets zum Zeichnen; Enter setzt einen Punkt im Fadenkreuz, Umschalt+Enter schließt ab'
            : 'Karte des Pakets; Pachtfläche antippen, um den Vertrag zu öffnen – alle Verträge stehen auch in der Liste'}
          onFocus={() => setKartenFokus(true)} onBlur={() => setKartenFokus(false)}
          onKeyDown={(e) => {
            const z = zeichenebene.current;
            if (!zeichnen || e.key !== 'Enter' || e.target !== e.currentTarget || !z) return;
            e.preventDefault();
            if (e.shiftKey) setMeldung(z.abschliessen() || 'Fläche abgeschlossen.');
            else {
              const mitte = karte.current?.getView().getCenter();
              if (mitte) setMeldung(punktMeldung(z.punktSetzen(mitte), 'flaeche'));
            }
          }} />
        {(fadenkreuz || (zeichnen && (kartenFokus || ohneZeigerOffen))) && <div className="fadenkreuz" aria-hidden="true" />}
      </div>
    </div>
  );
}
