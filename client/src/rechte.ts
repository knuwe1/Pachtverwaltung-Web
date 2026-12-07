// Rechte der angemeldeten Person für tief verschachtelte Bausteine (z. B. Vorgangsakte), ohne sie durch alle
// Bereiche zu reichen. App.tsx stellt sie bereit (aus /ich).
import { createContext, useContext } from 'react';

export const RechteKontext = createContext<string[]>([]);

export function useRechte(): string[] {
  return useContext(RechteKontext);
}
