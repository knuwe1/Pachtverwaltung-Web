// Zeichenebene (Phase 3.1, #333): Grundlage aller Geometriewerkzeuge auf der Karte.
// - lädt Flurstücke, Pachtflächen und Teilflächen im Ausschnitt vollständig (GET /karte/ausschnitt) – nur zum Fangen
// - Fangen an Stützpunkten und Kanten (OpenLayers Snap) und an Kantenschnittpunkten (als Punkte, über einen
//   räumlichen Index aus den Kanten im Ausschnitt berechnet; OpenLayers kennt sie nicht, PoC #264). Alles liegt in
//   einer Fangquelle: So gewinnt der nächste Punkt (Stützpunkt oder Schnittpunkt), Kanten erst ohne Punkt in Reichweite.
// - Zeichnen einer Fläche oder Linie, danach Stützpunkte verschieben; Rückgängig und Wiederholen je Schritt
// - mehrere Linien nacheinander („linien“, z. B. Schnittlinien beim Aufteilen, #337): Rückgängig nimmt die letzte
// - Tastatur: Esc bricht den Zeichenschritt ab, Strg+Z / Strg+Y (bzw. Strg+Umschalt+Z), Rücktaste nimmt den letzten Punkt
// - ohne Zeiger (#388): Punkt an einer Koordinate setzen (Fadenkreuz in der Kartenmitte oder eingegeben, mit Fangen),
//   abschließen, Stützpunkte als Liste lesen und setzen
import type OlMap from 'ol/Map';
import Feature from 'ol/Feature';
import VectorLayer from 'ol/layer/Vector';
import VectorSource from 'ol/source/Vector';
import GeoJSON from 'ol/format/GeoJSON';
import { Draw, Modify, Snap } from 'ol/interaction';
import { LineString, MultiLineString, MultiPoint, MultiPolygon, Point, Polygon } from 'ol/geom';
import type Geometry from 'ol/geom/Geometry';
import RBush from 'ol/structs/RBush';
import { Circle as CircleStyle, Fill, Stroke, Style } from 'ol/style';
import type { FeatureLike } from 'ol/Feature';
import { api } from '../anmeldung';

export type Werkzeug = 'flaeche' | 'linie' | 'linien';
export type GeoJsonGeometrie = { type: string; coordinates: unknown };

/** größte Kantenlänge des Ausschnitts, der zum Fangen geladen wird (wie MAX_KANTE_M auf dem Server) */
const MAX_KANTE_M = 3000;
/** Fangtoleranz in Bildschirmpixeln */
export const FANG_PX = 10;
/** Ergebnis eines Punkts ohne Zeiger: gesetzte Koordinate und woran gefangen wurde */
export type PunktErgebnis = { punkt: number[]; gefangen: 'Punkt' | 'Kante' | null; anzahl: number };
const MAX_SCHNITTPUNKTE = 20000;

const format = new GeoJSON({ dataProjection: 'EPSG:25832', featureProjection: 'EPSG:25832' });
const BLAU = '#0b6bcb';
const stuetzpunkte = new Style({
  image: new CircleStyle({ radius: 4, fill: new Fill({ color: '#fff' }), stroke: new Stroke({ color: BLAU, width: 2 }) }),
  geometry: (f: FeatureLike) => {
    const g = (f as Feature).getGeometry();
    if (g instanceof Polygon) return new MultiPoint(g.getCoordinates().flat());
    if (g instanceof MultiPolygon) return new MultiPoint(g.getCoordinates().flat(2));
    if (g instanceof LineString) return new MultiPoint(g.getCoordinates());
    return undefined;
  },
});
const ENTWURF_STIL = [new Style({ fill: new Fill({ color: 'rgba(11,107,203,0.15)' }),
  stroke: new Stroke({ color: BLAU, width: 3 }) }), stuetzpunkte];

type Strecke = [number[], number[]];

function kantenSchnitt([a, b]: Strecke, [c, d]: Strecke): number[] | null {
  const r = [b[0] - a[0], b[1] - a[1]], q = [d[0] - c[0], d[1] - c[1]];
  const n = r[0] * q[1] - r[1] * q[0];
  if (Math.abs(n) < 1e-9) return null;
  const t = ((c[0] - a[0]) * q[1] - (c[1] - a[1]) * q[0]) / n;
  const u = ((c[0] - a[0]) * r[1] - (c[1] - a[1]) * r[0]) / n;
  return t > 1e-9 && t < 1 - 1e-9 && u > 1e-9 && u < 1 - 1e-9 ? [a[0] + t * r[0], a[1] + t * r[1]] : null;
}

function strecken(objekte: Feature[]): Strecke[] {
  const erg: Strecke[] = [];
  for (const f of objekte) {
    const g = f.getGeometry();
    const ringe = g instanceof Polygon ? g.getCoordinates() : g instanceof MultiPolygon ? g.getCoordinates().flat()
      : g instanceof LineString ? [g.getCoordinates()] : [];
    for (const r of ringe) for (let i = 0; i + 1 < r.length; i++) erg.push([r[i], r[i + 1]]);
  }
  return erg;
}

/** Schnittpunkte aller Kanten (Flurstücke × Pachtflächen × Teilflächen) – über einen räumlichen Index. */
export function schnittpunkte(alle: Strecke[]): number[][] {
  // OpenLayers' RBush kennzeichnet die Werte intern – daher Objekte statt Zahlen
  const index = new RBush<{ i: number }>();
  const ausdehnung = (s: Strecke) => [Math.min(s[0][0], s[1][0]), Math.min(s[0][1], s[1][1]),
    Math.max(s[0][0], s[1][0]), Math.max(s[0][1], s[1][1])];
  index.load(alle.map(ausdehnung), alle.map((_, i) => ({ i })));
  const punkte: number[][] = [];
  const gesehen = new Set<string>();
  for (let i = 0; i < alle.length && punkte.length < MAX_SCHNITTPUNKTE; i++) {
    for (const { i: j } of index.getInExtent(ausdehnung(alle[i]))) {
      if (j <= i) continue;
      const p = kantenSchnitt(alle[i], alle[j]);
      if (!p) continue;
      const k = `${p[0].toFixed(3)} ${p[1].toFixed(3)}`;
      if (!gesehen.has(k)) { gesehen.add(k); punkte.push(p); }
    }
  }
  return punkte;
}

type Optionen = {
  mandant: string;
  /** feste Fangobjekte (GeoJSON-FeatureCollections, EPSG:25832) statt Abruf beim Server – ohne Netz (#399) */
  fangObjekte?: object[];
  werkzeug: Werkzeug;
  /** Geometrie nach jedem abgeschlossenen Schritt (null: nichts gezeichnet) */
  geaendert: (g: GeoJsonGeometrie | null) => void;
  /** Hinweis für die Statuszeile (z. B. „weiter hineinzoomen“) */
  hinweis: (text: string) => void;
  /** Zustand für die Knöpfe Rückgängig/Wiederholen */
  zustand: (z: { rueckgaengig: boolean; wiederholen: boolean; zeichnet: boolean }) => void;
};

export class Zeichenebene {
  private readonly fang = new VectorSource();
  private readonly entwurf = new VectorSource();
  private readonly ebene = new VectorLayer({ source: this.entwurf, style: ENTWURF_STIL, zIndex: 50 });
  private draw!: Draw;
  private readonly modify = new Modify({ source: this.entwurf, pixelTolerance: FANG_PX });
  private snaps: Snap[] = [];
  private fangenAn = true;
  private geladen: number[] | null = null;
  private verlauf: Geometry[] = [];
  private stelle = -1;  // Index des aktuellen Stands im Verlauf
  private zeichnet = false;
  /** Punkte des laufenden Zeichenschritts, die ohne Zeiger gesetzt wurden */
  private punkte = 0;
  private ladeTimer = 0;
  private readonly abbruch = new AbortController();

  constructor(private readonly karte: OlMap, private readonly opt: Optionen) {
    karte.addLayer(this.ebene);
    this.modify.on('modifyend', () => this.merken());
    this.neuerStift();
    karte.on('moveend', this.beiBewegung);
    document.addEventListener('keydown', this.taste);
    this.beiBewegung();
  }

  /** Alles von der Karte nehmen. */
  entfernen(): void {
    this.abbruch.abort();
    window.clearTimeout(this.ladeTimer);
    document.removeEventListener('keydown', this.taste);
    this.karte.un('moveend', this.beiBewegung);
    [this.draw, this.modify, ...this.snaps].forEach((i) => this.karte.removeInteraction(i));
    this.karte.removeLayer(this.ebene);
  }

  fangen(an: boolean): void {
    this.fangenAn = an;
    this.interaktionen();
  }

  /** Vorhandene Geometrie zum Bearbeiten übernehmen (z. B. Umriss einer Pachtfläche). */
  setzen(g: GeoJsonGeometrie | null): void {
    this.entwurf.clear();
    this.verlauf = [];
    this.stelle = -1;
    if (g) {
      this.einfuegen(format.readGeometry(g) as Geometry);
      this.merken(false);
    }
    this.interaktionen();
    this.melden();
  }

  rueckgaengig(): void {
    if (this.zeichnet) { this.letzterPunktWeg(); return; }
    if (this.stelle < 0) return;
    this.stelle -= 1;
    this.anwenden();
  }

  wiederholen(): void {
    if (this.zeichnet || this.stelle >= this.verlauf.length - 1) return;
    this.stelle += 1;
    this.anwenden();
  }

  /** Neu beginnen: Entwurf verwerfen (bleibt im Verlauf, Rückgängig holt ihn zurück). */
  neu(): void {
    if (this.zeichnet) { this.draw.abortDrawing(); return; }
    if (!this.entwurf.getFeatures().length) return;
    this.verlauf = this.verlauf.slice(0, this.stelle + 1);
    this.verlauf.push(new Point([NaN, NaN]));  // Platzhalter „leer“
    this.stelle = this.verlauf.length - 1;
    this.anwenden();
  }

  // --- ohne Zeiger (#388) ---------------------------------------------------------------------------------------
  /** Darf jetzt ein neuer Punkt gesetzt werden? (Bei einem fertigen Umriss gilt die Stützpunktliste.) */
  get kannPunktSetzen(): boolean {
    return this.zeichnet || this.mehrere || !this.entwurf.getFeatures().length;
  }

  /** Punkt an der Koordinate setzen (mit Fangen); beginnt bei Bedarf eine neue Fläche bzw. Linie. */
  punktSetzen(koordinate: number[]): PunktErgebnis | null {
    if (!this.kannPunktSetzen) return null;
    const { punkt, gefangen } = this.fangenBei(koordinate);
    if (!this.zeichnet) this.punkte = 0;
    this.draw.appendCoordinates([punkt]);
    this.punkte += 1;
    this.melden();
    return { punkt, gefangen, anzahl: this.punkte };
  }

  /** Den laufenden Zeichenschritt abschließen; Fehlertext, wenn noch zu wenige Punkte gesetzt sind. */
  abschliessen(): string {
    if (!this.zeichnet) return 'Es wird gerade nichts gezeichnet.';
    const mindestens = this.opt.werkzeug === 'flaeche' ? 3 : 2;
    if (this.punkte < mindestens) {
      return `Für ${this.opt.werkzeug === 'flaeche' ? 'eine Fläche' : 'eine Linie'} braucht es mindestens ${mindestens} Punkte.`;
    }
    this.draw.finishDrawing();
    return '';
  }

  /** Letzten Punkt des laufenden Zeichenschritts entfernen. */
  letzterPunktWeg(): void {
    if (!this.zeichnet) return;
    this.draw.removeLastPoint();
    // ohne Zeiger begonnen: mit dem letzten Punkt ist der Zeichenschritt leer (mit der Maus folgt der Zeiger)
    if (this.punkte > 0 && --this.punkte === 0) this.draw.abortDrawing();
  }

  /** Stützpunkte des fertigen Umrisses bzw. der Linie (ohne Schlusspunkt); null, wenn es so keinen gibt. */
  stuetzpunkte(): number[][] | null {
    if (this.zeichnet || this.mehrere) return null;
    const g = this.aktuell();
    if (g instanceof Polygon && g.getCoordinates().length === 1) return g.getCoordinates()[0].slice(0, -1);
    if (g instanceof MultiPolygon && g.getCoordinates().length === 1 && g.getCoordinates()[0].length === 1) {
      return g.getCoordinates()[0][0].slice(0, -1);
    }
    if (g instanceof LineString) return g.getCoordinates();
    return null;
  }

  /** Umriss bzw. Linie aus der Stützpunktliste setzen (ein Schritt im Verlauf). */
  stuetzpunkteSetzen(punkte: number[][]): void {
    const g = this.opt.werkzeug === 'flaeche' ? new Polygon([[...punkte, punkte[0]]]) : new LineString(punkte);
    this.entwurf.clear();
    this.einfuegen(g);
    this.merken();
    this.interaktionen();
  }

  /** Nächster Fangpunkt in Reichweite: Stützpunkt bzw. Schnittpunkt vor Kante. */
  private fangenBei(p: number[]): { punkt: number[]; gefangen: 'Punkt' | 'Kante' | null } {
    if (!this.fangenAn) return { punkt: p, gefangen: null };
    const toleranz = FANG_PX * (this.karte.getView().getResolution() ?? 1);
    const box = [p[0] - toleranz, p[1] - toleranz, p[0] + toleranz, p[1] + toleranz];
    const objekte = [...this.fang.getFeaturesInExtent(box), ...this.entwurf.getFeaturesInExtent(box)];
    let besterPunkt: number[] | null = null;
    let besteKante: number[] | null = null;
    const abstand = (q: number[]) => Math.hypot(q[0] - p[0], q[1] - p[1]);
    for (const f of objekte) {
      const g = f.getGeometry();
      if (!g) continue;
      const ecken = g instanceof Point ? [g.getCoordinates()] : g instanceof Polygon ? g.getCoordinates().flat()
        : g instanceof MultiPolygon ? g.getCoordinates().flat(2) : g instanceof LineString ? g.getCoordinates() : [];
      for (const e of ecken) if (abstand(e) <= toleranz && (!besterPunkt || abstand(e) < abstand(besterPunkt))) besterPunkt = e;
      if (!(g instanceof Point)) {
        const k = g.getClosestPoint(p);
        if (abstand(k) <= toleranz && (!besteKante || abstand(k) < abstand(besteKante))) besteKante = k;
      }
    }
    if (besterPunkt) return { punkt: [...besterPunkt], gefangen: 'Punkt' };
    if (besteKante) return { punkt: [...besteKante], gefangen: 'Kante' };
    return { punkt: p, gefangen: null };
  }

  // --- intern --------------------------------------------------------------------------------------------------
  private neuerStift(): void {
    this.draw = new Draw({ source: this.entwurf, type: this.opt.werkzeug === 'flaeche' ? 'Polygon' : 'LineString',
      style: ENTWURF_STIL });
    this.draw.on('drawstart', () => { this.zeichnet = true; this.melden(); });
    this.draw.on('drawabort', () => { this.zeichnet = false; this.punkte = 0; this.melden(); });
    this.draw.on('drawend', (e) => {
      this.zeichnet = false;
      this.punkte = 0;
      // nach dem Ereignis fügt OpenLayers das Objekt der Quelle hinzu; erst dann den Stand merken
      window.setTimeout(() => {
        if (this.mehrere) e.feature.getGeometry()?.set('nr', Date.now());
        else this.entwurf.getFeatures().filter((f) => f !== e.feature).forEach((f) => this.entwurf.removeFeature(f));
        this.merken();
        this.interaktionen();
      });
    });
  }

  private get mehrere(): boolean { return this.opt.werkzeug === 'linien'; }

  private aktuell(): Geometry | null {
    const objekte = this.entwurf.getFeatures();
    if (this.mehrere) {
      // in der Reihenfolge des Zeichnens (OpenLayers liefert die Objekte ungeordnet)
      const linien = objekte.map((f) => f.getGeometry()).filter((g): g is LineString => g instanceof LineString)
        .sort((a, b) => Number(a.get('nr') ?? 0) - Number(b.get('nr') ?? 0));
      return linien.length ? new MultiLineString(linien.map((l) => l.getCoordinates())) : null;
    }
    return objekte[0]?.getGeometry() ?? null;
  }

  /** Geometrie in den Entwurf legen – mehrere Linien als je ein Objekt. */
  private einfuegen(g: Geometry): void {
    if (g instanceof MultiLineString) {
      g.getLineStrings().forEach((l, i) => { l.set('nr', i); this.entwurf.addFeature(new Feature(l)); });
    } else this.entwurf.addFeature(new Feature(g));
  }

  private merken(melden = true): void {
    const g = this.aktuell();
    this.verlauf = this.verlauf.slice(0, this.stelle + 1);
    this.verlauf.push(g ? g.clone() : new Point([NaN, NaN]));
    this.stelle = this.verlauf.length - 1;
    if (melden) this.melden(true);
  }

  private anwenden(): void {
    const g = this.stelle >= 0 ? this.verlauf[this.stelle] : null;
    this.entwurf.clear();
    if (g && !(g instanceof Point)) this.einfuegen(g.clone());
    this.interaktionen();
    this.melden(true);
  }

  private interaktionen(): void {
    [this.draw, this.modify, ...this.snaps].forEach((i) => this.karte.removeInteraction(i));
    // ohne Entwurf: zeichnen; mit Entwurf: Stützpunkte verschieben (Klick auf Kante fügt einen ein, Alt+Klick löscht)
    // mehrere Linien: immer weiterzeichnen (Stützpunkte ziehen ginge nicht von einer Linie aus zu beginnen)
    this.karte.addInteraction(this.entwurf.getFeatures().length && !this.mehrere ? this.modify : this.draw);
    this.snaps = this.fangenAn
      ? [new Snap({ source: this.entwurf, pixelTolerance: FANG_PX }),
        new Snap({ source: this.fang, pixelTolerance: FANG_PX })]  // zuletzt hinzugefügt = Vorrang
      : [];
    this.snaps.forEach((s) => this.karte.addInteraction(s));
  }

  private melden(geometrie = false): void {
    this.opt.zustand({ rueckgaengig: this.zeichnet || this.stelle >= 0, wiederholen: !this.zeichnet
      && this.stelle < this.verlauf.length - 1, zeichnet: this.zeichnet });
    if (geometrie) {
      const g = this.aktuell();
      this.opt.geaendert(g ? format.writeGeometryObject(g) as GeoJsonGeometrie : null);
    }
  }

  private readonly taste = (e: KeyboardEvent) => {
    const ziel = e.target as HTMLElement | null;
    if (ziel && (ziel.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(ziel.tagName))) return;
    const strg = e.ctrlKey || e.metaKey;
    if (e.key === 'Escape' && this.zeichnet) {
      e.preventDefault(); this.draw.abortDrawing();
    } else if (e.key === 'Backspace' && this.zeichnet) {
      e.preventDefault(); this.letzterPunktWeg();
    } else if (strg && e.key.toLowerCase() === 'z' && !e.shiftKey) {
      e.preventDefault(); this.rueckgaengig();
    } else if (strg && (e.key.toLowerCase() === 'y' || (e.key.toLowerCase() === 'z' && e.shiftKey))) {
      e.preventDefault(); this.wiederholen();
    }
  };

  private readonly beiBewegung = () => {
    window.clearTimeout(this.ladeTimer);
    this.ladeTimer = window.setTimeout(() => this.laden(), 250);
  };

  private async laden(): Promise<void> {
    if (this.opt.fangObjekte) {  // ohne Netz: einmal alle Objekte des Pakets
      if (this.geladen) return;
      const objekte = this.opt.fangObjekte.flatMap((fc) => format.readFeatures(fc));
      this.fang.clear(true);
      this.fang.addFeatures([...objekte, ...schnittpunkte(strecken(objekte)).map((p) => new Feature(new Point(p)))]);
      this.geladen = [-Infinity, -Infinity, Infinity, Infinity];
      return;
    }
    const [x1, y1, x2, y2] = this.karte.getView().calculateExtent(this.karte.getSize());
    if (x2 - x1 > MAX_KANTE_M || y2 - y1 > MAX_KANTE_M) {
      this.opt.hinweis('Zum Fangen an Flurstücken und Pachtflächen weiter hineinzoomen.');
      return;
    }
    const g = this.geladen;
    if (g && x1 >= g[0] && y1 >= g[1] && x2 <= g[2] && y2 <= g[3]) return;
    // etwas mehr laden als sichtbar, damit kleines Verschieben nichts nachlädt
    const rand = Math.min((x2 - x1) * 0.25, (MAX_KANTE_M - (x2 - x1)) / 2, (MAX_KANTE_M - (y2 - y1)) / 2);
    const bbox = [x1 - rand, y1 - rand, x2 + rand, y2 + rand];
    try {
      const d = await api<{ flurstuecke: object; pachtflaechen: object; teilflaechen: object }>(this.opt.mandant,
        `/karte/ausschnitt?bbox=${bbox.map((v) => v.toFixed(2)).join(',')}`, { signal: this.abbruch.signal });
      const objekte = [d.flurstuecke, d.pachtflaechen, d.teilflaechen].flatMap((fc) => format.readFeatures(fc));
      const punkte = schnittpunkte(strecken(objekte)).map((p) => new Feature(new Point(p)));
      this.fang.clear(true);
      this.fang.addFeatures([...objekte, ...punkte]);
      this.geladen = bbox;
      this.opt.hinweis('');
    } catch (err) {
      if (!this.abbruch.signal.aborted) this.opt.hinweis((err as Error).message);
    }
  }
}
