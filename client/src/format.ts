// Deutsche Formate für Datum, Zahlen und Beträge (wie im Plugin: framework/table_utils).
const DATUM = new Intl.DateTimeFormat('de-DE', { day: '2-digit', month: '2-digit', year: 'numeric' });
const ZEIT = new Intl.DateTimeFormat('de-DE', { day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit' });

export function datum(wert: string | null | undefined): string {
  if (!wert) return '';
  const d = new Date(wert.length === 10 ? `${wert}T00:00:00` : wert);
  return Number.isNaN(d.getTime()) ? String(wert) : DATUM.format(d);
}

export function zeitpunkt(wert: string | null | undefined): string {
  if (!wert) return '';
  const d = new Date(wert);
  return Number.isNaN(d.getTime()) ? String(wert) : ZEIT.format(d);
}

export function zahl(wert: number | string | null | undefined, stellen = 0): string {
  if (wert === null || wert === undefined || wert === '') return '';
  return Number(wert).toLocaleString('de-DE', { minimumFractionDigits: stellen, maximumFractionDigits: stellen });
}

export function betrag(wert: number | string | null | undefined): string {
  return wert === null || wert === undefined || wert === '' ? '' : `${zahl(wert, 2)} €`;
}
