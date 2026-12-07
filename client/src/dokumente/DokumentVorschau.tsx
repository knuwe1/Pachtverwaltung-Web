// Dokument ansehen oder herunterladen (#288). Der Inhalt kommt mit Zugriffstoken als Blob; angezeigt werden nur
// Formate, die der Server zur Vorschau freigibt (PDF, Bilder, Text) – alles andere wird heruntergeladen.
import { useEffect, useRef, useState } from 'react';
import { datei, speichern } from '../anmeldung';
import { Laedt } from '../zustand';
import { Schliessen } from '../symbole';

// `pfad` statt `dokumentId`: andere Inhalte, z. B. ein Vertragsscan aus der Zwischenablage (#309)
type Props = { mandant: string; dokumentId?: number; pfad?: string; titel: string; schliessen: () => void };

export async function herunterladen(mandant: string, dokumentId: number): Promise<void> {
  const d = await datei(mandant, `/dokumente/${dokumentId}/inhalt?herunterladen=true`);
  speichern(d.blob, d.name);
}

export function DokumentVorschau({ mandant, dokumentId, pfad, titel, schliessen }: Props) {
  const quelle = pfad ?? `/dokumente/${dokumentId}/inhalt`;
  const dialog = useRef<HTMLDialogElement>(null);
  const [url, setUrl] = useState('');
  const [art, setArt] = useState('');
  const [fehler, setFehler] = useState('');

  useEffect(() => {
    dialog.current?.showModal();
    let adresse = '';
    datei(mandant, quelle).then((d) => {
      if (!d.inline) {  // keine Vorschau möglich: gleich herunterladen
        speichern(d.blob, d.name);
        schliessen();
        return;
      }
      adresse = URL.createObjectURL(d.blob);
      setArt(d.blob.type);
      setUrl(adresse);
    }).catch((e: Error) => setFehler(e.message));
    return () => { if (adresse) URL.revokeObjectURL(adresse); };
  }, [mandant, quelle, schliessen]);

  return (
    <dialog ref={dialog} className="vorschau" aria-label={`Vorschau: ${titel}`} onClose={schliessen}>
      <div className="vorschau-kopf">
        <strong>{titel}</strong>
        {dokumentId !== undefined && (
          <button className="leise-knopf" onClick={() => herunterladen(mandant, dokumentId).catch((e: Error) => setFehler(e.message))}>
            Herunterladen</button>)}
        <button className="leise-knopf" onClick={() => dialog.current?.close()} aria-label="Vorschau schließen"><Schliessen /></button>
      </div>
      {fehler && <p className="warnung" role="alert">{fehler}</p>}
      {!url && !fehler && <Laedt />}
      {url && (art.startsWith('image/')
        ? <img className="vorschau-inhalt" src={url} alt={titel} />
        : <iframe className="vorschau-inhalt" src={url} title={titel} />)}
    </dialog>
  );
}
