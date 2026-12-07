// Sicherung und Wiederherstellung je Kommune (Phase 4.1, #367): GeoPackage mit allen Fachdaten und Dokumenten als
// Hintergrundaufgabe erstellen und herunterladen (Recht „personendaten_exportieren“); eine Sicherung prüfen und
// einspielen (Recht „bestand_verwalten“, nur Mandantenadministration) – ersetzen (vorher automatisch eine Sicherung,
// Begründung Pflicht) oder zusammenführen. Fortschritt live, Ergebnis mit Prüfkette.
import { useEffect, useState } from 'react';
import { api, datei, ereignisse, speichern } from '../anmeldung';
import { hochladen, schreiben } from '../bearbeiten/schreiben';
import { MitFeldfehlern, Fehleruebersicht, useFeldfehler, useFeldpruefung, type Feldfehler } from '../bearbeiten/feldfehler';
import { useUngespeichert } from '../ungespeichert';
import { zahl, zeitpunkt } from '../format';
import { Badge } from '../badge';

export type Auftrag = { id: number; art: string; status: string; angelegt_am: string; fortschritt_i: number | null;
  fortschritt_n: number | null; fortschritt_text: string | null; fehler: string | null;
  ergebnis: Record<string, any> | null };
type Pruefung = { datei_id: number; dateiname: string; groesse: number; hinweise: string[];
  info: { exported_at: string; schema_version: string; source_database: string; count_parteien: number;
    count_vertraege: number; count_pacht_flaechen: number; count_dokumente: number; enthaelt_dokumente: boolean;
    total_flaeche_ha: string; total_jahrespacht_eur: string;
    vertraege_preview: { vertragsnummer: string; paechter?: string; status?: string }[] } };

const mb = (b: number) => `${zahl(b / 1024 / 1024, 1)} MB`;
export const laeuft = (a: Auftrag | null) => !!a && (a.status === 'wartend' || a.status === 'laeuft');

export function Fortschritt({ a }: { a: Auftrag }) {
  const prozent = a.fortschritt_n ? Math.round(100 * (a.fortschritt_i ?? 0) / a.fortschritt_n) : 0;
  return (
    <>
      <progress max={100} value={prozent} aria-label="Fortschritt" />
      <p role="status">{a.status === 'wartend' ? 'Wartet auf den Start …' : a.fortschritt_text}</p>
    </>);
}

export async function verfolgen(mandant: string, a: Auftrag, setze: (a: Auftrag) => void) {
  setze(a);
  await ereignisse<Auftrag>(mandant, `/auftraege/${a.id}/verlauf`, (z) => setze({ ...a, ...z }));
  setze(await api<Auftrag>(mandant, `/auftraege/${a.id}`));
}

export function SicherungSeite({ mandant, rechte }: { mandant: string; rechte: string[] }) {
  const darfSichern = rechte.includes('personendaten_exportieren');
  const darfEinspielen = rechte.includes('bestand_verwalten');
  const [liste, setListe] = useState<Auftrag[]>([]);
  const [stand, setStand] = useState(0);
  const [fehler, setFehler] = useState('');
  const [sicherung, setSicherung] = useState<Auftrag | null>(null);

  useEffect(() => {
    api<Auftrag[]>(mandant, '/auftraege').then((l) => setListe(l.filter((a) => a.art.startsWith('sicherung_'))))
      .catch(() => setListe([]));
  }, [mandant, stand]);

  const herunterladen = async (a: Auftrag, teil?: 'vorher') => {
    try {
      const d = await datei(mandant, `/sicherung/${a.id}.gpkg${teil ? '?teil=vorher' : ''}`);
      speichern(d.blob, d.name);
    } catch (e) { setFehler((e as Error).message); }
  };
  const sichern = async () => {
    setFehler('');
    try {
      await verfolgen(mandant, await schreiben<Auftrag>(mandant, '/sicherung', 'POST', undefined), setSicherung);
      setStand((s) => s + 1);
    } catch (e) { setFehler((e as Error).message); }
  };

  return (
    <div className="sicherung">
      <h2>Sicherung</h2>
      <p className="leise">Eine Sicherung enthält den ganzen Bestand der Kommune – Pächter, Verträge, Pachtflächen,
        Gliederung, Dokumente, Aufgaben, Vorgänge und Statistik – als GeoPackage-Datei. Dieselbe Datei liest auch das
        QGIS-Plugin (Daten → GeoPackage). Sie enthält personenbezogene Daten: bitte sicher aufbewahren.</p>
      {fehler && <p className="warnung" role="alert">{fehler}</p>}

      {darfSichern && (
        <section className="tafel" aria-labelledby="sicherung-erstellen">
          <h3 id="sicherung-erstellen">Sicherung erstellen</h3>
          <div className="knoepfe">
            <button type="button" className="haupt-knopf" onClick={sichern} disabled={laeuft(sicherung)}>
              Sicherung jetzt erstellen</button>
          </div>
          {sicherung && laeuft(sicherung) && <Fortschritt a={sicherung} />}
          {sicherung?.status === 'fehler' && <p className="warnung" role="alert">{sicherung.fehler}</p>}
          {sicherung?.status === 'fertig' && sicherung.ergebnis && (
            <p role="status" className="erfolg">Sicherung erstellt: {sicherung.ergebnis.zaehler.vertraege} Verträge,{' '}
              {sicherung.ergebnis.zaehler.parteien} Pächter, {sicherung.ergebnis.zaehler.dokumente} Dokumente
              ({mb(sicherung.ergebnis.groesse)}).{' '}
              <button type="button" className="haupt-knopf" onClick={() => herunterladen(sicherung)}>Herunterladen</button></p>)}
        </section>)}

      {liste.length > 0 && (
        <section aria-labelledby="sicherung-liste">
          <h3 id="sicherung-liste">Ihre letzten Sicherungen und Wiederherstellungen</h3>
          <p className="leise klein">Die Dateien liegen 7 Tage bereit.</p>
          <div className="tabelle-rahmen">
            <table className="tabelle klein statisch" aria-label="Sicherungen und Wiederherstellungen">
              <thead><tr><th>Zeitpunkt</th><th>Art</th><th>Stand</th><th>Datei</th></tr></thead>
              <tbody>{liste.map((a) => (
                <tr key={a.id}>
                  <td>{zeitpunkt(a.angelegt_am)}</td>
                  <td>{a.art === 'sicherung_erstellen' ? 'Sicherung'
                    : `Einspielen (${a.ergebnis?.modus === 'ersetzen' ? 'ersetzt' : 'zusammengeführt'})`}</td>
                  <td>{a.status === 'fertig' ? <Badge art="erfolg">fertig</Badge>
                    : a.status === 'fehler' ? <Badge art="warnung">Fehler</Badge>
                      : <Badge art="neutral">{a.status}</Badge>}</td>
                  <td>{a.status === 'fertig' && a.art === 'sicherung_erstellen' && (
                    <button type="button" className="leise-knopf klein" onClick={() => herunterladen(a)}>
                      {a.ergebnis?.dateiname ?? 'herunterladen'}</button>)}
                  {a.status === 'fertig' && a.ergebnis?.vorher && (
                    <button type="button" className="leise-knopf klein" onClick={() => herunterladen(a, 'vorher')}>
                      Stand vor dem Einspielen</button>)}</td>
                </tr>))}</tbody>
            </table>
          </div>
        </section>)}

      {darfEinspielen
        ? <Einspielen mandant={mandant} fertig={() => setStand((s) => s + 1)} herunterladen={herunterladen} />
        : <p className="leise">Eine Sicherung einspielen darf nur die Mandantenadministration.</p>}
    </div>);
}

type Werte = { modus: string; grund: string; verstanden: boolean };
function pruefeEinspielen(w: Werte): Feldfehler {
  if (w.modus !== 'ersetzen') return {};
  return { grund: w.grund.trim() ? '' : 'Bitte einen Grund angeben.',
    verstanden: w.verstanden ? '' : 'Bitte bestätigen, dass der Bestand ersetzt wird.' };
}

function Grund({ wert, setze, gesperrt }: { wert: string; setze: (t: string) => void; gesperrt: boolean }) {
  const f = useFeldfehler('grund');
  return (
    <div className="begruendung pflicht">
      <label htmlFor="feld-grund">Grund *</label>
      <textarea id="feld-grund" rows={2} value={wert} onChange={(e) => setze(e.target.value)} {...f.attribute}
        placeholder="z. B. Wiederherstellung nach Fehlbedienung" disabled={gesperrt} />
      {f.meldung}
    </div>);
}

function Verstanden({ wert, setze, gesperrt }: { wert: boolean; setze: (b: boolean) => void; gesperrt: boolean }) {
  const f = useFeldfehler('verstanden');
  return (
    <div className="feld">
      <label><input id="feld-verstanden" type="checkbox" checked={wert} onChange={(e) => setze(e.target.checked)}
        {...f.attribute} disabled={gesperrt} />{' '}
        Ich habe verstanden: Alle jetzigen Pächter, Verträge, Flächen, Dokumente und Vorgänge der Kommune werden durch
        den Stand der Sicherung ersetzt. *</label>
      {f.meldung}
    </div>);
}

function Einspielen({ mandant, fertig, herunterladen }: { mandant: string; fertig: () => void;
  herunterladen: (a: Auftrag, teil?: 'vorher') => void }) {
  const [p, setP] = useState<Pruefung | null>(null);
  const [laedt, setLaedt] = useState(false);
  const [modus, setModus] = useState<'zusammenfuehren' | 'ersetzen'>('zusammenfuehren');
  const [grund, setGrund] = useState('');
  const [verstanden, setVerstanden] = useState(false);
  const [auftrag, setAuftrag] = useState<Auftrag | null>(null);
  const [fehler, setFehler] = useState('');
  const werte = { modus, grund, verstanden };
  const pruefung = useFeldpruefung(pruefeEinspielen, werte);
  useUngespeichert(!!p && !auftrag);

  const pruefen = async (f: File | undefined) => {
    setP(null); setAuftrag(null); setFehler(''); setVerstanden(false);
    if (!f) return;
    setLaedt(true);
    try { setP(await hochladen<Pruefung>(mandant, '/sicherung/pruefen', f, { dateiname: f.name })); }
    catch (e) { setFehler((e as Error).message); }
    finally { setLaedt(false); }
  };
  const einspielen = async () => {
    if (!p) return;
    if (!pruefung.pruefe()) return;
    setFehler('');
    try {
      const a = await schreiben<Auftrag>(mandant, '/sicherung/einspielen', 'POST', { datei_id: p.datei_id, modus },
        { grund: modus === 'ersetzen' ? grund : undefined });
      await verfolgen(mandant, a, setAuftrag);
      fertig();
    } catch (e) { setFehler((e as Error).message); }
  };

  const i = p?.info;
  const erg = auftrag?.status === 'fertig' ? auftrag.ergebnis : null;
  return (
    <section className="tafel" aria-labelledby="sicherung-einspielen">
      <h3 id="sicherung-einspielen">Sicherung einspielen</h3>
      <div className="feld"><label htmlFor="sicherung-datei">GeoPackage-Datei (.gpkg)</label>
        <input id="sicherung-datei" type="file" accept=".gpkg" disabled={laeuft(auftrag)}
          onChange={(e) => {
            const f = e.target.files?.[0];
            e.target.value = '';  // dieselbe Datei lässt sich erneut wählen (sonst kein „change“)
            pruefen(f);
          }} /></div>
      {laedt && <p role="status" className="leise">Datei wird geprüft …</p>}
      {fehler && <p className="warnung" role="alert">{fehler}</p>}
      {p && i && (
        <>
          <dl className="felder abstand" aria-label="Inhalt der Sicherung">
            <dt>Datei</dt><dd>{p.dateiname} ({mb(p.groesse)})</dd>
            <dt>Erstellt</dt><dd>{i.exported_at} aus „{i.source_database}“ (Stand {i.schema_version})</dd>
            <dt>Inhalt</dt><dd>{i.count_vertraege} Verträge, {i.count_parteien} Pächter, {i.count_pacht_flaechen} Pachtflächen,{' '}
              {i.count_dokumente} Dokumente</dd>
            <dt>Fläche, Jahrespacht</dt><dd>{i.total_flaeche_ha} ha · {i.total_jahrespacht_eur} €</dd>
          </dl>
          {p.hinweise.map((h) => <p key={h} className="hinweis">{h}</p>)}
          <Fehleruebersicht fehler={pruefung.fehler} verweis={pruefung.uebersicht} />
          <MitFeldfehlern fehler={pruefung.fehler}>
            <fieldset className="auswahl-gruppe" disabled={laeuft(auftrag)}>
              <legend>Wie einspielen?</legend>
              <label><input type="radio" name="sicherung-modus" checked={modus === 'zusammenfuehren'}
                onChange={() => setModus('zusammenfuehren')} />{' '}<strong>Zusammenführen</strong> – fehlende Pächter, Verträge
                und Dokumente ergänzen; Vorhandenes bleibt (Abgleich über Pächter- und Vertragsnummer).</label>
              <label><input type="radio" name="sicherung-modus" checked={modus === 'ersetzen'}
                onChange={() => setModus('ersetzen')} />{' '}<strong>Ersetzen</strong> – der ganze Bestand wird durch die
                Sicherung ersetzt (Wiederherstellung, Umzug). Vorher entsteht automatisch eine Sicherung des jetzigen Stands.</label>
            </fieldset>
            {modus === 'ersetzen' && (
              <>
                <Grund wert={grund} setze={setGrund} gesperrt={laeuft(auftrag)} />
                <Verstanden wert={verstanden} setze={setVerstanden} gesperrt={laeuft(auftrag)} />
              </>)}
          </MitFeldfehlern>
          <div className="knoepfe">
            <button type="button" className={`haupt-knopf${modus === 'ersetzen' ? ' gefahr' : ''}`} onClick={einspielen}
              disabled={laeuft(auftrag) || auftrag?.status === 'fertig'}>
              {modus === 'ersetzen' ? 'Bestand ersetzen' : 'Zusammenführen'}</button>
          </div>
        </>)}
      {auftrag && laeuft(auftrag) && <Fortschritt a={auftrag} />}
      {auftrag?.status === 'fehler' && <p className="warnung" role="alert">{auftrag.fehler}</p>}
      {erg && (
        <div role="status">
          <p className="erfolg">Eingespielt: {erg.zaehler.vertraege} Verträge, {erg.zaehler.parteien} Pächter,{' '}
            {erg.zaehler.dokumente} Dokumente.{' '}
            {erg.pruefkette_befunde === 0 ? 'Die Prüfkette der Vorgänge ist in Ordnung.'
              : `Die Prüfkette meldet ${erg.pruefkette_befunde} Befund(e) – bitte die Integritätsprüfung ansehen.`}</p>
          {erg.vorher && auftrag && (
            <p><button type="button" className="leise-knopf" onClick={() => herunterladen(auftrag, 'vorher')}>
              Stand vor dem Einspielen herunterladen</button></p>)}
        </div>)}
    </section>);
}
