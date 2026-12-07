// Vorgangsakte als aufklappbarer Abschnitt im Detail (Pächter, Flurstück); geladen wird erst beim Aufklappen.
import { useState } from 'react';
import { VorgangAkte, type ObjektArt } from './VorgangAkte';

type Props = { mandant: string; objektArt: ObjektArt; schluessel: string;
  oeffne?: (art: ObjektArt, schluessel: string, bezeichnung: string) => void; stand?: number };

export function AkteAufklappbar(props: Props) {
  const [offen, setOffen] = useState(false);
  return (
    <details className="akte" onToggle={(e) => setOffen((e.target as HTMLDetailsElement).open)}>
      <summary>Vorgang</summary>
      {offen && <VorgangAkte {...props} />}
    </details>
  );
}
