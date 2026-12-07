// Kartenebenen je Druck (#423): Lageplan und Kartenkopie bieten alle Kartendienste der Kommune an; vorgewählt ist die
// Vorgabe aus Verwaltung → Lageplan. Hintergründe liegen unten, Überlagerungen darüber.
export type EbeneAngebot = { id: string; titel: string; art: 'hintergrund' | 'ueberlagerung' };

export function EbenenWahl({ verfuegbar, auswahl, setAuswahl, id }: { verfuegbar: EbeneAngebot[]; auswahl: string[];
  setAuswahl: (ids: string[]) => void; id: string }) {
  if (!verfuegbar.length) return null;
  const schalten = (e: string, an: boolean) => setAuswahl(an ? [...auswahl.filter((x) => x !== e), e]
    : auswahl.filter((x) => x !== e));
  const gruppe = (art: EbeneAngebot['art'], titel: string) => {
    const teil = verfuegbar.filter((d) => d.art === art);
    return teil.length > 0 && (
      <div className="ebenen-gruppe" role="group" aria-labelledby={`${id}-${art}`}>
        <span id={`${id}-${art}`} className="leise">{titel}</span>
        {teil.map((d) => (
          <label key={d.id}><input type="checkbox" checked={auswahl.includes(d.id)}
            onChange={(ev) => schalten(d.id, ev.target.checked)} /> {d.titel}</label>))}
      </div>);
  };
  return (
    <fieldset className="ebenen-wahl">
      <legend>Kartenebenen für diesen Druck</legend>
      {gruppe('hintergrund', 'Hintergrund')}
      {gruppe('ueberlagerung', 'Überlagerung')}
      {!auswahl.length && <p className="leise">Ohne Kartenebenen – nur Flurstücke und Pachtflächen.</p>}
    </fieldset>
  );
}
