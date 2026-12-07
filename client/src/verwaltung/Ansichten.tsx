// Ansichten pflegen (Phase 4.6, #372): die Kartenfilter-Vorlagen des Plugins im Web anlegen, ändern und löschen –
// Regeln zu ALKIS-Merkmalen, Pachtdaten und Lage (Gebiet gezeichnet oder aus einer GeoJSON-Datei), UND/ODER, mit
// Live-Zähler. Eine Ansicht gilt für Karte, Vertrags- und Pächterliste. Recht „stammdaten_pflegen“.
// Adresse: /{mandant}/verwaltung/ansichten[/{id}|/neu]
import { useEffect, useMemo, useRef, useState } from 'react';
import { api } from '../anmeldung';
import { schreiben } from '../bearbeiten/schreiben';
import { Fehleruebersicht, MitFeldfehlern, useFeldfehler, useFeldpruefung, type Feldfehler } from '../bearbeiten/feldfehler';
import { useUngespeichert } from '../ungespeichert';
import { zahl } from '../format';
import { Badge } from '../badge';
import { Laedt } from '../zustand';
import { Karte } from '../karte/Karte';
import type { GeoJsonGeometrie } from '../karte/zeichnen';
import { ansichtenGeaendert, useAnsicht } from '../ansicht';

type Option = { code: string; titel: string };
type PachtFeld = { code: string; titel: string; typ: string; ops: Option[]; auswahl: Option[] | null };
type Katalog = { alkis: { code: string; titel: string; typ: string }[]; alkis_ops: Option[]; pacht: PachtFeld[];
  raum_ops: Option[]; ohne_wert: string[] };
type Art = 'alkis' | 'pacht' | 'raum';
type Regel = { field: string; operator: string; value?: unknown; wkt?: string; layer?: string; anzahl?: number;
  geometrie?: GeoJsonGeometrie; flaeche_ha?: number };
type Ansicht = { id: number; name: string; beschreibung: string; kombination: string; regeln: Regel[];
  regel_texte: string[]; anwendbar: boolean; nur_plugin: boolean; im_plugin_aktiv: boolean };
type Gebiet = { wkt: string; anzahl: number; flaeche_ha: number; geometrie: GeoJsonGeometrie };

const art = (r: Regel): Art => (r.field === 'raum' ? 'raum' : r.field.startsWith('pacht:') ? 'pacht' : 'alkis');

function neueRegel(a: Art, k: Katalog): Regel {
  if (a === 'raum') return { field: 'raum', operator: 'schneidet', layer: 'Gebiet' };
  if (a === 'pacht') {
    const f = k.pacht[0];
    return { field: f.code, operator: f.ops[0].code, value: f.typ === 'auswahl' ? [] : '' };
  }
  return { field: k.alkis[0].code, operator: 'ILIKE', value: '' };
}

// --- Liste ----------------------------------------------------------------------------------------------------------

export function AnsichtenSeite({ mandant, id, oeffne, zurueck }: { mandant: string; id: number | 'neu' | null;
  oeffne: (id: number | 'neu') => void; zurueck: () => void }) {
  if (id !== null) return <AnsichtBearbeiten key={String(id)} mandant={mandant} id={id} zurueck={zurueck} />;
  return <AnsichtenListe mandant={mandant} oeffne={oeffne} />;
}

function AnsichtenListe({ mandant, oeffne }: { mandant: string; oeffne: (id: number | 'neu') => void }) {
  const [liste, setListe] = useState<Ansicht[] | null>(null);
  const [fehler, setFehler] = useState('');
  const [meldung, setMeldung] = useState(() => {
    try { return sessionStorage.getItem('pacht-ansicht-meldung') ?? ''; } catch { return ''; }
  });
  const [loeschen, setLoeschen] = useState<number | null>(null);
  const { meine, waehlen } = useAnsicht(mandant);
  const laden = () => api<{ ansichten: Ansicht[] }>(mandant, '/ansichten/verwaltung').then((d) => setListe(d.ansichten))
    .catch((e: Error) => setFehler(e.message));
  useEffect(() => { laden(); try { sessionStorage.removeItem('pacht-ansicht-meldung'); } catch { /* egal */ } }, [mandant]);

  const entfernen = async (a: Ansicht) => {
    setFehler('');
    try {
      await schreiben(mandant, `/ansichten/${a.id}`, 'DELETE', undefined);
      setMeldung(`Ansicht „${a.name}“ gelöscht.`);
      setLoeschen(null);
      ansichtenGeaendert();
      laden();
    } catch (e) { setFehler((e as Error).message); }
  };

  return (
    <div className="ansichten">
      <h2>Ansichten</h2>
      <p className="leise">Eine Ansicht blendet in der Karte nur die passenden Flurstücke und Pachtflächen ein und gilt
        ebenso für die Vertrags- und die Pächterliste. Jede Person wählt ihre Ansicht selbst. Dieselben Ansichten nutzt
        das QGIS-Plugin (Kartenfilter-Vorlagen).</p>
      <div className="knoepfe"><button type="button" className="haupt-knopf" onClick={() => oeffne('neu')}>Neue Ansicht</button></div>
      {meldung && <p className="erfolg" role="status">{meldung}</p>}
      {fehler && <p className="warnung" role="alert">{fehler}</p>}
      {liste === null ? <Laedt /> : !liste.length ? <p className="leise">Noch keine Ansichten.</p> : (
        <div className="tabelle-rahmen">
          <table className="tabelle klein statisch" aria-label="Ansichten">
            <thead><tr><th>Name</th><th>Regeln</th><th>Hinweis</th><th><span className="sr-only">Aktionen</span></th></tr></thead>
            <tbody>{liste.map((a) => (
              <tr key={a.id}>
                <td><strong>{a.name}</strong>{a.beschreibung && <><br /><span className="leise">{a.beschreibung}</span></>}</td>
                <td className="umbruch">{a.anwendbar ? a.regel_texte.join(a.kombination === 'OR' ? ' · oder · ' : ' · und · ')
                  : <span className="leise">frei bearbeitetes SQL</span>}</td>
                <td>{a.nur_plugin && <Badge art="neutral">nur im Plugin</Badge>}
                  {meine === a.id && <Badge art="info">meine Ansicht</Badge>}</td>
                <td className="aktionen-zelle">
                  {a.anwendbar && meine !== a.id && (
                    <button type="button" className="leise-knopf klein" onClick={() => waehlen(a.id)}
                      aria-label={`${a.name} als meine Ansicht wählen`}>Wählen</button>)}
                  <button type="button" className="leise-knopf klein" onClick={() => oeffne(a.id)}
                    aria-label={`${a.name} bearbeiten`}>Bearbeiten</button>
                  {loeschen === a.id ? (<>
                    <button type="button" className="leise-knopf klein gefahr-text" onClick={() => entfernen(a)}>
                      Wirklich löschen</button>
                    <button type="button" className="leise-knopf klein" onClick={() => setLoeschen(null)}>Nein</button>
                  </>) : (
                    <button type="button" className="leise-knopf klein" onClick={() => setLoeschen(a.id)}
                      aria-label={`${a.name} löschen`}>Löschen</button>)}
                </td></tr>))}</tbody>
          </table>
        </div>)}
    </div>);
}

// --- Bearbeiten -----------------------------------------------------------------------------------------------------

function NameFeld({ wert, setze }: { wert: string; setze: (s: string) => void }) {
  const f = useFeldfehler('name');
  return (
    <div className="feld"><label htmlFor="feld-name">Name *</label>
      <input id="feld-name" value={wert} maxLength={120} onChange={(e) => setze(e.target.value)} aria-required {...f.attribute} />
      {f.meldung}</div>);
}

function AnsichtBearbeiten({ mandant, id, zurueck }: { mandant: string; id: number | 'neu'; zurueck: () => void }) {
  const [k, setK] = useState<Katalog | null>(null);
  const [vorlage, setVorlage] = useState<Ansicht | null>(null);
  const [name, setName] = useState('');
  const [beschreibung, setBeschreibung] = useState('');
  const [kombination, setKombination] = useState('AND');
  const [regeln, setRegeln] = useState<Regel[]>([]);
  const [geaendert, setGeaendert] = useState(false);
  const [zaehler, setZaehler] = useState<{ flurstuecke: number; pachtflaechen: number } | null>(null);
  const [zaehlerHinweis, setZaehlerHinweis] = useState('');
  const [fehler, setFehler] = useState('');
  const [speichert, setSpeichert] = useState(false);
  const werte = useMemo(() => ({ name }), [name]);
  const pruefung = useFeldpruefung((w: { name: string }): Feldfehler => ({ name: w.name.trim() ? '' : 'Bitte einen Namen angeben.' }), werte);
  useUngespeichert(geaendert);

  useEffect(() => {
    api<Katalog>(mandant, '/ansichten/katalog').then((kat) => {
      setK(kat);
      if (id === 'neu') { setRegeln([neueRegel('pacht', kat)]); return; }
      api<{ ansichten: Ansicht[] }>(mandant, '/ansichten/verwaltung').then((d) => {
        const a = d.ansichten.find((x) => x.id === id);
        if (!a) { setFehler('Ansicht nicht gefunden.'); return; }
        setVorlage(a); setName(a.name); setBeschreibung(a.beschreibung); setKombination(a.kombination);
        setRegeln(a.regeln.length ? a.regeln : [neueRegel('pacht', kat)]);
      }).catch((e: Error) => setFehler(e.message));
    }).catch((e: Error) => setFehler(e.message));
  }, [mandant, id]);

  // Live-Zähler (verzögert)
  const regelnText = JSON.stringify(regeln.map(({ geometrie: _g, flaeche_ha: _f, ...r }) => r));
  useEffect(() => {
    if (!k || !regeln.length) return;
    const t = window.setTimeout(() => {
      api<{ flurstuecke: number; pachtflaechen: number }>(mandant, '/ansichten/zaehlen',
        { method: 'POST', body: JSON.stringify({ regeln: JSON.parse(regelnText), kombination }) })
        .then((z) => { setZaehler(z); setZaehlerHinweis(''); })
        .catch((e: Error) => { setZaehler(null); setZaehlerHinweis(e.message); });
    }, 500);
    return () => window.clearTimeout(t);
  }, [mandant, k, regelnText, kombination]);

  const aendern = (i: number, teil: Partial<Regel>) => {
    setRegeln((alt) => alt.map((r, j) => (j === i ? { ...r, ...teil } : r)));
    setGeaendert(true);
  };
  const speichern = async () => {
    if (!pruefung.pruefe()) return;
    setFehler('');
    setSpeichert(true);
    try {
      const rumpf = { name, beschreibung, kombination, regeln: JSON.parse(regelnText) };
      if (id === 'neu') await schreiben(mandant, '/ansichten', 'POST', rumpf);
      else await schreiben(mandant, `/ansichten/${id}`, 'PUT', rumpf);
      setGeaendert(false);
      ansichtenGeaendert();
      try { sessionStorage.setItem('pacht-ansicht-meldung', `Ansicht „${name.trim()}“ gespeichert.`); } catch { /* egal */ }
      window.setTimeout(() => zurueck(), 0);
    } catch (e) { setFehler((e as Error).message); } finally { setSpeichert(false); }
  };

  if (!k || (id !== 'neu' && !vorlage)) return fehler ? <p className="warnung" role="alert">{fehler}</p> : <Laedt />;
  return (
    <div className="ansichten ansicht-bearbeiten">
      <h2>{id === 'neu' ? 'Neue Ansicht' : `Ansicht „${vorlage?.name ?? ''}“ bearbeiten`}</h2>
      {vorlage?.nur_plugin && (
        <p className="hinweis">Diese Ansicht besteht im Plugin aus frei bearbeitetem SQL. Beim Speichern wird es durch die
          Regeln unten ersetzt.</p>)}
      {vorlage?.im_plugin_aktiv && <p className="leise">Im Plugin ist diese Ansicht gerade als Kartenfilter aktiv;
        Änderungen gelten dort nach „Aktualisieren“.</p>}
      <Fehleruebersicht fehler={pruefung.fehler} verweis={pruefung.uebersicht} />
      {fehler && <p className="warnung" role="alert">{fehler}</p>}
      <MitFeldfehlern fehler={pruefung.fehler}>
        <div className="formular">
          <NameFeld wert={name} setze={(s) => { setName(s); setGeaendert(true); }} />
          <div className="feld breit"><label htmlFor="feld-beschreibung">Beschreibung</label>
            <input id="feld-beschreibung" value={beschreibung} onChange={(e) => { setBeschreibung(e.target.value); setGeaendert(true); }} /></div>
          <div className="feld"><label htmlFor="feld-kombination">Regeln verknüpfen</label>
            <select id="feld-kombination" value={kombination} onChange={(e) => { setKombination(e.target.value); setGeaendert(true); }}>
              <option value="AND">alle müssen zutreffen (UND)</option><option value="OR">eine genügt (ODER)</option>
            </select></div>
        </div>
      </MitFeldfehlern>

      <h3>Regeln</h3>
      <ol className="regeln">{regeln.map((r, i) => (
        <RegelZeile key={i} mandant={mandant} k={k} nr={i + 1} r={r} aendern={(t) => aendern(i, t)}
          artWechseln={(a) => { setRegeln((alt) => alt.map((x, j) => (j === i ? neueRegel(a, k) : x))); setGeaendert(true); }}
          entfernen={regeln.length > 1 ? () => { setRegeln((alt) => alt.filter((_, j) => j !== i)); setGeaendert(true); } : undefined} />))}
      </ol>
      <div className="knoepfe">
        <button type="button" className="leise-knopf" onClick={() => { setRegeln([...regeln, neueRegel('pacht', k)]); setGeaendert(true); }}>
          Regel hinzufügen</button>
      </div>
      <p className="ansicht-zaehler" aria-live="polite">
        {zaehler ? <>Ergibt <strong>{zahl(zaehler.flurstuecke)}</strong> Flurstück(e) und{' '}
          <strong>{zahl(zaehler.pachtflaechen)}</strong> Pachtfläche(n).</>
          : <span className="leise">{zaehlerHinweis || 'wird gezählt …'}</span>}</p>
      <div className="knoepfe">
        <button type="button" className="haupt-knopf" onClick={speichern} disabled={speichert}>Speichern</button>
        <button type="button" className="leise-knopf" onClick={() => zurueck()}>Abbrechen</button>
      </div>
    </div>);
}

function RegelZeile({ mandant, k, nr, r, aendern, artWechseln, entfernen }: { mandant: string; k: Katalog; nr: number;
  r: Regel; aendern: (t: Partial<Regel>) => void; artWechseln: (a: Art) => void; entfernen?: () => void }) {
  const a = art(r);
  const beschriftung = (t: string) => `Regel ${nr}: ${t}`;
  return (
    <li className="regel">
      <div className="regel-zeile">
        <select aria-label={beschriftung('Art')} value={a} onChange={(e) => artWechseln(e.target.value as Art)}>
          <option value="pacht">Pachtdaten</option><option value="alkis">ALKIS-Merkmal</option><option value="raum">Lage</option>
        </select>
        {a === 'alkis' && <AlkisRegel mandant={mandant} k={k} r={r} aendern={aendern} beschriftung={beschriftung} />}
        {a === 'pacht' && <PachtRegel k={k} r={r} aendern={aendern} beschriftung={beschriftung} />}
        {a === 'raum' && <RaumRegel mandant={mandant} k={k} r={r} aendern={aendern} beschriftung={beschriftung} />}
        {entfernen && <button type="button" className="leise-knopf klein" onClick={entfernen}
          aria-label={beschriftung('entfernen')}>Entfernen</button>}
      </div>
    </li>);
}

function AlkisRegel({ mandant, k, r, aendern, beschriftung }: { mandant: string; k: Katalog; r: Regel;
  aendern: (t: Partial<Regel>) => void; beschriftung: (t: string) => string }) {
  const [vorschlaege, setVorschlaege] = useState<string[]>([]);
  useEffect(() => {
    api<string[]>(mandant, `/ansichten/vorschlaege?feld=${encodeURIComponent(r.field)}`).then(setVorschlaege)
      .catch(() => setVorschlaege([]));
  }, [mandant, r.field]);
  const liste = `vorschlaege-${r.field}`;
  return (<>
    <select aria-label={beschriftung('Merkmal')} value={r.field} onChange={(e) => aendern({ field: e.target.value, value: '' })}>
      {k.alkis.map((f) => <option key={f.code} value={f.code}>{f.titel}</option>)}
    </select>
    <select aria-label={beschriftung('Vergleich')} value={r.operator} onChange={(e) => aendern({ operator: e.target.value })}>
      {k.alkis_ops.map((o) => <option key={o.code} value={o.code}>{o.titel}</option>)}
    </select>
    <input aria-label={beschriftung('Wert')} value={String(r.value ?? '')} list={liste}
      onChange={(e) => aendern({ value: e.target.value })} />
    <datalist id={liste}>{vorschlaege.map((v) => <option key={v} value={v} />)}</datalist>
  </>);
}

function PachtRegel({ k, r, aendern, beschriftung }: { k: Katalog; r: Regel; aendern: (t: Partial<Regel>) => void;
  beschriftung: (t: string) => string }) {
  const f = k.pacht.find((x) => x.code === r.field) ?? k.pacht[0];
  const ohneWert = k.ohne_wert.includes(r.operator);
  const monate = r.operator === 'in_monaten' || r.operator === 'vor_monaten';
  return (<>
    <select aria-label={beschriftung('Merkmal')} value={f.code} onChange={(e) => {
      const nf = k.pacht.find((x) => x.code === e.target.value)!;
      aendern({ field: nf.code, operator: nf.ops[0].code, value: nf.typ === 'auswahl' ? [] : '' });
    }}>{k.pacht.map((x) => <option key={x.code} value={x.code}>{x.titel}</option>)}</select>
    <select aria-label={beschriftung('Vergleich')} value={r.operator} onChange={(e) => aendern({ operator: e.target.value })}>
      {f.ops.map((o) => <option key={o.code} value={o.code}>{o.titel}</option>)}
    </select>
    {!ohneWert && f.typ === 'auswahl' && f.auswahl && (
      <fieldset className="werte-wahl"><legend className="sr-only">{beschriftung('Werte')}</legend>
        {f.auswahl.map((o) => {
          const gewaehlt = Array.isArray(r.value) ? (r.value as string[]) : [];
          return (
            <label key={o.code}><input type="checkbox" checked={gewaehlt.includes(o.code)}
              onChange={(e) => aendern({ value: e.target.checked ? [...gewaehlt, o.code] : gewaehlt.filter((x) => x !== o.code) })} />
              {' '}{o.titel}</label>);
        })}
      </fieldset>)}
    {!ohneWert && f.typ !== 'auswahl' && (
      <input aria-label={beschriftung(monate ? 'Monate' : 'Wert')} value={String(r.value ?? '')}
        type={f.typ === 'datum' && !monate ? 'date' : f.typ === 'zahl' || monate ? 'number' : 'text'}
        onChange={(e) => aendern({ value: e.target.value })} />)}
  </>);
}

/** Ausdehnung einer GeoJSON-Geometrie [x0, y0, x1, y1] (zum Hinzoomen). */
function ausdehnung(g: GeoJsonGeometrie): number[] | null {
  const e = [Infinity, Infinity, -Infinity, -Infinity];
  const sammeln = (k: unknown): void => {
    if (Array.isArray(k) && typeof k[0] === 'number') {
      const [x, y] = k as number[];
      e[0] = Math.min(e[0], x); e[1] = Math.min(e[1], y); e[2] = Math.max(e[2], x); e[3] = Math.max(e[3], y);
    } else if (Array.isArray(k)) k.forEach(sammeln);
  };
  sammeln(g.coordinates);
  return Number.isFinite(e[0]) ? e : null;
}

function RaumRegel({ mandant, k, r, aendern, beschriftung }: { mandant: string; k: Katalog; r: Regel;
  aendern: (t: Partial<Regel>) => void; beschriftung: (t: string) => string }) {
  const [zeichnen, setZeichnen] = useState(false);
  const [zeigen, setZeigen] = useState(false);  // Gebiet in der Karte (#389)
  const [zeichnung, setZeichnung] = useState<GeoJsonGeometrie | null>(null);
  const [fehler, setFehler] = useState('');
  const datei = useRef<HTMLInputElement>(null);
  // gespeicherte Gebiete der räumlichen Abfrage (#373)
  const [gespeichert, setGespeichert] = useState<{ id: number; name: string }[]>([]);
  useEffect(() => {
    api<{ gebiete: { id: number; name: string }[] }>(mandant, '/raum/vorgaben')
      .then((v) => setGespeichert(v.gebiete)).catch(() => undefined);
  }, [mandant]);
  const gespeichertWaehlen = async (id: string) => {
    if (!id) return;
    setFehler('');
    try {
      const g = await api<Gebiet & { name: string }>(mandant, `/raum/gebiete/${id}/ansicht`,
        { method: 'POST', body: JSON.stringify({ lage: r.operator }) });
      aendern({ wkt: g.wkt, anzahl: g.anzahl, layer: g.name, geometrie: g.geometrie, flaeche_ha: g.flaeche_ha });
    } catch (e) { setFehler((e as Error).message); }
  };

  const gebiet = async (geojson: unknown, lage: string, layer: string) => {
    setFehler('');
    try {
      const g = await api<Gebiet>(mandant, '/ansichten/gebiet', { method: 'POST', body: JSON.stringify({ geojson, lage }) });
      aendern({ wkt: g.wkt, anzahl: g.anzahl, layer, geometrie: g.geometrie, flaeche_ha: g.flaeche_ha, operator: lage });
      return true;
    } catch (e) { setFehler((e as Error).message); return false; }
  };
  const mit25832 = (g: unknown) => ({ type: 'Feature', crs: { type: 'name', properties: { name: 'EPSG:25832' } }, geometry: g });
  const lageWechseln = async (lage: string) => {
    // „liegt ganz in“ braucht ein um die Toleranz gepuffertes Gebiet (wie im Plugin)
    if (r.geometrie && (lage === 'vollstaendig') !== (r.operator === 'vollstaendig')) {
      await gebiet(mit25832(r.geometrie), lage, r.layer ?? 'Gebiet');
    } else aendern({ operator: lage });
  };
  const laden = async (f: File | undefined) => {
    if (!f) return;
    try {
      const inhalt = JSON.parse(await f.text());
      await gebiet(inhalt, r.operator, f.name.replace(/\.(geo)?json$/i, ''));
    } catch { setFehler('Die Datei ist kein gültiges GeoJSON.'); }
  };

  return (<>
    <select aria-label={beschriftung('Lage')} value={r.operator} onChange={(e) => lageWechseln(e.target.value)}>
      {k.raum_ops.map((o) => <option key={o.code} value={o.code}>{o.titel.replace(' … m', '')}</option>)}
    </select>
    {r.operator === 'abstand' && (
      <input aria-label={beschriftung('Abstand in Metern')} type="number" min={0} max={10000} value={String(r.value ?? '')}
        onChange={(e) => aendern({ value: e.target.value })} />)}
    <span className="regel-gebiet">{r.wkt
      ? `Gebiet „${r.layer ?? 'Gebiet'}“${r.anzahl ? ` (${r.anzahl} Fläche(n)` : ''}${r.flaeche_ha ? `, ${zahl(r.flaeche_ha, 2)} ha` : ''}${r.anzahl ? ')' : ''}`
      : 'noch kein Gebiet'}</span>
    {r.geometrie && (
      <button type="button" className="leise-knopf klein" aria-expanded={zeigen && !zeichnen}
        onClick={() => { setZeigen(!zeigen); setZeichnen(false); }}>Gebiet in der Karte zeigen</button>)}
    <button type="button" className="leise-knopf klein" onClick={() => { setZeichnen(!zeichnen); setZeichnung(null); }}
      aria-expanded={zeichnen}>Gebiet zeichnen …</button>
    <button type="button" className="leise-knopf klein" onClick={() => datei.current?.click()}>GeoJSON laden …</button>
    {gespeichert.length > 0 && (
      <select aria-label={beschriftung('Gespeichertes Gebiet')} value="" onChange={(e) => gespeichertWaehlen(e.target.value)}>
        <option value="">Gespeichertes Gebiet …</option>
        {gespeichert.map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}
      </select>)}
    <input ref={datei} type="file" accept=".geojson,.json,application/geo+json" hidden aria-label={beschriftung('GeoJSON-Datei')}
      onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ''; laden(f); }} />
    {fehler && <p className="warnung regel-voll" role="alert">{fehler}</p>}
    {zeigen && !zeichnen && r.geometrie && (
      <div className="regel-voll regel-karte">
        <Karte mandant={mandant} vorschau={r.geometrie} zoomAuf={ausdehnung(r.geometrie)} />
      </div>)}
    {zeichnen && (
      <div className="regel-voll regel-karte">
        <p className="leise">Fläche in der Karte zeichnen: Punkte setzen, mit Doppelklick abschließen.</p>
        <Karte mandant={mandant} zeichnen={{ werkzeug: 'flaeche', geaendert: setZeichnung }}
          vorschau={r.geometrie ?? null} />
        <div className="knoepfe">
          <button type="button" className="haupt-knopf" disabled={!zeichnung} onClick={async () => {
            if (zeichnung && await gebiet(mit25832(zeichnung), r.operator, 'Gezeichnetes Gebiet')) setZeichnen(false);
          }}>Gebiet übernehmen</button>
          <button type="button" className="leise-knopf" onClick={() => setZeichnen(false)}>Abbrechen</button>
        </div>
      </div>)}
  </>);
}
