// Eigener Standort in der Karte (Phase 5, #397): Punkt mit Genauigkeitskreis über die Geolocation des Browsers.
// Läuft nur nach ausdrücklichem Einschalten (Freigabe durch den Browser); „Folgen“ hält den Standort in der Mitte.
// Der Browser verlangt einen sicheren Ursprung (HTTPS oder localhost).
import Geolocation from 'ol/Geolocation';
import Feature from 'ol/Feature';
import Point from 'ol/geom/Point';
import VectorLayer from 'ol/layer/Vector';
import VectorSource from 'ol/source/Vector';
import { Circle as CircleStyle, Fill, Stroke, Style } from 'ol/style';
import type OlMap from 'ol/Map';

export type StandortZustand = {
  /** Standort in EPSG:25832 und Genauigkeit in Metern; null, solange keiner vorliegt */
  punkt: [number, number] | null; genauigkeit: number | null;
  /** verständliche Meldung (Freigabe fehlt, kein Signal …) oder leer */
  meldung: string;
};

const PUNKT_STIL = new Style({ image: new CircleStyle({ radius: 8, fill: new Fill({ color: '#1d4ed8' }),
  stroke: new Stroke({ color: '#ffffff', width: 3 }) }) });
const KREIS_STIL = new Style({ fill: new Fill({ color: 'rgba(29, 78, 216, 0.12)' }),
  stroke: new Stroke({ color: 'rgba(29, 78, 216, 0.6)', width: 1 }) });

/** Meldungen zu den Fehlercodes der Geolocation-API (1 verweigert, 2 nicht verfügbar, 3 Zeitüberschreitung) */
export function standortFehler(code: number): string {
  if (code === 1) return 'Der Standort ist nicht freigegeben. Bitte in den Einstellungen des Browsers bzw. Geräts '
    + 'den Standortzugriff für diese Seite erlauben.';
  if (code === 3) return 'Der Standort wurde nicht rechtzeitig ermittelt – kein GPS-Empfang? Es wird weiter versucht.';
  return 'Der Standort ist gerade nicht verfügbar (kein GPS- oder Netzempfang).';
}

export class Standort {
  private geo: Geolocation;
  private ebene: VectorLayer<VectorSource>;
  private punkt = new Feature<Point>();
  private kreis = new Feature();
  private folgen = false;

  constructor(private karte: OlMap, private melde: (z: StandortZustand) => void) {
    this.punkt.setStyle(PUNKT_STIL);
    this.kreis.setStyle(KREIS_STIL);
    this.ebene = new VectorLayer({ source: new VectorSource({ features: [this.kreis, this.punkt] }), zIndex: 40 });
    this.geo = new Geolocation({ projection: karte.getView().getProjection(),
      trackingOptions: { enableHighAccuracy: true, maximumAge: 10000, timeout: 20000 } });
    this.geo.on('change:position', () => this.aktualisieren());
    this.geo.on('change:accuracyGeometry', () => this.kreis.setGeometry(this.geo.getAccuracyGeometry() ?? undefined));
    this.geo.on('error', (e) => {
      const code = (e as unknown as { code?: number }).code ?? 2;
      this.melde({ punkt: this.position(), genauigkeit: this.geo.getAccuracy() ?? null, meldung: standortFehler(code) });
    });
  }

  private position(): [number, number] | null {
    const p = this.geo.getPosition();
    return p ? [p[0], p[1]] : null;
  }

  private aktualisieren() {
    const p = this.position();
    this.punkt.setGeometry(p ? new Point(p) : undefined);
    if (p && this.folgen) this.karte.getView().setCenter(p);
    this.melde({ punkt: p, genauigkeit: this.geo.getAccuracy() ?? null, meldung: '' });
  }

  /** Standort ein- bzw. ausschalten; beim Einschalten zentriert die Karte auf den ersten Standort. */
  einschalten(an: boolean) {
    if (an) {
      if (!('geolocation' in navigator)) {
        this.melde({ punkt: null, genauigkeit: null, meldung: 'Dieses Gerät bzw. dieser Browser kann keinen Standort ermitteln.' });
        return;
      }
      if (!window.isSecureContext) {
        this.melde({ punkt: null, genauigkeit: null,
          meldung: 'Der Standort geht nur über eine sichere Verbindung (https). Bitte die Anwendung über https öffnen.' });
        return;
      }
      if (!this.karte.getLayers().getArray().includes(this.ebene)) this.karte.addLayer(this.ebene);
      this.geo.once('change:position', () => this.zentrieren());
      this.geo.setTracking(true);
      this.melde({ punkt: null, genauigkeit: null, meldung: 'Standort wird ermittelt …' });
    } else {
      this.geo.setTracking(false);
      this.karte.removeLayer(this.ebene);
      this.punkt.setGeometry(undefined);
      this.kreis.setGeometry(undefined);
      this.melde({ punkt: null, genauigkeit: null, meldung: '' });
    }
  }

  setzeFolgen(an: boolean) {
    this.folgen = an;
    if (an) this.zentrieren();
  }

  /** Karte auf den Standort; zoomt dabei mindestens auf Flurstücksebene. */
  zentrieren() {
    const p = this.position();
    if (!p) return;
    const v = this.karte.getView();
    const res = v.getResolution() ?? 1;
    v.animate({ center: p, resolution: Math.min(res, 1), duration: window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ? 0 : 300 });
  }

  entfernen() {
    this.geo.setTracking(false);
    this.karte.removeLayer(this.ebene);
  }
}
