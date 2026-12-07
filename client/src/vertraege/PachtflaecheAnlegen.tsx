// Pachtfläche anlegen (Phase 3.2, #334) – wie der Assistent im Plugin: ganze Flurstücke (eines oder mehrere) bilden
// ein Pachtlos. Flurstücke in der Liste anhaken oder in der Karte anklicken; Nutzungsart mit Vorschlag aus ALKIS,
// Hektarpreis nur bei Pachtzinsberechnung aus den Pachtlosen. Vor dem Speichern zeigt die Vorschau die Folgen
// (Probelauf über die Datenbank: Fläche, Teilfläche, Pachtzins, Überlappungen). Adresse: /vertraege/{nr}/pachtflaeche-neu
// Nur ein Teil (#390): „Teil davon als Pachtlos (aufteilen) …“ öffnet „Flurstück aufteilen“ für die gewählten –
// aneinandergrenzenden – Flurstücke mit diesem Vertrag als Vorgabe (wie im Plugin).
import { useEffect, useRef, useState, type FormEvent } from 'react';
import { api } from '../anmeldung';
import { zahl } from '../format';
import { BegruendungFehler, schreiben } from '../bearbeiten/schreiben';
import { Karte } from '../karte/Karte';
import { Pruefung, type PruefErgebnis } from '../karte/Pruefung';
import type { GeoJsonGeometrie } from '../karte/zeichnen';
import { Laedt } from '../zustand';
import { Schliessen, Warnung } from '../symbole';
import { PflichtHinweis } from '../bearbeiten/pflicht';
import { MAX_GEBIET, useZusammenhang, zusammenhangPruefen } from '../flurstuecke/FlurstueckAufteilen';

type Nutzungsart = { code: string; bezeichnung: string; standard_preis_ha: number };
type Vorgaben = { vertrag: { id: number; vertragsnummer: string; paechter_name: string | null; status: string };
  los_bezeichnung: string; pachtzins_berechnet: boolean; nutzungsarten: Nutzungsart[] };
type Flst = { gml_id: string; nr: string; gemarkung: string | null; flur: number | null; flaeche_m2: number;
  eigentuemer: string | null; verpachtet_m2: number };
type Vorschau = { nutzungsart_code: string; preis_pro_einheit_eur: number; geometrie: GeoJsonGeometrie;
  pruefung: PruefErgebnis };

type Props = { mandant: string; nummer: string; fertig: () => void; abbrechen: () => void;
  /** „Flurstück aufteilen“ für die gewählten Flurstücke mit diesem Vertrag als Vorgabe öffnen (#390) */
  aufteilen: (gmlIds: string[]) => void };

export function PachtflaecheAnlegen({ mandant, nummer, fertig, abbrechen, aufteilen }: Props) {
  const [v, setV] = useState<Vorgaben | null>(null);
  const [bezeichnung, setBezeichnung] = useState('');
  const [nutzung, setNutzung] = useState('');
  const [nutzungVonHand, setNutzungVonHand] = useState(false);
  const [vorschlag, setVorschlag] = useState<string | null>(null);
  const [preis, setPreis] = useState('');
  const [gewaehlt, setGewaehlt] = useState<string[]>([]);
  const [suche, setSuche] = useState('');
  const [nurGemeinde, setNurGemeinde] = useState(true);
  const [liste, setListe] = useState<Flst[]>([]);
  const [vorschau, setVorschau] = useState<Vorschau | null>(null);
  const [vorschauFehler, setVorschauFehler] = useState('');
  const [prueft, setPrueft] = useState(false);
  const [grund, setGrund] = useState('');
  const [grundPflicht, setGrundPflicht] = useState('');
  const [fehler, setFehler] = useState('');
  const [laeuft, setLaeuft] = useState(false);
  const [teilFehler, setTeilFehler] = useState('');
  const zusammenhang = useZusammenhang(mandant, gewaehlt.length > 1 ? gewaehlt : []);
  const erstesFeld = useRef<HTMLInputElement>(null);
  const titel = `Pachtfläche anlegen – ${nummer}`;

  useEffect(() => {
    api<Vorgaben>(mandant, `/vertraege/${encodeURIComponent(nummer)}/pachtflaechen/vorgaben`)
      .then((d) => { setV(d); setBezeichnung(d.los_bezeichnung); window.setTimeout(() => erstesFeld.current?.focus()); })
      .catch((e: Error) => setFehler(e.message));
  }, [mandant, nummer]);
  useEffect(() => { document.title = `${titel} – Pachtverwaltung`; }, [titel]);

  // Liste der Flurstücke (gewählte zuerst) und Nutzungsvorschlag aus ALKIS
  const gewaehltText = gewaehlt.join(',');
  useEffect(() => {
    const t = window.setTimeout(() => {
      api<{ flurstuecke: Flst[]; nutzungsart_vorschlag: string | null }>(mandant, `/flurstuecke-waehlbar?${new URLSearchParams(
        { suche: suche.trim(), nur_gemeinde: String(nurGemeinde), gml_ids: gewaehltText })}`)
        .then((r) => { setListe(r.flurstuecke); setVorschlag(r.nutzungsart_vorschlag); })
        .catch((e: Error) => setFehler(e.message));
    }, 250);
    return () => window.clearTimeout(t);
  }, [mandant, suche, nurGemeinde, gewaehltText]);

  // Vorschlag übernehmen, solange nicht von Hand gewählt; Standardpreis der Nutzungsart vorbelegen
  useEffect(() => {
    if (!v || nutzungVonHand) return;
    const code = vorschlag && v.nutzungsarten.some((n) => n.code === vorschlag) ? vorschlag : nutzung || 'ACKER';
    setNutzung(code);
  }, [v, vorschlag, nutzungVonHand]);  // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    const n = v?.nutzungsarten.find((x) => x.code === nutzung);
    if (n) setPreis(String(n.standard_preis_ha));
  }, [nutzung, v]);

  // Vorschau der Folgen (Probelauf auf dem Server)
  const daten = { los_bezeichnung: bezeichnung, nutzungsart_code: nutzung || null, flurstueck_gml_ids: gewaehlt,
    ...(v?.pachtzins_berechnet ? { preis_pro_einheit_eur: Number(preis.replace(',', '.')) } : {}) };
  const datenText = JSON.stringify({ ...daten, los_bezeichnung: 'x' });  // Bezeichnung ändert die Folgen nicht
  useEffect(() => {
    if (!v || !gewaehlt.length || !nutzung) { setVorschau(null); setVorschauFehler(''); return undefined; }
    const abbruch = new AbortController();
    const t = window.setTimeout(() => {
      setPrueft(true);
      api<Vorschau>(mandant, `/vertraege/${encodeURIComponent(nummer)}/pachtflaechen/vorschau`, { method: 'POST',
        signal: abbruch.signal, body: JSON.stringify({ daten: { ...daten, los_bezeichnung: 'Vorschau' } }) })
        .then((r) => { setVorschau(r); setVorschauFehler(''); })
        .catch((e: Error) => { if (!abbruch.signal.aborted) { setVorschau(null); setVorschauFehler(e.message); } })
        .finally(() => setPrueft(false));
    }, 350);
    return () => { window.clearTimeout(t); abbruch.abort(); };
  }, [mandant, nummer, datenText, v]);  // eslint-disable-line react-hooks/exhaustive-deps

  const umschalten = (f: { gml_id: string; nr?: string }) => {
    setTeilFehler('');
    setGewaehlt((alt) => {
      const neu = alt.includes(f.gml_id) ? alt.filter((g) => g !== f.gml_id) : [...alt, f.gml_id];
      const nr = f.nr ?? liste.find((x) => x.gml_id === f.gml_id)?.nr;
      if (!alt.length && neu.length && nr && bezeichnung.trim() === 'Los -') setBezeichnung(`Los Flst. ${nr}`);
      return neu;
    });
  };

  const teilAufteilen = async () => {
    if (!gewaehlt.length) {
      setTeilFehler('Bitte zuerst das Flurstück wählen, von dem ein Teil verpachtet wird – bei einem Teil über mehrere '
        + 'Flurstücke alle, die aneinandergrenzen.');
      return;
    }
    if (gewaehlt.length > MAX_GEBIET) { setTeilFehler(`Bitte höchstens ${MAX_GEBIET} Flurstücke wählen.`); return; }
    // läuft die Prüfung noch (gerade geändert), wird hier auf das Ergebnis gewartet statt abgewiesen
    const z = gewaehlt.length < 2 ? null : zusammenhang ?? await zusammenhangPruefen(mandant, gewaehlt);
    if (z && !z.zusammenhaengend) { setTeilFehler(z.text); return; }
    aufteilen(gewaehlt);
  };

  const speichern = async (ev: FormEvent) => {
    ev.preventDefault();
    if (!gewaehlt.length) { setFehler('Bitte mindestens ein Flurstück wählen.'); return; }
    if (!bezeichnung.trim() || bezeichnung.trim() === 'Los -') { setFehler('Bitte eine Los-Bezeichnung angeben.'); return; }
    if (grundPflicht && !grund.trim()) { setFehler('Bitte eine Begründung angeben.'); return; }
    setLaeuft(true);
    setFehler('');
    try {
      await schreiben(mandant, `/vertraege/${encodeURIComponent(nummer)}/pachtflaechen`, 'POST', { daten }, { grund });
      fertig();
    } catch (e) {
      if (e instanceof BegruendungFehler) {
        setGrundPflicht(e.message);
        window.setTimeout(() => document.getElementById('begruendung')?.focus());
      } else setFehler((e as Error).message);
    } finally {
      setLaeuft(false);
    }
  };

  if (!v) {
    return <section className="detail">{fehler ? <p className="warnung" role="alert">{fehler}</p>
      : <Laedt />}</section>;
  }
  return (
    <div className="liste-detail mit-detail">
      <section className="liste detail bearbeitung" aria-labelledby="pf-titel">
        <div className="detail-kopf">
          <div><h1 id="pf-titel">Pachtfläche anlegen</h1>
            <p className="leise">Vertrag {v.vertrag.vertragsnummer}{v.vertrag.paechter_name ? ` · ${v.vertrag.paechter_name}` : ''}</p></div>
          <button type="button" className="leise-knopf" onClick={abbrechen} aria-label="Anlegen abbrechen"><Schliessen /></button>
        </div>
        <PflichtHinweis />
        <form onSubmit={speichern} noValidate>
          <div className="formular">
            <div className="feld"><label htmlFor="pf-los">Los-Bezeichnung *</label>
              <input id="pf-los" ref={erstesFeld} value={bezeichnung} maxLength={100}
                onChange={(e) => setBezeichnung(e.target.value)} /></div>
            <div className="feld"><label htmlFor="pf-nutzung">Nutzungsart *</label>
              <select id="pf-nutzung" value={nutzung} aria-describedby="pf-vorschlag"
                onChange={(e) => { setNutzung(e.target.value); setNutzungVonHand(true); }}>
                {v.nutzungsarten.map((n) => (
                  <option key={n.code} value={n.code}>{n.bezeichnung}{v.pachtzins_berechnet
                    ? ` – Standard: ${zahl(n.standard_preis_ha, 2)} €/ha` : ''}</option>))}
              </select>
              <p id="pf-vorschlag" className="leise">{vorschlag && !nutzungVonHand
                ? `Vorschlag aus ALKIS: ${v.nutzungsarten.find((n) => n.code === vorschlag)?.bezeichnung ?? vorschlag}` : ''}</p></div>
            {v.pachtzins_berechnet && (
              <div className="feld"><label htmlFor="pf-preis">Hektarpreis (€/ha)</label>
                <input id="pf-preis" inputMode="decimal" value={preis} onChange={(e) => setPreis(e.target.value)} /></div>)}
          </div>

          <fieldset className="flurstueckswahl">
            <legend>Flurstücke * <span className="leise">– ganze Flurstücke, in der Liste anhaken oder in der Karte
              anklicken</span></legend>
            <div className="werkzeuge">
              <input type="search" value={suche} onChange={(e) => setSuche(e.target.value)}
                placeholder="Flurstücksnummer oder Eigentümer" aria-label="Flurstücke suchen" />
              <label><input type="checkbox" checked={nurGemeinde} onChange={(e) => setNurGemeinde(e.target.checked)} />
                {' '}nur Eigentum der Gemeinde</label>
            </div>
            <p className="leise" aria-live="polite">{gewaehlt.length} gewählt{gewaehlt.length > 1 && zusammenhang
              ? (zusammenhang.zusammenhaengend ? ' · grenzen aneinander' : ' · grenzen nicht alle aneinander') : ''}</p>
            <div className="tabelle-rahmen niedrig">
              <table className="tabelle" aria-label="Flurstücke zur Auswahl">
                <thead><tr><th scope="col"><span className="sr-only">Wahl</span></th><th scope="col">Flurstück</th>
                  <th scope="col">Gemarkung</th><th scope="col" className="rechts">Fläche</th><th scope="col">verpachtet</th></tr></thead>
                <tbody>{liste.map((f) => (
                  <tr key={f.gml_id} className={gewaehlt.includes(f.gml_id) ? 'gewaehlt' : ''}>
                    <td><input type="checkbox" checked={gewaehlt.includes(f.gml_id)} onChange={() => umschalten(f)}
                      aria-label={`Flurstück ${f.nr}${f.gemarkung ? ` (${f.gemarkung})` : ''} wählen`} /></td>
                    <td>{f.nr}</td><td>{f.gemarkung ?? ''}{f.flur ? `, Flur ${f.flur}` : ''}</td>
                    <td className="rechts">{zahl(f.flaeche_m2, 0)} m²</td>
                    <td>{f.verpachtet_m2 >= 0.5 ? (
                      <span className="hinweis mit-symbol"><Warnung />{f.verpachtet_m2 >= f.flaeche_m2 * 0.98 ? 'ganz'
                        : `${zahl(f.verpachtet_m2, 0)} m²`}</span>) : '–'}</td></tr>))}</tbody>
              </table>
            </div>
            <div className="teil-aufteilen">
              <p className="leise" id="pf-teil-hilfe">Nur ein Teil eines Flurstücks – oder ein Teil über mehrere
                aneinandergrenzende Flurstücke? Flurstücke wählen, dann aufteilen: in der Karte die Schnittlinien
                zeichnen und das Teil diesem Vertrag zuordnen.</p>
              <button type="button" className="leise-knopf" onClick={() => void teilAufteilen()} aria-describedby="pf-teil-hilfe">
                Teil davon als Pachtlos (aufteilen) …</button>
              {teilFehler && <p className="warnung" role="alert">{teilFehler}</p>}
            </div>
          </fieldset>

          <section className="vorschau-folgen" aria-labelledby="pf-folgen">
            <h2 id="pf-folgen">Folgen</h2>
            {vorschauFehler ? <p className="warnung" role="alert">{vorschauFehler}</p>
              : vorschau ? <Pruefung ergebnis={vorschau.pruefung} fehler="" laeuft={prueft} />
                : <p className="leise" aria-live="polite">{prueft ? 'prüft …' : 'Flurstücke wählen – dann erscheinen hier Fläche und Pachtzins.'}</p>}
          </section>

          <div className={`begruendung${grundPflicht ? ' pflicht' : ''}`}>
            <label htmlFor="begruendung">Begründung{grundPflicht ? ' (vorgeschrieben)' : ' (optional)'}</label>
            {grundPflicht && <p className="hinweis" id="begruendung-hinweis">{grundPflicht}</p>}
            <textarea id="begruendung" rows={2} value={grund} onChange={(e) => setGrund(e.target.value)}
              aria-required={Boolean(grundPflicht)} aria-describedby={grundPflicht ? 'begruendung-hinweis' : undefined} />
          </div>
          {fehler && <p className="warnung" role="alert">{fehler}</p>}
          <div className="knoepfe">
            <button type="submit" className="haupt-knopf" disabled={laeuft}>{laeuft ? 'Speichert …' : 'Anlegen'}</button>
            <button type="button" className="leise-knopf" onClick={abbrechen}>Abbrechen</button>
          </div>
        </form>
      </section>
      <div className="rechte-spalte">
        <Karte mandant={mandant} gross gewaehlt={nummer} markiert={gewaehlt} vorschau={vorschau?.geometrie ?? null}
          onFlurstueck={(id) => umschalten({ gml_id: id })} />
      </div>
    </div>
  );
}
