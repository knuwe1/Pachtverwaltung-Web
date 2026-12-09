// Flurstück aufteilen (Phase 3.5, #337) – wie der Assistent im Plugin (flurstueck_aufteilen_dialog.py) über
// core/gliederung.py: ein Flurstück oder ein Gebiet aus mehreren aneinandergrenzenden Flurstücken wird in einem
// Durchgang in Teile zerlegt; jedes Teil gehört danach genau einem Los (vorhandenes, neues) oder ist unverpachtet.
// 1. Übersicht der Lose  2. Schnittlinien in der Karte  3. Zuordnung je Teil  4. Folgen je Vertrag, Grund, Speichern.
// Adresse: /flurstuecke/aufteilen/{gml_id[,gml_id…]}; aus einem Vertrag (#390, „Pachtfläche anlegen“, Pachtlos über
// mehrere Flurstücke): /vertraege/{nr}/aufteilen/{gml_id[,…]} – der Vertrag ist Vorgabe für neue Pachtlose.
import { useEffect, useMemo, useState, type FormEvent } from 'react';
import { api } from '../anmeldung';
import { betrag, zahl } from '../format';
import { BegruendungFehler, schreiben } from '../bearbeiten/schreiben';
import { Karte, type KartenTeil } from '../karte/Karte';
import type { GeoJsonGeometrie } from '../karte/zeichnen';
import { alsZahl, BetragFeld } from '../vertraege/PachtflaechenAktionen';
import { Laedt } from '../zustand';
import { Schliessen, Warnung } from '../symbole';
import { aussendienstVorschlagAbholen } from '../uebergabe';
import { vorschlagUebernommen } from '../aussendienst/vorschlag';

export type Nutzungsart = { code: string; bezeichnung: string; standard_preis_ha: number };
type Los = { id: number; los_bezeichnung: string; vertrag_id: number; vertragsnummer: string; paechter_name: string | null;
  nutzungsart: string | null; im_flurstueck_m2: number; anteil_prozent: number; ganz: boolean; andere_flurstuecke: boolean };
export type Uebersicht = {
  flurstueck: { flurstueck_nr: string; flaeche_m2: number; flurnummer: number | null; geometrie: GeoJsonGeometrie;
    ausdehnung: number[] };
  gml_ids: string[]; lose: Los[]; ueberlagernd: Los[]; doppelt_m2: number; gebiet: boolean; gegliedert: boolean;
  teilflaechen: { id: number; bezeichnung: string; status: string; geometrie: GeoJsonGeometrie }[];
  pachtzins_berechnet: boolean; betrag_bezeichnung: string; leere_lose: 'beenden' | 'loeschen';
  nutzungsarten: Nutzungsart[]; nutzungsart_vorschlag: string | null };
type Teil = { nr: number; wkt: string; flaeche_m2: number; anteil_prozent: number; geometrie: GeoJsonGeometrie;
  lose: { los_id: number; los_bezeichnung: string; vertragsnummer: string; anteil_prozent: number }[];
  vorschlag: { ziel: string; los_id?: number; bezeichnung?: string | null } | null };
/** Zuordnung je Teil: '' offen, 'los:ID', 'frei', 'neu:Vertragsnummer', 'neu:' (anderer Vertrag) */
type Zuordnung = { wahl: string; vertrag: string; bezeichnung: string };
type VorschauLos = { id: number | null; los_bezeichnung: string; vorher_m2: number; nachher_m2: number;
  art: 'bleibt' | 'geaendert' | 'neu' | 'leer' };
type Vorschau = { vertraege: { vertrag_id: number; vertragsnummer: string; paechter_name: string | null;
  pachtzins_pauschal_eur: number | null; vorher_m2: number; nachher_m2: number; lose: VorschauLos[]; geaendert: boolean;
  anpassbar: boolean; keine_aktive_mehr: boolean }[];
  leere_lose: { id: number; los_bezeichnung: string; vertragsnummer: string }[]; unverpachtet_m2: number;
  vertraege_ohne_pachtflaeche: { vertrag_id: number; vertragsnummer: string; paechter_name: string | null }[];
  leere_lose_aktion: 'beenden' | 'loeschen'; pachtzins_berechnet: boolean; betrag_bezeichnung: string };

const ha = (m2: number) => `${zahl(m2 / 10000, 4)} ha`;
const heute = () => new Date().toISOString().slice(0, 10);

function ausVorschlag(t: Teil): Zuordnung {
  const v = t.vorschlag;
  if (v?.ziel === 'los' && v.los_id) return { wahl: `los:${v.los_id}`, vertrag: '', bezeichnung: '' };
  if (v?.ziel === 'unverpachtet') return { wahl: 'frei', vertrag: '', bezeichnung: v.bezeichnung ?? '' };
  return { wahl: '', vertrag: '', bezeichnung: '' };
}

/** Teil mit Zuordnung für den Server; null, solange die Zuordnung unvollständig ist. */
function eintrag(t: Teil, z: Zuordnung): Record<string, unknown> | null {
  const basis = { nr: t.nr, wkt: t.wkt, flaeche_m2: t.flaeche_m2, bezeichnung: z.bezeichnung.trim() };
  if (z.wahl.startsWith('los:')) return { ...basis, ziel: 'los', los_id: Number(z.wahl.slice(4)) };
  if (z.wahl === 'frei') return { ...basis, ziel: 'unverpachtet' };
  if (z.wahl.startsWith('neu:')) {
    const nr = z.wahl.slice(4) || z.vertrag.trim();
    return nr ? { ...basis, ziel: 'neues_los', vertragsnummer: nr } : null;
  }
  return null;
}

/** Vertragsnummern als Vorschläge (Suche nach Nummer oder Pächter), z. B. für ein neues Pachtlos. */
export function useVertragsvorschlaege(mandant: string, suche: string): { vertragsnummer: string; paechter_name: string | null }[] {
  const [liste, setListe] = useState<{ vertragsnummer: string; paechter_name: string | null }[]>([]);
  useEffect(() => {
    const t = window.setTimeout(() => {
      api<{ eintraege: { vertragsnummer: string; paechter_name: string | null }[] }>(mandant,
        `/vertraege?${new URLSearchParams({ suche: suche.trim(), groesse: '20' })}`)
        .then((r) => setListe(r.eintraege)).catch(() => undefined);
    }, 250);
    return () => window.clearTimeout(t);
  }, [mandant, suche]);
  return liste;
}

export type Zusammenhang = { flurstuecke: { gml_id: string; nr: string; flurnummer: number | null; gruppe: number | null }[];
  nicht_gefunden: string[]; zusammenhaengend: boolean; text: string };
/** Höchstzahl der Flurstücke, die gemeinsam aufgeteilt werden (wie im Plugin) */
export const MAX_GEBIET = 30;

/** Prüfung sofort (z. B. beim Klick, solange der Hook noch rechnet); Fehler kommen als nicht zusammenhängend zurück. */
export function zusammenhangPruefen(mandant: string, gmlIds: string[]): Promise<Zusammenhang> {
  return api<Zusammenhang>(mandant, `/gliederung/zusammenhang?${new URLSearchParams({ gml_ids: gmlIds.join(',') })}`)
    .catch((e: Error) => ({ flurstuecke: [], nicht_gefunden: [], zusammenhaengend: false, text: e.message }));
}

/** Grenzen die gewählten Flurstücke aneinander (#390)? Prüft der Server mit der Regel des Plugins; null = noch offen. */
export function useZusammenhang(mandant: string, gmlIds: string[]): Zusammenhang | null {
  const [z, setZ] = useState<Zusammenhang | null>(null);
  const ids = gmlIds.join(',');
  useEffect(() => {
    setZ(null);
    if (!ids) return undefined;
    if (gmlIds.length > MAX_GEBIET) {
      setZ({ flurstuecke: [], nicht_gefunden: [], zusammenhaengend: false,
        text: `Bitte höchstens ${MAX_GEBIET} Flurstücke auf einmal aufteilen (${gmlIds.length} gewählt).` });
      return undefined;
    }
    let aktuell = true;
    const t = window.setTimeout(() => {
      api<Zusammenhang>(mandant, `/gliederung/zusammenhang?${new URLSearchParams({ gml_ids: ids })}`)
        .then((x) => { if (aktuell) setZ(x); })
        .catch((e: Error) => { if (aktuell) setZ({ flurstuecke: [], nicht_gefunden: [], zusammenhaengend: false, text: e.message }); });
    }, 200);
    return () => { aktuell = false; window.clearTimeout(t); };
  }, [mandant, ids]);  // eslint-disable-line react-hooks/exhaustive-deps
  return z;
}

type Props = { mandant: string; gmlIds: string[]; fertig: () => void; abbrechen: () => void;
  /** Vertragsnummer als Vorgabe für neue Pachtlose (wie `vertrag_vorgabe` im Plugin): steht in der Zuordnung oben */
  vertragVorgabe?: string };

export function FlurstueckAufteilen({ mandant, gmlIds, fertig, abbrechen, vertragVorgabe }: Props) {
  // Flächenvorschlag aus dem Außendienst (#400): Umriss als Ausschnitt (geschlossene Schnittlinie), Grund vorbelegt
  const [vorschlag] = useState(() => aussendienstVorschlagAbholen());
  const startLinien = useMemo(() => {
    const g = vorschlag?.geometrie;
    if (!g) return [];
    const ring = g.type === 'MultiPolygon' ? (g.coordinates as number[][][][])[0][0] : (g.coordinates as number[][][])[0];
    return [ring];
  }, [vorschlag]);
  const [u, setU] = useState<Uebersicht | null>(null);
  const [linien, setLinien] = useState<number[][][]>(startLinien);
  const [kanten, setKanten] = useState(true);
  const [grenzen, setGrenzen] = useState(false);
  const [teile, setTeile] = useState<Teil[]>([]);
  const [zuordnung, setZuordnung] = useState<Zuordnung[]>([]);
  const [markiert, setMarkiert] = useState<number | null>(null);
  const [teileFehler, setTeileFehler] = useState('');
  const [v, setV] = useState<Vorschau | null>(null);
  const [vorschauFehler, setVorschauFehler] = useState('');
  const [nutzung, setNutzung] = useState('');
  const [preis, setPreis] = useState('');
  const [betraege, setBetraege] = useState<Record<string, string>>({});
  const [beendetAm, setBeendetAm] = useState(heute());
  const [grund, setGrund] = useState(vorschlag?.grund ?? '');
  const [fehler, setFehler] = useState('');
  const [laeuft, setLaeuft] = useState(false);
  /** Verträge, die danach keine aktive Pachtfläche mehr haben, ausdrücklich bestätigt */
  const [ohneBestaetigt, setOhneBestaetigt] = useState(false);
  const [vertragSuche, setVertragSuche] = useState('');
  const vorschlaege = useVertragsvorschlaege(mandant, vertragSuche);
  const ids = gmlIds.join(',');

  useEffect(() => {
    api<Uebersicht>(mandant, `/gliederung?${new URLSearchParams({ gml_ids: ids })}`)
      .then((x) => {
        setU(x); setKanten(x.gegliedert); setFehler('');
        const n = x.nutzungsarten.find((a) => a.code === x.nutzungsart_vorschlag) ?? x.nutzungsarten[0];
        if (n) { setNutzung(n.code); setPreis(String(n.standard_preis_ha).replace('.', ',')); }
      })
      .catch((e: Error) => setFehler(e.message));
  }, [mandant, ids]);
  const wort = u?.gebiet ? 'Flurstücke' : 'Flurstück';
  useEffect(() => { document.title = `${wort} aufteilen – Pachtverwaltung`; }, [wort]);

  // Teile bilden – maßgeblich ist der Server (Einrasten, Gliederung)
  useEffect(() => {
    if (!u) return;
    api<{ teile: Teil[] }>(mandant, '/gliederung/teile', { method: 'POST', body: JSON.stringify({ gml_ids: gmlIds,
      linien, mit_gliederung: kanten, flurstuecksgrenzen: u.gebiet && grenzen }) })
      .then((r) => { setTeile(r.teile); setZuordnung(r.teile.map(ausVorschlag)); setMarkiert(null); setTeileFehler(''); })
      .catch((e: Error) => { setTeile([]); setZuordnung([]); setTeileFehler(e.message); });
  }, [mandant, u, ids, JSON.stringify(linien), kanten, grenzen]);  // eslint-disable-line react-hooks/exhaustive-deps

  const eintraege = useMemo(() => teile.map((t, i) => (zuordnung[i] ? eintrag(t, zuordnung[i]) : null)),
    [teile, zuordnung]);
  const vollstaendig = teile.length > 0 && eintraege.every(Boolean);

  // Folgen je Vertrag, sobald jedes Teil zugeordnet ist
  useEffect(() => {
    setV(null);
    setOhneBestaetigt(false);
    if (!vollstaendig) { setVorschauFehler(''); return undefined; }
    const t = window.setTimeout(() => {
      api<Vorschau>(mandant, '/gliederung/vorschau', { method: 'POST', body: JSON.stringify({ gml_ids: gmlIds,
        teile: eintraege }) })
        .then((x) => { setV(x); setVorschauFehler(''); })
        .catch((e: Error) => setVorschauFehler(e.message));
    }, 300);
    return () => window.clearTimeout(t);
  }, [mandant, ids, JSON.stringify(eintraege)]);  // eslint-disable-line react-hooks/exhaustive-deps

  const setze = (i: number, z: Partial<Zuordnung>) => setZuordnung((alt) => alt.map((x, k) => {
    if (k === i) return { ...x, ...z };
    // ein Los = ein Teil: dasselbe Los in einer anderen Zeile wird dort zurückgesetzt
    return z.wahl?.startsWith('los:') && x.wahl === z.wahl ? { ...x, wahl: '' } : x;
  }));

  const neueLose = eintraege.some((e) => e?.ziel === 'neues_los');
  const aenderung = Boolean(v?.vertraege.some((x) => x.lose.some((lo) => lo.art === 'geaendert' || lo.art === 'leer')));
  const vertraegeImGebiet = u ? [...new Map(u.lose.map((lo) => [lo.vertragsnummer, lo])).values()]
    .filter((lo) => lo.vertragsnummer !== vertragVorgabe) : [];
  const fuerVorgabe = vertragVorgabe ? `neu:${vertragVorgabe}` : '';
  const vorgabeZugeordnet = Boolean(vertragVorgabe) && (zuordnung.some((z) => z.wahl === fuerVorgabe)
    || Boolean(u?.lose.some((lo) => lo.vertragsnummer === vertragVorgabe
      && zuordnung.some((z) => z.wahl === `los:${lo.id}`))));

  const absenden = async (ev: FormEvent) => {
    ev.preventDefault();
    if (teile.length < 2 && !linien.length) { setFehler('Bitte zuerst Schnittlinien zeichnen.'); return; }
    if (!vollstaendig) { setFehler('Bitte jedem Teil eine Zuordnung geben.'); return; }
    if (!v) { setFehler(vorschauFehler || 'Die Folgen werden noch berechnet.'); return; }
    if (v.vertraege_ohne_pachtflaeche.length && !ohneBestaetigt) {
      setFehler('Bitte bestätigen, dass Verträge danach keine aktive Pachtfläche mehr haben.');
      document.getElementById('auf-ohne-pachtflaeche')?.focus();
      return;
    }
    if (aenderung && !grund.trim()) {
      setFehler('Bitte einen Grund angeben – Pachtlose ändern sich.');
      document.getElementById('begruendung')?.focus();
      return;
    }
    const pachtNeu: Record<string, number> = {};
    for (const [nr, s] of Object.entries(betraege)) {
      const z = alsZahl(s);
      if (z === null || !v.vertraege.some((x) => x.vertragsnummer === nr && x.anpassbar)) continue;
      if (Number.isNaN(z) || z < 0) { setFehler('Der Betrag muss eine Zahl ab 0 sein.'); return; }
      pachtNeu[nr] = z;
    }
    const preisZahl = alsZahl(preis);
    if (neueLose && u?.pachtzins_berechnet && (preisZahl === null || Number.isNaN(preisZahl) || preisZahl < 0)) {
      setFehler('Bitte einen gültigen Hektarpreis angeben.'); return;
    }
    setLaeuft(true);
    setFehler('');
    try {
      await schreiben(mandant, '/gliederung/aufteilen', 'POST', { gml_ids: gmlIds, teile: eintraege, pacht_neu: pachtNeu,
        ...(v.leere_lose.length && v.leere_lose_aktion === 'beenden' ? { beendet_am: beendetAm } : {}),
        ...(neueLose ? { vorlage: { nutzungsart_code: nutzung,
          ...(u?.pachtzins_berechnet ? { preis_pro_einheit_eur: preisZahl } : {}) } } : {}) }, { grund });
      if (vorschlag) await vorschlagUebernommen(mandant, vorschlag.erfassungId, `als neue Fläche aufgeteilt (${u?.flurstueck.flurstueck_nr ?? ''})`);
      else fertig();
    } catch (e) {
      setFehler(e instanceof BegruendungFehler ? 'Bitte einen Grund angeben – Pachtlose ändern sich.' : (e as Error).message);
    } finally {
      setLaeuft(false);
    }
  };

  const kartenTeile: KartenTeil[] = teile.map((t, i) => {
    const w = zuordnung[i]?.wahl ?? '';
    return { nr: t.nr, geometrie: t.geometrie, markiert: markiert === i,
      art: w.startsWith('los:') ? 'los' : w === 'frei' ? 'frei' : w.startsWith('neu:') ? 'neu' : 'offen' };
  });
  const zeichnen = useMemo(() => ({ werkzeug: 'linien' as const, schluessel: ids,
    start: startLinien.length ? { type: 'MultiLineString', coordinates: startLinien } : null,
    geaendert: (g: GeoJsonGeometrie | null) => setLinien(g ? g.coordinates as number[][][] : []) }), [ids, startLinien]);

  if (!u) {
    return <section className="detail">{fehler ? <p className="warnung" role="alert">{fehler}</p>
      : <Laedt />}</section>;
  }
  const f = u.flurstueck;
  return (
    <div className="liste-detail mit-detail">
      <section className="liste detail bearbeitung aufteilen" aria-labelledby="auf-titel">
        <div className="detail-kopf">
          <div><h1 id="auf-titel">{wort} {f.flurstueck_nr} aufteilen</h1>
            <p className="leise">{u.gebiet ? `${u.gml_ids.length} aneinandergrenzende Flurstücke` : `Flur ${f.flurnummer ?? '–'}`}
              {' '}· {ha(f.flaeche_m2)} · {u.lose.length ? `${u.lose.length} Pachtlos(e)` : 'kein Pachtlos'}</p></div>
          <button type="button" className="leise-knopf" onClick={abbrechen} aria-label="Aufteilen abbrechen"><Schliessen /></button>
        </div>
        {vertragVorgabe && <p className="hinweis" role="note">Für Vertrag {vertragVorgabe}: das Teil, das ein neues Los
          dieses Vertrags werden soll, mit „neues Pachtlos in Vertrag {vertragVorgabe}“ zuordnen; die übrigen Teile
          behalten ihr Los oder bleiben unverpachtet. Nach dem Speichern geht es zurück zum Vertrag.</p>}
        {u.doppelt_m2 >= 1 && <p className="warnung">Doppelt verpachtet: {ha(u.doppelt_m2)} – beim Aufteilen bekommt jedes
          Teil genau ein Los.</p>}
        {u.lose.length > 0 && (
          <table className="tabelle klein" aria-label="Pachtlose im Gebiet">
            <thead><tr><th scope="col">Los</th><th scope="col">Vertrag</th><th scope="col">Pächter</th>
              <th scope="col" className="rechts">Fläche hier</th><th scope="col">Umfang</th></tr></thead>
            <tbody>{u.lose.map((lo) => (
              <tr key={lo.id}><td>{lo.los_bezeichnung}</td><td>{lo.vertragsnummer}</td><td>{lo.paechter_name}</td>
                <td className="rechts">{ha(lo.im_flurstueck_m2)} ({zahl(lo.anteil_prozent, 1)} %)</td>
                <td>{(lo.ganz ? (u.gebiet ? 'ganzes Gebiet' : 'ganzes Flurstück') : 'Teil')
                  + (lo.andere_flurstuecke ? ' + andere Flurstücke' : '')}</td></tr>))}</tbody>
          </table>)}
        {u.ueberlagernd.length > 0 && <p className="leise">Überlagernde Nutzung (bleibt unberührt): {u.ueberlagernd
          .map((lo) => `${lo.los_bezeichnung} – Vertrag ${lo.vertragsnummer} (${lo.nutzungsart ?? ''})`).join(', ')}</p>}

        <form onSubmit={absenden} noValidate>
          <fieldset>
            <legend>Schnittlinien</legend>
            <p className="leise">Alle Linien in der Karte zeichnen – {u.gebiet ? 'auch über die Flurstücksgrenzen hinweg; '
              + 'ein Teil kann mehrere Flurstücke umfassen. ' : ''}Jede Linie ganz hindurch, über den Rand hinaus oder bis
              an eine andere Linie. Endet eine Linie an ihrem Anfang, entsteht ein Ausschnitt.</p>
            <label><input type="checkbox" checked={kanten} disabled={!u.gegliedert}
              onChange={(e) => setKanten(e.target.checked)} />
              {' '}{u.gebiet ? 'Vorhandene Grenzen der Lose und Teilflächen gelten mit' : 'Vorhandene Teilflächenkanten gelten mit'}</label>
            {u.gebiet && (
              <label><input type="checkbox" checked={grenzen} onChange={(e) => setGrenzen(e.target.checked)} />
                {' '}Flurstücksgrenzen teilen mit</label>)}
            <p className="leise" aria-live="polite">{linien.length} Linie(n) · {teile.length} Teil(e)</p>
            {teileFehler && <p className="warnung" role="alert">{teileFehler}</p>}
          </fieldset>

          {teile.length > 0 && (
            <fieldset>
              <legend>Teile zuordnen – jedes Teil gehört genau einem Los oder ist unverpachtet</legend>
              <datalist id="auf-vertraege">{vorschlaege.map((x) => (
                <option key={x.vertragsnummer} value={x.vertragsnummer}>{x.paechter_name ?? ''}</option>))}</datalist>
              <table className="tabelle klein aufteilen-teile" aria-label="Teile">
                <thead><tr><th scope="col">Teil</th><th scope="col" className="rechts">Fläche</th><th scope="col">Bisher</th>
                  <th scope="col">Zuordnung</th><th scope="col">Bezeichnung</th></tr></thead>
                <tbody>{teile.map((t, i) => {
                  const z = zuordnung[i] ?? { wahl: '', vertrag: '', bezeichnung: '' };
                  const doppelt = t.lose.filter((lo) => lo.anteil_prozent >= 1).length > 1;
                  return (
                    <tr key={t.nr} className={markiert === i ? 'gewaehlt' : ''} onFocus={() => setMarkiert(i)}
                      onMouseEnter={() => setMarkiert(i)}>
                      <th scope="row">Teil {t.nr}</th>
                      <td className="rechts">{ha(t.flaeche_m2)}<br /><span className="leise">{zahl(t.anteil_prozent, 1)} %</span></td>
                      <td className={doppelt ? 'warnung-text' : ''}>{t.lose.map((lo) =>
                        `${lo.los_bezeichnung} (${lo.vertragsnummer}) ${zahl(lo.anteil_prozent, 0)} %`).join(', ') || 'unverpachtet'}</td>
                      <td>
                        <select aria-label={`Zuordnung Teil ${t.nr}`} value={z.wahl}
                          onChange={(e) => setze(i, { wahl: e.target.value })}>
                          <option value="">– bitte wählen –</option>
                          {vertragVorgabe && <option value={fuerVorgabe}>
                            {`neues Pachtlos in Vertrag ${vertragVorgabe} (dieser Vertrag)`}</option>}
                          {u.lose.map((lo) => <option key={lo.id} value={`los:${lo.id}`}>
                            {lo.los_bezeichnung} – Vertrag {lo.vertragsnummer}</option>)}
                          <option value="frei">unverpachtet</option>
                          {vertraegeImGebiet.map((lo) => <option key={lo.vertragsnummer} value={`neu:${lo.vertragsnummer}`}>
                            neues Pachtlos in Vertrag {lo.vertragsnummer}</option>)}
                          <option value="neu:">neues Pachtlos in anderem Vertrag …</option>
                        </select>
                        {z.wahl === 'neu:' && (
                          <input className="abstand-oben" aria-label={`Vertrag für Teil ${t.nr}`} list="auf-vertraege"
                            value={z.vertrag} placeholder="Vertragsnummer oder Pächter"
                            onChange={(e) => { setze(i, { vertrag: e.target.value }); setVertragSuche(e.target.value); }} />)}
                      </td>
                      <td><input aria-label={`Bezeichnung Teil ${t.nr}`} value={z.bezeichnung} maxLength={100}
                        disabled={z.wahl.startsWith('los:')} onChange={(e) => setze(i, { bezeichnung: e.target.value })}
                        placeholder={z.wahl.startsWith('neu:') ? `Los Flst. ${f.flurstueck_nr} – Teil ${t.nr}`
                          : z.wahl === 'frei' ? 'automatisch (TF n)' : ''} /></td>
                    </tr>);
                })}</tbody>
              </table>
            </fieldset>)}

          {neueLose && (
            <fieldset>
              <legend>Neue Pachtlose</legend>
              <div className="formular">
                <div className="feld"><label htmlFor="auf-nutzung">Nutzungsart</label>
                  <select id="auf-nutzung" value={nutzung} onChange={(e) => {
                    setNutzung(e.target.value);
                    const n = u.nutzungsarten.find((a) => a.code === e.target.value);
                    if (n) setPreis(String(n.standard_preis_ha).replace('.', ','));
                  }}>
                    {u.nutzungsarten.map((n) => <option key={n.code} value={n.code}>{n.bezeichnung}</option>)}
                  </select>
                  {u.nutzungsart_vorschlag && <p className="leise">Vorschlag aus ALKIS: {u.nutzungsarten
                    .find((n) => n.code === u.nutzungsart_vorschlag)?.bezeichnung}</p>}</div>
                {u.pachtzins_berechnet && (
                  <div className="feld"><label htmlFor="auf-preis">Hektarpreis (€/ha)</label>
                    <input id="auf-preis" inputMode="decimal" value={preis} onChange={(e) => setPreis(e.target.value)} /></div>)}
              </div>
            </fieldset>)}

          <section className="vorschau-folgen" aria-labelledby="auf-folgen" aria-live="polite">
            <h2 id="auf-folgen">Folgen</h2>
            {!vollstaendig ? <p className="leise">Sobald jedes Teil zugeordnet ist, steht hier, was sich je Vertrag ändert.</p>
              : vorschauFehler ? <p className="warnung">{vorschauFehler}</p>
                : !v ? <p className="leise">wird berechnet …</p> : (
                  <>
                    <ul className="folgen">{v.vertraege.map((x) => (
                      <li key={x.vertragsnummer}><strong>Vertrag {x.vertragsnummer}</strong> ({x.paechter_name ?? ''}):
                        {' '}{ha(x.vorher_m2)} → <strong>{ha(x.nachher_m2)}</strong>
                        <ul>{x.lose.map((lo) => (
                          <li key={`${lo.id}-${lo.los_bezeichnung}`}>{lo.los_bezeichnung}: {
                            lo.art === 'bleibt' ? 'bleibt' : lo.art === 'neu' ? `neu, ${ha(lo.nachher_m2)}`
                              : lo.art === 'leer' ? <strong>geht leer aus – wird {v.leere_lose_aktion === 'loeschen'
                                ? 'gelöscht' : 'beendet'}</strong> : `${ha(lo.vorher_m2)} → ${ha(lo.nachher_m2)}`}</li>))}</ul>
                      </li>))}
                      {v.unverpachtet_m2 > 0 && <li>unverpachtet: {ha(v.unverpachtet_m2)}</li>}
                    </ul>
                    {v.vertraege_ohne_pachtflaeche.length > 0 && (() => {
                      const mehrere = v.vertraege_ohne_pachtflaeche.length > 1;
                      return (
                        <div className="warnung" role="status">
                          <p><Warnung /> {mehrere ? 'Diese Verträge haben' : 'Dieser Vertrag hat'} danach keine aktive
                            Pachtfläche mehr: {v.vertraege_ohne_pachtflaeche.map((x) =>
                              `${x.vertragsnummer}${x.paechter_name ? ` (${x.paechter_name})` : ''}`).join(', ')}.
                            {' '}Für {mehrere ? 'sie' : 'ihn'} lässt sich z. B. kein Lageplan mehr erzeugen. Bitte prüfen,
                            ob ein Teil einem Los {mehrere ? 'dieser Verträge' : 'dieses Vertrags'} zugeordnet werden soll.</p>
                          <label><input id="auf-ohne-pachtflaeche" type="checkbox" checked={ohneBestaetigt}
                            onChange={(e) => setOhneBestaetigt(e.target.checked)} /> Trotzdem so aufteilen</label>
                        </div>);
                    })()}
                    {vertragVorgabe && !vorgabeZugeordnet && <p className="hinweis">Noch kein Teil ist Vertrag
                      {' '}{vertragVorgabe} zugeordnet.</p>}
                    <div className="formular">
                      {v.leere_lose.length > 0 && v.leere_lose_aktion === 'beenden' && (
                        <div className="feld"><label htmlFor="auf-beendet">Leer ausgehende Lose beendet zum</label>
                          <input id="auf-beendet" type="date" value={beendetAm} onChange={(e) => setBeendetAm(e.target.value)} /></div>)}
                      {v.vertraege.filter((x) => x.anpassbar).map((x) => (
                        <BetragFeld key={x.vertragsnummer} id={`auf-betrag-${x.vertragsnummer}`}
                          bezeichnung={`${v.betrag_bezeichnung} ${x.vertragsnummer}`} bisher={x.pachtzins_pauschal_eur}
                          wert={betraege[x.vertragsnummer] ?? ''} berechnet={v.pachtzins_berechnet}
                          setze={(s) => setBetraege((b) => ({ ...b, [x.vertragsnummer]: s }))} />))}
                    </div>
                    {v.vertraege.some((x) => x.geaendert && !x.anpassbar) && (
                      <p className="leise">Der Pachtzins der Lose wird aus Fläche und Hektarpreis neu berechnet.</p>)}
                    {v.vertraege.some((x) => x.anpassbar && x.pachtzins_pauschal_eur !== null) && (
                      <p className="leise">Bisher: {v.vertraege.filter((x) => x.anpassbar).map((x) =>
                        `${x.vertragsnummer} ${betrag(x.pachtzins_pauschal_eur) || 'keine Angabe'}`).join(' · ')}</p>)}
                  </>)}
          </section>

          <div className={`begruendung${aenderung ? ' pflicht' : ''}`}>
            <label htmlFor="begruendung">Grund{aenderung ? ' *' : ''}</label>
            <textarea id="begruendung" rows={2} value={grund} onChange={(e) => setGrund(e.target.value)}
              aria-required={aenderung} placeholder={`z. B. ${wort} ${f.flurstueck_nr} für neuen Pächter geteilt`} />
          </div>
          {fehler && <p className="warnung" role="alert">{fehler}</p>}
          <div className="knoepfe">
            <button type="submit" className="haupt-knopf" disabled={laeuft || !v}>{laeuft ? 'Läuft …' : 'Aufteilen'}</button>
            <button type="button" className="leise-knopf" onClick={abbrechen}>Abbrechen</button>
          </div>
        </form>
      </section>
      <div className="rechte-spalte">
        <Karte mandant={mandant} gross markiert={u.gml_ids} zoomAuf={f.ausdehnung} teile={kartenTeile} zeichnen={zeichnen} />
      </div>
    </div>
  );
}
