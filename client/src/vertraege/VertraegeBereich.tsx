// Bereich „Verträge“ (Phase 1.2, #284): Liste und Detail nebeneinander (Bedienkonzept Kap. 11), nur lesen.
// Adresse: /{mandant}/vertraege[/{nummer}[/{reiter}]], …/{nummer}/aufteilen/{gml_id[,…]} (#390), …/neu, …/scan[/{datei_id}] (Vertragsscan, #309),
// …/ordner[/{auftrag}] (Dokumentenordner, #309), …/dokumentpruefung[/{aufgabe}|/vertrag/{nummer}] (#309)
import { useAnsicht } from '../ansicht';
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { api } from '../anmeldung';
import { betrag, datum, zahl } from '../format';
import { VertragDetail } from './VertragDetail';
import { Karte } from '../karte/Karte';
import { LISTENSUCHE, RAUMABFRAGE, kartenkopieMerken, listenSucheAbholen, raumAbfrageAbholen, serieMerken,
  type RaumAbfrage } from '../uebergabe';
import { SerienLageplaene } from './SerienLageplaene';
import { GemeinsameGrenze } from './GemeinsameGrenze';
import type { ObjektArt } from '../vorgang/VorgangAkte';
import { betrifft, useLive } from '../live';
import { NeuerVertrag } from './VertragPflege';
import { Vertragsscan } from './Vertragsscan';
import { Dokumentenordner } from './Dokumentenordner';
import { Dokumentpruefung } from './Dokumentpruefung';
import { VertragstextBearbeiten } from '../vertragstext/Vertragstext';
import { PachtflaecheAnlegen } from './PachtflaecheAnlegen';
import { FlurstueckAufteilen } from '../flurstuecke/FlurstueckAufteilen';
import { PachtflaecheBearbeiten } from './PachtflaecheBearbeiten';
import { PachtflaechenStatus, PachtflaechenVerschmelzen, PachtflaecheUmhaengen, type StatusAktion } from './PachtflaechenAktionen';
import { Absteigend, Aufsteigend, DOKUMENT, Dokument } from '../symbole';
import { FaelligBadge, FortfuehrungBadge, KlonBadge, VertragStatus } from '../badge';
import { ZeilenLink, adresse } from '../zeilenlink';

export type DokumentKurz = { art: string; bezeichnung?: string; symbol?: string; anzahl?: number };
export type Vertrag = {
  id: number; vertragsnummer: string; version: number; vertragsart: string; vertragsart_text?: string; status: string;
  pachtbeginn: string | null; pachtende: string | null; paechter_name: string | null; paechter_nr: string | null;
  paechter_ort: string | null; anzahl_lose: number; gesamt_flaeche_ha: number | null; jahrespacht_eur: number | null;
  aktenzeichen: string | null; dokumente: DokumentKurz[] | null; aufgaben_faellig: number; klon_pruefen: boolean;
  hat_fortfuehrung: boolean; kopiert_aus?: string | null; kuendigungsfrist_monate?: number | null;
  auto_verlaengerung_jahre?: number | null; zahlungsweise?: string | null; besondere_vereinbarungen?: string | null;
  /** Doppelverpachtung und Gliederungsbefunde auf seinen Flurstücken (nur im Detail, #338) */
  flaechenhinweise?: { art: 'doppelt' | 'gliederung'; gml: string; flurstueck_nr: string; text: string }[];
};
type Seite = { eintraege: Vertrag[]; gesamt: number; seite: number; seiten: number; ungefiltert: number };
type Auswahl = { status: string[]; filter: { code: string; titel: string }[] };

export const STATUS_TEXT: Record<string, string> = {
  AKTIV: 'Aktiv', ENTWURF: 'Entwurf', GEKUENDIGT: 'Gekündigt', ABGELAUFEN: 'Abgelaufen', RUHEND: 'Ruhend',
};
type Spalte = { id: string; titel: string; wert: (v: Vertrag) => ReactNode; rechts?: boolean; sortierbar?: boolean };
const SPALTEN: Spalte[] = [
  { id: 'vertragsnummer', titel: 'Vertrag', sortierbar: true, wert: (v) => (
    // Kennzeichen als Badge mit Text (#363, #361): nicht nur Symbol, title oder Farbe
    <span className="mit-badges">{v.vertragsnummer}
      {v.klon_pruefen && <KlonBadge />}
      {v.hat_fortfuehrung && <FortfuehrungBadge />}
      {v.aufgaben_faellig > 0 && <FaelligBadge anzahl={v.aufgaben_faellig} />}</span>) },
  { id: 'paechter_name', titel: 'Pächter', sortierbar: true, wert: (v) => v.paechter_name },
  { id: 'status', titel: 'Status', sortierbar: true, wert: (v) => <VertragStatus status={v.status} /> },
  { id: 'vertragsart', titel: 'Art', sortierbar: true, wert: (v) => v.vertragsart },
  { id: 'pachtbeginn', titel: 'Beginn', sortierbar: true, wert: (v) => datum(v.pachtbeginn) },
  { id: 'pachtende', titel: 'Ende', sortierbar: true, wert: (v) => datum(v.pachtende) || 'unbefristet' },
  { id: 'anzahl_lose', titel: 'Lose', sortierbar: true, rechts: true, wert: (v) => v.anzahl_lose },
  { id: 'gesamt_flaeche_ha', titel: 'Fläche (ha)', sortierbar: true, rechts: true, wert: (v) => zahl(v.gesamt_flaeche_ha, 2) },
  { id: 'jahrespacht_eur', titel: 'Jahrespacht', sortierbar: true, rechts: true, wert: (v) => betrag(v.jahrespacht_eur) },
  { id: 'aktenzeichen', titel: 'Aktenzeichen', sortierbar: true, wert: (v) => v.aktenzeichen },
  { id: 'dokumente', titel: 'Dokumente', wert: (v) => (
    <span className="dok-symbole">{(v.dokumente ?? []).map((d) => {
      const Symbol = DOKUMENT[d.art] ?? Dokument;
      return <span key={d.art} title={d.bezeichnung ?? d.art}><Symbol /><span className="sr-only">{d.bezeichnung ?? d.art} </span></span>;
    })}</span>) },
];
const STANDARD_SPALTEN = ['vertragsnummer', 'paechter_name', 'status', 'pachtende', 'gesamt_flaeche_ha', 'dokumente'];
const EINSTELLUNG = 'vertraege.spalten';
const KARTE_EINSTELLUNG = 'vertraege.karte';

type Props = { mandant: string; rest: string[]; navigiere: (rest: string[], ersetzen?: boolean) => void; rechte: string[];
  oeffneObjekt?: (art: ObjektArt, schluessel: string, bezeichnung: string) => void; ich?: string;
  neueAufgabe?: (vertragsnummer: string) => void;
  /** Kartenkopie der gefilterten Liste (#341); die Auswahl wartet in uebergabe.ts */
  kartenkopie?: () => void;
  /** offene ALKIS-Fortführung eines Loses in der Arbeitsliste öffnen (#370) */
  zuFortfuehrung?: (pachtFlaecheId: number) => void };

export function VertraegeBereich({ mandant, rest, navigiere, rechte, oeffneObjekt, ich, neueAufgabe, kartenkopie,
  zuFortfuehrung }: Props) {
  const scan = rest[0] === 'scan';
  const neu = rest[0] === 'neu' || scan;
  const [nummer, reiter] = [neu ? '' : rest[0] ?? '', rest[1] ?? 'uebersicht'];
  const [suche, setSuche] = useState('');
  const [gesucht, setGesucht] = useState('');
  const [status, setStatus] = useState('');
  const [filter, setFilter] = useState('alle');
  const ansicht = useAnsicht(mandant);  // persönliche Ansicht, wie in der Karte (#372)
  const [raum, setRaum] = useState<RaumAbfrage | null>(null);  // aus der räumlichen Abfrage (#373)
  const [sortierung, setSortierung] = useState('standard');
  const [seite, setSeite] = useState(1);
  const [daten, setDaten] = useState<Seite | null>(null);
  const [auswahl, setAuswahl] = useState<Auswahl | null>(null);
  const [spalten, setSpalten] = useState<string[]>(STANDARD_SPALTEN);
  const [spaltenOffen, setSpaltenOffen] = useState(false);
  const [mitKarte, setMitKarte] = useState(true);
  const [laedt, setLaedt] = useState(false);
  const [stand, setStand] = useState(0);  // erhöht bei Live-Meldungen → Liste neu laden
  useLive((e) => { if (betrifft(e, 'VERTRAG') || betrifft(e, 'PAECHTER')) setStand((s) => s + 1); });
  const [fehler, setFehler] = useState('');
  const suchfeld = useRef<HTMLInputElement>(null);

  // Suchtext aus der globalen Suche übernehmen („Alle Treffer anzeigen“, #361)
  useEffect(() => {
    const holen = () => {
      const t = listenSucheAbholen('vertraege');
      if (t !== null) { setSuche(t); setGesucht(t); setSeite(1); }
    };
    holen();
    window.addEventListener(LISTENSUCHE, holen);
    return () => window.removeEventListener(LISTENSUCHE, holen);
  }, []);
  useEffect(() => {
    const holen = () => {
      const r = raumAbfrageAbholen();
      if (r) { setRaum(r); setSeite(1); }
    };
    holen();
    window.addEventListener(RAUMABFRAGE, holen);
    return () => window.removeEventListener(RAUMABFRAGE, holen);
  }, []);
  useEffect(() => {
    api<Auswahl>(mandant, '/vertraege-filter').then(setAuswahl).catch(() => undefined);
    api<{ wert: string[] | null }>(mandant, `/einstellungen/${EINSTELLUNG}`)
      .then((r) => r.wert?.length && setSpalten(r.wert.filter((s) => SPALTEN.some((x) => x.id === s))))
      .catch(() => undefined);
    api<{ wert: boolean | null }>(mandant, `/einstellungen/${KARTE_EINSTELLUNG}`)
      .then((r) => r.wert !== null && setMitKarte(r.wert)).catch(() => undefined);
  }, [mandant]);

  const karteUmschalten = () => {
    setMitKarte(!mitKarte);
    api(mandant, `/einstellungen/${KARTE_EINSTELLUNG}`, { method: 'PUT', body: JSON.stringify({ wert: !mitKarte }) })
      .catch(() => undefined);
  };

  // Suche erst nach kurzer Tipp-Pause abschicken
  useEffect(() => {
    const t = window.setTimeout(() => { setGesucht(suche.trim()); setSeite(1); }, 300);
    return () => window.clearTimeout(t);
  }, [suche]);

  useEffect(() => {
    if (!ansicht.geladen) return;
    const p = new URLSearchParams({ suche: gesucht, status, filter, sortierung, seite: String(seite), groesse: '50',
      ...(ansicht.meine ? { ansicht: String(ansicht.meine) } : {}), ...(raum ? { raum: raum.raum } : {}) });
    setLaedt(true);
    api<Seite>(mandant, `/vertraege?${p}`)
      .then((d) => { setDaten(d); setFehler(''); })
      .catch((e: Error) => setFehler(e.message))
      .finally(() => setLaedt(false));
  }, [mandant, gesucht, status, filter, sortierung, seite, stand, ansicht.geladen, ansicht.meine, raum]);

  const sichtbar = useMemo(() => SPALTEN.filter((s) => spalten.includes(s.id)), [spalten]);

  const sortiere = (id: string) => {
    setSortierung((alt) => (alt === id ? `-${id}` : id));
    setSeite(1);
  };
  const spalteUmschalten = (id: string) => {
    const neu = spalten.includes(id) ? spalten.filter((s) => s !== id) : SPALTEN.map((s) => s.id).filter((s) => s === id || spalten.includes(s));
    if (!neu.length) return;
    setSpalten(neu);
    api(mandant, `/einstellungen/${EINSTELLUNG}`, { method: 'PUT', body: JSON.stringify({ wert: neu }) }).catch(() => undefined);
  };
  const oeffne = (v: Vertrag) => navigiere([v.vertragsnummer]);
  /** Beschreibung der gefilterten Liste für Kartenkopie und Serien-Lagepläne */
  const listenText = () => {
    const teile = [gesucht && `Suche „${gesucht}“`, status && `Status ${STATUS_TEXT[status] ?? status}`,
      filter !== 'alle' && (auswahl?.filter.find((f) => f.code === filter)?.titel ?? filter),
      ansicht.aktuell && `Ansicht „${ansicht.aktuell.name}“`, raum && `Lage: ${raum.text}`].filter(Boolean);
    return `Verträge der Vertragsliste${teile.length ? ` (${teile.join(', ')})` : ''}`;
  };

  if (rest[1] === 'vertragstext-bearbeiten' && rechte.includes('bearbeiten')) {
    return <VertragstextBearbeiten key={rest[0]} mandant={mandant} nummer={rest[0]}
      zurueck={() => navigiere([rest[0], 'vertragstext'])} />;
  }
  if (rest[1] === 'pachtflaeche-neu' && rechte.includes('bearbeiten')) {
    return <PachtflaecheAnlegen key={rest[0]} mandant={mandant} nummer={rest[0]}
      fertig={() => navigiere([rest[0], 'pachtflaechen'])} abbrechen={() => navigiere([rest[0], 'pachtflaechen'])}
      aufteilen={(gml) => navigiere([rest[0], 'aufteilen', gml.join(',')])} />;
  }
  const zumReiter = () => navigiere([rest[0], 'pachtflaechen']);
  if (rest[1] === 'aufteilen' && rest[2] && rechte.includes('bearbeiten')) {
    // Teil eines oder mehrerer angrenzender Flurstücke als Pachtlos dieses Vertrags (#390)
    return <FlurstueckAufteilen key={rest[2]} mandant={mandant} gmlIds={rest[2].split(',').filter(Boolean)}
      vertragVorgabe={rest[0]} fertig={zumReiter} abbrechen={zumReiter} />;
  }
  if (rest[1] === 'pachtflaeche' && rest[2] && rest[3] === 'grenze' && rechte.includes('bearbeiten')) {
    return <GemeinsameGrenze key={rest[2]} mandant={mandant} nummer={rest[0]} id={Number(rest[2])}
      fertig={zumReiter} abbrechen={() => navigiere([rest[0], 'pachtflaeche', rest[2]])} />;
  }
  if (rest[1] === 'pachtflaeche' && rest[2] && rest[3] === 'vertrag' && rechte.includes('bearbeiten')) {
    return <PachtflaecheUmhaengen key={rest[2]} mandant={mandant} nummer={rest[0]} id={Number(rest[2])}
      fertig={zumReiter} abbrechen={zumReiter} />;
  }
  if (rest[1] === 'pachtflaechen-aktion' && rest[2] && rest[3] && rechte.includes('bearbeiten')) {
    const ids = rest[3].split(',').map(Number).filter((x) => x > 0);
    if (rest[2] === 'verschmelzen') {
      return <PachtflaechenVerschmelzen mandant={mandant} nummer={rest[0]} ids={ids} fertig={zumReiter} abbrechen={zumReiter} />;
    }
    if (['beenden', 'reaktivieren', 'loeschen'].includes(rest[2])) {
      return <PachtflaechenStatus key={rest[2]} mandant={mandant} nummer={rest[0]} aktion={rest[2] as StatusAktion} ids={ids}
        fertig={zumReiter} abbrechen={zumReiter} />;
    }
  }
  if (rest[1] === 'pachtflaeche' && rest[2] && rechte.includes('bearbeiten')) {
    return <PachtflaecheBearbeiten key={rest[2]} mandant={mandant} nummer={rest[0]} id={Number(rest[2])}
      fertig={() => navigiere([rest[0], 'pachtflaechen'])} abbrechen={() => navigiere([rest[0], 'pachtflaechen'])}
      grenze={() => navigiere([rest[0], 'pachtflaeche', rest[2], 'grenze'])} />;
  }
  if (rest[0] === 'serien-lageplaene' && rechte.includes('drucken')) {
    return <SerienLageplaene mandant={mandant} rechte={rechte} auftragId={rest[1] ? Number(rest[1]) : null}
      zeige={(id) => navigiere(id === null ? ['serien-lageplaene'] : ['serien-lageplaene', String(id)])}
      zurueck={() => navigiere([])}
      oeffneVertrag={(nr) => navigiere([nr, 'lageplan'])} />;
  }
  if (rest[0] === 'dokumentpruefung' && rechte.includes('bearbeiten')) {
    return <Dokumentpruefung mandant={mandant} aufgabeId={rest[1] && rest[1] !== 'vertrag' ? Number(rest[1]) : null}
      vertrag={rest[1] === 'vertrag' ? rest[2] ?? null : null} zeige={(id) => navigiere(id === null ? ['dokumentpruefung'] : ['dokumentpruefung', String(id)])}
      zurueck={() => navigiere([])} oeffneVertrag={(nr) => navigiere([nr, 'dokumente'])} />;
  }
  if (rest[0] === 'ordner' && rechte.includes('importieren')) {
    return <Dokumentenordner mandant={mandant} auftragId={rest[1] ? Number(rest[1]) : null}
      zeige={(id) => navigiere(id === null ? ['ordner'] : ['ordner', String(id)])} zurueck={() => navigiere([])}
      oeffneVertrag={(nr) => navigiere([nr])} oeffneScan={(id) => navigiere(['scan', String(id)])} />;
  }

  return (
    <div className={`liste-detail${nummer || mitKarte || neu ? ' mit-detail' : ''}${scan ? ' breites-detail' : ''}`}>
      <section className="liste" aria-label="Vertragsliste">
        <div className="liste-kopf">
          <h1>Verträge</h1>
          <div className="werkzeuge">
            <input ref={suchfeld} type="search" value={suche} onChange={(e) => setSuche(e.target.value)}
              placeholder="Suchen: Nummer, Pächter, Aktenzeichen …" aria-label="Verträge durchsuchen" />
            <select aria-label="Status" value={status} onChange={(e) => { setStatus(e.target.value); setSeite(1); }}>
              <option value="">Alle Status</option>
              {auswahl?.status.map((s) => <option key={s} value={s}>{STATUS_TEXT[s] ?? s}</option>)}
            </select>
            <select aria-label="Zusatzfilter" value={filter} onChange={(e) => { setFilter(e.target.value); setSeite(1); }}>
              {auswahl?.filter.map((f) => <option key={f.code} value={f.code}>{f.titel}</option>)}
            </select>
            {ansicht.ansichten.length > 0 && (
              <select aria-label="Ansicht" value={ansicht.meine ?? ''}
                onChange={(e) => { ansicht.waehlen(e.target.value ? Number(e.target.value) : null); setSeite(1); }}>
                <option value="">Ansicht: alle</option>
                {ansicht.ansichten.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
              </select>)}
            <button className="leise-knopf" aria-expanded={spaltenOffen} onClick={() => setSpaltenOffen(!spaltenOffen)}>
              Spalten</button>
            <button className="leise-knopf" aria-pressed={mitKarte} onClick={karteUmschalten}>
              {mitKarte ? 'Karte ausblenden' : 'Karte zeigen'}</button>
            {kartenkopie && rechte.includes('drucken') && (
              <button className="leise-knopf" onClick={() => {
                kartenkopieMerken({ liste: { suche: gesucht, status, filter, ansicht: ansicht.meine ? String(ansicht.meine) : '', raum: raum?.raum ?? '' }, text: listenText() });
                kartenkopie();
              }}>Kartenkopie der Liste …</button>)}
            {rechte.includes('drucken') && (
              <button className="leise-knopf" onClick={() => {
                serieMerken({ liste: { suche: gesucht, status, filter, ansicht: ansicht.meine ? String(ansicht.meine) : '', raum: raum?.raum ?? '' }, text: listenText() });
                navigiere(['serien-lageplaene']);
              }}>Serien-Lagepläne …</button>)}
            {rechte.includes('bearbeiten') && (
              <>
                <button className="leise-knopf" onClick={() => navigiere(['neu'])}>Neuer Vertrag</button>
                <button className="leise-knopf" onClick={() => navigiere(['scan'])}>Vertragsscan …</button>
                {rechte.includes('importieren') && (
                  <button className="leise-knopf" onClick={() => navigiere(['ordner'])}>Dokumentenordner …</button>)}
                <button className="leise-knopf" onClick={() => navigiere(['dokumentpruefung'])}>Dokumentprüfung …</button>
              </>)}
          </div>
          {raum && (
            <p className="raum-filter" role="status">Räumliche Abfrage: nur Verträge mit Pachtlosen {raum.text}{' '}
              <button type="button" className="verweis-knopf" onClick={() => { setRaum(null); setSeite(1); }}>
                Abfrage aufheben</button></p>)}
          {spaltenOffen && (
            <fieldset className="spaltenwahl">
              <legend>Sichtbare Spalten</legend>
              {SPALTEN.map((s) => (
                <label key={s.id}><input type="checkbox" checked={spalten.includes(s.id)}
                  onChange={() => spalteUmschalten(s.id)} /> {s.titel}</label>
              ))}
            </fieldset>
          )}
          <p className="leise" aria-live="polite">
            {daten ? `${daten.gesamt} von ${daten.ungefiltert} Verträgen` : ''}{laedt ? ' · lädt …' : ''}</p>
          {fehler && <p className="warnung" role="alert">{fehler}</p>}
        </div>
        <div className="tabelle-rahmen">
          <table className="tabelle">
            <thead>
              <tr>{sichtbar.map((s) => {
                const richtung = sortierung === s.id ? 'ascending' : sortierung === `-${s.id}` ? 'descending' : undefined;
                return (
                  <th key={s.id} className={s.rechts ? 'rechts' : ''} aria-sort={s.sortierbar ? richtung ?? 'none' : undefined}>
                    {s.sortierbar ? <button className="spaltenkopf" onClick={() => sortiere(s.id)}>
                      {s.titel}{richtung === 'ascending' ? <Aufsteigend /> : richtung === 'descending' ? <Absteigend /> : null}</button>
                      : s.titel}
                  </th>);
              })}</tr>
            </thead>
            <tbody>
              {daten?.eintraege.map((v) => (
                <tr key={v.id} aria-current={v.vertragsnummer === nummer ? 'true' : undefined}
                  className={v.vertragsnummer === nummer ? 'gewaehlt' : ''} onClick={() => oeffne(v)}>
                  {sichtbar.map((s, i) => <td key={s.id} className={s.rechts ? 'rechts' : ''}>{i === 0
                    ? <ZeilenLink href={adresse(mandant, 'vertraege', v.vertragsnummer)} oeffne={() => oeffne(v)}>{s.wert(v)}</ZeilenLink>
                    : s.wert(v)}</td>)}
                </tr>
              ))}
              {daten && !daten.eintraege.length && (
                <tr><td colSpan={sichtbar.length} className="leise">Keine Verträge gefunden.</td></tr>)}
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
      {(nummer || mitKarte || neu) && (
        <div className="rechte-spalte">
          {scan && rechte.includes('bearbeiten') && (
            <Vertragsscan mandant={mandant} dateiId={rest[1] ? Number(rest[1]) : null}
              zeige={(id) => navigiere(id === null ? ['scan'] : ['scan', String(id)], true)}
              fertig={(nr) => navigiere([nr])} abbrechen={() => navigiere([])} />)}
          {neu && !scan && rechte.includes('bearbeiten') && (
            <NeuerVertrag mandant={mandant} abbrechen={() => navigiere([])} angelegt={(nr) => navigiere([nr])} />)}
          {mitKarte && !neu && !['bearbeiten', 'kopieren', 'zusammenfuehren'].includes(reiter) && (
            <Karte mandant={mandant} gewaehlt={nummer || undefined} onWaehle={(nr) => navigiere([nr])} />)}
          {nummer && (
            <VertragDetail key={nummer} mandant={mandant} nummer={nummer} reiter={reiter} rechte={rechte} ich={ich}
              zeigeReiter={(r) => navigiere(r === 'uebersicht' ? [nummer] : [nummer, r])}
              oeffneVertrag={(nr) => navigiere([nr], true)} neueAufgabe={neueAufgabe} zuFortfuehrung={zuFortfuehrung}
              pruefeDokumente={(nr) => navigiere(['dokumentpruefung', 'vertrag', nr])}
              losAktionen={{ bearbeiten: (id) => navigiere([nummer, 'pachtflaeche', String(id)]),
                umhaengen: (id) => navigiere([nummer, 'pachtflaeche', String(id), 'vertrag']),
                aufteilen: (gml) => navigiere([nummer, 'aufteilen', gml.join(',')]),
                sammel: (aktion, ids) => navigiere([nummer, 'pachtflaechen-aktion', aktion, ids.join(',')]) }}
              schliessen={() => navigiere([])} oeffneObjekt={oeffneObjekt} />
          )}
        </div>
      )}
    </div>
  );
}
