// Bereich „Aufgaben“ (Phase 1.6, #288): fällige (Arbeitskorb), meine, alle offenen und abgeschlossene Aufgaben mit
// Detail (Beschreibung, Checkliste, Notizen). Bearbeiten ab Phase 2.6 (#307). Adresse: /{mandant}/aufgaben[/{id}
// [/bearbeiten|/hinzufuegen]] bzw. /aufgaben/neu[/{vertragsnummer}]. Dazu der kompakte Arbeitskorb für die Startseite.
import { useEffect, useState } from 'react';
import { api } from '../anmeldung';
import { datum, zeitpunkt } from '../format';
import { schreiben } from '../bearbeiten/schreiben';
import { aufgabeObjekteAbholen } from '../uebergabe';
import { AufgabeAktionen, AufgabeBearbeiten, NeueAufgabe, ObjekteHinzufuegen, type Abfrage } from './AufgabenPflege';
import { Laedt } from '../zustand';
import { Schliessen } from '../symbole';
import { Badge } from '../badge';
import { useDetailFokus } from '../fokus';
import { ZeilenLink, adresse } from '../zeilenlink';

export type Aufgabe = {
  id: number; titel: string; beschreibung: string | null; kategorie: string | null; prioritaet: string;
  prioritaet_text: string; status: string; status_text: string; zustaendig: string | null; vertrag_id: number | null;
  vertragsnummer: string | null; paechter_name: string | null; faellig: string | null; rest_tage: number | null;
  ueberfaellig: boolean; objekte_anzahl: number; objekte_erledigt: number; erledigt_am: string | null;
  erledigt_von: string | null; erledigt_notiz: string | null; wiederholung: string; erstellt_von: string | null;
  erstellt_am: string;
};
type Objekt = { id: number; art: 'VERTRAG' | 'PAECHTER' | 'PACHTLOS'; bezeichnung: string | null; erledigt: boolean;
  notiz: string | null; oeffnen_vertrag_id: number | null; vertrag_id: number | null; partei_id: number | null };
type Notiz = { id: number; text: string; erstellt_am: string; erstellt_von: string | null };
type Detail = Aufgabe & { objekte: Objekt[]; notizen: Notiz[]; version: string; abfrage: Abfrage | null; pruefliste?: boolean;
  abfrage_text: string } & Record<string, unknown>;
type Seite = { eintraege: Aufgabe[]; gesamt: number; seite: number; seiten: number; ich: string | null };

const ANSICHTEN = [
  { code: 'faellig', titel: 'Fällig (Arbeitskorb)' },
  { code: 'meine', titel: 'Meine offenen' },
  { code: 'offen', titel: 'Alle offenen' },
  { code: 'abgeschlossen', titel: 'Abgeschlossene' },
];

/** Fälligkeit als Text: „überfällig seit 3 Tagen“, „heute“, „in 5 Tagen“. */
export function faelligText(a: Aufgabe): string {
  if (!a.faellig) return 'ohne Termin';
  const t = a.rest_tage;
  if (t === null || a.erledigt_am) return datum(a.faellig);
  if (t < 0) return `${datum(a.faellig)} · überfällig seit ${-t} ${-t === 1 ? 'Tag' : 'Tagen'}`;
  if (t === 0) return `${datum(a.faellig)} · heute`;
  return `${datum(a.faellig)} · in ${t} ${t === 1 ? 'Tag' : 'Tagen'}`;
}

type Props = { mandant: string; rest: string[]; navigiere: (rest: string[]) => void;
  zuVertrag: (nummer: string) => void; zuPaechter: (id: number) => void; rechte?: string[];
  zuPruefliste?: (aufgabeId: number) => void };

export function AufgabenBereich({ mandant, rest, navigiere, zuVertrag, zuPaechter, rechte = [], zuPruefliste }: Props) {
  const neu = rest[0] === 'neu';
  const gewaehlt = rest[0] && !neu ? Number(rest[0]) : null;
  const darfBearbeiten = rechte.includes('bearbeiten');
  const [stand, setStand] = useState(0);
  const [uebergabe] = useState(() => (neu ? aufgabeObjekteAbholen() : null));
  const [ansicht, setAnsicht] = useState('faellig');
  const [suche, setSuche] = useState('');
  const [gesucht, setGesucht] = useState('');
  const [seite, setSeite] = useState(1);
  const [daten, setDaten] = useState<Seite | null>(null);
  const [fehler, setFehler] = useState('');

  useEffect(() => {
    const t = window.setTimeout(() => { setGesucht(suche.trim()); setSeite(1); }, 300);
    return () => window.clearTimeout(t);
  }, [suche]);

  useEffect(() => {
    const p = new URLSearchParams({ ansicht, suche: gesucht, seite: String(seite), groesse: '50' });
    api<Seite>(mandant, `/aufgaben?${p}`).then((d) => { setDaten(d); setFehler(''); })
      .catch((e: Error) => setFehler(e.message));
  }, [mandant, ansicht, gesucht, seite, stand]);

  return (
    <div className={`liste-detail${gewaehlt || neu ? ' mit-detail' : ''}`}>
      <section className="liste" aria-label="Aufgabenliste">
        <div className="liste-kopf">
          <h1>Aufgaben</h1>
          <div className="werkzeuge">
            <input type="search" value={suche} onChange={(e) => setSuche(e.target.value)}
              placeholder="Suchen: Titel, Vertrag, Pächter, Zuständig …" aria-label="Aufgaben durchsuchen" />
            <select aria-label="Ansicht" value={ansicht} onChange={(e) => { setAnsicht(e.target.value); setSeite(1); }}>
              {ANSICHTEN.map((a) => <option key={a.code} value={a.code}>{a.titel}</option>)}
            </select>
            {darfBearbeiten && <button className="leise-knopf" onClick={() => navigiere(['neu'])}>Neue Aufgabe</button>}
          </div>
          <p className="leise" aria-live="polite">{daten && `${daten.gesamt} ${daten.gesamt === 1 ? 'Aufgabe' : 'Aufgaben'}`}
            {daten && !daten.ich && (ansicht === 'meine' || ansicht === 'faellig')
              && ' · Ihr Anmeldename ist keinem Bearbeiter zugeordnet (Stammdaten „Ersteller“) – „Meine“ bleibt leer.'}</p>
          {fehler && <p className="warnung" role="alert">{fehler}</p>}
        </div>
        <div className="tabelle-rahmen">
          <table className="tabelle">
            <thead><tr><th>Aufgabe</th><th>Fällig</th><th>Bezug</th><th>Zuständig</th><th>Status</th></tr></thead>
            <tbody>
              {daten?.eintraege.map((a) => (
                <tr key={a.id} aria-current={a.id === gewaehlt ? 'true' : undefined}
                  className={a.id === gewaehlt ? 'gewaehlt' : ''} onClick={() => navigiere([String(a.id)])}>
                  <td><ZeilenLink href={adresse(mandant, 'aufgaben', String(a.id))} oeffne={() => navigiere([String(a.id)])}>{a.titel}</ZeilenLink>{a.prioritaet === 'HOCH' && <> <Badge art="warnung">Priorität hoch</Badge></>}
                    {a.objekte_anzahl > 0 && <span className="leise"> ({a.objekte_erledigt}/{a.objekte_anzahl})</span>}</td>
                  <td className={a.ueberfaellig ? 'warnung' : ''}>{faelligText(a)}</td>
                  <td>{a.vertragsnummer ?? ''}</td>
                  <td>{a.zustaendig || '–'}{daten.ich && a.zustaendig === daten.ich ? ' (ich)' : ''}</td>
                  <td>{a.status_text}</td>
                </tr>))}
              {daten && !daten.eintraege.length && (
                <tr><td colSpan={5} className="leise">Keine Aufgaben in dieser Ansicht.</td></tr>)}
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
      {neu && darfBearbeiten && (
        <NeueAufgabe mandant={mandant} vertragsnummer={rest[1]} objekte={uebergabe ?? undefined}
          abbrechen={() => navigiere([])} angelegt={(id) => { setStand((x) => x + 1); navigiere([String(id)]); }} />)}
      {gewaehlt && <AufgabeDetail key={gewaehlt} mandant={mandant} id={gewaehlt} schliessen={() => navigiere([])}
        zuVertrag={zuVertrag} zuPaechter={zuPaechter} zuPruefliste={zuPruefliste} rechte={rechte} modus={rest[1] ?? ''}
        setzeModus={(m) => navigiere(m ? [String(gewaehlt), m] : [String(gewaehlt)])}
        listeNeu={() => setStand((x) => x + 1)} />}
    </div>
  );
}

function AufgabeDetail({ mandant, id, schliessen, zuVertrag, zuPaechter, zuPruefliste, rechte, modus, setzeModus, listeNeu }: {
  mandant: string; id: number; schliessen: () => void; zuVertrag: (nummer: string) => void; zuPaechter: (id: number) => void;
  zuPruefliste?: (aufgabeId: number) => void;
  rechte: string[]; modus: string; setzeModus: (m: string) => void; listeNeu: () => void }) {
  const [a, setA] = useState<Detail | null>(null);
  const titel = useDetailFokus(a?.id);
  const [fehler, setFehler] = useState('');
  const [stand, setStand] = useState(0);
  const [meldung, setMeldung] = useState('');
  const [notiz, setNotiz] = useState('');
  const [haken, setHaken] = useState<Record<number, boolean>>({});  // sofort sichtbar, bis der Server bestätigt
  const darfBearbeiten = rechte.includes('bearbeiten');
  const darfErledigen = darfBearbeiten || rechte.includes('aussendienst');
  useEffect(() => {
    api<Detail>(mandant, `/aufgaben/${id}`).then((d) => { setA(d); setHaken({}); }).catch((e: Error) => setFehler(e.message));
  }, [mandant, id, stand]);
  const neu = (text = '') => { setMeldung(text); setStand((x) => x + 1); listeNeu(); };
  const schreibe = (pfad: string, methode: 'POST' | 'PATCH' | 'DELETE' | 'PUT', daten?: unknown, text = '') =>
    schreiben(mandant, pfad, methode, daten).then(() => neu(text)).catch((e: Error) => setFehler(e.message));
  if (fehler && !a) return <section className="detail"><p className="warnung" role="alert">{fehler}</p></section>;
  if (!a) return <section className="detail"><Laedt /></section>;
  const abgeschlossen = Boolean(a.erledigt_am);

  if (modus === 'bearbeiten' && darfBearbeiten && !abgeschlossen) {
    return <AufgabeBearbeiten mandant={mandant} a={a} abbrechen={() => setzeModus('')}
      gespeichert={() => { neu('Gespeichert.'); setzeModus(''); }} />;
  }
  if (modus === 'hinzufuegen' && darfBearbeiten) {
    return <ObjekteHinzufuegen mandant={mandant} id={id} abfrage={a.abfrage} abbrechen={() => setzeModus('')}
      fertig={(text) => { neu(text); setzeModus(''); }} />;
  }
  return (
    <section className="detail" aria-label={`Aufgabe ${a.titel}`}>
      <div className="detail-kopf">
        <div><h2 ref={titel} tabIndex={-1}>{a.titel}</h2><p className="leise">{a.status_text} · Priorität {a.prioritaet_text}</p></div>
        <div className="detail-aktionen">
          {darfBearbeiten && !abgeschlossen && <button className="leise-knopf" onClick={() => setzeModus('bearbeiten')}>Bearbeiten</button>}
          <button className="leise-knopf" onClick={schliessen} aria-label="Detail schließen"><Schliessen /></button>
        </div>
      </div>
      {meldung && <p className="erfolg" role="status">{meldung}</p>}
      {fehler && <p className="warnung" role="alert">{fehler}</p>}
      {darfErledigen && <AufgabeAktionen mandant={mandant} id={id} abgeschlossen={abgeschlossen} darfBearbeiten={darfBearbeiten}
        geaendert={neu} geloescht={() => { listeNeu(); schliessen(); }} />}
      <dl className="felder abstand">
        <dt>Fällig</dt><dd className={a.ueberfaellig ? 'warnung' : ''}>{faelligText(a)}</dd>
        <dt>Zuständig</dt><dd>{a.zustaendig || '–'}</dd>
        <dt>Kategorie</dt><dd>{a.kategorie || '–'}</dd>
        <dt>Vertrag</dt><dd>{a.vertragsnummer
          ? <button className="verweis-knopf" onClick={() => zuVertrag(a.vertragsnummer!)}>{a.vertragsnummer}</button>
          : '–'}{a.paechter_name && <span className="leise"> · {a.paechter_name}</span>}</dd>
        <dt>Angelegt</dt><dd>{zeitpunkt(a.erstellt_am)}{a.erstellt_von ? ` · ${a.erstellt_von}` : ''}</dd>
        {a.erledigt_am && <><dt>Abgeschlossen</dt><dd>{zeitpunkt(a.erledigt_am)}{a.erledigt_von ? ` · ${a.erledigt_von}` : ''}
          {a.erledigt_notiz && <><br /><span className="leise">{a.erledigt_notiz}</span></>}</dd></>}
      </dl>
      {a.beschreibung && <p className="vereinbarungen">{a.beschreibung}</p>}
      {(a.objekte.length > 0 || darfBearbeiten) && (
        <>
          <h3>Checkliste{a.objekte.length ? ` (${a.objekte_erledigt}/${a.objekte_anzahl} erledigt)` : ''}</h3>
          {a.abfrage_text && <p className="leise">Kriterien: {a.abfrage_text}</p>}
          <ul className="checkliste">
            {a.objekte.map((o) => (
              <li key={o.id} className={o.erledigt ? 'erledigt' : ''}>
                {darfErledigen && !abgeschlossen
                  ? <input type="checkbox" checked={haken[o.id] ?? o.erledigt} aria-label={`${o.bezeichnung ?? o.art} erledigt`}
                      onChange={(e) => {
                        const an = e.target.checked;
                        setHaken((h) => ({ ...h, [o.id]: an }));
                        schreiben(mandant, `/aufgaben/${id}/objekte/${o.id}`, 'PATCH', { erledigt: an }).then(() => neu())
                          .catch((x: Error) => { setHaken((h) => { const n = { ...h }; delete n[o.id]; return n; }); setFehler(x.message); });
                      }} />
                  : <span aria-label={o.erledigt ? 'erledigt' : 'offen'}>{o.erledigt ? '☑' : '☐'}</span>}{' '}
                {o.art === 'PAECHTER' && o.partei_id
                  ? <button className="verweis-knopf" onClick={() => zuPaechter(o.partei_id!)}>{o.bezeichnung ?? 'Pächter'}</button>
                  : <span>{o.bezeichnung ?? o.art}</span>}
                {o.notiz && <span className="leise"> – {o.notiz}</span>}
                {darfBearbeiten && !abgeschlossen && (
                  <button className="leise-knopf klein" aria-label={`${o.bezeichnung ?? o.art} aus der Liste entfernen`}
                    onClick={() => schreibe(`/aufgaben/${id}/objekte/${o.id}`, 'DELETE')}><Schliessen /></button>)}
              </li>))}
          </ul>
          {darfBearbeiten && !abgeschlossen && (
            <div className="knoepfe">
              <button className="leise-knopf" onClick={() => setzeModus('hinzufuegen')}>Einträge hinzufügen …</button>
              {a.abfrage && <button className="leise-knopf" onClick={() => schreibe(`/aufgaben/${id}/kriterien`, 'PUT',
                { abfrage: a.abfrage }, 'Liste neu ermittelt.')}>Liste neu ermitteln</button>}
            </div>)}
        </>
      )}
      {a.pruefliste && zuPruefliste && rechte.includes('bearbeiten') && (
        <p><button className="leise-knopf" onClick={() => zuPruefliste(id)}>Prüfliste der Dokumentprüfung öffnen</button></p>)}
      <h3>Notizen</h3>
      {!a.notizen.length ? <p className="leise">Keine Notizen.</p> : (
        <ol className="aktionen">{a.notizen.map((n) => (
          <li key={n.id}><div className="aktion-kopf"><span className="leise">{zeitpunkt(n.erstellt_am)}
            {n.erstellt_von ? ` · ${n.erstellt_von}` : ''}</span></div><p>{n.text}</p></li>))}</ol>
      )}
      {darfErledigen && (
        <div className="notiz-neu">
          <label htmlFor="notiz-neu">Neue Notiz</label>
          <textarea id="notiz-neu" rows={2} value={notiz} onChange={(e) => setNotiz(e.target.value)} />
          <button className="leise-knopf" disabled={!notiz.trim()}
            onClick={() => schreibe(`/aufgaben/${id}/notizen`, 'POST', { text: notiz }, 'Notiz gespeichert.').then(() => setNotiz(''))}>
            Notiz hinzufügen</button>
        </div>)}
    </section>
  );
}

/** Arbeitskorb auf der Startseite: die nächsten fälligen Aufgaben, meine zuerst. */
export function Arbeitskorb({ mandant, oeffne, alle }: { mandant: string; oeffne: (id: number) => void; alle: () => void }) {
  const [daten, setDaten] = useState<Seite | null>(null);
  const [fehler, setFehler] = useState('');
  useEffect(() => {
    api<Seite>(mandant, '/aufgaben?ansicht=faellig&groesse=8').then(setDaten).catch((e: Error) => setFehler(e.message));
  }, [mandant]);
  return (
    <section className="arbeitskorb" aria-labelledby="arbeitskorb-titel">
      <h2 id="arbeitskorb-titel">Arbeitskorb</h2>
      {fehler && <p className="warnung" role="alert">{fehler}</p>}
      {daten && !daten.gesamt && <p className="leise">Keine fälligen Aufgaben.</p>}
      {daten && daten.gesamt > 0 && (
        <>
          <ul className="korb">
            {daten.eintraege.map((a) => (
              <li key={a.id}>
                <button className="korb-eintrag" onClick={() => oeffne(a.id)}>
                  <strong>{a.titel}</strong>
                  <span className={a.ueberfaellig ? 'warnung' : 'leise'}>{faelligText(a)}</span>
                  <span className="leise">{[a.vertragsnummer, a.zustaendig && (a.zustaendig === daten.ich ? 'ich' : a.zustaendig)]
                    .filter(Boolean).join(' · ')}</span>
                </button>
              </li>))}
          </ul>
          <button className="leise-knopf" onClick={alle}>
            {daten.gesamt > daten.eintraege.length ? `Alle ${daten.gesamt} fälligen Aufgaben` : 'Zu den Aufgaben'}</button>
        </>
      )}
    </section>
  );
}
