// Bereich „Pächter“ (Phase 1.4, #286): Liste und Detail nebeneinander wie bei den Verträgen, nur lesen.
// Adresse: /{mandant}/paechter[/{id}]. Bankverbindung nur mit dem Recht „bankverbindung_sehen“ (liefert der Server).
import { useAnsicht } from '../ansicht';
import { PaechterPaket } from './PaechterPaket';
import { useEffect, useMemo, useState, type ReactNode } from 'react';
import { api } from '../anmeldung';
import { betrag, datum, zahl } from '../format';
import { STATUS_TEXT } from '../vertraege/VertraegeBereich';
import { AkteAufklappbar } from '../vorgang/AkteAufklappbar';
import type { ObjektArt } from '../vorgang/VorgangAkte';
import { betrifft, useBearbeiter, useLive, wer } from '../live';
import { BearbeiterHinweis, Bearbeitung, Feld } from '../bearbeiten/Bearbeitung';
import { NeuerPaechter, PaechterEntfernen, type Entfernen } from './PaechterPflege';
import { Doubletten } from './Doubletten';
import { LISTENSUCHE, aufgabeObjekteMerken, listenSucheAbholen } from '../uebergabe';
import { LiveHinweis } from '../LiveHinweis';
import { Laedt } from '../zustand';
import { Absteigend, Aufsteigend, Schliessen } from '../symbole';
import { useDetailFokus } from '../fokus';
import { ZeilenLink, adresse } from '../zeilenlink';

type Paechter = {
  id: number; partei_nr: string; name: string; rolle: string; anrede: string | null; nachname_oder_firma: string;
  vorname: string | null; betriebsnummer_lw: string | null; strasse_hausnr: string | null; plz: string | null;
  ort: string | null; telefon: string | null; email: string | null; iban?: string | null;
  kassenzeichen_hkr?: string | null; aktiv: boolean; vertraege_anzahl: number; bankverbindung_sichtbar: boolean;
};
type VertragKurz = { id: number; vertragsnummer: string; status: string; pachtbeginn: string | null;
  pachtende: string | null; gesamt_flaeche_ha: number | null; jahrespacht_eur: number | null; anzahl_lose: number };
type Kennzahl = { code: string; bezeichnung: string; flaeche_ha: number; anteil_prozent: number };
type Detail = Paechter & { version: string; vertraege: VertragKurz[]; kennzahlen: Kennzahl[];
  summen: { flaeche_ha: number; jahrespacht_eur: number; vertraege_aktiv: number } };
type Seite = { eintraege: Paechter[]; gesamt: number; seite: number; seiten: number; ungefiltert: number };
type Auswahl = { filter: { code: string; titel: string }[] };

type Spalte = { id: string; titel: string; wert: (p: Paechter) => ReactNode; rechts?: boolean };
const SPALTEN: Spalte[] = [
  { id: 'name', titel: 'Name', wert: (p) => <>{p.name}{!p.aktiv && <span className="leise"> (inaktiv)</span>}</> },
  { id: 'partei_nr', titel: 'Nr.', wert: (p) => p.partei_nr },
  { id: 'ort', titel: 'Ort', wert: (p) => [p.plz, p.ort].filter(Boolean).join(' ') },
  { id: 'vertraege_anzahl', titel: 'Verträge', rechts: true, wert: (p) => p.vertraege_anzahl },
];

type Props = { mandant: string; rest: string[]; navigiere: (rest: string[]) => void;
  zuVertrag: (nummer: string) => void; oeffneObjekt?: (art: ObjektArt, schluessel: string, bezeichnung: string) => void;
  rechte: string[]; ich: string; neueAufgabe?: () => void };

const FELDER = [
  { name: 'anrede', titel: 'Anrede' }, { name: 'nachname_oder_firma', titel: 'Name bzw. Firma' },
  { name: 'vorname', titel: 'Vorname' }, { name: 'strasse_hausnr', titel: 'Straße und Hausnummer' },
  { name: 'plz', titel: 'PLZ' }, { name: 'ort', titel: 'Ort' }, { name: 'telefon', titel: 'Telefon' },
  { name: 'email', titel: 'E-Mail' }, { name: 'betriebsnummer_lw', titel: 'Betriebsnummer' },
];
const BANK = [{ name: 'iban', titel: 'IBAN' }, { name: 'kassenzeichen_hkr', titel: 'Kassenzeichen' }];

export function PaechterBereich(props: Props) {
  // Pächter-Paket (#371): /{mandant}/paechter/paket[/{id,id…}]
  if (props.rest[0] === 'paket' && props.rechte.includes('personendaten_exportieren')) {
    return <PaechterPaket mandant={props.mandant} zurueck={() => props.navigiere([])}
      vorauswahl={(props.rest[1] ?? '').split(',').map(Number).filter(Boolean)} />;
  }
  return <PaechterListe {...props} />;
}

function PaechterListe({ mandant, rest, navigiere, zuVertrag, oeffneObjekt, rechte, ich, neueAufgabe }: Props) {
  const neu = rest[0] === 'neu';
  const doubletten = rest[0] === 'doubletten';
  const gewaehlt = rest[0] && !neu && !doubletten ? Number(rest[0]) : null;
  const darfBearbeiten = rechte.includes('bearbeiten');
  const [markiert, setMarkiert] = useState<Set<number>>(new Set());
  const [entfernen, setEntfernen] = useState<{ aktion: Entfernen; ids: number[] } | null>(null);
  const [meldung, setMeldung] = useState('');
  const [suche, setSuche] = useState('');
  const [gesucht, setGesucht] = useState('');
  const [filter, setFilter] = useState('aktiv');
  const ansicht = useAnsicht(mandant);  // persönliche Ansicht, wie in der Karte (#372)
  const [sortierung, setSortierung] = useState('name');
  const [seite, setSeite] = useState(1);
  const [daten, setDaten] = useState<Seite | null>(null);
  const [auswahl, setAuswahl] = useState<Auswahl | null>(null);
  const [laedt, setLaedt] = useState(false);
  const [fehler, setFehler] = useState('');
  const [stand, setStand] = useState(0);
  useLive((e) => { if (betrifft(e, 'PAECHTER') || betrifft(e, 'VERTRAG')) setStand((s) => s + 1); });

  // Suchtext aus der globalen Suche übernehmen („Alle Treffer anzeigen“, #361)
  useEffect(() => {
    const holen = () => {
      const t = listenSucheAbholen('paechter');
      if (t !== null) { setSuche(t); setGesucht(t); setSeite(1); }
    };
    holen();
    window.addEventListener(LISTENSUCHE, holen);
    return () => window.removeEventListener(LISTENSUCHE, holen);
  }, []);
  useEffect(() => {
    api<Auswahl>(mandant, '/paechter-filter').then(setAuswahl).catch(() => undefined);
  }, [mandant]);

  useEffect(() => {
    const t = window.setTimeout(() => { setGesucht(suche.trim()); setSeite(1); }, 300);
    return () => window.clearTimeout(t);
  }, [suche]);

  useEffect(() => {
    if (!ansicht.geladen) return;
    const p = new URLSearchParams({ suche: gesucht, filter, sortierung, seite: String(seite), groesse: '50',
      ...(ansicht.meine ? { ansicht: String(ansicht.meine) } : {}) });
    setLaedt(true);
    api<Seite>(mandant, `/paechter?${p}`)
      .then((d) => { setDaten(d); setFehler(''); })
      .catch((e: Error) => setFehler(e.message))
      .finally(() => setLaedt(false));
  }, [mandant, gesucht, filter, sortierung, seite, stand, ansicht.geladen, ansicht.meine]);

  const sortiere = (id: string) => { setSortierung((alt) => (alt === id ? `-${id}` : id)); setSeite(1); };
  const oeffne = (p: Paechter) => navigiere([String(p.id)]);
  const titel = useMemo(() => auswahl?.filter.find((f) => f.code === filter)?.titel ?? 'Pächter', [auswahl, filter]);
  const markieren = (id: number, an: boolean) => setMarkiert((m) => { const n = new Set(m); if (an) n.add(id); else n.delete(id); return n; });
  const alleMarkiert = Boolean(daten?.eintraege.length) && daten!.eintraege.every((p) => markiert.has(p.id));
  const starteEntfernen = (aktion: Entfernen, ids: number[]) => { setMeldung(''); setEntfernen({ aktion, ids }); };
  const rechts = neu || entfernen || gewaehlt;

  if (doubletten && darfBearbeiten) {
    return <Doubletten mandant={mandant} paar={rest[1]} darfLoeschen={rechte.includes('endgueltig_loeschen')}
      waehle={(paar) => navigiere(paar ? ['doubletten', paar] : ['doubletten'])} zurueck={() => navigiere([])}
      oeffne={(id) => navigiere([String(id)])} />;
  }

  return (
    <div className={`liste-detail${rechts ? ' mit-detail' : ''}`}>
      <section className="liste" aria-label="Pächterliste">
        <div className="liste-kopf">
          <h1>Pächter</h1>
          <div className="werkzeuge">
            <input type="search" value={suche} onChange={(e) => setSuche(e.target.value)}
              placeholder="Suchen: Name, Nummer, Ort, Betriebsnummer …" aria-label="Pächter durchsuchen" />
            <select aria-label="Filter" value={filter} onChange={(e) => { setFilter(e.target.value); setSeite(1); }}>
              {(auswahl?.filter ?? [{ code: 'aktiv', titel: 'aktive Pächter' }]).map((f) => (
                <option key={f.code} value={f.code}>{f.titel}</option>))}
            </select>
            {ansicht.ansichten.length > 0 && (
              <select aria-label="Ansicht" value={ansicht.meine ?? ''}
                onChange={(e) => { ansicht.waehlen(e.target.value ? Number(e.target.value) : null); setSeite(1); }}>
                <option value="">Ansicht: alle</option>
                {ansicht.ansichten.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
              </select>)}
            {darfBearbeiten && <button className="leise-knopf" onClick={() => { setEntfernen(null); navigiere(['neu']); }}>
              Neuer Pächter</button>}
            {darfBearbeiten && <button className="leise-knopf" onClick={() => navigiere(['doubletten'])}>Doubletten</button>}
            {rechte.includes('personendaten_exportieren') && (
              <button className="leise-knopf" onClick={() => navigiere(['paket'])}>Pächter-Paket …</button>)}
          </div>
          {markiert.size > 0 && (
            <div className="auswahlleiste" role="toolbar" aria-label="Aktionen für die Auswahl">
              <span>{markiert.size} gewählt</span>
              <button className="leise-knopf" onClick={() => starteEntfernen('deaktivieren', [...markiert])}>Deaktivieren</button>
              <button className="leise-knopf" onClick={() => starteEntfernen('reaktivieren', [...markiert])}>Reaktivieren</button>
              {rechte.includes('endgueltig_loeschen') && (
                <button className="leise-knopf" onClick={() => starteEntfernen('loeschen', [...markiert])}>Löschen</button>)}
              {neueAufgabe && (
                <button className="leise-knopf" onClick={() => {
                  aufgabeObjekteMerken({ art: 'PAECHTER', ids: [...markiert], text: `${markiert.size} Pächter aus der Auswahl` });
                  neueAufgabe();
                }}>Aufgabe für Auswahl …</button>)}
              {rechte.includes('personendaten_exportieren') && (
                <button className="leise-knopf" onClick={() => navigiere(['paket', [...markiert].join(',')])}>
                  Pächter-Paket …</button>)}
              <button className="leise-knopf" onClick={() => setMarkiert(new Set())}>Auswahl aufheben</button>
            </div>
          )}
          {meldung && <p className="erfolg" role="status">{meldung}</p>}
          <p className="leise" aria-live="polite">
            {daten ? `${daten.gesamt} ${titel} (von ${daten.ungefiltert} insgesamt)` : ''}{laedt ? ' · lädt …' : ''}</p>
          {fehler && <p className="warnung" role="alert">{fehler}</p>}
        </div>
        <div className="tabelle-rahmen">
          <table className="tabelle">
            <thead>
              <tr>{darfBearbeiten && (
                <th className="auswahl-spalte"><input type="checkbox" aria-label="Alle auf dieser Seite wählen"
                  checked={alleMarkiert} onChange={(e) => daten?.eintraege.forEach((p) => markieren(p.id, e.target.checked))} /></th>)}
                {SPALTEN.map((s) => {
                const richtung = sortierung === s.id ? 'ascending' : sortierung === `-${s.id}` ? 'descending' : undefined;
                return (
                  <th key={s.id} className={s.rechts ? 'rechts' : ''} aria-sort={richtung ?? 'none'}>
                    <button className="spaltenkopf" onClick={() => sortiere(s.id)}>
                      {s.titel}{richtung === 'ascending' ? <Aufsteigend /> : richtung === 'descending' ? <Absteigend /> : null}</button>
                  </th>);
              })}</tr>
            </thead>
            <tbody>
              {daten?.eintraege.map((p) => (
                <tr key={p.id} aria-current={p.id === gewaehlt ? 'true' : undefined}
                  className={p.id === gewaehlt ? 'gewaehlt' : ''} onClick={() => oeffne(p)}>
                  {darfBearbeiten && (
                    <td className="auswahl-spalte" onClick={(e) => e.stopPropagation()}>
                      <input type="checkbox" aria-label={`${p.name} wählen`} checked={markiert.has(p.id)}
                        onChange={(e) => markieren(p.id, e.target.checked)} onKeyDown={(e) => e.stopPropagation()} /></td>)}
                  {SPALTEN.map((s, i) => <td key={s.id} className={s.rechts ? 'rechts' : ''}>{i === 0
                    ? <ZeilenLink href={adresse(mandant, 'paechter', String(p.id))} oeffne={() => oeffne(p)}>{s.wert(p)}</ZeilenLink>
                    : s.wert(p)}</td>)}
                </tr>
              ))}
              {daten && !daten.eintraege.length && (
                <tr><td colSpan={SPALTEN.length + (darfBearbeiten ? 1 : 0)} className="leise">Keine Pächter gefunden.</td></tr>)}
            </tbody>
          </table>
        </div>
        {daten && daten.seiten > 1 && (
          <nav className="seiten" aria-label="Seiten">
            <button className="leise-knopf" disabled={seite <= 1} onClick={() => setSeite(seite - 1)}>Zurück</button>
            <span>Seite {daten.seite} von {daten.seiten}</span>
            <button className="leise-knopf" disabled={seite >= daten.seiten} onClick={() => setSeite(seite + 1)}>Weiter</button>
          </nav>
        )}
      </section>
      {entfernen ? (
        <PaechterEntfernen key={`${entfernen.aktion}-${entfernen.ids.join(',')}`} mandant={mandant}
          aktion={entfernen.aktion} ids={entfernen.ids} abbrechen={() => setEntfernen(null)}
          fertig={(text) => {
            setMeldung(text); setEntfernen(null); setMarkiert(new Set()); setStand((x) => x + 1);
            if (entfernen.aktion === 'loeschen' && gewaehlt && entfernen.ids.includes(gewaehlt)) navigiere([]);
          }} />
      ) : neu && darfBearbeiten ? (
        <NeuerPaechter mandant={mandant} bank={rechte.includes('bankverbindung_sehen')} abbrechen={() => navigiere([])}
          oeffne={(id) => navigiere([String(id)])}
          angelegt={(id) => { setMeldung('Pächter angelegt.'); setStand((x) => x + 1); navigiere([String(id)]); }} />
      ) : gewaehlt ? (
        <PaechterDetail key={gewaehlt} mandant={mandant} id={gewaehlt} schliessen={() => navigiere([])}
          zuVertrag={zuVertrag} oeffneObjekt={oeffneObjekt} ich={ich}
          bearbeiten={rest[1] === 'bearbeiten' && darfBearbeiten} darfBearbeiten={darfBearbeiten}
          darfLoeschen={rechte.includes('endgueltig_loeschen')}
          entfernen={(aktion) => starteEntfernen(aktion, [gewaehlt])}
          setzeBearbeiten={(an) => navigiere(an ? [String(gewaehlt), 'bearbeiten'] : [String(gewaehlt)])} />
      ) : null}
    </div>
  );
}

function PaechterDetail({ mandant, id, schliessen, zuVertrag, oeffneObjekt, ich, bearbeiten, darfBearbeiten,
  darfLoeschen, entfernen, setzeBearbeiten }: { mandant: string; id: number; schliessen: () => void;
  zuVertrag: (nummer: string) => void; oeffneObjekt?: (art: ObjektArt, schluessel: string, bezeichnung: string) => void;
  ich: string; bearbeiten: boolean; darfBearbeiten: boolean; darfLoeschen: boolean;
  entfernen: (aktion: Entfernen) => void; setzeBearbeiten: (an: boolean) => void }) {
  const [p, setP] = useState<Detail | null>(null);
  const titel = useDetailFokus(p?.id);
  const [fehler, setFehler] = useState('');
  const [stand, setStand] = useState(0);
  const [hinweis, setHinweis] = useState('');
  useLive((e) => {
    // eigene Angaben oder einer seiner Verträge (Kennzahlen, Liste) geändert
    if (betrifft(e, 'PAECHTER', String(id)) || (p && p.vertraege.some((v) => betrifft(e, 'VERTRAG', String(v.id))))) {
      setStand((s) => s + 1);
      setHinweis(wer(e));
    }
  });

  useEffect(() => {
    api<Detail>(mandant, `/paechter/${id}`).then(setP).catch((e: Error) => setFehler(e.message));
  }, [mandant, id, stand]);

  const andere = useBearbeiter('PAECHTER', String(id), ich);

  if (fehler) return <section className="detail"><p className="warnung" role="alert">{fehler}</p></section>;
  if (!p) return <section className="detail"><Laedt /></section>;

  if (bearbeiten) {
    const felder = p.bankverbindung_sichtbar ? [...FELDER, ...BANK] : FELDER;
    return (
      <>
        <BearbeiterHinweis namen={andere} was="diesen Pächter" />
        <Bearbeitung mandant={mandant} objekt={{ art: 'PAECHTER', schluessel: String(id) }} titel={p.name}
          ausgang={Object.fromEntries(felder.map((f) => [f.name, (p as Record<string, unknown>)[f.name] ?? null]))}
          version={p.version} felder={felder} pfad={`/paechter/${id}`}
          pruefen={(w) => ({ nachname_oder_firma: String(w.nachname_oder_firma ?? '').trim() ? '' : 'Bitte Name bzw. Firma angeben.' })}
          gespeichert={() => { setStand((s) => s + 1); setzeBearbeiten(false); }}
          abbrechen={() => setzeBearbeiten(false)}>
          {(w, setze) => (
            <>
              <Feld name="anrede" titel="Anrede" werte={w} setze={setze} />
              <Feld name="nachname_oder_firma" titel="Name bzw. Firma" werte={w} setze={setze} pflicht breit />
              <Feld name="vorname" titel="Vorname" werte={w} setze={setze} />
              <Feld name="strasse_hausnr" titel="Straße und Hausnummer" werte={w} setze={setze} breit />
              <Feld name="plz" titel="PLZ" werte={w} setze={setze} />
              <Feld name="ort" titel="Ort" werte={w} setze={setze} />
              <Feld name="telefon" titel="Telefon" werte={w} setze={setze} typ="tel" />
              <Feld name="email" titel="E-Mail" werte={w} setze={setze} typ="email" />
              <Feld name="betriebsnummer_lw" titel="Betriebsnummer" werte={w} setze={setze} />
              {p.bankverbindung_sichtbar && <>
                <Feld name="iban" titel="IBAN" werte={w} setze={setze} breit />
                <Feld name="kassenzeichen_hkr" titel="Kassenzeichen" werte={w} setze={setze} />
              </>}
            </>
          )}
        </Bearbeitung>
      </>
    );
  }

  return (
    <section className="detail" aria-label={`Pächter ${p.name}`}>
      <div className="detail-kopf">
        <div>
          <h2 ref={titel} tabIndex={-1}>{p.name}</h2>
          <p className="leise">{p.partei_nr}{p.aktiv ? '' : ' · inaktiv'}</p>
          <LiveHinweis text={hinweis} stand={stand} />
          <BearbeiterHinweis namen={andere} was="diesen Pächter" />
        </div>
        <div className="detail-aktionen">
          {darfBearbeiten && <button className="leise-knopf" onClick={() => setzeBearbeiten(true)}>Bearbeiten</button>}
          {darfBearbeiten && !p.vertraege_anzahl && (p.aktiv
            ? <button className="leise-knopf" onClick={() => entfernen('deaktivieren')}>Deaktivieren</button>
            : <button className="leise-knopf" onClick={() => entfernen('reaktivieren')}>Reaktivieren</button>)}
          {darfLoeschen && !p.vertraege_anzahl && (
            <button className="leise-knopf" onClick={() => entfernen('loeschen')}>Löschen</button>)}
          <button className="leise-knopf" onClick={schliessen} aria-label="Detail schließen"><Schliessen /></button>
        </div>
      </div>
      <dl className="felder abstand">
        <dt>Anschrift</dt><dd>{[p.anrede, p.vorname, p.nachname_oder_firma].filter(Boolean).join(' ')}<br />
          {p.strasse_hausnr}{p.strasse_hausnr && <br />}{[p.plz, p.ort].filter(Boolean).join(' ') || '–'}</dd>
        <dt>Telefon</dt><dd>{p.telefon ? <a href={`tel:${p.telefon}`}>{p.telefon}</a> : '–'}</dd>
        <dt>E-Mail</dt><dd>{p.email ? <a href={`mailto:${p.email}`}>{p.email}</a> : '–'}</dd>
        <dt>Betriebsnummer</dt><dd>{p.betriebsnummer_lw || '–'}</dd>
        {p.bankverbindung_sichtbar ? (
          <><dt>IBAN</dt><dd>{p.iban || '–'}</dd><dt>Kassenzeichen</dt><dd>{p.kassenzeichen_hkr || '–'}</dd></>
        ) : (
          <><dt>Bankverbindung</dt><dd className="leise">für Ihre Rolle nicht sichtbar</dd></>
        )}
      </dl>
      <h3>Kennzahlen</h3>
      <dl className="felder">
        <dt>Aktive Verträge</dt><dd>{p.summen.vertraege_aktiv} von {p.vertraege.length}</dd>
        <dt>Gepachtete Fläche</dt><dd>{zahl(p.summen.flaeche_ha, 4)} ha</dd>
        <dt>Jahrespacht</dt><dd>{betrag(p.summen.jahrespacht_eur) || '–'}</dd>
      </dl>
      {p.kennzahlen.length > 0 && (
        <table className="tabelle klein" aria-label="Fläche nach Nutzungsart">
          <thead><tr><th>Nutzungsart</th><th className="rechts">Fläche (ha)</th></tr></thead>
          <tbody>{p.kennzahlen.map((k) => (
            <tr key={k.code}><td>{k.bezeichnung}</td><td className="rechts">{zahl(k.flaeche_ha, 4)}</td></tr>))}</tbody>
        </table>
      )}
      <h3>Verträge</h3>
      {!p.vertraege.length ? <p className="leise">Keine Verträge.</p> : (
        <table className="tabelle klein verweise" aria-label="Verträge des Pächters">
          <thead><tr><th>Vertrag</th><th>Status</th><th>Laufzeit</th><th className="rechts">Fläche (ha)</th></tr></thead>
          <tbody>{p.vertraege.map((v) => (
            <tr key={v.id} tabIndex={0} onClick={() => zuVertrag(v.vertragsnummer)}
              onKeyDown={(e) => { if (e.key === 'Enter') zuVertrag(v.vertragsnummer); }}>
              <td><span className="verweis">{v.vertragsnummer}</span></td><td>{STATUS_TEXT[v.status] ?? v.status}</td>
              <td>{datum(v.pachtbeginn)} – {datum(v.pachtende) || 'unbefristet'}</td>
              <td className="rechts">{zahl(v.gesamt_flaeche_ha, 2)}</td></tr>))}</tbody>
        </table>
      )}
      <AkteAufklappbar mandant={mandant} objektArt="PAECHTER" schluessel={String(p.id)} oeffne={oeffneObjekt}
        stand={stand} />
    </section>
  );
}
