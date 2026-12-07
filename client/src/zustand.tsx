// Einheitliche Lade-, Fehler- und Leer-Zustände (#356): überall gleich aussehend und für Screenreader angesagt.
// - Laedt: „lädt …“ als Status (role="status", wird vorgelesen, ohne zu unterbrechen)
// - Ladefehler: rote Meldung (role="alert", wird sofort vorgelesen)
// - Ladezustand: Fehler, falls vorhanden, sonst „lädt …“ – für `if (!daten) return …`
// - Leer: leise Zeile für leere Listen; LeerZeile: dasselbe als Tabellenzeile
import type { ReactNode } from 'react';

export function Laedt({ text = 'lädt …' }: { text?: string }) {
  return <p className="leise" role="status">{text}</p>;
}

export function Ladefehler({ text }: { text: string }) {
  return <p className="warnung" role="alert">{text}</p>;
}

export function Ladezustand({ fehler, text }: { fehler?: string | null; text?: string }) {
  return fehler ? <Ladefehler text={fehler} /> : <Laedt text={text} />;
}

export function Leer({ children }: { children: ReactNode }) {
  return <p className="leise leer">{children}</p>;
}

export function LeerZeile({ spalten, children }: { spalten: number; children: ReactNode }) {
  return <tr className="leer"><td colSpan={spalten} className="leise">{children}</td></tr>;
}
