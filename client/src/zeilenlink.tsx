// Zeilen einer Liste öffnen ihr Objekt über einen echten Link in der ersten Zelle (#361): per Tab erreichbar, mit
// Enter zu öffnen, in neuem Tab öffnbar und für Bildschirmleser ein Link mit Ziel. Ein normaler Klick wechselt ohne
// Neuladen; die ganze Zeile bleibt mit der Maus anklickbar. Die gewählte Zeile trägt aria-current statt aria-selected.
import type { MouseEvent, ReactNode } from 'react';

export function ZeilenLink({ href, oeffne, children }: { href: string; oeffne: () => void; children: ReactNode }) {
  const klick = (e: MouseEvent<HTMLAnchorElement>) => {
    e.stopPropagation();
    if (e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;  // neuer Tab / Fenster
    e.preventDefault();
    oeffne();
  };
  return <a className="zeilen-link" href={href} onClick={klick}>{children}</a>;
}

/** Adresse innerhalb des Mandanten, z. B. adresse('musterstadt', 'vertraege', 'PV-2024-001') */
export const adresse = (mandant: string, ...teile: string[]) =>
  `/${mandant}/${teile.map((t) => encodeURIComponent(t)).join('/')}`;
