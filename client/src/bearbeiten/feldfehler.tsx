// Fehler direkt am Feld (#359; UX-Richtlinien „Error Placement“, „Focusable Error Summary“, „Clear Errors After
// Correction“): Prüffunktionen melden Fehler je Feld; die Feld-Bausteine (Feld, Auswahl, Eingabe, Textbereich) zeigen
// sie unter dem Feld (aria-invalid, aria-describedby). Nach einem Speicherversuch steht oben eine Fehlerübersicht, die
// den Fokus bekommt und auf die Felder verweist; ab dann wird bei jeder Eingabe neu geprüft, korrigierte Fehler
// verschwinden sofort.
import { createContext, useContext, useMemo, useRef, useState, type ReactNode } from 'react';

/** Fehler je Feldname; der Schlüssel '' steht für einen Fehler ohne bestimmtes Feld. */
export type Feldfehler = Record<string, string>;
/** Ergebnis einer Prüffunktion: Text (alter Stil, ohne Feld) oder Fehler je Feld; leer = in Ordnung. */
export type Pruefergebnis = string | Feldfehler;

export const FeldfehlerKontext = createContext<Feldfehler>({});

export function alsFeldfehler(e: Pruefergebnis | undefined | null): Feldfehler {
  if (!e) return {};
  if (typeof e === 'string') return { '': e };
  return Object.fromEntries(Object.entries(e).filter(([, t]) => Boolean(t)));
}

/** Prüfung eines Formulars: `pruefe()` vor dem Speichern (false = Fehler, Fokus auf die Übersicht). */
export function useFeldpruefung<W>(pruefen: ((werte: W) => Pruefergebnis) | undefined, werte: W) {
  const [versucht, setVersucht] = useState(false);
  const uebersicht = useRef<HTMLDivElement>(null);
  const fehler = useMemo(() => (versucht ? alsFeldfehler(pruefen?.(werte)) : {}), [versucht, werte, pruefen]);
  const pruefe = (): boolean => {
    setVersucht(true);
    if (!Object.keys(alsFeldfehler(pruefen?.(werte))).length) return true;
    window.setTimeout(() => uebersicht.current?.focus());
    return false;
  };
  return { fehler, pruefe, uebersicht };
}

/** Feldfehler für einen Feld-Baustein: Attribute für das Eingabeelement und die Meldung darunter. */
export function useFeldfehler(name: string, hinweisId?: string) {
  const text = useContext(FeldfehlerKontext)[name];
  const id = `feld-${name}-fehler`;
  const beschreibung = [hinweisId, text ? id : undefined].filter(Boolean).join(' ');
  return {
    attribute: { 'aria-invalid': text ? true : undefined, 'aria-describedby': beschreibung || undefined },
    meldung: text ? <span id={id} className="feld-fehler">{text}</span> : null,
  };
}

/** Übersicht oben im Formular: bekommt nach einem Speicherversuch den Fokus, verweist auf die Felder. */
export function Fehleruebersicht({ fehler, verweis }: { fehler: Feldfehler; verweis: React.RefObject<HTMLDivElement> }) {
  const eintraege = Object.entries(fehler);
  if (!eintraege.length) return null;
  const zu = (feld: string) => {
    const el = document.getElementById(`feld-${feld}`);
    el?.focus();
    el?.scrollIntoView({ block: 'center' });
  };
  return (
    <div ref={verweis} tabIndex={-1} className="fehleruebersicht" role="alert" aria-labelledby="fehleruebersicht-titel">
      <h3 id="fehleruebersicht-titel">{eintraege.length === 1 ? 'Bitte prüfen Sie diese Angabe:' : `Bitte prüfen Sie diese ${eintraege.length} Angaben:`}</h3>
      <ul>{eintraege.map(([feld, text]) => (
        <li key={feld || 'allgemein'}>{feld
          ? <a href={`#feld-${feld}`} onClick={(e) => { e.preventDefault(); zu(feld); }}>{text}</a>
          : text}</li>))}</ul>
    </div>
  );
}

/** Kontext für die Feld-Bausteine eines Formulars. */
export function MitFeldfehlern({ fehler, children }: { fehler: Feldfehler; children: ReactNode }) {
  return <FeldfehlerKontext.Provider value={fehler}>{children}</FeldfehlerKontext.Provider>;
}
