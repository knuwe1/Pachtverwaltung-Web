// Pächter-Paket (Phase 4.5, #371): die Daten eines oder mehrerer Pächter als verschlüsselte HTML-Datei, die in jedem
// Browser läuft (Fachdienst des Plugins). Erzeugen als Hintergrundaufgabe; danach ZIP der Pakete und – getrennt – die
// Passwortliste herunterladen; auf Wunsch zusätzlich per E-Mail an die hinterlegte Adresse, nie mit dem Passwort.
// Recht „personendaten_exportieren“. Adresse: /{mandant}/paechter/paket[/{id,id…}]
import { useEffect, useMemo, useState } from 'react';
import { api, datei, speichern } from '../anmeldung';
import { schreiben } from '../bearbeiten/schreiben';
import { Fehleruebersicht, MitFeldfehlern, useFeldfehler, useFeldpruefung, type Feldfehler } from '../bearbeiten/feldfehler';
import { zahl } from '../format';
import { Laedt } from '../zustand';
import { Fortschritt, laeuft, verfolgen, type Auftrag } from '../verwaltung/Sicherung';

type Paechter = { id: number; name: string; partei_nr: string | null; ort: string | null; vertraege: number; email: boolean };
type Vorgaben = { paechter: Paechter[]; versand_moeglich: boolean; max_paechter: number; max_anhang_mb: number };
type Eintrag = { id: number; ok: boolean; text?: string; paechter?: string; nr?: string; datei?: string; bytes?: number;
  vertraege?: number; lose?: number; dokumente?: number; versand?: string | null };
type Werte = { auswahl: number; gemeinsam: boolean; passwort: string };

const ZEICHEN = 'abcdefghijkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789';
/** gut lesbares Zufallspasswort wie im Plugin, z. B. „Kp7m-W4xr-Z9tf“ */
function passwortVorschlag(): string {
  const z = new Uint32Array(12);
  crypto.getRandomValues(z);
  return [0, 4, 8].map((s) => Array.from(z.slice(s, s + 4), (n) => ZEICHEN[n % ZEICHEN.length]).join('')).join('-');
}

function pruefen(w: Werte): Feldfehler {
  return {
    auswahl: w.auswahl ? '' : 'Bitte mindestens einen Pächter wählen.',
    passwort: w.gemeinsam && w.passwort.trim().length < 14 ? 'Das Passwort muss mindestens 14 Zeichen lang sein.' : '',
  };
}

function PasswortFeld({ wert, setze }: { wert: string; setze: (s: string) => void }) {
  const f = useFeldfehler('passwort', 'feld-passwort-hinweis');
  return (
    <div className="feld">
      <label htmlFor="feld-passwort">Gemeinsames Passwort *</label>
      <span className="eingabe-mit-knopf">
        <input id="feld-passwort" type="text" autoComplete="off" spellCheck={false} value={wert}
          onChange={(e) => setze(e.target.value)} aria-required {...f.attribute} />
        <button type="button" className="leise-knopf" onClick={() => setze(passwortVorschlag())}>Vorschlagen</button>
      </span>
      <span id="feld-passwort-hinweis" className="feld-hinweis">mindestens 14 Zeichen</span>
      {f.meldung}
    </div>);
}

export function PaechterPaket({ mandant, vorauswahl, zurueck }: { mandant: string; vorauswahl: number[]; zurueck: () => void }) {
  const [v, setV] = useState<Vorgaben | null>(null);
  const [fehler, setFehler] = useState('');
  const [listeGeladen, setListeGeladen] = useState(false);
  const [suche, setSuche] = useState('');
  const [gewaehlt, setGewaehlt] = useState<Set<number>>(new Set(vorauswahl));
  const [gemeinsam, setGemeinsam] = useState(false);
  const [passwort, setPasswort] = useState('');
  const [versand, setVersand] = useState(false);
  const [auftrag, setAuftrag] = useState<Auftrag | null>(null);
  const werte = useMemo(() => ({ auswahl: gewaehlt.size, gemeinsam, passwort }), [gewaehlt, gemeinsam, passwort]);
  const feldpruefung = useFeldpruefung(pruefen, werte);

  useEffect(() => {
    api<Vorgaben>(mandant, '/paechter-paket/vorgaben').then((d) => {
      setV(d);
      const bekannt = new Set(d.paechter.map((p) => p.id));
      setGewaehlt((g) => new Set([...g].filter((id) => bekannt.has(id))));
    }).catch((e: Error) => setFehler(e.message));
  }, [mandant]);

  const sichtbar = (v?.paechter ?? []).filter((p) => !suche.trim()
    || `${p.name} ${p.partei_nr ?? ''} ${p.ort ?? ''}`.toLowerCase().includes(suche.trim().toLowerCase()));
  const umschalten = (id: number, an: boolean) => setGewaehlt((g) => {
    const n = new Set(g);
    if (an) n.add(id); else n.delete(id);
    return n;
  });
  const ohneMail = (v?.paechter ?? []).filter((p) => gewaehlt.has(p.id) && !p.email).length;

  const erzeugen = async () => {
    if (!feldpruefung.pruefe()) return;
    setFehler('');
    setListeGeladen(false);
    try {
      const a = await schreiben<Auftrag>(mandant, '/paechter-paket', 'POST', { ids: [...gewaehlt], gemeinsam,
        passwort: gemeinsam ? passwort.trim() : null, versand });
      await verfolgen(mandant, a, setAuftrag);
    } catch (e) { setFehler((e as Error).message); }
  };
  const laden = async (teil: 'pakete' | 'passwoerter') => {
    if (!auftrag) return;
    try {
      const d = await datei(mandant, `/paechter-paket/${auftrag.id}/${teil}`);
      speichern(d.blob, d.name);
      if (teil === 'passwoerter') setListeGeladen(true);
    } catch (e) { setFehler((e as Error).message); }
  };

  const erg = auftrag?.status === 'fertig' ? auftrag.ergebnis : null;
  const eintraege = (erg?.eintraege ?? []) as Eintrag[];
  const beschaeftigt = laeuft(auftrag);
  return (
    <div className="paechter-paket">
      <div className="liste-kopf">
        <h1>Pächter-Paket</h1>
        <div className="werkzeuge">
          <button type="button" className="leise-knopf" onClick={zurueck}>← Zu den Pächtern</button>
        </div>
        <p className="leise">Je Pächter eine Datei mit seinen Verträgen, Flächen, Karte und Dokumenten (Vertragsscan,
          Lageplan, Vertragstext und freigegebene Dokumente). Sie öffnet sich in jedem Browser, ohne Installation, und
          ist mit einem Passwort verschlüsselt. Eigentümer anderer Flurstücke stehen nicht darin.</p>
        {fehler && <p className="warnung" role="alert">{fehler}</p>}
      </div>
      {!v ? (!fehler && <Laedt />) : (<>
        <Fehleruebersicht fehler={feldpruefung.fehler} verweis={feldpruefung.uebersicht} />
        <MitFeldfehlern fehler={feldpruefung.fehler}>
          <section className="tafel" aria-labelledby="pp-auswahl">
            <h2 id="pp-auswahl">1. Pächter wählen</h2>
            <div className="werkzeuge">
              <input type="search" value={suche} onChange={(e) => setSuche(e.target.value)} aria-label="Pächter filtern"
                placeholder="Name, Nummer, Ort" />
              <span className="leise" aria-live="polite">{gewaehlt.size} gewählt · {v.paechter.length} Pächter mit Vertrag</span>
            </div>
            <div className="tabelle-rahmen niedrig" id="feld-auswahl" tabIndex={-1}>
              <table className="tabelle klein" aria-label="Pächter mit Vertrag">
                <thead><tr><th><input type="checkbox" aria-label="Alle angezeigten wählen"
                  checked={sichtbar.length > 0 && sichtbar.every((p) => gewaehlt.has(p.id))}
                  onChange={(e) => sichtbar.forEach((p) => umschalten(p.id, e.target.checked))} /></th>
                  <th>Pächter</th><th>Nummer</th><th>Ort</th><th className="rechts">Verträge</th><th>E-Mail</th></tr></thead>
                <tbody>{sichtbar.map((p) => (
                  <tr key={p.id} onClick={() => umschalten(p.id, !gewaehlt.has(p.id))}
                    className={gewaehlt.has(p.id) ? 'gewaehlt' : ''}>
                    <td onClick={(e) => e.stopPropagation()}><input type="checkbox" checked={gewaehlt.has(p.id)}
                      aria-label={`${p.name} wählen`} onChange={(e) => umschalten(p.id, e.target.checked)} /></td>
                    <td>{p.name}</td><td>{p.partei_nr}</td><td>{p.ort}</td>
                    <td className="rechts">{p.vertraege}</td><td>{p.email ? 'hinterlegt' : '–'}</td></tr>))}</tbody>
              </table>
            </div>
            {feldpruefung.fehler.auswahl && <p className="feld-fehler">{feldpruefung.fehler.auswahl}</p>}
          </section>

          <section className="tafel" aria-labelledby="pp-passwort">
            <h2 id="pp-passwort">2. Passwort</h2>
            <fieldset className="teile">
              <legend className="sr-only">Passwort</legend>
              <label><input type="radio" name="pp-passwort" checked={!gemeinsam} onChange={() => setGemeinsam(false)} />
                {' '}für jeden Pächter ein eigenes, zufälliges Passwort (empfohlen)</label>
              <label><input type="radio" name="pp-passwort" checked={gemeinsam}
                onChange={() => { setGemeinsam(true); if (!passwort) setPasswort(passwortVorschlag()); }} />
                {' '}ein gemeinsames Passwort für alle</label>
            </fieldset>
            {gemeinsam && <PasswortFeld wert={passwort} setze={setPasswort} />}
            <p className="leise">Die Passwörter stehen nach dem Erzeugen in einer eigenen Liste zum Herunterladen –
              bitte getrennt von den Paketen weitergeben (z. B. telefonisch oder per Brief).</p>
          </section>

          <section className="tafel" aria-labelledby="pp-versand">
            <h2 id="pp-versand">3. Übergabe</h2>
            <p>Die Pakete stehen danach als ZIP-Datei zum Herunterladen bereit.</p>
            {v.versand_moeglich ? (<>
              <label><input type="checkbox" checked={versand} onChange={(e) => setVersand(e.target.checked)}
                aria-describedby="pp-versand-hinweis" />{' '}zusätzlich per E-Mail an die hinterlegte Adresse senden</label>
              <p id="pp-versand-hinweis" className="leise">Das Passwort wird nie mit der E-Mail versendet. Pakete über
                {' '}{v.max_anhang_mb} MB werden nicht gemailt.{versand && ohneMail > 0
                  ? ` ${ohneMail} der gewählten Pächter haben keine E-Mail-Adresse – ihr Paket gibt es nur zum Herunterladen.` : ''}</p>
            </>) : <p className="leise">E-Mail-Versand ist für diese Kommune nicht eingerichtet (Betrieb: SMTP-Zugang in
              der Steuerdatenbank).</p>}
          </section>
        </MitFeldfehlern>
        <div className="knoepfe">
          <button type="button" className="haupt-knopf" onClick={erzeugen} disabled={beschaeftigt}>
            {gewaehlt.size > 1 ? `${gewaehlt.size} Pakete erzeugen` : 'Paket erzeugen'}</button>
        </div>
        {auftrag && beschaeftigt && <Fortschritt a={auftrag} />}
        {auftrag?.status === 'fehler' && <p className="warnung" role="alert">{auftrag.fehler}</p>}

        {erg && (
          <section className="tafel" aria-labelledby="pp-ergebnis">
            <h2 id="pp-ergebnis">Ergebnis</h2>
            <p role="status" className={erg.erstellt ? 'erfolg' : 'warnung'}>
              {erg.erstellt} Paket(e) erzeugt{versand ? `, ${erg.versendet} per E-Mail versendet` : ''}.</p>
            {erg.erstellt > 0 && (
              <div className="knoepfe">
                <button type="button" className="haupt-knopf" onClick={() => laden('pakete')}>Pakete herunterladen (ZIP)</button>
                <button type="button" className="leise-knopf" onClick={() => laden('passwoerter')} disabled={listeGeladen}>
                  Passwortliste herunterladen (CSV)</button>
              </div>)}
            {erg.erstellt > 0 && !erg.gemeinsames_passwort && (
              <p className="hinweis">{listeGeladen
                ? 'Die Passwortliste ist heruntergeladen und auf dem Server gelöscht. Bitte getrennt von den Paketen aufbewahren.'
                : 'Die Passwortliste lässt sich nur einmal herunterladen; danach wird sie auf dem Server gelöscht.'}</p>)}
            <div className="tabelle-rahmen">
              <table className="tabelle klein statisch" aria-label="Erzeugte Pakete">
                <thead><tr><th>Pächter</th><th>Datei</th><th className="rechts">Größe</th><th className="rechts">Verträge</th>
                  <th className="rechts">Dokumente</th>{versand && <th>E-Mail</th>}</tr></thead>
                <tbody>{eintraege.map((e) => e.ok ? (
                  <tr key={e.id}><td>{e.paechter}</td><td>{e.datei}</td>
                    <td className="rechts">{zahl((e.bytes ?? 0) / 1024 / 1024, 1)} MB</td>
                    <td className="rechts">{e.vertraege}</td><td className="rechts">{e.dokumente}</td>
                    {versand && <td>{e.versand}</td>}</tr>) : (
                  <tr key={e.id}><td colSpan={versand ? 6 : 5} className="warnung">nicht erzeugt: {e.text}</td></tr>))}</tbody>
              </table>
            </div>
            <p className="leise">Die Dateien stehen 7 Tage bereit, nur für Sie. Jede Erzeugung steht im Vorgang des
              Pächters.</p>
          </section>)}
      </>)}
    </div>);
}
