// Warnung bei ungespeicherten Änderungen (#359; UX-Richtlinie „Unsaved Changes Warning“): Formulare melden, solange
// sie geändert und nicht gespeichert sind. Beim Schließen bzw. Neuladen des Tabs fragt der Browser nach
// (beforeunload), beim Wechsel innerhalb der Anwendung (Bereich, Adresse, Zurück-Knopf) fragt App.tsx über
// `verlassenErlaubt()`. Ohne Änderung bzw. nach dem Speichern wird nicht gefragt.
import { useCallback, useEffect, useRef } from 'react';

const offen = new Set<symbol>();

function beimSchliessen(e: BeforeUnloadEvent) {
  e.preventDefault();
  e.returnValue = '';
}

/** Solange `aktiv`, gilt das Formular als ungespeichert. `freigeben()` vor einem Sprung nach dem Speichern bzw. nach
 * bewusstem Verwerfen aufrufen – sonst würde der Sprung selbst nachfragen. */
export function useUngespeichert(aktiv: boolean): () => void {
  const schluessel = useRef(Symbol('formular'));
  useEffect(() => {
    if (!aktiv) return undefined;
    const k = schluessel.current;
    offen.add(k);
    window.addEventListener('beforeunload', beimSchliessen);
    return () => {
      offen.delete(k);
      if (!offen.size) window.removeEventListener('beforeunload', beimSchliessen);
    };
  }, [aktiv]);
  return useCallback(() => {
    offen.delete(schluessel.current);
    if (!offen.size) window.removeEventListener('beforeunload', beimSchliessen);
  }, []);
}

export const FRAGE = 'Es gibt Änderungen, die noch nicht gespeichert sind. Wenn Sie fortfahren, gehen sie verloren.\n\n'
  + 'OK: Änderungen verwerfen · Abbrechen: weiter bearbeiten';

/** Vor einem Wechsel innerhalb der Anwendung: true = weiter (nichts offen oder Verwerfen bestätigt). */
export function verlassenErlaubt(): boolean {
  if (!offen.size) return true;
  if (!window.confirm(FRAGE)) return false;
  offen.clear();
  window.removeEventListener('beforeunload', beimSchliessen);
  return true;
}

/** Abbrechen eines Formulars: bei Änderungen nachfragen; true = abbrechen. */
export function verwerfenErlaubt(geaendert: boolean): boolean {
  return !geaendert || window.confirm(FRAGE);
}
