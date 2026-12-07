// Globale Suche im Kopf (Phase 1.5, #287): Verträge, Pächter, Flurstücke in einem Feld. Strg+K (⌘K) setzt den
// Fokus, Pfeiltasten wählen, Enter springt zum Objekt, Escape schließt. Muster: WAI-ARIA Combobox mit Listbox.
import { useEffect, useRef, useState, type KeyboardEvent } from 'react';
import { api } from './anmeldung';
import { STATUS_TEXT } from './vertraege/VertraegeBereich';
import { ListenBereich, listenSucheMerken } from './uebergabe';

type Ergebnis = {
  text: string;
  vertraege: { vertragsnummer: string; paechter_name: string | null; status: string; grund: string }[];
  paechter: { id: number; name: string; partei_nr: string; ort: string | null; aktiv: boolean }[];
  flurstuecke: { gml_id: string; nummer: string; flur: number | null; gemarkung: string | null }[];
  dokumente?: { id: number; titel: string; art: string; vertragsnummer: string; auszug: string }[];
  mehr: Partial<Record<'vertraege' | 'paechter' | 'flurstuecke' | 'dokumente', number>>;
};
export type Sprungziel = { bereich: 'vertraege' | 'paechter' | 'flurstuecke'; rest: string[] };
type Eintrag = { id: string; ziel: Sprungziel; titel: string; zusatz: string; alle?: ListenBereich };
type Gruppe = { titel: string; eintraege: Eintrag[]; mehr: number };

function gruppen(e: Ergebnis): Gruppe[] {
  return [
    { titel: 'Verträge', mehr: e.mehr.vertraege ?? 0, eintraege: e.vertraege.map((v) => ({
      id: `v-${v.vertragsnummer}`, ziel: { bereich: 'vertraege' as const, rest: [v.vertragsnummer] }, titel: v.vertragsnummer,
      zusatz: [v.paechter_name, STATUS_TEXT[v.status] ?? v.status, v.grund && `Treffer: ${v.grund}`].filter(Boolean).join(' · ') })) },
    { titel: 'Pächter', mehr: e.mehr.paechter ?? 0, eintraege: e.paechter.map((p) => ({
      id: `p-${p.id}`, ziel: { bereich: 'paechter' as const, rest: [String(p.id)] }, titel: p.name,
      zusatz: [p.partei_nr, p.ort, !p.aktiv && 'inaktiv'].filter(Boolean).join(' · ') })) },
    { titel: 'Flurstücke', mehr: e.mehr.flurstuecke ?? 0, eintraege: e.flurstuecke.map((f) => ({
      id: `f-${f.gml_id}`, ziel: { bereich: 'flurstuecke' as const, rest: [f.gml_id] }, titel: `Flurstück ${f.nummer}`,
      zusatz: [f.gemarkung, f.flur !== null && `Flur ${f.flur}`].filter(Boolean).join(' · ') })) },
    { titel: 'Dokumente (Volltext)', mehr: e.mehr.dokumente ?? 0, eintraege: (e.dokumente ?? []).map((d) => ({
      id: `d-${d.id}`, ziel: { bereich: 'vertraege' as const, rest: [d.vertragsnummer, 'dokumente'] }, titel: d.titel,
      zusatz: `${d.vertragsnummer} · ${d.auszug.replace(/[«»]/g, '').replace(/\s+/g, ' ').slice(0, 90)}` })) },
  ].filter((g) => g.eintraege.length).map((g) => {
    // weitere Treffer: Weg zu allen über die Listensuche (#361) – nur wo die Liste nach demselben Text sucht
    const bereich: ListenBereich | null = g.titel === 'Verträge' ? 'vertraege' : g.titel === 'Pächter' ? 'paechter' : null;
    if (!g.mehr || !bereich) return g;
    const anzahl = g.eintraege.length + g.mehr;
    return { ...g, eintraege: [...g.eintraege, { id: `alle-${bereich}`, ziel: { bereich, rest: [] }, alle: bereich,
      titel: `Alle ${anzahl} in ${g.titel} anzeigen`, zusatz: 'öffnet die Liste mit diesem Suchtext' }] };
  });
}

export function GlobaleSuche({ mandant, springe }: { mandant: string; springe: (z: Sprungziel) => void }) {
  const feld = useRef<HTMLInputElement>(null);
  const [text, setText] = useState('');
  const [ergebnis, setErgebnis] = useState<Ergebnis | null>(null);
  const [offen, setOffen] = useState(false);
  const [aktiv, setAktiv] = useState(0);
  const [laedt, setLaedt] = useState(false);
  const [fehler, setFehler] = useState('');
  const anfrage = useRef(0);
  const schliessen = useRef<number | undefined>(undefined);

  // Strg+K / ⌘K aus der ganzen Anwendung
  useEffect(() => {
    const taste = (e: globalThis.KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        feld.current?.focus();
        feld.current?.select();
      }
    };
    window.addEventListener('keydown', taste);
    return () => window.removeEventListener('keydown', taste);
  }, []);

  useEffect(() => {
    const t = text.trim();
    // eine noch laufende Anfrage gilt nicht mehr – sonst öffnet ihre Antwort die Liste nach einem Sprung wieder (Web #1)
    if (t.length < 2) { anfrage.current += 1; setErgebnis(null); setLaedt(false); return; }
    const nr = ++anfrage.current;
    setLaedt(true);
    const zeit = window.setTimeout(() => {
      api<Ergebnis>(mandant, `/suche?${new URLSearchParams({ text: t })}`)
        .then((e) => { if (nr === anfrage.current) { setErgebnis(e); setAktiv(0); setOffen(true); setFehler(''); } })
        // ein Fehler ist kein „Nichts gefunden“ (#343)
        .catch((e: Error) => { if (nr === anfrage.current) { setErgebnis(null); setFehler(e.message); setOffen(true); } })
        .finally(() => nr === anfrage.current && setLaedt(false));
    }, 200);
    return () => window.clearTimeout(zeit);
  }, [text, mandant]);

  const liste = ergebnis ? gruppen(ergebnis) : [];
  const flach = liste.flatMap((g) => g.eintraege);
  const sichtbar = offen && text.trim().length >= 2 && ergebnis !== null;

  const waehle = (e: Eintrag) => {
    if (e.alle) listenSucheMerken(e.alle, text.trim());
    springe(e.ziel);
    setOffen(false);
    setText('');
    feld.current?.blur();
  };

  const tastatur = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      if (!sichtbar) { setOffen(true); return; }
      if (flach.length) setAktiv((a) => (a + (e.key === 'ArrowDown' ? 1 : flach.length - 1)) % flach.length);
    } else if (e.key === 'Enter') {
      if (sichtbar && flach[aktiv]) { e.preventDefault(); waehle(flach[aktiv]); }
    } else if (e.key === 'Escape') {
      if (sichtbar) setOffen(false); else { setText(''); feld.current?.blur(); }
    }
  };

  let zaehler = -1;
  return (
    <div className="globale-suche">
      <input ref={feld} className="suche" type="search" value={text} placeholder="Suchen: Vertrag, Pächter, Flurstück (Strg+K)"
        role="combobox" aria-label="Globale Suche" aria-autocomplete="list" aria-expanded={sichtbar}
        aria-controls="suche-treffer" aria-activedescendant={sichtbar && flach[aktiv] ? `suche-${flach[aktiv].id}` : undefined}
        onChange={(e) => { setText(e.target.value); setOffen(true); }} onKeyDown={tastatur}
        /* Fokus kurz nach dem Verlassen zurück (Sprung, dann Strg+K): das ausstehende Schließen entfällt (Web #1) */
        onFocus={() => { window.clearTimeout(schliessen.current); setOffen(true); }}
        onBlur={() => { schliessen.current = window.setTimeout(() => setOffen(false), 150); }} />
      {/* Trefferzahl bzw. Fehler für Screenreader ansagen (#343) */}
      <span className="sr-only" role="status">{sichtbar ? `${flach.length} Treffer` : ''}</span>
      {offen && fehler && text.trim().length >= 2 && !sichtbar && (
        <div className="suche-treffer" role="alert"><p className="warnung">Suche nicht möglich: {fehler}</p></div>)}
      {sichtbar && (
        <div className="suche-treffer" id="suche-treffer" role="listbox" aria-label="Suchtreffer">
          {!flach.length && <p className="leise">{laedt ? 'sucht …' : `Nichts gefunden zu „${ergebnis.text}“.`}</p>}
          {liste.map((g) => (
            <div key={g.titel} role="group" aria-label={g.titel}>
              <div className="suche-gruppe" aria-hidden="true">{g.titel}</div>
              {g.eintraege.map((e) => {
                zaehler += 1;
                const i = zaehler;
                return (
                  <div key={e.id} id={`suche-${e.id}`} role="option" aria-selected={i === aktiv}
                    className={`suche-eintrag${i === aktiv ? ' aktiv' : ''}`}
                    onMouseDown={(ev) => { ev.preventDefault(); waehle(e); }} onMouseEnter={() => setAktiv(i)}>
                    {e.alle ? <span className="verweis">{e.titel}</span> : <strong>{e.titel}</strong>} <span className="leise">{e.zusatz}</span>
                  </div>);
              })}
              {g.mehr > 0 && !g.eintraege.some((x) => x.alle) && (
                <div className="suche-mehr leise">… und {g.mehr} weitere – Suchtext genauer fassen</div>)}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
