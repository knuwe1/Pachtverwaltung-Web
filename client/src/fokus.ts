// Fokusführung beim Öffnen und Schließen von Details und Seitenpanels (#361, WCAG 2.4.3):
// Öffnen nach einer Aktion (Zeile, Suche, Knopf) → Fokus auf die Überschrift des Details (tabIndex -1), damit Tastatur
// und Bildschirmleser dort weitermachen – auch wenn das Detail unter der Liste steht. Schließen → zurück zum
// auslösenden Element, sonst in den Inhaltsbereich. Beim ersten Laden einer Adresse (Fokus auf body) bleibt alles, wie
// es ist.
import { useEffect, useRef } from 'react';

function zurueck(ausloeser: HTMLElement) {
  requestAnimationFrame(() => {
    const jetzt = document.activeElement;
    if (jetzt && jetzt !== document.body && jetzt.isConnected) return;  // der Fokus ist schon sinnvoll weitergezogen
    if (ausloeser.isConnected) ausloeser.focus();
    else document.getElementById('inhalt')?.focus();
  });
}

/** Ref für die Überschrift eines Details; `schluessel` = angezeigtes Objekt (Wechsel = neues Öffnen). */
export function useDetailFokus<T extends HTMLElement = HTMLHeadingElement>(schluessel: unknown) {
  const ziel = useRef<T>(null);
  useEffect(() => {
    const ausloeser = document.activeElement as HTMLElement | null;
    if (!ausloeser || ausloeser === document.body) return undefined;
    if (!ziel.current?.contains(ausloeser)) ziel.current?.focus();
    return () => zurueck(ausloeser);
  }, [schluessel]);
  return ziel;
}

/** Für Seitenpanels, die sich selbst fokussieren: beim Schließen zurück zum auslösenden Element. */
export function useFokusZurueck() {
  useEffect(() => {
    const ausloeser = document.activeElement as HTMLElement | null;
    return () => { if (ausloeser && ausloeser !== document.body) zurueck(ausloeser); };
  }, []);
}
