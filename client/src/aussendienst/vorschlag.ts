// Abschluss eines Flächenvorschlags aus dem Außendienst (#400): nach dem Speichern in der normalen Bearbeitung die
// Erfassung als übernommen vermerken und in den Eingang zurückkehren.
import { schreiben } from '../bearbeiten/schreiben';

export async function vorschlagUebernommen(mandant: string, erfassungId: number, ergebnis: string): Promise<void> {
  try {
    await schreiben(mandant, `/aussendienst/erfassungen/${erfassungId}/uebernehmen`, 'POST', { aktion: 'flaeche',
      daten: { ergebnis } });
  } finally {
    window.history.pushState(null, '', `/${mandant}/aussendienst/eingang/${erfassungId}`);
    window.dispatchEvent(new PopStateEvent('popstate'));
  }
}
