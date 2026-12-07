// Detail eines Vertrags mit Reitern wie im Plugin (Übersicht, Pachtflächen, Dokumente, Aufgaben, Vorgang), nur lesen.
import { useEffect, useState, type KeyboardEvent } from 'react';
import { api } from '../anmeldung';
import { betrag, datum, zahl } from '../format';
import { type Vertrag } from './VertraegeBereich';
import { DokumentVorschau, herunterladen } from '../dokumente/DokumentVorschau';
import { DokumentAngaben, DokumentHochladen } from '../dokumente/DokumentePflege';
import { VorgangAkte, type ObjektArt } from '../vorgang/VorgangAkte';
import { betrifft, useLive, wer } from '../live';
import { LiveHinweis } from '../LiveHinweis';
import { BearbeiterHinweis } from '../bearbeiten/Bearbeitung';
import { useBearbeiter } from '../live';
import { VertragBearbeiten, VertragLoeschen } from './VertragPflege';
import { VertragKopieren, VertragZusammenfuehren } from './VertragAktionen';
import { schreiben } from '../bearbeiten/schreiben';
import { VertragstextReiter, type Stand } from '../vertragstext/Vertragstext';
import { LageplanReiter, type LageplanStand } from './Lageplan';
import { Laedt } from '../zustand';
import { Bearbeiten, Loeschen, Schliessen } from '../symbole';
import { FaelligBadge, FortfuehrungBadge, KlonBadge, VertragStatus } from '../badge';
import { useDetailFokus } from '../fokus';

const REITER = [
  { id: 'uebersicht', titel: 'Übersicht' },
  { id: 'pachtflaechen', titel: 'Pachtflächen' },
  { id: 'dokumente', titel: 'Dokumente' },
  { id: 'vertragstext', titel: 'Vertragstext' },
  { id: 'lageplan', titel: 'Lageplan' },
  { id: 'aufgaben', titel: 'Aufgaben' },
  { id: 'vorgang', titel: 'Vorgang' },
] as const;

type Ref = { id: number; alkis_gml_id: string; alkis_endet: string | null; flurstueck_nr: string; flurstueckskennzeichen: string; flurnummer: number | null;
  flaeche_schnitt_gis_m2: number; anteil_prozent: number; ist_teilflaeche_von_fs: boolean; status_zuordnung: string };
type Los = { pacht_flaeche_id: number; los_bezeichnung: string; nutzungsart_bezeichnung: string | null;
  flaeche_gis_m2: number; flaeche_vertrag_m2: number | null; pachtzins_berechnet_eur: number; ist_teilflaeche: boolean;
  aktiv: boolean; beendet_am: string | null; auflagen: string | null; hat_alkis_fortfuehrung: boolean; flurstuecke: Ref[] };
type Dokument = { id: number; dokument_art: string; dokument_art_code: string; einzeln: boolean; titel: string; dateiname: string; version: number | null;
  ist_aktiv: boolean | null; versioniert: boolean; erstellt_am: string; dokument_datum: string | null;
  groesse_bytes: number; blatt_nr: number | null; blatt_anzahl: number | null; fuer_paechter?: boolean };
/** gehören immer zum Pächter-Paket (#371); sonstige Dokumente nur mit Freigabe */
const IMMER_IM_PAKET = ['VERTRAG_SCAN', 'LAGEPLAN', 'VERTRAGSTEXT'];
type Aufgabe = { id: number; titel: string; kategorie: string | null; prioritaet: string | null; status: string;
  faellig_am: string | null; faellig: boolean; zustaendig: string | null; objekte_anzahl: number | null;
  objekte_erledigt: number | null };

type Props = { mandant: string; nummer: string; reiter: string; rechte: string[];
  losAktionen?: Omit<LosAktionen, 'loeschen'>;
  zeigeReiter: (r: string) => void; schliessen: () => void;
  oeffneObjekt?: (art: ObjektArt, schluessel: string, bezeichnung: string) => void;
  /** nach dem Speichern (die Nummer kann sich geändert haben) */
  oeffneVertrag?: (nummer: string) => void; ich?: string; neueAufgabe?: (vertragsnummer: string) => void;
  pruefeDokumente?: (vertragsnummer: string) => void;
  /** offene ALKIS-Fortführung eines Loses in der Arbeitsliste öffnen (#370) */
  zuFortfuehrung?: (pachtFlaecheId: number) => void };

const ZAHLUNGSWEISE: Record<string, string> = {
  JAEHRLICH: 'jährlich', HALBJAEHRLICH: 'halbjährlich', QUARTALSWEISE: 'vierteljährlich', MONATLICH: 'monatlich',
};

function groesse(bytes: number): string {
  return bytes >= 1048576 ? `${zahl(bytes / 1048576, 1)} MB` : `${zahl(Math.max(1, bytes / 1024), 0)} KB`;
}

export function VertragDetail({ mandant, nummer, reiter, rechte, zeigeReiter, schliessen, oeffneObjekt, oeffneVertrag,
  ich = '', neueAufgabe, pruefeDokumente, losAktionen, zuFortfuehrung }: Props) {
  const [v, setV] = useState<Vertrag | null>(null);
  const titel = useDetailFokus(v?.vertragsnummer);
  // geladener Inhalt samt Reiter, zu dem er gehört – beim Wechsel nie den des vorigen Reiters zeigen
  const [geladen, setGeladen] = useState<{ reiter: string; daten: unknown } | null>(null);
  const [fehler, setFehler] = useState('');
  const [stand, setStand] = useState(0);
  const [hinweis, setHinweis] = useState('');
  const pfad = `/vertraege/${encodeURIComponent(nummer)}`;
  useLive((e) => {
    if (v && betrifft(e, 'VERTRAG', String(v.id))) { setStand((s) => s + 1); setHinweis(wer(e)); }
  });
  // Lageplan nur mit dem Recht „drucken“
  const reiterListe = REITER.filter((r) => r.id !== 'lageplan' || rechte.includes('drucken'));
  const aktiv = reiterListe.some((r) => r.id === reiter) ? reiter : 'uebersicht';
  const [loeschen, setLoeschen] = useState(false);
  const andere = useBearbeiter('VERTRAG', v ? String(v.id) : undefined, ich);

  useEffect(() => {
    api<Vertrag>(mandant, pfad).then(setV).catch((e: Error) => setFehler(e.message));
  }, [mandant, pfad, stand]);

  useEffect(() => {
    if (aktiv === 'uebersicht' || aktiv === 'vorgang') return;
    api(mandant, `${pfad}/${aktiv}`).then((d) => setGeladen({ reiter: aktiv, daten: d })).catch((e: Error) => setFehler(e.message));
  }, [mandant, pfad, aktiv, stand]);

  const inhalt = geladen && geladen.reiter === aktiv ? geladen.daten : null;

  // Pfeiltasten wechseln den Reiter (WAI-ARIA Tabs)
  const tastatur = (e: KeyboardEvent) => {
    const i = reiterListe.findIndex((r) => r.id === aktiv);
    if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') {
      const neu = reiterListe[(i + (e.key === 'ArrowRight' ? 1 : reiterListe.length - 1)) % reiterListe.length];
      zeigeReiter(neu.id);
      window.setTimeout(() => document.getElementById(`reiter-${neu.id}`)?.focus());
    }
  };

  if (fehler && !v) return <section className="detail"><p className="warnung" role="alert">{fehler}</p></section>;
  if (!v) return <section className="detail"><Laedt /></section>;

  if (reiter === 'bearbeiten' && rechte.includes('bearbeiten')) {
    return (
      <>
        <BearbeiterHinweis namen={andere} was="diesen Vertrag" />
        <VertragBearbeiten mandant={mandant} v={v as Vertrag & Record<string, unknown>}
          gespeichert={(nr) => { setStand((s) => s + 1); if (nr !== nummer && oeffneVertrag) oeffneVertrag(nr); else zeigeReiter('uebersicht'); }}
          abbrechen={() => zeigeReiter('uebersicht')} />
      </>
    );
  }
  if (reiter === 'kopieren' && rechte.includes('bearbeiten')) {
    return <VertragKopieren mandant={mandant} nummer={v.vertragsnummer} abbrechen={() => zeigeReiter('uebersicht')}
      fertig={(nummern) => (oeffneVertrag ? oeffneVertrag(nummern[0]) : zeigeReiter('uebersicht'))} />;
  }
  if (reiter === 'zusammenfuehren' && rechte.includes('endgueltig_loeschen')) {
    return <VertragZusammenfuehren mandant={mandant} nummer={v.vertragsnummer} abbrechen={() => zeigeReiter('uebersicht')}
      fertig={(ziel) => { setStand((s) => s + 1); if (ziel !== nummer && oeffneVertrag) oeffneVertrag(ziel); else zeigeReiter('uebersicht'); }} />;
  }
  if (loeschen) {
    return <VertragLoeschen mandant={mandant} nummer={v.vertragsnummer} abbrechen={() => setLoeschen(false)}
      geloescht={schliessen} />;
  }

  return (
    <section className="detail" aria-label={`Vertrag ${v.vertragsnummer}`}>
      <div className="detail-kopf">
        <div>
          <h2 ref={titel} tabIndex={-1}>{v.vertragsnummer}</h2>
          <p className="leise mit-badges">{v.paechter_name} <VertragStatus status={v.status} />{v.klon_pruefen && <KlonBadge />}</p>
          <LiveHinweis text={hinweis} stand={stand} />
          <BearbeiterHinweis namen={andere} was="diesen Vertrag" />
        </div>
        <div className="detail-aktionen">
          {rechte.includes('bearbeiten') && (
            <button className="leise-knopf" onClick={() => zeigeReiter('bearbeiten')}>Bearbeiten</button>)}
          {rechte.includes('bearbeiten') && (
            <button className="leise-knopf" onClick={() => zeigeReiter('kopieren')}>Kopieren</button>)}
          {rechte.includes('endgueltig_loeschen') && (
            <button className="leise-knopf" onClick={() => zeigeReiter('zusammenfuehren')}>Zusammenführen</button>)}
          {rechte.includes('endgueltig_loeschen') && (
            <button className="leise-knopf" onClick={() => setLoeschen(true)}>Löschen</button>)}
          <button className="leise-knopf" onClick={schliessen} aria-label="Detail schließen"><Schliessen /></button>
        </div>
      </div>
      <div role="tablist" aria-label="Bereiche des Vertrags" className="reiter" onKeyDown={tastatur}>
        {reiterListe.map((r) => (
          <button key={r.id} id={`reiter-${r.id}`} role="tab" aria-selected={aktiv === r.id}
            aria-controls="reiter-inhalt" tabIndex={aktiv === r.id ? 0 : -1} onClick={() => zeigeReiter(r.id)}>
            {r.titel}</button>
        ))}
      </div>
      <div id="reiter-inhalt" role="tabpanel" aria-labelledby={`reiter-${aktiv}`} className="reiter-inhalt">
        {fehler && <p className="warnung" role="alert">{fehler}</p>}
        {aktiv === 'uebersicht' && <Uebersicht v={v} mandant={mandant}
          zuFortfuehrung={rechte.includes('bearbeiten') ? zuFortfuehrung : undefined} zuFlurstueck={oeffneObjekt
          ? (gml, nr) => oeffneObjekt('FLURSTUECK', gml, `Flurstück ${nr}`) : undefined} klonQuittieren={rechte.includes('bearbeiten')
          ? () => schreiben(mandant, '/vertrag-klon', 'POST', { nummer: v.vertragsnummer })
            .then(() => setStand((s) => s + 1)).catch((e: Error) => setFehler(e.message)) : undefined} />}
        {aktiv !== 'uebersicht' && aktiv !== 'vorgang' && inhalt === null && !fehler && <Laedt />}
        {aktiv === 'pachtflaechen' && rechte.includes('bearbeiten') && (
          <button className="leise-knopf" onClick={() => zeigeReiter('pachtflaeche-neu')}>Pachtfläche anlegen …</button>)}
        {aktiv === 'pachtflaechen' && inhalt !== null && <Pachtflaechen lose={inhalt as Los[]}
          zuFortfuehrung={rechte.includes('bearbeiten') ? zuFortfuehrung : undefined}
          aktionen={rechte.includes('bearbeiten') && losAktionen ? { ...losAktionen,
            loeschen: rechte.includes('endgueltig_loeschen') } : undefined} />}
        {aktiv === 'dokumente' && inhalt !== null && <Dokumente mandant={mandant} nummer={v.vertragsnummer}
          doks={inhalt as Dokument[]} darfBearbeiten={rechte.includes('bearbeiten')} neu={() => setStand((x) => x + 1)} />}
        {aktiv === 'vertragstext' && inhalt !== null && <VertragstextReiter mandant={mandant} nummer={v.vertragsnummer}
          stand={inhalt as Stand} rechte={rechte} bearbeiten={() => zeigeReiter('vertragstext-bearbeiten')}
          neu={() => setStand((x) => x + 1)} />}
        {aktiv === 'lageplan' && inhalt !== null && <LageplanReiter mandant={mandant} nummer={v.vertragsnummer}
          stand={inhalt as LageplanStand} rechte={rechte} neu={() => setStand((x) => x + 1)} />}
        {aktiv === 'dokumente' && rechte.includes('bearbeiten') && pruefeDokumente && (
          <button className="leise-knopf" onClick={() => pruefeDokumente(v.vertragsnummer)}>Dokumente prüfen …</button>)}
        {aktiv === 'aufgaben' && rechte.includes('bearbeiten') && neueAufgabe && (
          <button className="leise-knopf" onClick={() => neueAufgabe(v.vertragsnummer)}>Neue Aufgabe am Vertrag</button>)}
        {aktiv === 'aufgaben' && inhalt !== null && <Aufgaben liste={inhalt as Aufgabe[]} />}
        {aktiv === 'vorgang' && <VorgangAkte mandant={mandant} objektArt="VERTRAG" schluessel={String(v.id)} oeffne={oeffneObjekt}
          stand={stand} />}
      </div>
    </section>
  );
}

function Uebersicht({ v, mandant, klonQuittieren, zuFlurstueck, zuFortfuehrung }: { v: Vertrag; mandant: string;
  klonQuittieren?: () => void; zuFlurstueck?: (gml: string, nr: string) => void;
  zuFortfuehrung?: (pachtFlaecheId: number) => void }) {
  // erste offene Fortführung des Vertrags in der Arbeitsliste öffnen
  const fortfuehrung = () => api<{ faelle: { pacht_flaeche_id: number }[] }>(mandant,
    `/fortfuehrungen?status=alle&vertrag=${encodeURIComponent(v.vertragsnummer)}`)
    .then((l) => { if (l.faelle.length && zuFortfuehrung) zuFortfuehrung(l.faelle[0].pacht_flaeche_id); })
    .catch(() => undefined);
  const flaechen = v.flaechenhinweise ?? [];
  return (
    <>
      {(v.klon_pruefen || v.hat_fortfuehrung || v.aufgaben_faellig > 0 || flaechen.length > 0) && (
        <ul className="hinweise">
          {v.klon_pruefen && <li>Kopie von {v.kopiert_aus} – noch zu prüfen.{klonQuittieren && <>{' '}
            <button className="leise-knopf klein" onClick={klonQuittieren}>Prüfung abgeschlossen</button></>}</li>}
          {v.hat_fortfuehrung && <li>ALKIS-Fortführung offen.{zuFortfuehrung && <>{' '}
            <button className="leise-knopf klein" onClick={fortfuehrung}>In der Arbeitsliste öffnen</button></>}</li>}
          {v.aufgaben_faellig > 0 && <li>{v.aufgaben_faellig} fällige Aufgabe(n).</li>}
          {flaechen.map((h) => (
            <li key={`${h.art}-${h.gml}`}>{h.text}.{zuFlurstueck && <>{' '}
              <button className="leise-knopf klein" onClick={() => zuFlurstueck(h.gml, h.flurstueck_nr)}>
                Flurstück öffnen</button></>}</li>))}
        </ul>
      )}
      <dl className="felder">
        <dt>Vertragsart</dt><dd>{v.vertragsart_text ?? v.vertragsart}</dd>
        <dt>Laufzeit</dt><dd>{datum(v.pachtbeginn)} – {datum(v.pachtende) || 'unbefristet'}</dd>
        <dt>Kündigungsfrist</dt><dd>{v.kuendigungsfrist_monate ? `${v.kuendigungsfrist_monate} Monate` : '–'}</dd>
        <dt>Verlängerung</dt><dd>{v.auto_verlaengerung_jahre ? `${v.auto_verlaengerung_jahre} Jahr(e)` : 'nein'}</dd>
        <dt>Aktenzeichen</dt><dd>{v.aktenzeichen || '–'}</dd>
        <dt>Lose</dt><dd>{v.anzahl_lose}</dd>
        <dt>Fläche</dt><dd>{zahl(v.gesamt_flaeche_ha, 4)} ha</dd>
        <dt>Jahrespacht</dt><dd>{betrag(v.jahrespacht_eur) || '–'}</dd>
        <dt>Zahlungsweise</dt><dd>{(v.zahlungsweise && (ZAHLUNGSWEISE[v.zahlungsweise] ?? v.zahlungsweise)) || '–'}</dd>
        <dt>Pächter</dt><dd>{v.paechter_name} {v.paechter_nr && <span className="leise">({v.paechter_nr})</span>}</dd>
        <dt>Ort</dt><dd>{v.paechter_ort || '–'}</dd>
      </dl>
      <h3>Besondere Vereinbarungen</h3>
      <p className="vereinbarungen">{v.besondere_vereinbarungen || '–'}</p>
    </>
  );
}

export type LosAktionen = { bearbeiten: (id: number) => void; umhaengen: (id: number) => void;
  /** „Flurstück bzw. Gebiet aufteilen“ für die aktuellen Flurstücke des Loses (#390) */
  aufteilen: (gmlIds: string[]) => void;
  sammel: (aktion: 'beenden' | 'reaktivieren' | 'loeschen' | 'verschmelzen', ids: number[]) => void; loeschen: boolean };

function Pachtflaechen({ lose, aktionen, zuFortfuehrung }: { lose: Los[]; aktionen?: LosAktionen;
  zuFortfuehrung?: (pachtFlaecheId: number) => void }) {
  const [wahl, setWahl] = useState<number[]>([]);
  if (!lose.length) return <p className="leise">Keine Pachtflächen.</p>;
  const gewaehlt = lose.filter((lo) => wahl.includes(lo.pacht_flaeche_id));
  const alleAktiv = gewaehlt.length > 0 && gewaehlt.every((lo) => lo.aktiv);
  const alleBeendet = gewaehlt.length > 0 && gewaehlt.every((lo) => !lo.aktiv);
  const umschalten = (id: number) => setWahl((w) => (w.includes(id) ? w.filter((x) => x !== id) : [...w, id]));
  return (
    <>
      {aktionen && (
        <div className="knoepfe sammel" role="toolbar" aria-label="Aktionen für die gewählten Lose">
          <span className="leise" aria-live="polite">{gewaehlt.length} gewählt</span>
          <button type="button" className="leise-knopf klein" disabled={!alleAktiv}
            onClick={() => aktionen.sammel('beenden', wahl)}>Beenden …</button>
          <button type="button" className="leise-knopf klein" disabled={!alleBeendet}
            onClick={() => aktionen.sammel('reaktivieren', wahl)}>Wieder aktivieren …</button>
          <button type="button" className="leise-knopf klein" disabled={!alleAktiv || gewaehlt.length < 2}
            onClick={() => aktionen.sammel('verschmelzen', wahl)}>Verschmelzen …</button>
          {aktionen.loeschen && (
            <button type="button" className="leise-knopf klein gefahr-text" disabled={!gewaehlt.length}
              onClick={() => aktionen.sammel('loeschen', wahl)}>Endgültig löschen …</button>)}
        </div>)}
      <ul className="lose">
        {lose.map((lo) => {
          const gml = [...new Set(lo.flurstuecke.filter((r) => r.status_zuordnung === 'AKTIV' && !r.alkis_endet)
            .map((r) => r.alkis_gml_id.trim()))];
          return (
          <li key={lo.pacht_flaeche_id} className={lo.aktiv ? '' : 'beendet'}>
            <div className="los-kopf">
              {aktionen && (
                <input type="checkbox" checked={wahl.includes(lo.pacht_flaeche_id)}
                  onChange={() => umschalten(lo.pacht_flaeche_id)} aria-label={`${lo.los_bezeichnung} wählen`} />)}
              <strong>{lo.los_bezeichnung}</strong>
              <span className="leise">{lo.nutzungsart_bezeichnung}{lo.ist_teilflaeche ? ' · Teilfläche' : ''}
                {lo.aktiv ? '' : ` · beendet ${datum(lo.beendet_am)}`}</span>
              {lo.hat_alkis_fortfuehrung && <FortfuehrungBadge />}
              {lo.hat_alkis_fortfuehrung && lo.aktiv && zuFortfuehrung && (
                <button type="button" className="leise-knopf klein" onClick={() => zuFortfuehrung(lo.pacht_flaeche_id)}
                  aria-label={`Fortführung von ${lo.los_bezeichnung} bearbeiten`}>Fortführung …</button>)}
              <span className="rechts">{zahl(lo.flaeche_gis_m2, 0)} m² · {betrag(lo.pachtzins_berechnet_eur)}</span>
              {aktionen && lo.aktiv && (
                <span className="los-aktionen">
                  <button type="button" className="leise-knopf klein" onClick={() => aktionen.bearbeiten(lo.pacht_flaeche_id)}
                    aria-label={`${lo.los_bezeichnung} bearbeiten`}>Bearbeiten …</button>
                  <button type="button" className="leise-knopf klein" onClick={() => aktionen.umhaengen(lo.pacht_flaeche_id)}
                    aria-label={`${lo.los_bezeichnung} einem anderen Vertrag zuordnen`}>Anderem Vertrag …</button>
                  {gml.length > 0 && gml.length <= 30 && (
                    <button type="button" className="leise-knopf klein" onClick={() => aktionen.aufteilen(gml)}
                      aria-label={gml.length > 1 ? `${lo.los_bezeichnung}: Gebiet aufteilen (${gml.length} Flurstücke)`
                        : `${lo.los_bezeichnung}: Flurstück aufteilen`}>
                      {gml.length > 1 ? 'Gebiet aufteilen …' : 'Flurstück aufteilen …'}</button>)}
                </span>)}
            </div>
            {lo.auflagen && <p className="leise">Auflagen: {lo.auflagen}</p>}
            {lo.flurstuecke.length > 0 && (
              <table className="tabelle klein">
                <thead><tr><th>Flurstück</th><th>Flur</th><th className="rechts">Anteil</th><th className="rechts">Fläche</th></tr></thead>
                <tbody>{lo.flurstuecke.map((r) => (
                  <tr key={r.id}><td>{r.flurstueck_nr}{r.ist_teilflaeche_von_fs ? ' (Teil)' : ''}</td><td>{r.flurnummer ?? ''}</td>
                    <td className="rechts">{zahl(r.anteil_prozent, 1)} %</td>
                    <td className="rechts">{zahl(r.flaeche_schnitt_gis_m2, 0)} m²</td></tr>))}</tbody>
              </table>
            )}
          </li>);
        })}
      </ul>
    </>
  );
}

function Dokumente({ mandant, nummer, doks, darfBearbeiten, neu }: { mandant: string; nummer: string; doks: Dokument[];
  darfBearbeiten: boolean; neu: () => void }) {
  const [vorschau, setVorschau] = useState<Dokument | null>(null);
  const [alteVersionen, setAlteVersionen] = useState(false);
  const [angaben, setAngaben] = useState<number | null>(null);
  const [loeschen, setLoeschen] = useState<number | null>(null);
  const [meldung, setMeldung] = useState('');
  const [fehler, setFehler] = useState('');
  const alte = doks.filter((d) => d.versioniert && !d.ist_aktiv).length;
  const sichtbar = alteVersionen ? doks : doks.filter((d) => !d.versioniert || d.ist_aktiv);
  const aktion = (p: Promise<unknown>, text: string) => p.then(() => { setMeldung(text); setFehler(''); neu(); })
    .catch((e: Error) => setFehler(e.message));
  if (angaben) return <DokumentAngaben mandant={mandant} id={angaben} fertig={() => { setAngaben(null); neu(); }} />;
  return (
    <>
      {darfBearbeiten && <DokumentHochladen mandant={mandant} nummer={nummer}
        fertig={(n) => { setMeldung(`${n} Dokument(e) gespeichert.`); neu(); }} />}
      {meldung && <p className="erfolg" role="status">{meldung}</p>}
      {fehler && <p className="warnung" role="alert">{fehler}</p>}
      {!doks.length ? <p className="leise">Keine Dokumente.</p> : (
        <>
          {alte > 0 && (
            <label className="zeile"><input type="checkbox" checked={alteVersionen}
              onChange={(e) => setAlteVersionen(e.target.checked)} /> frühere Versionen zeigen ({alte})</label>)}
          <div className="tabelle-ueberlauf">
          <table className="tabelle dokumente">
            <thead><tr><th>Dokument</th><th>Stand</th>
              <th title="Im Pächter-Paket enthalten">Pächter-Paket</th>
              <th><span className="sr-only">Aktionen</span></th></tr></thead>
            <tbody>{sichtbar.map((d) => {
              const name = d.titel || d.dateiname;
              return (
                <tr key={d.id} className={d.versioniert && !d.ist_aktiv ? 'beendet' : ''}>
                  <td className="dokument-zelle">{name}
                    {d.blatt_anzahl && d.blatt_anzahl > 1 ? ` (Blatt ${d.blatt_nr}/${d.blatt_anzahl})` : ''}
                    <span className="leise">{d.dokument_art}
                      {d.versioniert ? ` · Version ${d.version ?? ''}${d.ist_aktiv ? ' – aktiv' : ''}` : ''}</span></td>
                  <td>{datum(d.dokument_datum ?? d.erstellt_am)}<span className="leise">{groesse(d.groesse_bytes)}</span></td>
                  <td>{IMMER_IM_PAKET.includes(d.dokument_art_code) ? <span className="leise">immer</span> : (
                    <label><input type="checkbox" checked={!!d.fuer_paechter} disabled={!darfBearbeiten}
                      onChange={(e) => aktion(schreiben(mandant, `/dokumente/${d.id}/fuer-paechter`, 'PUT',
                        { freigegeben: e.target.checked }), e.target.checked
                        ? `${name} ist für das Pächter-Paket freigegeben.` : `${name} ist nicht mehr im Pächter-Paket.`)} />
                      <span className="sr-only"> {name} für das Pächter-Paket freigeben</span></label>)}</td>
                  <td className="aktionen-zelle">
                    <button className="leise-knopf klein" onClick={() => setVorschau(d)} aria-label={`${name} ansehen`}>Ansehen</button>
                    <button className="leise-knopf klein" aria-label={`${name} herunterladen`}
                      onClick={() => herunterladen(mandant, d.id).catch((e: Error) => setFehler(e.message))}>⤓</button>
                    {darfBearbeiten && d.einzeln && (
                      <button className="leise-knopf klein" aria-label={`Angaben zu ${name} ändern`} onClick={() => setAngaben(d.id)}><Bearbeiten /></button>)}
                    {darfBearbeiten && d.versioniert && !d.ist_aktiv && (
                      <button className="leise-knopf klein" aria-label={`${name} (Version ${d.version}) aktiv setzen`}
                        onClick={() => aktion(schreiben(mandant, `/dokumente/${d.id}/aktiv`, 'POST', undefined), `Version ${d.version} ist jetzt aktiv.`)}>
                        aktiv</button>)}
                    {darfBearbeiten && (loeschen === d.id ? (
                      <>
                        <button className="leise-knopf klein gefahr-text" onClick={() => { setLoeschen(null);
                          aktion(schreiben(mandant, `/dokumente/${d.id}`, 'DELETE', undefined), `${name} gelöscht.`); }}>
                          Wirklich löschen</button>
                        <button className="leise-knopf klein" onClick={() => setLoeschen(null)}>Nein</button>
                      </>
                    ) : (
                      <button className="leise-knopf klein" aria-label={`${name} löschen`} onClick={() => setLoeschen(d.id)}><Loeschen /></button>
                    ))}
                  </td></tr>);
            })}</tbody>
          </table>
          </div>
        </>
      )}
      {vorschau && <DokumentVorschau mandant={mandant} dokumentId={vorschau.id}
        titel={vorschau.titel || vorschau.dateiname} schliessen={() => setVorschau(null)} />}
    </>
  );
}

function Aufgaben({ liste }: { liste: Aufgabe[] }) {
  if (!liste.length) return <p className="leise">Keine offenen Aufgaben.</p>;
  return (
    <table className="tabelle">
      <thead><tr><th>Aufgabe</th><th>Fällig</th><th>Zuständig</th><th>Status</th></tr></thead>
      <tbody>{liste.map((a) => (
        <tr key={a.id}><td>{a.titel}{a.faellig && <> <FaelligBadge /></>}
          {a.objekte_anzahl ? <span className="leise"> ({a.objekte_erledigt ?? 0}/{a.objekte_anzahl})</span> : null}</td>
          <td>{datum(a.faellig_am) || 'ohne Termin'}</td><td>{a.zustaendig || '–'}</td><td>{a.status}</td></tr>))}</tbody>
    </table>
  );
}
