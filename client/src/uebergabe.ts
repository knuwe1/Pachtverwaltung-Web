// Übergabe zwischen Bereichen innerhalb der Sitzung (#307), z. B. „Aufgabe für die Auswahl“ aus der Pächterliste:
// Die Auswahl wartet hier, bis das Formular „Neue Aufgabe“ sie abholt. Nur im Speicher – nach Neuladen ist sie weg.
export type AufgabeObjekte = { art: string; ids: number[]; text: string };
let wartend: AufgabeObjekte | null = null;

export function aufgabeObjekteMerken(o: AufgabeObjekte): void { wartend = o; }
export function aufgabeObjekteAbholen(): AufgabeObjekte | null { const o = wartend; wartend = null; return o; }

// Kartenkopie (#341): Auswahl aus der Karte (Ansicht, Ausschnitt) bzw. der gefilterten Vertragsliste
export type KartenkopieAuswahl = { ansicht?: number | null; bbox?: number[] | null;
  liste?: { suche: string; status: string; filter: string; ansicht?: string; raum?: string } | null; text: string };
let kartenkopie: KartenkopieAuswahl | null = null;

export function kartenkopieMerken(a: KartenkopieAuswahl): void { kartenkopie = a; }
export function kartenkopieAbholen(): KartenkopieAuswahl | null { const a = kartenkopie; kartenkopie = null; return a; }

// Serien-Lagepläne (#342): Filter der Vertragsliste
export type SerieAuswahl = { liste: { suche: string; status: string; filter: string; ansicht?: string; raum?: string }; text: string };
let serie: SerieAuswahl | null = null;

export function serieMerken(a: SerieAuswahl): void { serie = a; }
export function serieAbholen(): SerieAuswahl | null { const a = serie; serie = null; return a; }

// Globale Suche → „Alle Treffer anzeigen“ (#361): Suchtext für die Vertrags- bzw. Pächterliste. Ist die Liste schon
// offen, meldet ein Ereignis den neuen Text; sonst holt sie ihn beim Start ab.
export type ListenBereich = 'vertraege' | 'paechter';
const listenSuche: Partial<Record<ListenBereich, string>> = {};
export const LISTENSUCHE = 'pacht-listensuche';

export function listenSucheMerken(bereich: ListenBereich, text: string): void {
  listenSuche[bereich] = text;
  window.dispatchEvent(new CustomEvent(LISTENSUCHE, { detail: bereich }));
}
export function listenSucheAbholen(bereich: ListenBereich): string | null {
  const t = listenSuche[bereich];
  delete listenSuche[bereich];
  return t ?? null;
}

// Räumliche Abfrage (#373) → „In der Vertragsliste zeigen“: Kurzform der Abfrage (Parameter `raum`) und Beschreibung.
// Ist die Liste schon offen, meldet ein Ereignis die neue Abfrage; sonst holt sie sie beim Start ab.
export type RaumAbfrage = { raum: string; text: string };
let raumAbfrage: RaumAbfrage | null = null;
export const RAUMABFRAGE = 'pacht-raumabfrage';

export function raumAbfrageMerken(a: RaumAbfrage): void {
  raumAbfrage = a;
  window.dispatchEvent(new CustomEvent(RAUMABFRAGE));
}
export function raumAbfrageAbholen(): RaumAbfrage | null { const a = raumAbfrage; raumAbfrage = null; return a; }

// Außendienst (#400): Flächenvorschlag aus dem Eingang → Bearbeitung des Loses bzw. „Flurstück aufteilen“. Die Seite
// holt den Vorschlag einmal ab; nach dem Speichern vermerkt sie die Übernahme und kehrt in den Eingang zurück.
export type AussendienstVorschlag = { erfassungId: number; geometrie: { type: string; coordinates: unknown }; grund: string };
let vorschlag: AussendienstVorschlag | null = null;

export function aussendienstVorschlagMerken(v: AussendienstVorschlag): void { vorschlag = v; }
export function aussendienstVorschlagAbholen(): AussendienstVorschlag | null { const v = vorschlag; vorschlag = null; return v; }
