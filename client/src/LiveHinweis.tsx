// Kurzer Hinweis nach einer Live-Aktualisierung („Soeben geändert von … (QGIS)“), verschwindet nach 8 s.
import { useEffect, useState } from 'react';

export function LiveHinweis({ text, stand }: { text: string; stand: number }) {
  const [sichtbar, setSichtbar] = useState(false);
  useEffect(() => {
    if (!text || !stand) return;
    setSichtbar(true);
    const t = window.setTimeout(() => setSichtbar(false), 8000);
    return () => window.clearTimeout(t);
  }, [text, stand]);
  return <p className="live-hinweis" role="status" aria-live="polite">{sichtbar ? `↻ ${text}` : ''}</p>;
}
