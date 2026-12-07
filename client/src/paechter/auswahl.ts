// Pächter für Auswahlfelder (#356): seitenweise vollständig geladen. Mit nur einer Seite (500) fehlten bei großen
// Kommunen Pächter in der Auswahl – im schlimmsten Fall der bisherige Pächter eines Vertrags.
import { api } from '../anmeldung';

export type PaechterKurz = { id: number; name: string; partei_nr: string };

export async function allePaechter(mandant: string, filter: 'alle' | 'aktiv'): Promise<PaechterKurz[]> {
  const alle: PaechterKurz[] = [];
  for (let seite = 1; ; seite += 1) {
    const r = await api<{ eintraege: PaechterKurz[]; seiten: number }>(mandant,
      `/paechter?filter=${filter}&groesse=500&seite=${seite}`);
    alle.push(...r.eintraege);
    if (seite >= r.seiten) return alle;
  }
}
