// Aufgaben bearbeiten (Phase 2.6, #307): Formular für neue und bestehende Aufgaben, Aktionen (erledigen, verwerfen,
// wieder öffnen, Wiedervorlage, löschen), Notizen, Checkliste abhaken und erweitern – einzeln oder über den
// Kriterien-Baukasten des Plugins. Erledigen, Abhaken und Notizen auch für den Außendienst.
import { useEffect, useState, type FormEvent } from 'react';
import { api } from '../anmeldung';
import { Auswahl, Bearbeitung, Eingabe, Feld, Textbereich } from '../bearbeiten/Bearbeitung';
import { Fehleruebersicht, MitFeldfehlern, useFeldpruefung, type Feldfehler } from '../bearbeiten/feldfehler';
import { useUngespeichert, verwerfenErlaubt } from '../ungespeichert';
import { schreiben, type Werte } from '../bearbeiten/schreiben';
import { Ladezustand } from '../zustand';
import { Schliessen } from '../symbole';
import { PflichtHinweis } from '../bearbeiten/pflicht';

type Option = { code: string; titel: string };
type Kriterium = { code: string; titel: string; typ: string; hinweis: string; ops: Option[]; auswahl: Option[] | null };
export type Vorgaben = { vorschlaege: string[]; kategorien: string[]; vorlauf_tage: number;
  bearbeiter: { name: string; anmeldename: string | null }[]; prioritaeten: Option[]; status: Option[];
  bezug: Option[]; wiederholung: Option[]; objektarten: Option[]; kriterien: Record<string, Kriterium[]>;
  ohne_wert: string[] };
export type Abfrage = { objekt: string; verknuepfung: string; bedingungen: { feld: string; op: string; wert: unknown }[] };

export const FELDER = [
  { name: 'titel', titel: 'Titel' }, { name: 'beschreibung', titel: 'Beschreibung' },
  { name: 'kategorie', titel: 'Kategorie' }, { name: 'prioritaet', titel: 'Priorität' }, { name: 'status', titel: 'Status' },
  { name: 'zustaendig', titel: 'Zuständig' }, { name: 'bezug', titel: 'Fälligkeit' }, { name: 'faellig_am', titel: 'Fällig am' },
  { name: 'versatz_monate', titel: 'Monate vorher' }, { name: 'vorlauf_tage', titel: 'Vorlauf (Tage)' },
  { name: 'wiederholung', titel: 'Wiederholung' }, { name: 'wiederholung_jahre', titel: 'alle … Jahre' },
];

/** Vorgaben der Aufgaben; ein Ladefehler steht in `ladefehler` (statt endlos „lädt …“, #356). */
export function useVorgaben(mandant: string) {
  const [v, setV] = useState<Vorgaben | null>(null);
  const [ladefehler, setLadefehler] = useState('');
  useEffect(() => {
    api<Vorgaben>(mandant, '/aufgabe-vorgaben').then(setV).catch((e: Error) => setLadefehler(e.message));
  }, [mandant]);
  return { v, ladefehler };
}

/** Felder des Aufgabenformulars (für neu und bearbeiten). */
export function AufgabeFelder({ w, setze, v, mitStatus }: { w: Werte; setze: (f: string, x: unknown) => void;
  v: Vorgaben; mitStatus: boolean }) {
  const zustaendig = [...v.bearbeiter.map((b) => ({ code: b.name, titel: b.name })),
    ...(w.zustaendig && !v.bearbeiter.some((b) => b.name === w.zustaendig) ? [{ code: String(w.zustaendig), titel: String(w.zustaendig) }] : [])];
  return (
    <>
      <Feld name="titel" titel="Titel" werte={w} setze={setze} pflicht breit vorschlaege={v.vorschlaege} />
      <Feld name="kategorie" titel="Kategorie" werte={w} setze={setze} vorschlaege={v.kategorien} />
      <Auswahl name="prioritaet" titel="Priorität" werte={w} setze={setze} pflicht optionen={v.prioritaeten} />
      {mitStatus && <Auswahl name="status" titel="Status" werte={w} setze={setze} pflicht optionen={v.status} />}
      <Auswahl name="zustaendig" titel="Zuständig" werte={w} setze={setze} optionen={zustaendig} />
      <Auswahl name="bezug" titel="Fälligkeit" werte={w} setze={setze} pflicht optionen={v.bezug} />
      {w.bezug === 'FEST' && <Eingabe name="faellig_am" titel="Fällig am" werte={w} setze={setze} typ="date" pflicht />}
      {(w.bezug === 'PACHTENDE' || w.bezug === 'KUENDIGUNG') && (
        <Eingabe name="versatz_monate" titel="Monate vorher" werte={w} setze={setze} typ="number" min={0} max={60} />)}
      {w.bezug !== 'OHNE' && (
        <Eingabe name="vorlauf_tage" titel="Vorlauf (Tage)" werte={w} setze={setze} typ="number" min={0} max={365}
          hinweis="so viele Tage vorher im Arbeitskorb" />)}
      {w.bezug === 'FEST' && <Auswahl name="wiederholung" titel="Wiederholung" werte={w} setze={setze} pflicht optionen={v.wiederholung} />}
      {w.bezug === 'FEST' && w.wiederholung === 'JAHRE' && (
        <Eingabe name="wiederholung_jahre" titel="alle … Jahre" werte={w} setze={setze} typ="number" min={1} max={50} />)}
      <Textbereich name="beschreibung" titel="Beschreibung" werte={w} setze={setze} zeilen={3} />
    </>
  );
}

/** Prüfung vor dem Speichern – Fehler je Feld (#359). */
export function pruefeAufgabe(w: Werte): Feldfehler {
  const f: Feldfehler = {};
  if (!String(w.titel ?? '').trim()) f.titel = 'Bitte einen Titel angeben.';
  if (w.bezug === 'FEST' && !w.faellig_am) f.faellig_am = 'Bitte das Fälligkeitsdatum angeben.';
  return f;
}

export function AufgabeBearbeiten({ mandant, a, gespeichert, abbrechen }: { mandant: string; a: Werte & { id: number;
  version: string; titel: string }; gespeichert: () => void; abbrechen: () => void }) {
  const { v, ladefehler } = useVorgaben(mandant);
  if (!v) return <section className="detail"><Ladezustand fehler={ladefehler} /></section>;
  return (
    <Bearbeitung mandant={mandant} objekt={{ art: 'AUFGABE', schluessel: String(a.id) }} titel={a.titel}
      ausgang={Object.fromEntries(FELDER.map((f) => [f.name, a[f.name] ?? null]))} version={a.version} felder={FELDER}
      pfad={`/aufgaben/${a.id}`} pruefen={pruefeAufgabe} gespeichert={gespeichert} abbrechen={abbrechen}>
      {(w, setze) => <AufgabeFelder w={w} setze={setze} v={v} mitStatus />}
    </Bearbeitung>
  );
}

export function NeueAufgabe({ mandant, vertragsnummer, objekte, angelegt, abbrechen }: { mandant: string;
  vertragsnummer?: string; objekte?: { art: string; ids: number[]; text: string }; angelegt: (id: number) => void;
  abbrechen: () => void }) {
  const { v, ladefehler } = useVorgaben(mandant);
  const [werte, setWerte] = useState<Werte | null>(null);
  const [vertrag, setVertrag] = useState(vertragsnummer ?? '');
  const [fehler, setFehler] = useState('');
  const [laeuft, setLaeuft] = useState(false);
  useEffect(() => {
    if (v && !werte) {
      setWerte({ titel: '', prioritaet: 'NORMAL', bezug: 'FEST', wiederholung: 'EINMALIG', vorlauf_tage: v.vorlauf_tage,
        faellig_am: null, zustaendig: null });
      window.setTimeout(() => document.getElementById('feld-titel')?.focus());
    }
  }, [v, werte]);
  const [beruehrt, setBeruehrt] = useState(false);
  const pruefung = useFeldpruefung((w: Werte | null) => (w ? pruefeAufgabe(w) : {}), werte);
  const freigeben = useUngespeichert(beruehrt);
  if (!v || !werte) return <section className="detail"><Ladezustand fehler={ladefehler} /></section>;
  const setze = (f: string, x: unknown) => { setWerte((w) => ({ ...w, [f]: x })); setBeruehrt(true); };
  const schliessen = () => { if (verwerfenErlaubt(beruehrt)) { freigeben(); abbrechen(); } };

  const speichern = async (ev: FormEvent) => {
    ev.preventDefault();
    setFehler('');
    if (!pruefung.pruefe()) return;
    setLaeuft(true);
    try {
      let vertrag_id: number | null = null;
      if (vertrag.trim()) {
        vertrag_id = (await api<{ id: number }>(mandant, `/vertraege/${encodeURIComponent(vertrag.trim())}`)).id;
      }
      const r = await schreiben<{ id: number }>(mandant, '/aufgaben', 'POST', { daten: { ...werte, vertrag_id },
        objekte: objekte ? { art: objekte.art, ids: objekte.ids } : null });
      freigeben();
      angelegt(r.id);
    } catch (e) {
      setFehler((e as Error).message);
    } finally {
      setLaeuft(false);
    }
  };

  return (
    <section className="detail bearbeitung" aria-label="Neue Aufgabe">
      <div className="detail-kopf">
        <div><h2>Neue Aufgabe</h2>{objekte && <p className="leise">Checkliste: {objekte.text}</p>}</div>
        <button type="button" className="leise-knopf" onClick={schliessen} aria-label="Anlegen abbrechen"><Schliessen /></button>
      </div>
      <PflichtHinweis />
      <form onSubmit={speichern} noValidate>
        <Fehleruebersicht fehler={pruefung.fehler} verweis={pruefung.uebersicht} />
        <MitFeldfehlern fehler={pruefung.fehler}>
          <div className="formular">
            <div className="feld">
              <label htmlFor="feld-vertrag">Vertrag (Nummer, optional)</label>
              <input id="feld-vertrag" value={vertrag} onChange={(e) => { setVertrag(e.target.value); setBeruehrt(true); }}
                placeholder="z. B. PV-2024-001" />
            </div>
            <AufgabeFelder w={werte} setze={setze} v={v} mitStatus={false} />
          </div>
        </MitFeldfehlern>
        {fehler && <p className="warnung" role="alert">{fehler}</p>}
        <div className="knoepfe">
          <button type="submit" className="haupt-knopf" disabled={laeuft}>{laeuft ? 'Speichert …' : 'Anlegen'}</button>
          <button type="button" className="leise-knopf" onClick={schliessen}>Abbrechen</button>
        </div>
      </form>
    </section>
  );
}

/** Aktionen am Detail: erledigen/verwerfen mit Notiz, Wiedervorlage mit Datum, wieder öffnen, löschen. */
export function AufgabeAktionen({ mandant, id, abgeschlossen, darfBearbeiten, geaendert, geloescht }: { mandant: string;
  id: number; abgeschlossen: boolean; darfBearbeiten: boolean; geaendert: (text: string) => void; geloescht: () => void }) {
  const [offen, setOffen] = useState<'' | 'erledigen' | 'verwerfen' | 'wiedervorlage' | 'loeschen'>('');
  const [notiz, setNotiz] = useState('');
  const [datum, setDatum] = useState('');
  const [fehler, setFehler] = useState('');
  const ausfuehren = async (art: string) => {
    setFehler('');
    try {
      const r = await schreiben<{ folgeaufgabe?: number | null }>(mandant, `/aufgaben/${id}/${art}`, 'POST', { notiz, datum: datum || null });
      setOffen('');
      setNotiz('');
      if (art === 'loeschen') { geloescht(); return; }
      geaendert(art === 'erledigen' ? `Erledigt.${r.folgeaufgabe ? ' Die nächste Aufgabe der Serie ist angelegt.' : ''}`
        : art === 'verwerfen' ? 'Verworfen.' : art === 'wiedervorlage' ? 'Wiedervorlage gesetzt.' : 'Wieder geöffnet.');
    } catch (e) {
      setFehler((e as Error).message);
    }
  };
  return (
    <div className="aufgabe-aktionen">
      <div className="knoepfe">
        {!abgeschlossen && <button className="haupt-knopf" onClick={() => setOffen('erledigen')}>Erledigt …</button>}
        {!abgeschlossen && darfBearbeiten && <button className="leise-knopf" onClick={() => setOffen('wiedervorlage')}>Wiedervorlage …</button>}
        {!abgeschlossen && darfBearbeiten && <button className="leise-knopf" onClick={() => setOffen('verwerfen')}>Verwerfen …</button>}
        {abgeschlossen && darfBearbeiten && <button className="leise-knopf" onClick={() => ausfuehren('wieder_oeffnen')}>Wieder öffnen</button>}
        {darfBearbeiten && <button className="leise-knopf" onClick={() => setOffen('loeschen')}>Löschen …</button>}
      </div>
      {(offen === 'erledigen' || offen === 'verwerfen') && (
        <div className="aktion-eingabe">
          <label htmlFor="aktion-notiz">{offen === 'erledigen' ? 'Vermerk zur Erledigung (optional)' : 'Grund (optional)'}</label>
          <textarea id="aktion-notiz" rows={2} value={notiz} onChange={(e) => setNotiz(e.target.value)} autoFocus />
          <div className="knoepfe">
            <button className="haupt-knopf" onClick={() => ausfuehren(offen)}>{offen === 'erledigen' ? 'Als erledigt abschließen' : 'Verwerfen'}</button>
            <button className="leise-knopf" onClick={() => setOffen('')}>Abbrechen</button>
          </div>
        </div>
      )}
      {offen === 'wiedervorlage' && (
        <div className="aktion-eingabe">
          <label htmlFor="aktion-datum">Wieder vorlegen am</label>
          <input id="aktion-datum" type="date" value={datum} onChange={(e) => setDatum(e.target.value)} autoFocus />
          <div className="knoepfe">
            <button className="haupt-knopf" onClick={() => ausfuehren('wiedervorlage')} disabled={!datum}>Übernehmen</button>
            <button className="leise-knopf" onClick={() => setOffen('')}>Abbrechen</button>
          </div>
        </div>
      )}
      {offen === 'loeschen' && (
        <div className="aktion-eingabe" role="alertdialog" aria-label="Aufgabe löschen">
          <p>Die Aufgabe mit Checkliste und Notizen wird endgültig gelöscht.</p>
          <div className="knoepfe">
            <button className="haupt-knopf gefahr" onClick={() => ausfuehren('loeschen')}>Endgültig löschen</button>
            <button className="leise-knopf" onClick={() => setOffen('')}>Abbrechen</button>
          </div>
        </div>
      )}
      {fehler && <p className="warnung" role="alert">{fehler}</p>}
    </div>
  );
}

/** Einträge zur Checkliste hinzufügen: einzeln über die Suche oder über Kriterien (Baukasten des Plugins). */
export function ObjekteHinzufuegen({ mandant, id, abfrage, fertig, abbrechen }: { mandant: string; id: number;
  abfrage: Abfrage | null; fertig: (text: string) => void; abbrechen: () => void }) {
  const { v, ladefehler } = useVorgaben(mandant);
  const [modus, setModus] = useState<'kriterien' | 'einzeln'>(abfrage ? 'kriterien' : 'einzeln');
  const [art, setArt] = useState(abfrage?.objekt ?? 'VERTRAG');
  const [suche, setSuche] = useState('');
  const [treffer, setTreffer] = useState<{ id: number; text: string }[]>([]);
  const [gewaehlt, setGewaehlt] = useState<number[]>([]);
  const [k, setK] = useState<Abfrage>(abfrage ?? { objekt: 'VERTRAG', verknuepfung: 'UND', bedingungen: [] });
  const [pruefung, setPruefung] = useState<{ anzahl: number; beschreibung: string; vorschau: { id: number; text: string }[] } | null>(null);
  const [fehler, setFehler] = useState('');

  useEffect(() => {
    if (modus !== 'einzeln' || suche.trim().length < 2 || art === 'PACHTLOS') { setTreffer([]); return; }
    const t = window.setTimeout(() => {
      const p = new URLSearchParams({ suche: suche.trim(), groesse: '10', ...(art === 'PAECHTER' ? { filter: 'alle' } : {}) });
      api<{ eintraege: Record<string, unknown>[] }>(mandant, `/${art === 'VERTRAG' ? 'vertraege' : 'paechter'}?${p}`)
        .then((r) => setTreffer(r.eintraege.map((e) => ({ id: Number(e.id), text: art === 'VERTRAG'
          ? `${e.vertragsnummer} – ${e.paechter_name ?? ''}` : `${e.name} (${e.partei_nr})` }))))
        .catch(() => undefined);
    }, 300);
    return () => window.clearTimeout(t);
  }, [mandant, modus, suche, art]);
  useEffect(() => setPruefung(null), [k]);
  if (!v) return <section className="detail"><Ladezustand fehler={ladefehler} /></section>;
  const pruefen = () => api<NonNullable<typeof pruefung>>(mandant, '/aufgabe-kriterien/pruefen',
    { method: 'POST', body: JSON.stringify({ abfrage: k }) }).then((p) => { setPruefung(p); setFehler(''); })
    .catch((e: Error) => setFehler(e.message));
  const uebernehmen = async () => {
    try {
      if (modus === 'einzeln') {
        const r = await schreiben<{ neu: number }>(mandant, `/aufgaben/${id}/objekte`, 'POST', { art, ids: gewaehlt });
        fertig(`${r.neu} Eintrag/Einträge hinzugefügt.`);
      } else {
        const r = await schreiben<{ neu: number }>(mandant, `/aufgaben/${id}/kriterien`, 'PUT', { abfrage: k });
        fertig(`Kriterien gespeichert – ${r.neu} Eintrag/Einträge neu in der Liste.`);
      }
    } catch (e) {
      setFehler((e as Error).message);
    }
  };

  return (
    <section className="detail bearbeitung" aria-label="Einträge hinzufügen">
      <div className="detail-kopf">
        <div><h2>Einträge hinzufügen</h2><p className="leise">Verträge, Pächter oder Pachtlose für die Checkliste</p></div>
        <button type="button" className="leise-knopf" onClick={abbrechen} aria-label="Schließen"><Schliessen /></button>
      </div>
      <PflichtHinweis />
      <fieldset className="ziel-wahl">
        <legend>Wie?</legend>
        <label><input type="radio" name="modus" checked={modus === 'einzeln'} onChange={() => setModus('einzeln')} /> einzeln suchen</label>
        <label><input type="radio" name="modus" checked={modus === 'kriterien'} onChange={() => setModus('kriterien')}
          aria-describedby="kriterien-hinweis" /> nach Kriterien</label>
        <span id="kriterien-hinweis" className="feld-hinweis">Kriterien bleiben an der Aufgabe gespeichert; die Liste lässt sich
          später neu ermitteln, bei Wiederholung auch automatisch.</span>
      </fieldset>
      {modus === 'einzeln' ? (
        <>
          <div className="formular">
            <div className="feld"><label htmlFor="obj-art">Art</label>
              <select id="obj-art" value={art} onChange={(e) => { setArt(e.target.value); setGewaehlt([]); }}>
                {v.objektarten.filter((o) => o.code !== 'PACHTLOS').map((o) => <option key={o.code} value={o.code}>{o.titel}</option>)}
              </select></div>
            <div className="feld breit"><label htmlFor="obj-suche">Suchen</label>
              <input id="obj-suche" type="search" value={suche} onChange={(e) => setSuche(e.target.value)} autoFocus /></div>
          </div>
          <ul className="checkliste">{treffer.map((t) => (
            <li key={t.id}><label><input type="checkbox" checked={gewaehlt.includes(t.id)}
              onChange={(e) => setGewaehlt(e.target.checked ? [...gewaehlt, t.id] : gewaehlt.filter((x) => x !== t.id))} /> {t.text}</label></li>))}</ul>
        </>
      ) : (
        <div className="kriterien">
          <KriterienFelder v={v} k={k} setK={setK} />
          <div className="knoepfe">
            <button type="button" className="leise-knopf" onClick={pruefen}>Treffer anzeigen</button>
          </div>
          {pruefung && (
            <div className="hinweise vorschau-folgen" role="status"><strong>{pruefung.anzahl} Treffer</strong> – {pruefung.beschreibung}
              <ul>{pruefung.vorschau.map((x) => <li key={x.id}>{x.text}</li>)}</ul>
              {pruefung.anzahl > pruefung.vorschau.length && <p className="leise">… und {pruefung.anzahl - pruefung.vorschau.length} weitere</p>}</div>)}
        </div>
      )}
      {fehler && <p className="warnung" role="alert">{fehler}</p>}
      <div className="knoepfe">
        <button type="button" className="haupt-knopf" onClick={uebernehmen}
          disabled={modus === 'einzeln' ? !gewaehlt.length : !pruefung}>
          {modus === 'einzeln' ? `${gewaehlt.length} hinzufügen` : 'Kriterien übernehmen'}</button>
        <button type="button" className="leise-knopf" onClick={abbrechen}>Abbrechen</button>
      </div>
    </section>
  );
}

/** Kriterien-Baukasten (Objektart, Verknüpfung, Bedingungen) – Aufgaben (#307) und eigene Auswertungen (#374). */
export function KriterienFelder({ v, k, setK }: { v: Pick<Vorgaben, 'objektarten' | 'kriterien' | 'ohne_wert'>;
  k: Abfrage; setK: (k: Abfrage) => void }) {
  const felder = v.kriterien[k.objekt] ?? [];
  const bedingung = (i: number, teil: Partial<Abfrage['bedingungen'][number]>) =>
    setK({ ...k, bedingungen: k.bedingungen.map((b, j) => (j === i ? { ...b, ...teil } : b)) });
  return (
    <>
    <div className="formular">
      <div className="feld"><label htmlFor="k-objekt">Objekte</label>
        <select id="k-objekt" value={k.objekt} onChange={(e) => setK({ objekt: e.target.value, verknuepfung: k.verknuepfung, bedingungen: [] })}>
          {v.objektarten.map((o) => <option key={o.code} value={o.code}>{o.titel}</option>)}
        </select></div>
      <div className="feld"><label htmlFor="k-verknuepfung">Bedingungen verknüpfen</label>
        <select id="k-verknuepfung" value={k.verknuepfung} onChange={(e) => setK({ ...k, verknuepfung: e.target.value })}>
          <option value="UND">alle müssen zutreffen</option><option value="ODER">eine genügt</option>
        </select></div>
    </div>
    <ol className="bedingungen">{k.bedingungen.map((bd, i) => {
      const f = felder.find((x) => x.code === bd.feld) ?? felder[0];
      const ohneWert = v.ohne_wert.includes(bd.op);
      const monate = bd.op === 'in_monaten' || bd.op === 'vor_monaten';
      return (
        <li key={i} className="bedingung">
          <select aria-label={`Bedingung ${i + 1}: Feld`} value={bd.feld}
            onChange={(e) => { const nf = felder.find((x) => x.code === e.target.value)!;
              bedingung(i, { feld: nf.code, op: nf.ops[0].code, wert: nf.typ === 'auswahl' ? [] : '' }); }}>
            {felder.map((x) => <option key={x.code} value={x.code}>{x.titel}</option>)}
          </select>
          <select aria-label={`Bedingung ${i + 1}: Vergleich`} value={bd.op} onChange={(e) => bedingung(i, { op: e.target.value })}>
            {f.ops.map((o) => <option key={o.code} value={o.code}>{o.titel}</option>)}
          </select>
          {!ohneWert && f.typ === 'auswahl' && f.auswahl && (
            <select multiple aria-label={`Bedingung ${i + 1}: Werte`} value={(bd.wert as string[]) ?? []}
              onChange={(e) => bedingung(i, { wert: Array.from(e.target.selectedOptions).map((o) => o.value) })}>
              {f.auswahl.map((o) => <option key={o.code} value={o.code}>{o.titel}</option>)}
            </select>)}
          {!ohneWert && f.typ !== 'auswahl' && (
            <input aria-label={`Bedingung ${i + 1}: Wert`} type={f.typ === 'zahl' || monate ? 'number' : f.typ === 'datum' ? 'date' : 'text'}
              value={String(bd.wert ?? '')} onChange={(e) => bedingung(i, { wert: f.typ === 'zahl' || monate ? Number(e.target.value) : e.target.value })} />)}
          <button type="button" className="leise-knopf klein" aria-label={`Bedingung ${i + 1} entfernen`}
            onClick={() => setK({ ...k, bedingungen: k.bedingungen.filter((_, j) => j !== i) })}><Schliessen /></button>
        </li>);
    })}</ol>
      <div className="knoepfe">
        <button type="button" className="leise-knopf" onClick={() => setK({ ...k, bedingungen: [...k.bedingungen,
          { feld: felder[0].code, op: felder[0].ops[0].code, wert: felder[0].typ === 'auswahl' ? [] : '' }] })}>+ Bedingung</button>
      </div>
    </>
  );
}
