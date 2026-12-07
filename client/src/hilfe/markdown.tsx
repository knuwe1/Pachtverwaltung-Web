// Kleine Markdown-Teilmenge für das Handbuch (eigener Text aus dem Repository): Absätze, ### Überschriften, Listen,
// Tabellen, **fett**, *kursiv*, `Code` (als Taste dargestellt, im Changelog als Code) und Links [Text](#abschnitt) bzw.
// [Text](https://…) (neuer Tab). Erzeugt React-Elemente – kein innerHTML, also kein eingeschleustes HTML möglich.
import type { ReactNode } from 'react';

export type Abschnitt = { id: string; titel: string; text: string };

/** Nummer des Kapitels der Dokumentation („3.12 “) vor einer Überschrift – in der Hilfe nicht gezeigt. */
const NUMMER = /^\d+(\.\d+)*\s+/;

/** Handbuch in Abschnitte zerlegen: „## 3.n Titel {#id}“ (Text vor dem ersten Abschnitt entfällt). */
export function abschnitte(md: string): Abschnitt[] {
  const erg: Abschnitt[] = [];
  for (const teil of md.split(/^## /m).slice(1)) {
    const [roh, ...rest] = teil.split('\n');
    const kopf = roh.replace(NUMMER, '');
    const m = /^(.*?)\s*\{#([\w-]+)\}\s*$/.exec(kopf);
    erg.push({ id: m ? m[2] : kopf.toLowerCase(), titel: m ? m[1] : kopf, text: rest.join('\n').trim() });
  }
  return erg;
}

type CodeArt = 'taste' | 'code';

function inline(text: string, verweis: (id: string) => void, schluessel = 0, code: CodeArt = 'taste'): ReactNode[] {
  const teile: ReactNode[] = [];
  const muster = /(\*\*([^*]+)\*\*|`([^`]+)`|\[([^\]]+)\]\(#([\w-]+)\)|\*([^*]+)\*|\[([^\]]+)\]\((https:\/\/[^)\s]+)\))/g;
  let pos = 0;
  let m: RegExpExecArray | null;
  while ((m = muster.exec(text))) {
    if (m.index > pos) teile.push(text.slice(pos, m.index));
    const k = `${schluessel}-${m.index}`;
    if (m[2]) teile.push(<strong key={k}>{m[2]}</strong>);
    else if (m[3]) teile.push(code === 'code' ? <code key={k}>{m[3]}</code> : <kbd key={k}>{m[3]}</kbd>);
    else if (m[4]) teile.push(<a key={k} href={`#${m[5]}`} onClick={(e) => { e.preventDefault(); verweis(m![5]); }}>{m[4]}</a>);
    else if (m[6]) teile.push(<em key={k}>{m[6]}</em>);
    else if (m[7]) teile.push(<a key={k} href={m[8]} target="_blank" rel="noopener noreferrer">{m[7]}</a>);
    pos = m.index + m[0].length;
  }
  if (pos < text.length) teile.push(text.slice(pos));
  return teile;
}

export function Markdown({ text, verweis, code = 'taste' }: { text: string; verweis: (id: string) => void; code?: CodeArt }) {
  const bloecke = text.split(/\n\s*\n/);
  const inline_ = (t: string, v: (id: string) => void, s = 0) => inline(t, v, s, code);
  return (
    <>
      {bloecke.map((b, i) => {
        const zeilen = b.split('\n').filter((z) => z.trim());
        if (!zeilen.length) return null;
        if (zeilen[0].startsWith('### ')) return <h4 key={i}>{inline_(zeilen[0].slice(4).replace(NUMMER, ''), verweis, i)}</h4>;
        if (zeilen.every((z) => z.startsWith('- '))) {
          return <ul key={i}>{zeilen.map((z, j) => <li key={j}>{inline_(z.slice(2), verweis, i * 100 + j)}</li>)}</ul>;
        }
        if (zeilen.every((z) => /^\d+\. /.test(z))) {
          return <ol key={i}>{zeilen.map((z, j) => <li key={j}>{inline_(z.replace(/^\d+\. /, ''), verweis, i * 100 + j)}</li>)}</ol>;
        }
        if (zeilen.every((z) => z.startsWith('|'))) {
          const zellen = (z: string) => z.trim().replace(/^\||\|$/g, '').split('|').map((c) => c.trim());
          const [kopf, , ...koerper] = zeilen;
          return (
            <div className="tabelle-rahmen" key={i}>
              <table className="tabelle statisch">
                <thead><tr>{zellen(kopf).map((c, j) => <th key={j} scope="col">{inline_(c, verweis, j)}</th>)}</tr></thead>
                <tbody>{koerper.map((z, r) => (
                  <tr key={r}>{zellen(z).map((c, j) => <td key={j}>{inline_(c, verweis, r * 100 + j)}</td>)}</tr>))}</tbody>
              </table>
            </div>);
        }
        return <p key={i}>{inline_(zeilen.join(' '), verweis, i)}</p>;
      })}
    </>
  );
}

/** Reiner Text eines Abschnitts für die Suche (ohne Auszeichnung). */
export function klartext(md: string): string {
  return md.replace(/\[([^\]]+)\]\((#[\w-]+|https:\/\/[^)\s]+)\)/g, '$1').replace(/[*`|#]/g, ' ').replace(/\s+/g, ' ').trim();
}
