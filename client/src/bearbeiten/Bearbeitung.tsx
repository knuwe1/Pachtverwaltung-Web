// Bearbeiten im Seitenbereich (#302; Konzept Kap. 7 und 11): gemeinsamer Rahmen für alle Formulare.
// - nur geänderte Felder werden gesendet, mit Version und Stand beim Laden („basis“)
// - Entwurf je Person automatisch gespeichert (Einstellung entwurf.…), beim nächsten Öffnen wiederherstellbar
// - „wird gerade bearbeitet“ alle 30 s gemeldet, beim Schließen abgemeldet
// - Begründung: optional jederzeit, Pflicht, wenn der Server sie verlangt (Aktionskatalog)
// - Konflikt: Ihre Änderung und aktueller Stand je Feld nebeneinander, je Feld wählen
// - Fehler am Feld mit Fehlerübersicht, Rückfrage beim Verlassen mit ungespeicherten Änderungen (#359)
import { useEffect, useMemo, useRef, useState, type FormEvent, type ReactNode } from 'react';
import { api, token } from '../anmeldung';
import { zeitpunkt } from '../format';
import { useUngespeichert, verwerfenErlaubt } from '../ungespeichert';
import { BegruendungFehler, KonfliktFehler, schreiben, type KonfliktFeld, type Werte } from './schreiben';
import { Fehleruebersicht, MitFeldfehlern, useFeldfehler, useFeldpruefung, type Pruefergebnis } from './feldfehler';
import { Bearbeiten, Schliessen } from '../symbole';
import { PflichtHinweis } from './pflicht';

type Entwurf = { version: string; werte: Werte; gespeichert: string };

export type Feldbeschreibung = { name: string; titel: string };

type Props = {
  mandant: string;
  /** Objekt für „wird gerade bearbeitet“, z. B. { art: 'PAECHTER', schluessel: '17' } */
  objekt: { art: string; schluessel: string };
  titel: string;
  /** Stand beim Laden und seine Version */
  ausgang: Werte;
  version: string;
  felder: Feldbeschreibung[];
  /** Ziel des Speicherns (PATCH) */
  pfad: string;
  /** Felder des Formulars; `werte` und `setze` kommen vom Rahmen */
  children: (werte: Werte, setze: (feld: string, wert: unknown) => void) => ReactNode;
  /** Prüfung vor dem Speichern: Fehler je Feld (oder ein Text); leer = in Ordnung */
  pruefen?: (werte: Werte) => Pruefergebnis;
  gespeichert: (antwort: unknown) => void;
  abbrechen: () => void;
};

const leer = (w: unknown) => w === null || w === undefined || (typeof w === 'string' && w.trim() === '');
const gleich = (a: unknown, b: unknown) => (leer(a) && leer(b)) || String(a ?? '').trim() === String(b ?? '').trim();
const anzeige = (w: unknown) => (leer(w) ? '–' : String(w));

export function Bearbeitung({ mandant, objekt, titel, ausgang, version, felder, pfad, children, pruefen,
  gespeichert, abbrechen }: Props) {
  const entwurfSchluessel = `entwurf.${objekt.art.toLowerCase()}.${objekt.schluessel}`.replace(/[^a-z0-9_.-]/g, '-');
  const [basis, setBasis] = useState<Werte>(ausgang);
  const [stand, setStand] = useState(version);
  const [werte, setWerte] = useState<Werte>(ausgang);
  const [grund, setGrund] = useState('');
  const [grundPflicht, setGrundPflicht] = useState('');
  const [konflikt, setKonflikt] = useState<KonfliktFehler | null>(null);
  const [wahl, setWahl] = useState<Record<string, 'meins' | 'aktuell'>>({});
  const [entwurf, setEntwurf] = useState<Entwurf | null>(null);
  const [fehler, setFehler] = useState('');
  const [laeuft, setLaeuft] = useState(false);
  const erstesFeld = useRef<HTMLDivElement>(null);
  const geaendert = useMemo(() => felder.filter((f) => !gleich(werte[f.name], basis[f.name])).map((f) => f.name),
    [werte, basis, felder]);
  const pruefung = useFeldpruefung(pruefen, werte);
  const freigeben = useUngespeichert(geaendert.length > 0);
  const schliessen = () => {
    if (!verwerfenErlaubt(geaendert.length > 0)) return;
    freigeben();
    entwurfVerwerfen();
    abbrechen();
  };

  // Entwurf vom letzten Mal?
  useEffect(() => {
    api<{ wert: Entwurf | null }>(mandant, `/einstellungen/${entwurfSchluessel}`)
      .then((r) => r.wert && setEntwurf(r.wert)).catch(() => undefined);
    erstesFeld.current?.querySelector<HTMLElement>('input, select, textarea')?.focus();
  }, [mandant, entwurfSchluessel]);

  // Entwurf automatisch speichern (kurz nach dem Tippen)
  useEffect(() => {
    if (!geaendert.length) return;
    const t = window.setTimeout(() => {
      const wert: Entwurf = { version: stand, werte, gespeichert: new Date().toISOString() };
      api(mandant, `/einstellungen/${entwurfSchluessel}`, { method: 'PUT', body: JSON.stringify({ wert }) })
        .catch(() => undefined);
    }, 800);
    return () => window.clearTimeout(t);
  }, [werte, geaendert.length, mandant, entwurfSchluessel, stand]);

  // „wird gerade bearbeitet“ melden
  useEffect(() => {
    const melden = (aktiv: boolean) => api(mandant, '/bearbeitung', { method: 'POST',
      body: JSON.stringify({ objekt_art: objekt.art, schluessel: objekt.schluessel, aktiv }) }).catch(() => undefined);
    melden(true);
    const t = window.setInterval(() => melden(true), 30000);
    const abmelden = () => {  // auch beim Schließen des Fensters
      token(mandant).then((tk) => fetch(`/api/m/${mandant}/bearbeitung`, { method: 'POST', keepalive: true,
        headers: { Authorization: `Bearer ${tk}`, 'Content-Type': 'application/json' },
        body: JSON.stringify({ objekt_art: objekt.art, schluessel: objekt.schluessel, aktiv: false }) }))
        .catch(() => undefined);
    };
    window.addEventListener('pagehide', abmelden);
    return () => { window.clearInterval(t); window.removeEventListener('pagehide', abmelden); melden(false); };
  }, [mandant, objekt.art, objekt.schluessel]);

  const entwurfVerwerfen = () => api(mandant, `/einstellungen/${entwurfSchluessel}`, { method: 'DELETE' })
    .catch(() => undefined);
  const setze = (feld: string, wert: unknown) => setWerte((w) => ({ ...w, [feld]: wert }));

  const senden = async (aenderungen: Werte, mitBasis: Werte, mitVersion: string) => {
    setLaeuft(true);
    setFehler('');
    try {
      const antwort = await schreiben(mandant, pfad, 'PATCH', { version: mitVersion, aenderungen, basis: mitBasis },
        { grund });
      await entwurfVerwerfen();
      freigeben();
      gespeichert(antwort);
    } catch (e) {
      if (e instanceof KonfliktFehler) {
        setKonflikt(e);
        setWahl(Object.fromEntries(e.konflikte.map((k) => [k.feld, 'meins'])));
      } else if (e instanceof BegruendungFehler) {
        setGrundPflicht(e.message);
        window.setTimeout(() => document.getElementById('begruendung')?.focus());
      } else {
        setFehler((e as Error).message);
      }
    } finally {
      setLaeuft(false);
    }
  };

  const speichern = (ev: FormEvent) => {
    ev.preventDefault();
    setFehler('');
    if (!pruefung.pruefe()) return;
    if (grundPflicht && !grund.trim()) { setFehler('Bitte eine Begründung angeben.'); return; }
    if (!geaendert.length) { entwurfVerwerfen(); abbrechen(); return; }
    senden(Object.fromEntries(geaendert.map((f) => [f, werte[f]])), Object.fromEntries(geaendert.map((f) => [f, basis[f]])),
      stand);
  };

  // Konfliktansicht: je Feld meins oder aktueller Stand; danach mit neuer Version erneut senden
  const konfliktLoesen = () => {
    if (!konflikt) return;
    const aktuell = konflikt.aktuell;
    const neueWerte = { ...werte };
    konflikt.konflikte.forEach((k) => { if (wahl[k.feld] === 'aktuell') neueWerte[k.feld] = k.aktuell; });
    const neueBasis = { ...basis, ...Object.fromEntries(felder.map((f) => [f.name, aktuell[f.name]])) };
    setBasis(neueBasis);
    setWerte(neueWerte);
    setStand(konflikt.version);
    setKonflikt(null);
    const rest = felder.map((f) => f.name).filter((f) => !gleich(neueWerte[f], neueBasis[f]));
    if (!rest.length) { entwurfVerwerfen(); freigeben(); gespeichert(null); return; }
    senden(Object.fromEntries(rest.map((f) => [f, neueWerte[f]])), Object.fromEntries(rest.map((f) => [f, neueBasis[f]])),
      konflikt.version);
  };
  const titelVon = (feld: string) => felder.find((f) => f.name === feld)?.titel ?? feld;

  return (
    <section className="detail bearbeitung" aria-label={titel}>
      <div className="detail-kopf">
        <div><h2>{titel}</h2><p className="leise">Bearbeiten · nur geänderte Angaben werden gespeichert</p></div>
        <button type="button" className="leise-knopf" onClick={schliessen} aria-label="Bearbeiten abbrechen"><Schliessen /></button>
      </div>
      <PflichtHinweis />
      {entwurf && (
        <div className="hinweise entwurf" role="status">
          Es gibt einen nicht gespeicherten Entwurf vom {zeitpunkt(entwurf.gespeichert)}.{' '}
          <button type="button" className="leise-knopf klein" onClick={() => { setWerte({ ...werte, ...entwurf.werte });
            setEntwurf(null); }}>Wiederherstellen</button>{' '}
          <button type="button" className="leise-knopf klein" onClick={() => { entwurfVerwerfen(); setEntwurf(null); }}>
            Verwerfen</button>
        </div>
      )}
      {konflikt ? (
        <div className="konflikt" role="alertdialog" aria-labelledby="konflikt-titel">
          <h3 id="konflikt-titel">Inzwischen geändert</h3>
          <p>Jemand anderes hat diese Angaben geändert, während Sie bearbeitet haben. Bitte je Feld wählen:</p>
          <table className="tabelle statisch">
            <thead><tr><th scope="col">Angabe</th><th scope="col">Ihre Änderung</th><th scope="col">Aktueller Stand</th></tr></thead>
            <tbody>{konflikt.konflikte.map((k: KonfliktFeld) => (
              <tr key={k.feld}><th scope="row">{titelVon(k.feld)}</th>
                <td><label><input type="radio" name={`wahl-${k.feld}`} checked={wahl[k.feld] === 'meins'}
                  onChange={() => setWahl({ ...wahl, [k.feld]: 'meins' })} /> {anzeige(k.ihr_wert)}</label></td>
                <td><label><input type="radio" name={`wahl-${k.feld}`} checked={wahl[k.feld] === 'aktuell'}
                  onChange={() => setWahl({ ...wahl, [k.feld]: 'aktuell' })} /> {anzeige(k.aktuell)}</label></td></tr>))}</tbody>
          </table>
          <div className="knoepfe">
            <button type="button" className="haupt-knopf" onClick={konfliktLoesen} disabled={laeuft}>Übernehmen und speichern</button>
            <button type="button" className="leise-knopf" onClick={() => setKonflikt(null)}>Zurück zum Formular</button>
          </div>
        </div>
      ) : (
        <form onSubmit={speichern} noValidate>
          <Fehleruebersicht fehler={pruefung.fehler} verweis={pruefung.uebersicht} />
          <MitFeldfehlern fehler={pruefung.fehler}>
            <div ref={erstesFeld} className="formular">{children(werte, setze)}</div>
          </MitFeldfehlern>
          <div className={`begruendung${grundPflicht ? ' pflicht' : ''}`}>
            <label htmlFor="begruendung">Begründung{grundPflicht ? ' (vorgeschrieben)' : ' (optional)'}</label>
            {grundPflicht && <p className="hinweis" id="begruendung-hinweis">{grundPflicht}</p>}
            <textarea id="begruendung" rows={2} value={grund} onChange={(e) => setGrund(e.target.value)}
              aria-required={Boolean(grundPflicht)} aria-describedby={grundPflicht ? 'begruendung-hinweis' : undefined}
              placeholder="z. B. „Schreiben des Pächters vom …“" />
          </div>
          {fehler && <p className="warnung" role="alert">{fehler}</p>}
          <div className="knoepfe">
            <button type="submit" className="haupt-knopf" disabled={laeuft}>
              {laeuft ? 'Speichert …' : geaendert.length ? `Speichern (${geaendert.length})` : 'Schließen'}</button>
            <button type="button" className="leise-knopf" onClick={schliessen}>Abbrechen</button>
          </div>
        </form>
      )}
    </section>
  );
}

/** Ein Textfeld mit Beschriftung für Formulare im Rahmen. */
export function Feld({ name, titel, werte, setze, pflicht, typ = 'text', autoComplete, breit, vorschlaege }: {
  name: string; titel: string; werte: Werte; setze: (f: string, w: unknown) => void; pflicht?: boolean;
  typ?: string; autoComplete?: string; breit?: boolean; vorschlaege?: string[] }) {
  const id = `feld-${name}`;
  const f = useFeldfehler(name);
  return (
    <div className={`feld${breit ? ' breit' : ''}`}>
      <label htmlFor={id}>{titel}{pflicht ? ' *' : ''}</label>
      <input id={id} type={typ} value={String(werte[name] ?? '')} onChange={(e) => setze(name, e.target.value)}
        required={pflicht} aria-required={pflicht} autoComplete={autoComplete ?? 'off'} {...f.attribute}
        list={vorschlaege?.length ? `${id}-vorschlaege` : undefined} />
      {vorschlaege && vorschlaege.length > 0 && (
        <datalist id={`${id}-vorschlaege`}>{vorschlaege.map((v) => <option key={v} value={v} />)}</datalist>)}
      {f.meldung}
    </div>
  );
}

/** Hinweis „X bearbeitet gerade …“ (nur Information, keine Sperre). */
export function BearbeiterHinweis({ namen, was }: { namen: string[]; was: string }) {
  if (!namen.length) return null;
  return <p className="bearbeiter-hinweis" role="status"><Bearbeiten /> {namen.join(', ')} {namen.length > 1 ? 'bearbeiten' : 'bearbeitet'} gerade {was}.</p>;
}

/** Auswahl (select) mit Beschriftung. */
export function Auswahl({ name, titel, werte, setze, optionen, pflicht, breit, zahl }: {
  name: string; titel: string; werte: Werte; setze: (f: string, w: unknown) => void;
  optionen: { code: string | number; titel: string }[]; pflicht?: boolean; breit?: boolean; zahl?: boolean }) {
  const id = `feld-${name}`;
  const f = useFeldfehler(name);
  return (
    <div className={`feld${breit ? ' breit' : ''}`}>
      <label htmlFor={id}>{titel}{pflicht ? ' *' : ''}</label>
      <select id={id} value={String(werte[name] ?? '')} required={pflicht} aria-required={pflicht} {...f.attribute}
        onChange={(e) => setze(name, e.target.value === '' ? null : zahl ? Number(e.target.value) : e.target.value)}>
        {!pflicht && <option value="">–</option>}
        {pflicht && werte[name] == null && <option value="">bitte wählen</option>}
        {optionen.map((o) => <option key={o.code} value={String(o.code)}>{o.titel}</option>)}
      </select>
      {f.meldung}
    </div>
  );
}

/** Datum (leer erlaubt, z. B. „unbefristet“) bzw. Zahl mit Beschriftung und optionalem Hinweis. */
export function Eingabe({ name, titel, werte, setze, typ, pflicht, hinweis, min, max, schritt }: {
  name: string; titel: string; werte: Werte; setze: (f: string, w: unknown) => void; typ: 'date' | 'number';
  pflicht?: boolean; hinweis?: string; min?: number; max?: number; schritt?: string }) {
  const id = `feld-${name}`;
  const w = werte[name];
  const f = useFeldfehler(name, hinweis ? `${id}-hinweis` : undefined);
  return (
    <div className="feld">
      <label htmlFor={id}>{titel}{pflicht ? ' *' : ''}</label>
      <input id={id} type={typ} value={w === null || w === undefined ? '' : String(w).slice(0, typ === 'date' ? 10 : undefined)}
        min={min} max={max} step={schritt} required={pflicht} aria-required={pflicht} {...f.attribute}
        onChange={(e) => setze(name, e.target.value === '' ? null : typ === 'number' ? Number(e.target.value) : e.target.value)} />
      {hinweis && <span id={`${id}-hinweis`} className="feld-hinweis">{hinweis}</span>}
      {f.meldung}
    </div>
  );
}

/** Mehrzeiliger Text über die ganze Breite. */
export function Textbereich({ name, titel, werte, setze, zeilen = 4 }: {
  name: string; titel: string; werte: Werte; setze: (f: string, w: unknown) => void; zeilen?: number }) {
  const id = `feld-${name}`;
  const f = useFeldfehler(name);
  return (
    <div className="feld ganz">
      <label htmlFor={id}>{titel}</label>
      <textarea id={id} rows={zeilen} value={String(werte[name] ?? '')} onChange={(e) => setze(name, e.target.value)}
        {...f.attribute} />
      {f.meldung}
    </div>
  );
}
