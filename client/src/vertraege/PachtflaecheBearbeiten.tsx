// Pachtfläche bearbeiten (Phase 3.3, #335) – wie der Dialog im Plugin: Umriss nachjustieren (Stützpunkte ziehen) oder
// neu abschneiden bzw. ausschneiden, immer in der freien Fläche der Flurstücke (ohne andere Pachtflächen); Losangaben
// ändern; Flächenprotokoll. Vor dem Speichern die Folgen (Probelauf), beim Speichern Konfliktschutz gegenüber Änderungen
// aus dem Plugin oder von anderen. Adresse: /vertraege/{nr}/pachtflaeche/{id}
import { aussendienstVorschlagAbholen } from '../uebergabe';
import { vorschlagUebernommen } from '../aussendienst/vorschlag';
import { useEffect, useMemo, useState, type FormEvent } from 'react';
import { api } from '../anmeldung';
import { datum, zahl } from '../format';
import { BegruendungFehler, KonfliktFehler, schreiben } from '../bearbeiten/schreiben';
import { Karte } from '../karte/Karte';
import { Pruefung, usePruefung } from '../karte/Pruefung';
import type { GeoJsonGeometrie } from '../karte/zeichnen';
import { Laedt } from '../zustand';
import { useUngespeichert, verwerfenErlaubt } from '../ungespeichert';
import { Schliessen } from '../symbole';
import { PflichtHinweis } from '../bearbeiten/pflicht';

type Nutzungsart = { code: string; bezeichnung: string; standard_preis_ha: number };
type Angaben = { los_bezeichnung: string; nutzungsart_code: string; auflagen: string | null; berechnungsmodus: string;
  preis_pro_einheit_eur: number; vertragsnummer: string; aktiv: boolean };
type Protokoll = { id: number; ausgefuehrt_am: string | null; bearbeiter: string | null; alt_flaeche_m2?: number;
  neu_flaeche_m2?: number; differenz_flaeche_m2?: number; bemerkung: string | null };
type Daten = { id: number; version: string; geometrie: GeoJsonGeometrie; aktiv: boolean; flaeche_m2: number;
  angaben: Angaben; pachtzins_berechnet: boolean; nutzungsarten: Nutzungsart[];
  moeglich: { nachjustieren: boolean; zuschneiden: boolean; grund: string | null }; protokoll: Protokoll[] };
type Teil = { nr: number; flaeche_m2: number; anteil_prozent: number; gewaehlt: boolean; geometrie: GeoJsonGeometrie };
type Zuschnitt = { geometrie: GeoJsonGeometrie | null; flaeche_m2: number; teile?: Teil[] };
type Modus = 'nachjustieren' | 'abschneiden' | 'ausschneiden' | null;

const MODI: { id: Exclude<Modus, null>; titel: string; hilfe: string }[] = [
  { id: 'nachjustieren', titel: 'Umriss nachjustieren',
    hilfe: 'Stützpunkte ziehen; Klick auf eine Kante setzt einen Punkt, Alt+Klick löscht ihn.' },
  { id: 'abschneiden', titel: 'Neu abschneiden',
    hilfe: 'Linie außerhalb beginnen, durch das Flurstück ziehen, außerhalb beenden (Doppelklick); dann Teile wählen.' },
  { id: 'ausschneiden', titel: 'Neu ausschneiden',
    hilfe: 'Fläche innerhalb des Flurstücks beginnen und Punkt für Punkt zeichnen.' },
];

/** Polygon aus einer einteiligen (Multi-)Fläche – zum Nachjustieren der Stützpunkte. */
function alsPolygon(g: GeoJsonGeometrie): GeoJsonGeometrie {
  return g.type === 'MultiPolygon' ? { type: 'Polygon', coordinates: (g.coordinates as number[][][][])[0] } : g;
}

type Props = { mandant: string; nummer: string; id: number; fertig: () => void; abbrechen: () => void;
  /** „Erweitert“: gemeinsame Grenze mit einer Nachbarfläche verschieben (#347) */
  grenze?: () => void };

export function PachtflaecheBearbeiten({ mandant, nummer, id, fertig, abbrechen, grenze }: Props) {
  // Flächenvorschlag aus dem Außendienst (#400): Umriss als Entwurf, Grund vorbelegt; Übernahme nach dem Speichern
  const [vorschlag] = useState(() => aussendienstVorschlagAbholen());
  const [d, setD] = useState<Daten | null>(null);
  const [laden, setLaden] = useState(0);
  const [modus, setModus] = useState<Modus>(null);
  const [linie, setLinie] = useState<number[][] | null>(null);
  const [zuschnitt, setZuschnitt] = useState<Zuschnitt | null>(null);
  const [zuschnittFehler, setZuschnittFehler] = useState('');
  const [los, setLos] = useState('');
  const [nutzung, setNutzung] = useState('');
  const [auflagen, setAuflagen] = useState('');
  const [preisUebernehmen, setPreisUebernehmen] = useState(false);
  const [grund, setGrund] = useState('');
  const [fehler, setFehler] = useState('');
  const [konflikt, setKonflikt] = useState<KonfliktFehler | null>(null);
  const [laeuft, setLaeuft] = useState(false);

  useEffect(() => {
    api<Daten>(mandant, `/pachtflaechen/${id}`).then((x) => {
      setD(x);
      setLos(x.angaben.los_bezeichnung);
      setNutzung(x.angaben.nutzungsart_code);
      setAuflagen(x.angaben.auflagen ?? '');
      setFehler('');
      if (vorschlag && laden === 0 && !x.moeglich.nachjustieren) {
        setFehler('Der Flächenvorschlag aus dem Außendienst lässt sich hier nicht als Entwurf übernehmen – das Los ist '
          + 'mehrteilig, hat Aussparungen oder keinem aktuellen Flurstück zugeordnet. Bitte über „Flurstück aufteilen“ '
          + 'übernehmen oder im Eingang verwerfen.');
      } else if (vorschlag && laden === 0) {
        setModus('nachjustieren');
        setGrund(vorschlag.grund);
        const g = vorschlag.geometrie as GeoJsonGeometrie;
        const ring = (g.type === 'MultiPolygon' ? (g.coordinates as number[][][][])[0][0] : (g.coordinates as number[][][])[0]).slice(0, -1);
        zuschneiden('frei', ring);
      }
    }).catch((e: Error) => setFehler(e.message));
  }, [mandant, id, laden]);
  useEffect(() => { document.title = `Pachtfläche bearbeiten – ${nummer} – Pachtverwaltung`; }, [nummer]);

  const neu = zuschnitt?.geometrie ?? null;
  const pruefung = usePruefung(mandant, neu, { pacht_flaeche_id: id });

  // Zuschnitt auf dem Server: freie Fläche, Teile, gewählte Teile
  const zuschneiden = (art: string, punkte: number[][], gewaehlt?: number[]) => {
    api<Zuschnitt>(mandant, `/pachtflaechen/${id}/zuschnitt`, { method: 'POST',
      body: JSON.stringify({ art, punkte, ...(gewaehlt ? { gewaehlt } : {}) }) })
      .then((z) => { setZuschnitt(z); setZuschnittFehler(''); })
      .catch((e: Error) => { setZuschnitt(null); setZuschnittFehler(e.message); });
  };
  const gezeichnet = (g: GeoJsonGeometrie | null) => {
    if (!g || !modus) { setZuschnitt(null); setLinie(null); return; }
    if (modus === 'abschneiden') {
      const pkt = g.coordinates as number[][];
      setLinie(pkt);
      zuschneiden('abschneiden', pkt, []);
    } else {
      const ring = (g.coordinates as number[][][])[0].slice(0, -1);
      zuschneiden(modus === 'nachjustieren' ? 'frei' : 'ausschneiden', ring);
    }
  };
  const teilUmschalten = (nr: number) => {
    if (!linie || !zuschnitt?.teile) return;
    const teile = zuschnitt.teile.map((t) => (t.nr === nr ? { ...t, gewaehlt: !t.gewaehlt } : t));
    setZuschnitt({ ...zuschnitt, teile });  // sofort anzeigen; Fläche und Umriss kommen vom Server
    zuschneiden('abschneiden', linie, teile.filter((t) => t.gewaehlt).map((t) => t.nr - 1));
  };
  const modusWaehlen = (m: Modus) => { setModus(m); setZuschnitt(null); setLinie(null); setZuschnittFehler(''); };

  const nutzungNeu = d?.nutzungsarten.find((n) => n.code === nutzung);
  const preisAngebot = d && d.pachtzins_berechnet && nutzung !== d.angaben.nutzungsart_code && nutzungNeu
    && d.angaben.berechnungsmodus === 'HEKTARPREIS' && nutzungNeu.standard_preis_ha !== d.angaben.preis_pro_einheit_eur
    ? nutzungNeu.standard_preis_ha : null;
  const angabenGeaendert = d ? (los.trim() !== d.angaben.los_bezeichnung || nutzung !== d.angaben.nutzungsart_code
    || (auflagen.trim() || null) !== d.angaben.auflagen || (preisAngebot !== null && preisUebernehmen)) : false;
  const aenderungen = (neu ? 1 : 0) + (angabenGeaendert ? 1 : 0);
  const freigeben = useUngespeichert(aenderungen > 0);
  const schliessen = () => { if (verwerfenErlaubt(aenderungen > 0)) { freigeben(); abbrechen(); } };

  const senden = async (version: string) => {
    setLaeuft(true);
    setFehler('');
    try {
      await schreiben(mandant, `/pachtflaechen/${id}`, 'PATCH', { version, ...(neu ? { geometrie: neu } : {}),
        ...(angabenGeaendert ? { angaben: { los_bezeichnung: los, nutzungsart_code: nutzung, auflagen,
          ...(preisAngebot !== null && preisUebernehmen ? { preis_pro_einheit_eur: preisAngebot } : {}) } } : {}) },
      { grund });
      freigeben();
      if (vorschlag) await vorschlagUebernommen(mandant, vorschlag.erfassungId, `Umriss von ${los} angepasst (Vertrag ${nummer})`);
      else fertig();
    } catch (e) {
      if (e instanceof KonfliktFehler) setKonflikt(e);
      else if (e instanceof BegruendungFehler) {
        setFehler(e.message);
        window.setTimeout(() => document.getElementById('begruendung')?.focus());
      } else setFehler((e as Error).message);
    } finally {
      setLaeuft(false);
    }
  };
  const speichern = (ev: FormEvent) => {
    ev.preventDefault();
    if (!aenderungen) { setFehler('Es gibt nichts zu speichern.'); return; }
    if (!grund.trim()) {
      setFehler('Bitte einen Grund der Änderung angeben.');
      document.getElementById('begruendung')?.focus();
      return;
    }
    if (d) senden(d.version);
  };

  const zeichnen = useMemo(() => (d && modus ? { werkzeug: modus === 'abschneiden' ? 'linie' as const : 'flaeche' as const,
    geaendert: gezeichnet, start: modus === 'nachjustieren' ? alsPolygon((vorschlag?.geometrie as GeoJsonGeometrie | undefined) ?? d.geometrie) : null,
    schluessel: `${modus}-${d.version}` } : undefined),
  [modus, d?.version]);  // eslint-disable-line react-hooks/exhaustive-deps

  if (!d) {
    return <section className="detail">{fehler ? <p className="warnung" role="alert">{fehler}</p>
      : <Laedt />}</section>;
  }
  const hilfe = MODI.find((x) => x.id === modus)?.hilfe;
  return (
    <div className="liste-detail mit-detail">
      <section className="liste detail bearbeitung" aria-labelledby="pfb-titel">
        <div className="detail-kopf">
          <div><h1 id="pfb-titel">Pachtfläche bearbeiten</h1>
            <p className="leise">{d.angaben.los_bezeichnung} · Vertrag {d.angaben.vertragsnummer} ·
              {' '}{zahl(d.flaeche_m2, 2)} m² ({zahl(d.flaeche_m2 / 10000, 4)} ha)</p></div>
          <button type="button" className="leise-knopf" onClick={schliessen} aria-label="Bearbeiten abbrechen"><Schliessen /></button>
        </div>
        <PflichtHinweis />
        {konflikt ? (
          <div className="konflikt" role="alertdialog" aria-labelledby="pfb-konflikt">
            <h2 id="pfb-konflikt">Inzwischen geändert</h2>
            <p>Jemand anderes – im Web oder im QGIS-Plugin – hat diese Pachtfläche geändert, während Sie bearbeitet haben.
              Die Karte zeigt den aktuellen Umriss gestrichelt.</p>
            <div className="knoepfe">
              <button type="button" className="haupt-knopf" disabled={laeuft}
                onClick={() => { const v = konflikt.version; setKonflikt(null); senden(v); }}>Meine Änderung trotzdem speichern</button>
              <button type="button" className="leise-knopf" onClick={() => { setKonflikt(null); modusWaehlen(null); setLaden((x) => x + 1); }}>
                Aktuellen Stand laden</button>
            </div>
          </div>
        ) : (
          <form onSubmit={speichern} noValidate>
            <fieldset className="umriss">
              <legend>Umriss ändern</legend>
              {d.moeglich.grund && <p className="hinweis">{d.moeglich.grund}</p>}
              <div className="knoepfe" role="group" aria-label="Werkzeug">
                {MODI.map((x) => (
                  <button key={x.id} type="button" className="leise-knopf" aria-pressed={modus === x.id}
                    disabled={x.id === 'nachjustieren' ? !d.moeglich.nachjustieren : !d.moeglich.zuschneiden}
                    aria-describedby={x.id !== 'nachjustieren' && !d.moeglich.zuschneiden ? 'pfb-kein-zuschnitt' : undefined}
                    onClick={() => modusWaehlen(modus === x.id ? null : x.id)}>{x.titel}</button>))}
              </div>
              {!d.moeglich.zuschneiden && (  /* Begründung sichtbar statt nur im title (#361) */
                <p className="grund-deaktiviert" id="pfb-kein-zuschnitt">
                  Neu zuschneiden ist nur bei Pachtflächen aus genau einem Flurstück möglich.</p>)}
              <p className="leise" aria-live="polite">{hilfe ?? 'Kein Werkzeug gewählt – der Umriss bleibt.'}
                {' '}Gezeichnet wird nur in der freien Fläche des Flurstücks; was darüber hinausragt, wird abgeschnitten.</p>
              {zuschnittFehler && <p className="warnung" role="alert">{zuschnittFehler}</p>}
              {zuschnitt?.teile && (
                <fieldset className="teile">
                  <legend>Teile – welche gehören zur Pachtfläche?</legend>
                  {zuschnitt.teile.map((t) => (
                    <label key={t.nr}><input type="checkbox" checked={t.gewaehlt} onChange={() => teilUmschalten(t.nr)} />
                      {' '}Teil {t.nr}: {zahl(t.flaeche_m2, 2)} m² ({zahl(t.anteil_prozent, 1)} % des Flurstücks)</label>))}
                </fieldset>)}
              {grenze && d.aktiv && (
                <details className="erweitert">
                  <summary>Erweitert</summary>
                  <p><button type="button" className="leise-knopf" onClick={grenze}>Gemeinsame Grenze mit einer Nachbarfläche
                    verschieben …</button></p>
                  <p className="leise klein">Ein Stützpunkt auf der Grenze zu einer angrenzenden Pachtfläche wird gezogen, die
                    Nachbarfläche folgt; beide werden zusammen gespeichert.</p>
                </details>)}
              {neu && (
                <p className="erfolg" aria-live="polite">Neue Fläche: {zahl(zuschnitt?.flaeche_m2 ?? 0, 2)} m² – vorher
                  {' '}{zahl(d.flaeche_m2, 2)} m², Differenz {zahl((zuschnitt?.flaeche_m2 ?? 0) - d.flaeche_m2, 2)} m².</p>)}
            </fieldset>

            <fieldset>
              <legend>Angaben</legend>
              <div className="formular">
                <div className="feld"><label htmlFor="pfb-los">Los-Bezeichnung *</label>
                  <input id="pfb-los" value={los} maxLength={100} onChange={(e) => setLos(e.target.value)} /></div>
                <div className="feld"><label htmlFor="pfb-nutzung">Nutzungsart</label>
                  <select id="pfb-nutzung" value={nutzung} onChange={(e) => { setNutzung(e.target.value); setPreisUebernehmen(false); }}>
                    {d.nutzungsarten.map((n) => <option key={n.code} value={n.code}>{n.bezeichnung}</option>)}
                  </select></div>
                <div className="feld breit"><label htmlFor="pfb-auflagen">Auflagen</label>
                  <input id="pfb-auflagen" value={auflagen} onChange={(e) => setAuflagen(e.target.value)}
                    placeholder="z. B. kein Umbruch, 5 m Gewässerrandstreifen" /></div>
              </div>
              {preisAngebot !== null && (
                <label><input type="checkbox" checked={preisUebernehmen} onChange={(e) => setPreisUebernehmen(e.target.checked)} />
                  {' '}Standardpreis der Nutzungsart übernehmen: {zahl(d.angaben.preis_pro_einheit_eur, 2)} € / ha →
                  {' '}{zahl(preisAngebot, 2)} € / ha</label>)}
            </fieldset>

            {neu && (
              <section className="vorschau-folgen" aria-labelledby="pfb-folgen">
                <h2 id="pfb-folgen">Folgen</h2>
                <Pruefung {...pruefung} />
              </section>)}

            <div className="begruendung pflicht">
              <label htmlFor="begruendung">Grund der Änderung *</label>
              <textarea id="begruendung" rows={2} value={grund} onChange={(e) => setGrund(e.target.value)} aria-required
                placeholder="z. B. Grenze an Feldweg angepasst" />
            </div>
            {fehler && <p className="warnung" role="alert">{fehler}</p>}
            <div className="knoepfe">
              <button type="submit" className="haupt-knopf" disabled={laeuft || !aenderungen}>
                {laeuft ? 'Speichert …' : aenderungen ? `Speichern (${aenderungen})` : 'Speichern'}</button>
              <button type="button" className="leise-knopf" onClick={schliessen}>Abbrechen</button>
            </div>
          </form>)}

        <section aria-labelledby="pfb-protokoll">
          <h2 id="pfb-protokoll">Bearbeitungen</h2>
          {d.protokoll.length ? (
            <table className="tabelle klein">
              <thead><tr><th scope="col">Datum</th><th scope="col">Bearbeiter</th><th scope="col" className="rechts">vorher</th>
                <th scope="col" className="rechts">nachher</th><th scope="col">Grund</th></tr></thead>
              <tbody>{d.protokoll.map((p) => (
                <tr key={p.id}><td>{datum(p.ausgefuehrt_am)}</td><td>{p.bearbeiter ?? ''}</td>
                  <td className="rechts">{zahl(p.alt_flaeche_m2, 0)} m²</td><td className="rechts">{zahl(p.neu_flaeche_m2, 0)} m²</td>
                  <td>{p.bemerkung ?? ''}</td></tr>))}</tbody>
            </table>) : <p className="leise">Noch keine Bearbeitung des Umrisses.</p>}
        </section>
      </section>
      <div className="rechte-spalte">
        <Karte mandant={mandant} gross gewaehlt={nummer} zeichnen={zeichnen}
          vorschau={konflikt ? (konflikt.aktuell.geometrie as GeoJsonGeometrie) : neu} />
      </div>
    </div>
  );
}
