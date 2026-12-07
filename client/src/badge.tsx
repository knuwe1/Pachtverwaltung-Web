// Status-Badges (#363): Bedeutung immer als Text, Symbol und Farbe nur zusätzlich (WCAG 1.4.1).
import type { ReactNode } from 'react';
import { Bearbeiten, Faellig, Klon, Kritisch, Neutral, Ok, Warnung } from './symbole';

export type BadgeArt = 'erfolg' | 'hinweis' | 'warnung' | 'info' | 'neutral';
const SYMBOL: Record<BadgeArt, () => JSX.Element> = {
  erfolg: () => <Ok />, hinweis: () => <Warnung />, warnung: () => <Kritisch />, info: () => <Bearbeiten />,
  neutral: () => <Neutral />,
};

export function Badge({ art, children, symbol }: { art: BadgeArt; children: ReactNode; symbol?: ReactNode }) {
  return <span className={`badge badge-${art}`}>{symbol ?? SYMBOL[art]()}{children}</span>;
}

const VERTRAG_STATUS: Record<string, [BadgeArt, string]> = {
  AKTIV: ['erfolg', 'Aktiv'], ENTWURF: ['info', 'Entwurf'], GEKUENDIGT: ['hinweis', 'Gekündigt'],
  ABGELAUFEN: ['neutral', 'Abgelaufen'], RUHEND: ['neutral', 'Ruhend'],
};

export function VertragStatus({ status }: { status: string }) {
  const [art, text] = VERTRAG_STATUS[status] ?? ['neutral', status];
  return <Badge art={art}>{text}</Badge>;
}

export const KlonBadge = () => <Badge art="hinweis" symbol={<Klon />}>Klon – prüfen</Badge>;
export const FortfuehrungBadge = () => <Badge art="hinweis">Fortführung offen</Badge>;
export const FaelligBadge = ({ anzahl }: { anzahl?: number }) => (
  <Badge art="hinweis" symbol={<Faellig />}>{anzahl ? `${anzahl} fällig` : 'fällig'}</Badge>);
