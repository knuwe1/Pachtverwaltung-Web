// Bereich „Flurstücke & Karte“ (Phase 1.4, #286): Suche mit der Syntax des Plugins, Trefferliste, große Karte und
// Detail des Flurstücks (ALKIS-Angaben, Lose mit Anteil, Gliederung). Adresse: /{mandant}/flurstuecke[/{gml_id}]
// Fläche messen und prüfen (#333): /{mandant}/flurstuecke/messen – Zeichnen mit Fangen, Prüfung wie vor dem Speichern.
// Flurstück aufteilen (#337): /{mandant}/flurstuecke/aufteilen/{gml_id[,gml_id…]}; Gliederung im Detail pflegen.
// Gliederung prüfen und reparieren, Doppelverpachtung (#338): /{mandant}/flurstuecke/pruefen; Befund im Detail.
// ALKIS-Fortführungen als Arbeitsliste (#370): /{mandant}/flurstuecke/fortfuehrungen[/{pacht_flaeche_id}]
// Mehrfachauswahl zum gemeinsamen Aufteilen (#390): Häkchen in der Trefferliste, Strg/Umschalt+Klick in der Karte oder
// „Zur Auswahl“ im Detail; die Auswahl bleibt in der Sitzung (sessionStorage) erhalten.
import { useEffect, useState, type FormEvent } from 'react';
import { api } from '../anmeldung';
import { betrag, zahl } from '../format';
import { Karte, type KartenTeil } from '../karte/Karte';
import { Kartenkopie } from '../karte/Kartenkopie';
import { kartenkopieMerken } from '../uebergabe';
import { Pruefung, usePruefung } from '../karte/Pruefung';
import type { GeoJsonGeometrie } from '../karte/zeichnen';
import { STATUS_TEXT } from '../vertraege/VertraegeBereich';
import { AkteAufklappbar } from '../vorgang/AkteAufklappbar';
import type { ObjektArt } from '../vorgang/VorgangAkte';
import { betrifft, useLive, wer } from '../live';
import { LiveHinweis } from '../LiveHinweis';
import { useRechte } from '../rechte';
import { FlurstueckAufteilen, MAX_GEBIET, useZusammenhang, zusammenhangPruefen, type Uebersicht } from './FlurstueckAufteilen';
import { GliederungPflege, type TeilflaecheZeile } from './GliederungPflege';
import { GliederungPruefen, type Befund, type Reparatur } from './GliederungPruefen';
import { Fortfuehrungen } from './Fortfuehrungen';
import { RaeumlicheAbfrage } from './RaeumlicheAbfrage';
import { schreiben } from '../bearbeiten/schreiben';
import { Laedt } from '../zustand';
import { Schliessen } from '../symbole';
import { useDetailFokus } from '../fokus';
import { ZeilenLink, adresse } from '../zeilenlink';

type Treffer = { gml_id: string; flurstueckskennzeichen: string; flurstuecksnummer_kurz: string;
  gemarkung_name: string | null; gemarkungsnummer: string; flurnummer: number | null; amtlicheflaeche: number | null;
  eigentuemer_alkis: string | null };
type Suche = { treffer: Treffer[]; nicht_gefunden: string[]; beschreibung: string; eindeutig: boolean; begrenzt: boolean };
type GliederungLos = { id: number; los_bezeichnung: string; nutzungsart: string | null; vertragsnummer: string;
  vertragsstatus: string; paechter_name: string | null; im_flurstueck_m2: number; anteil_prozent: number;
  ganz: boolean; andere_flurstuecke: boolean; ueberlagernd: boolean; pachtzins_pauschal_eur: number | null };
type LosKurz = { pacht_flaeche_id: number; vertrag_id: number; vertragsnummer: string; status: string; paechter_name: string | null;
  los_bezeichnung: string };
type Detail = Treffer & { gis_flaeche_m2: number | null; nutzungsarten_alkis: string | null; ausdehnung: number[];
  lose: LosKurz[];
  gliederung: { lose: GliederungLos[]; ueberlagernd: GliederungLos[]; teilflaechen: TeilflaecheZeile[];
    doppelt_m2: number | null } | null; befunde?: Befund[] };

type Props = { mandant: string; rest: string[]; navigiere: (rest: string[], ersetzen?: boolean) => void;
  zuVertrag: (nummer: string) => void; oeffneObjekt?: (art: ObjektArt, schluessel: string, bezeichnung: string) => void;
  /** Räumliche Abfrage (#373): neue Aufgabe mit der Auswahl bzw. Vertragsliste mit der Abfrage öffnen */
  neueAufgabe?: () => void; zurVertragsliste?: () => void };

export function FlurstueckeBereich(props: Props) {
  const { mandant, rest, navigiere, zuVertrag } = props;
  const darf = useRechte().includes('bearbeiten');
  if (rest[0] === 'kartenkopie') {
    return <Kartenkopie mandant={mandant} zurueck={() => navigiere([])} />;
  }
  if (rest[0] === 'pruefen') {
    return <GliederungPruefen mandant={mandant} darf={darf} zurueck={() => navigiere([])}
      oeffne={(gml) => navigiere([gml])} aufteilen={(gml) => navigiere(['aufteilen', gml])} zuVertrag={zuVertrag} />;
  }
  if (rest[0] === 'fortfuehrungen') {
    return <Fortfuehrungen mandant={mandant} darf={darf} gewaehlt={rest[1] ? Number(rest[1]) || null : null}
      waehle={(id) => navigiere(id ? ['fortfuehrungen', String(id)] : ['fortfuehrungen'])} zurueck={() => navigiere([])}
      zuVertrag={zuVertrag} />;
  }
  if (rest[0] === 'abfrage') {
    return <RaeumlicheAbfrage mandant={mandant} zurueck={() => navigiere([])} zuVertrag={zuVertrag}
      neueAufgabe={props.neueAufgabe} zurVertragsliste={props.zurVertragsliste}
      kartenkopie={() => navigiere(['kartenkopie'])} />;
  }
  if (rest[0] === 'aufteilen' && rest[1]) {
    const ids = rest[1].split(',').filter(Boolean);
    const fertig = () => {
      try { window.sessionStorage.removeItem(auswahlSchluessel(mandant)); } catch { /* ohne Speicher */ }
      navigiere([ids[0]]);
    };
    return <FlurstueckAufteilen key={rest[1]} mandant={mandant} gmlIds={ids} fertig={fertig}
      abbrechen={() => navigiere(ids.length === 1 ? [ids[0]] : [])} />;
  }
  return <Flurstuecke {...props} />;
}

const auswahlSchluessel = (mandant: string) => `pacht-aufteilen-auswahl:${mandant}`;
function auswahlLesen(mandant: string): string[] {
  try {
    const x: unknown = JSON.parse(window.sessionStorage.getItem(auswahlSchluessel(mandant)) ?? '[]');
    return Array.isArray(x) ? x.filter((g): g is string => typeof g === 'string') : [];
  } catch { return []; }
}

/** Flurstücke für das gemeinsame Aufteilen (#390) – bleibt beim Öffnen von Treffern und nach „Abbrechen“ erhalten. */
function useAufteilAuswahl(mandant: string) {
  const [wahl, setWahl] = useState<string[]>(() => auswahlLesen(mandant));
  useEffect(() => {
    try { window.sessionStorage.setItem(auswahlSchluessel(mandant), JSON.stringify(wahl)); } catch { /* ohne Speicher */ }
  }, [mandant, wahl]);
  const umschalten = (gml: string) => setWahl((w) => (w.includes(gml) ? w.filter((g) => g !== gml) : [...w, gml]));
  return { wahl, setWahl, umschalten };
}

function Flurstuecke({ mandant, rest, navigiere, zuVertrag, oeffneObjekt }: Props) {
  const rechte = useRechte();
  const darf = rechte.includes('bearbeiten');
  const drucken = rechte.includes('drucken');
  const messen = rest[0] === 'messen';
  const gewaehlt = messen ? '' : rest[0] ?? '';
  const [messung, setMessung] = useState<GeoJsonGeometrie | null>(null);
  const pruefung = usePruefung(mandant, messen ? messung : null);
  const [eingabe, setEingabe] = useState('');
  const [ergebnis, setErgebnis] = useState<Suche | null>(null);
  const [detail, setDetail] = useState<Detail | null>(null);
  const [laedt, setLaedt] = useState(false);
  const [fehler, setFehler] = useState('');
  const [stand, setStand] = useState(0);
  const [hinweis, setHinweis] = useState('');
  const [gliederung, setGliederung] = useState<Uebersicht['teilflaechen']>([]);
  const [auswahl, setAuswahl] = useState<number[]>([]);
  const mehrfach = useAufteilAuswahl(mandant);
  // Auswahlmodus „Gebiet aufteilen“ (#419): ein einfacher Klick in der Karte wählt aus – auch auf dem Tablet ohne Strg
  const [sammelnAn, setSammeln] = useState(false);
  const sammeln = sammelnAn || mehrfach.wahl.length > 0;  // solange eine Auswahl besteht, wählt ein Klick aus
  const sammelnStarten = () => {
    setSammeln(true);
    if (gewaehlt && !mehrfach.wahl.includes(gewaehlt)) mehrfach.umschalten(gewaehlt);
  };
  const sammelnBeenden = () => { setSammeln(false); mehrfach.setWahl([]); };
  const zusammenhang = useZusammenhang(mandant, mehrfach.wahl);
  const [mehrfachFehler, setMehrfachFehler] = useState('');
  const gemeinsamAufteilen = async () => {
    // läuft die Prüfung noch (gerade geändert), wird hier auf das Ergebnis gewartet statt abgewiesen
    const z = zusammenhang ?? await zusammenhangPruefen(mandant, mehrfach.wahl);
    if (!z.zusammenhaengend) { setMehrfachFehler(z.text); return; }
    navigiere(['aufteilen', mehrfach.wahl.join(',')]);
  };
  const nrVon = (gml: string) => zusammenhang?.flurstuecke.find((f) => f.gml_id === gml)?.nr
    ?? ergebnis?.treffer.find((t) => t.gml_id === gml)?.flurstuecksnummer_kurz ?? (detail?.gml_id === gml
      ? detail.flurstuecksnummer_kurz : '…');
  useEffect(() => setMehrfachFehler(''), [mehrfach.wahl]);
  useLive((e) => {
    // das Flurstück selbst oder ein Vertrag mit Los darauf geändert
    if (gewaehlt && (betrifft(e, 'FLURSTUECK', gewaehlt)
        || (detail && detail.lose.some((lo) => betrifft(e, 'VERTRAG', String(lo.vertrag_id)))))) {
      setStand((s) => s + 1);
      setHinweis(wer(e));
    }
  });

  const suchen = (e?: FormEvent) => {
    e?.preventDefault();
    const text = eingabe.trim();
    if (!text) { setErgebnis(null); return; }
    setLaedt(true);
    api<Suche>(mandant, `/flurstuecke?${new URLSearchParams({ suche: text })}`)
      .then((s) => {
        setErgebnis(s); setFehler('');
        if (s.eindeutig) navigiere([s.treffer[0].gml_id]);  // genau ein Treffer: gleich öffnen
      })
      .catch((err: Error) => setFehler(err.message))
      .finally(() => setLaedt(false));
  };

  useEffect(() => {
    setDetail(null);
    setStand(0);
    setAuswahl([]);
  }, [gewaehlt]);
  // Gliederung mit Umrissen für die Karte (nur bei gegliederten Flurstücken)
  const gegliedert = Boolean(detail?.gliederung?.teilflaechen.length);
  useEffect(() => {
    setGliederung([]);
    if (!gewaehlt || !gegliedert) return;
    api<Uebersicht>(mandant, `/gliederung?${new URLSearchParams({ gml_ids: gewaehlt })}`)
      .then((u) => setGliederung(u.teilflaechen)).catch(() => undefined);
  }, [mandant, gewaehlt, gegliedert, stand]);
  const kartenTeile: KartenTeil[] = gliederung.map((t, i) => ({ nr: i + 1, geometrie: t.geometrie, text: t.bezeichnung,
    art: t.status === 'VERPACHTET' ? 'los' : 'frei', markiert: auswahl.includes(t.id) }));
  useEffect(() => {
    if (!gewaehlt) return;
    api<Detail>(mandant, `/flurstuecke/${encodeURIComponent(gewaehlt)}`)
      .then((d) => { setDetail(d); setFehler(''); })
      .catch((e: Error) => setFehler(e.message));
  }, [mandant, gewaehlt, stand]);

  return (
    <div className="liste-detail mit-detail flurstuecke">
      <section className="liste" aria-label="Flurstückssuche">
        <div className="liste-kopf">
          <h1>Flurstücke &amp; Karte</h1>
          <form className="werkzeuge" role="search" onSubmit={suchen}>
            <input type="search" value={eingabe} onChange={(e) => setEingabe(e.target.value)}
              placeholder="102/1 · Flur 3 102 · Gemarkung 102 · Kennzeichen · Eigentümer" aria-label="Flurstück suchen"
              aria-describedby="flst-hilfe" />
            <button className="leise-knopf" type="submit">Suchen</button>
          </form>
          <p id="flst-hilfe" className="leise">Mehrere Flurstücke mit „;“ trennen, z. B. „101; 102; 105/2“. Oder in der
            Karte ein Flurstück anklicken{darf ? '. Mehrere aneinandergrenzende Flurstücke teilt „Gebiet aufteilen“ gemeinsam auf' : ''}.</p>
          {!messen && <p>{darf && <><button type="button" className="leise-knopf" onClick={sammelnStarten}
            aria-pressed={sammeln}>Gebiet aufteilen …</button>{' '}</>}
            <button type="button" className="leise-knopf" onClick={() => navigiere(['messen'])}>
            Fläche messen und prüfen …</button>{' '}
            <button type="button" className="leise-knopf" onClick={() => navigiere(['pruefen'])}>
              Gliederung prüfen, Doppelverpachtung …</button>{' '}
            <button type="button" className="leise-knopf" onClick={() => navigiere(['abfrage'])}>
              Räumliche Abfrage …</button>{' '}
            <button type="button" className="leise-knopf" onClick={() => navigiere(['fortfuehrungen'])}>
              ALKIS-Fortführungen …</button>{' '}
            {drucken && <button type="button" className="leise-knopf" onClick={() => navigiere(['kartenkopie'])}>
              Kartenkopie …</button>}</p>}
          <p className="leise" aria-live="polite">
            {ergebnis && `${ergebnis.treffer.length} Treffer${ergebnis.beschreibung ? ` · ${ergebnis.beschreibung}` : ''}`}
            {ergebnis?.begrenzt ? ' · nur die ersten Treffer – bitte genauer suchen' : ''}{laedt ? ' · sucht …' : ''}</p>
          {darf && ergebnis && ergebnis.treffer.length > 1 && ergebnis.treffer.length <= 30 && (
            <p><button type="button" className="leise-knopf"
              onClick={() => navigiere(['aufteilen', ergebnis.treffer.map((t) => t.gml_id).join(',')])}>
              Treffer gemeinsam aufteilen …</button> <span className="leise">(aneinandergrenzende Flurstücke)</span></p>)}
          {darf && sammeln && (
            <section className="tafel aufteil-auswahl" aria-labelledby="auswahl-titel">
              <h2 id="auswahl-titel">Gebiet aufteilen – Auswahl ({mehrfach.wahl.length})</h2>
              <p className="leise">Flurstücke in der Karte antippen oder in der Trefferliste anhaken; erneut antippen nimmt
                sie heraus. Sie müssen aneinandergrenzen (höchstens {MAX_GEBIET}). Danach teilt der Assistent das
                Gebiet in Pachtlose auf.</p>
              <ul className="auswahl-liste">{mehrfach.wahl.map((g) => (
                <li key={g}>Flurstück {nrVon(g)}{' '}
                  <button type="button" className="leise-knopf klein" onClick={() => mehrfach.umschalten(g)}
                    aria-label={`Flurstück ${nrVon(g)} aus der Auswahl nehmen`}><Schliessen /></button></li>))}</ul>
              <p className={zusammenhang && !zusammenhang.zusammenhaengend ? 'hinweis' : 'leise'} aria-live="polite">
                {mehrfach.wahl.length < 2 ? 'Weitere angrenzende Flurstücke hinzufügen.' : !zusammenhang ? 'wird geprüft …'
                  : zusammenhang.zusammenhaengend ? 'Die Flurstücke grenzen aneinander.' : zusammenhang.text}</p>
              {mehrfachFehler && <p className="warnung" role="alert">{mehrfachFehler}</p>}
              <div className="werkzeuge">
                {mehrfach.wahl.length > 1 && (
                  <button type="button" className="haupt-knopf" onClick={() => void gemeinsamAufteilen()}>
                    Ausgewählte gemeinsam aufteilen …</button>)}
                <button type="button" className="leise-knopf" onClick={sammelnBeenden}>Abbrechen</button>
              </div>
            </section>)}
          {ergebnis && ergebnis.nicht_gefunden.length > 0 && (
            <p className="hinweis" role="status">Nicht gefunden: {ergebnis.nicht_gefunden.join('; ')}</p>)}
          {fehler && <p className="warnung" role="alert">{fehler}</p>}
        </div>
        {ergebnis && ergebnis.treffer.length > 0 && (
          <div className="tabelle-rahmen">
            <table className="tabelle" aria-label="Treffer">
              <thead><tr>{darf && <th><span className="sr-only">Auswahl zum Aufteilen</span></th>}<th>Flurstück</th><th>Gemarkung</th><th>Flur</th><th className="rechts">Fläche (m²)</th>
                <th>Eigentümer</th></tr></thead>
              <tbody>{ergebnis.treffer.map((t) => (
                <tr key={t.gml_id} aria-current={t.gml_id === gewaehlt ? 'true' : undefined}
                  className={t.gml_id === gewaehlt ? 'gewaehlt' : ''} onClick={() => navigiere([t.gml_id])}>
                  {darf && <td onClick={(e) => e.stopPropagation()}><input type="checkbox"
                    checked={mehrfach.wahl.includes(t.gml_id)} onChange={() => mehrfach.umschalten(t.gml_id)}
                    aria-label={`Flurstück ${t.flurstuecksnummer_kurz} zum gemeinsamen Aufteilen auswählen`} /></td>}
                  <td><ZeilenLink href={adresse(mandant, 'flurstuecke', t.gml_id)} oeffne={() => navigiere([t.gml_id])}>
                    {t.flurstuecksnummer_kurz}</ZeilenLink></td><td>{t.gemarkung_name ?? t.gemarkungsnummer}</td>
                  <td>{t.flurnummer ?? ''}</td><td className="rechts">{zahl(t.amtlicheflaeche, 0)}</td>
                  <td>{t.eigentuemer_alkis}</td></tr>))}</tbody>
            </table>
          </div>
        )}
        {messen && (
          <section className="detail" aria-labelledby="messen-titel">
            <div className="detail-kopf">
              <div><h2 id="messen-titel">Fläche messen und prüfen</h2>
                <p className="leise">In der Karte zeichnen – Punkte rasten an Flurstücken und Pachtflächen ein. Es wird
                  nichts gespeichert.</p></div>
              <button type="button" className="leise-knopf" onClick={() => { setMessung(null); navigiere([]); }}
                aria-label="Messen beenden"><Schliessen /></button>
            </div>
            {messung ? <Pruefung {...pruefung} /> : <p className="leise">Noch keine Fläche gezeichnet.</p>}
          </section>)}
        {gewaehlt && (detail
          ? <FlurstueckDetail mandant={mandant} f={detail} schliessen={() => navigiere([])} zuVertrag={zuVertrag}
              oeffneObjekt={oeffneObjekt} hinweis={hinweis} stand={stand} darf={darf}
              aufteilen={() => navigiere(['aufteilen', detail.gml_id])} auswahl={auswahl} setAuswahl={setAuswahl}
              inMehrfach={mehrfach.wahl.includes(detail.gml_id)}
              mehrfachUmschalten={mehrfach.wahl.length < MAX_GEBIET || mehrfach.wahl.includes(detail.gml_id)
                ? () => { if (!mehrfach.wahl.includes(detail.gml_id)) setSammeln(true); mehrfach.umschalten(detail.gml_id); }
                : undefined}
              geaendert={() => setStand((s) => s + 1)} />
          : !fehler && <Laedt />)}
      </section>
      <div className="rechte-spalte">
        <Karte mandant={mandant} gross flurstueck={gewaehlt || undefined} zoomAuf={detail?.ausdehnung}
          onFlurstueck={(id, zusatz) => ((zusatz || sammeln) && darf ? mehrfach.umschalten(id) : navigiere([id]))}
          markiert={darf ? mehrfach.wahl : undefined} teile={kartenTeile}
          onKartenkopie={drucken && !messen ? (ansicht, bbox) => {
            kartenkopieMerken({ ansicht, bbox, text: 'Kartenausschnitt' });
            navigiere(['kartenkopie']);
          } : undefined}
          zeichnen={messen ? { werkzeug: 'flaeche', geaendert: setMessung } : undefined} />
      </div>
    </div>
  );
}

function FlurstueckDetail({ mandant, f, schliessen, zuVertrag, oeffneObjekt, hinweis, stand, darf, aufteilen, auswahl,
  setAuswahl, geaendert, inMehrfach, mehrfachUmschalten }: { mandant: string; f: Detail; schliessen: () => void;
  zuVertrag: (nummer: string) => void;
  hinweis: string; stand: number; oeffneObjekt?: (art: ObjektArt, schluessel: string, bezeichnung: string) => void;
  darf: boolean; aufteilen: () => void; auswahl: number[]; setAuswahl: (ids: number[]) => void; geaendert: () => void;
  inMehrfach: boolean; mehrfachUmschalten?: () => void }) {
  const g = f.gliederung;
  const lose = g?.lose ?? [];
  const verpachtet = lose.reduce((s, lo) => s + (lo.ueberlagernd ? 0 : lo.im_flurstueck_m2), 0);
  const flaeche = f.amtlicheflaeche ?? f.gis_flaeche_m2 ?? 0;
  const titel = useDetailFokus(f.gml_id);
  return (
    <section className="detail" aria-label={`Flurstück ${f.flurstuecksnummer_kurz}`}>
      <div className="detail-kopf">
        <div>
          <h2 ref={titel} tabIndex={-1}>Flurstück {f.flurstuecksnummer_kurz}</h2>
          <p className="leise">{f.gemarkung_name ?? f.gemarkungsnummer} · Flur {f.flurnummer ?? '–'}</p>
          <LiveHinweis text={hinweis} stand={stand} />
        </div>
        <button className="leise-knopf" onClick={schliessen} aria-label="Detail schließen"><Schliessen /></button>
      </div>
      <dl className="felder abstand">
        <dt>Kennzeichen</dt><dd>{f.flurstueckskennzeichen}</dd>
        <dt>Gemarkung</dt><dd>{f.gemarkung_name} ({f.gemarkungsnummer})</dd>
        <dt>Amtliche Fläche</dt><dd>{zahl(f.amtlicheflaeche, 0)} m²</dd>
        <dt>Nutzung (ALKIS)</dt><dd>{f.nutzungsarten_alkis || '–'}</dd>
        <dt>Eigentümer (ALKIS)</dt><dd>{f.eigentuemer_alkis || '–'}</dd>
        <dt>Verpachtet</dt><dd>{lose.length ? `${zahl(verpachtet, 0)} m² (${zahl(flaeche ? verpachtet / flaeche * 100 : 0, 1)} %)`
          : f.lose.length ? 'ja' : 'nein'}</dd>
      </dl>
      {g?.doppelt_m2 ? <ul className="hinweise"><li>{zahl(g.doppelt_m2, 0)} m² sind von mehr als einem Los
        überdeckt (doppelt verpachtet).</li></ul> : null}
      <BefundHinweis mandant={mandant} befunde={f.befunde ?? []} darf={darf} geaendert={geaendert} />
      <h3>Lose auf diesem Flurstück</h3>
      {!lose.length && !f.lose.length ? <p className="leise">Keine aktiven Pachtflächen.</p> : lose.length ? (
        <table className="tabelle klein verweise" aria-label="Lose auf dem Flurstück">
          <thead><tr><th>Vertrag</th><th>Los</th><th>Pächter</th><th className="rechts">Anteil</th></tr></thead>
          <tbody>{lose.map((lo) => (
            <tr key={lo.id} tabIndex={0} onClick={() => zuVertrag(lo.vertragsnummer)}
              onKeyDown={(e) => { if (e.key === 'Enter') zuVertrag(lo.vertragsnummer); }}
              title={`${lo.nutzungsart ?? ''}${lo.pachtzins_pauschal_eur ? ` · ${betrag(lo.pachtzins_pauschal_eur)}` : ''}`}>
              <td><span className="verweis">{lo.vertragsnummer}</span>
                {lo.vertragsstatus !== 'AKTIV' && <span className="leise"> ({STATUS_TEXT[lo.vertragsstatus] ?? lo.vertragsstatus})</span>}</td>
              <td>{lo.los_bezeichnung}{lo.ueberlagernd ? ' (überlagernd)' : ''}</td><td>{lo.paechter_name}</td>
              <td className="rechts">{lo.ganz ? 'ganz' : `${zahl(lo.anteil_prozent, 1)} %`}</td></tr>))}</tbody>
        </table>
      ) : (
        <table className="tabelle klein verweise" aria-label="Lose auf dem Flurstück">
          <thead><tr><th>Vertrag</th><th>Los</th><th>Pächter</th></tr></thead>
          <tbody>{f.lose.map((lo) => (
            <tr key={lo.pacht_flaeche_id} tabIndex={0} onClick={() => zuVertrag(lo.vertragsnummer)}
              onKeyDown={(e) => { if (e.key === 'Enter') zuVertrag(lo.vertragsnummer); }}>
              <td><span className="verweis">{lo.vertragsnummer}</span></td><td>{lo.los_bezeichnung}</td>
              <td>{lo.paechter_name}</td></tr>))}</tbody>
        </table>
      )}
      {g && g.teilflaechen.length > 0 && (
        <>
          <h3>Gliederung</h3>
          <GliederungPflege mandant={mandant} gmlId={f.gml_id} teilflaechen={g.teilflaechen} darf={darf}
            auswahl={auswahl} setAuswahl={setAuswahl} geaendert={geaendert} />
        </>
      )}
      {darf && <p><button type="button" className="leise-knopf" onClick={aufteilen}>Flurstück aufteilen …</button>
        {mehrfachUmschalten && <>{' '}<button type="button" className="leise-knopf" onClick={mehrfachUmschalten}>{inMehrfach ? 'Aus der Auswahl zum Aufteilen nehmen' : 'Mit Nachbarflurstücken aufteilen …'}
        </button></>}</p>}
      <AkteAufklappbar mandant={mandant} objektArt="FLURSTUECK" schluessel={f.gml_id} oeffne={oeffneObjekt}
        stand={stand} />
    </section>
  );
}

/** Befund der Gliederung im Detail des Flurstücks, mit der empfohlenen Reparatur (#338). */
function BefundHinweis({ mandant, befunde, darf, geaendert }: { mandant: string; befunde: Befund[]; darf: boolean;
  geaendert: () => void }) {
  const [laeuft, setLaeuft] = useState(false);
  const [fehler, setFehler] = useState('');
  if (!befunde.length) return null;
  const reparieren = (b: Befund) => {
    setLaeuft(true);
    setFehler('');
    schreiben<Reparatur>(mandant, '/gliederung/reparieren', 'POST', { eintraege: [{ gml: b.gml, aktion: b.aktion }] })
      .then((r) => { if (r.ok) geaendert(); else setFehler(r.ergebnisse[0]?.text ?? 'Reparatur nicht möglich.'); })
      .catch((e: Error) => setFehler(e.message)).finally(() => setLaeuft(false));
  };
  return (
    <ul className="hinweise" aria-label="Befund der Gliederung">
      {befunde.map((b) => (
        <li key={b.befund}>Gliederung stimmt nicht: {b.text}.{b.aktion && <> Empfehlung: {b.aktion_text}.
          {darf && <>{' '}<button type="button" className="leise-knopf klein" disabled={laeuft}
            onClick={() => reparieren(b)}>Reparieren ({b.aktion_text})</button></>}</>}</li>))}
      {fehler && <li className="warnung" role="alert">{fehler}</li>}
    </ul>
  );
}
