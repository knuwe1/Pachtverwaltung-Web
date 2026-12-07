// Persönliche Ansicht (#372): eine gewählte Ansicht gilt für Karte, Vertrags- und Pächterliste zugleich. Gespeichert
// als persönliche Einstellung (Server); alle Stellen der Seite bleiben über ein Ereignis gleich.
import { useCallback, useEffect, useState } from 'react';
import { api } from './anmeldung';

export type AnsichtKurz = { id: number; name: string; beschreibung: string; anwendbar: boolean; nur_plugin: boolean;
  regel_texte: string[] };
type Antwort = { ansichten: AnsichtKurz[]; meine: number | null };
const EREIGNIS = 'pacht-ansicht';

/** Ansichten neu laden lassen (z. B. nach dem Speichern in der Verwaltung). */
export function ansichtenGeaendert() {
  window.dispatchEvent(new CustomEvent(EREIGNIS, { detail: { neu: true } }));
}

export function useAnsicht(mandant: string) {
  const [daten, setDaten] = useState<Antwort | null>(null);
  const laden = useCallback(() => {
    api<Antwort>(mandant, '/ansichten/verwaltung').then(setDaten).catch(() => setDaten({ ansichten: [], meine: null }));
  }, [mandant]);
  useEffect(laden, [laden]);
  useEffect(() => {
    const hoeren = (e: Event) => {
      const d = (e as CustomEvent<{ meine?: number | null; neu?: boolean }>).detail;
      if (d.neu) laden();
      else setDaten((alt) => (alt ? { ...alt, meine: d.meine ?? null } : alt));
    };
    window.addEventListener(EREIGNIS, hoeren);
    return () => window.removeEventListener(EREIGNIS, hoeren);
  }, [laden]);

  const waehlen = useCallback((id: number | null) => {
    setDaten((alt) => (alt ? { ...alt, meine: id } : alt));
    window.dispatchEvent(new CustomEvent(EREIGNIS, { detail: { meine: id } }));
    api(mandant, '/ansicht-meine', { method: 'PUT', body: JSON.stringify({ ansicht: id }) }).catch(() => undefined);
  }, [mandant]);

  const anwendbar = (daten?.ansichten ?? []).filter((a) => a.anwendbar);
  const meine = daten?.meine ?? null;
  return { geladen: daten !== null, ansichten: anwendbar, meine, aktuell: anwendbar.find((a) => a.id === meine) ?? null,
    waehlen };
}
