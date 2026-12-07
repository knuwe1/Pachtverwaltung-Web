// Stammdaten im Web (Phase 2.10, #311): Ersteller, Vertragsarten, Nutzungsarten, Pachtzins, Pachtflächen, Aufgaben –
// wie die gleichnamigen Seiten der Stammdaten im Plugin. Konfliktschutz über die Version jeder Zeile.
import { useCallback, useEffect, useState, type ReactNode } from 'react';
import { api } from '../anmeldung';
import { betrag } from '../format';
import { schreiben } from '../bearbeiten/schreiben';
import { Laedt, Ladezustand, LeerZeile } from '../zustand';
import { useUngespeichert } from '../ungespeichert';
import { Bearbeiten, Schliessen } from '../symbole';

const B = '/stammdaten';

function useListe<T>(mandant: string, pfad: string) {
  const [liste, setListe] = useState<T[] | null>(null);
  const [fehler, setFehler] = useState('');
  const laden = useCallback(() => {
    api<T[]>(mandant, `${B}${pfad}`).then((l) => { setListe(l); setFehler(''); }).catch((e: Error) => setFehler(e.message));
  }, [mandant, pfad]);
  useEffect(laden, [laden]);
  return { liste, fehler, setFehler, laden };
}

export function Rahmen({ titel, text, fehler, meldung, children }: { titel: string; text: ReactNode; fehler: string; meldung: string;
  children: ReactNode }) {
  return (
    <>
      <h2>{titel}</h2>
      <p className="leise">{text}</p>
      {meldung && <p className="erfolg" role="status">{meldung}</p>}
      {fehler && <p className="warnung" role="alert">{fehler}</p>}
      {children}
    </>
  );
}

/** Formular unter der Liste (neu bzw. bearbeiten); Speichern und Abbrechen. */
function Formular({ titel, speichern, abbrechen, children }: { titel: string; speichern: () => void; abbrechen: () => void;
  children: ReactNode }) {
  return (
    <form className="ordner-kasten stammdaten-formular" aria-label={titel}
      onSubmit={(e) => { e.preventDefault(); speichern(); }}>
      <h3>{titel}</h3>
      {children}
      <div className="knoepfe">
        <button type="submit" className="haupt-knopf">Speichern</button>
        <button type="button" className="leise-knopf" onClick={abbrechen}>Abbrechen</button>
      </div>
    </form>
  );
}

// --- Ersteller ---------------------------------------------------------------------------------------------------
type Ersteller = { id?: number; name: string; dienststelle: string | null; telefon: string | null; email: string | null;
  anmeldename: string | null; ist_standard: boolean; aktiv?: boolean; version?: string };

export function ErstellerSeite({ mandant }: { mandant: string }) {
  const [inaktive, setInaktive] = useState(false);
  const { liste, fehler, setFehler, laden } = useListe<Ersteller>(mandant, `/ersteller?inaktive=${inaktive}`);
  const [form, setForm] = useState<Ersteller | null>(null);
  const [meldung, setMeldung] = useState('');
  const speichern = async () => {
    if (!form) return;
    try {
      if (form.id) await schreiben(mandant, `${B}/ersteller/${form.id}`, 'PUT', { daten: form, version: form.version });
      else await schreiben(mandant, `${B}/ersteller`, 'POST', { daten: form });
      setForm(null); setMeldung(`„${form.name}“ gespeichert.`); laden();
    } catch (e) { setFehler((e as Error).message); }
  };
  const feld = (k: keyof Ersteller, titel: string, pflicht = false) => (
    <div className="feld"><label htmlFor={`er-${k}`}>{titel}{pflicht ? ' *' : ''}</label>
      <input id={`er-${k}`} value={String(form?.[k] ?? '')} onChange={(e) => setForm({ ...form!, [k]: e.target.value })} /></div>);
  return (
    <Rahmen titel="Ersteller" fehler={fehler} meldung={meldung} text={<>Ersteller erscheinen auf erzeugten Dokumenten. Als
      Bearbeiter sind sie für Aufgaben zuständig; der <strong>Anmeldename</strong> ordnet „meine Aufgaben“ zu.</>}>
      <div className="werkzeuge">
        <button className="haupt-knopf" onClick={() => setForm({ name: '', dienststelle: '', telefon: '', email: '', anmeldename: '', ist_standard: false })}>
          Neuer Ersteller</button>
        <label className="zeile"><input type="checkbox" checked={inaktive} onChange={(e) => setInaktive(e.target.checked)} /> entfernte zeigen</label>
      </div>
      <div className="tabelle-rahmen"><table className="tabelle">
        <thead><tr><th>Name</th><th>Dienststelle</th><th>Telefon</th><th>E-Mail</th><th>Anmeldename</th><th>Standard</th><th /></tr></thead>
        <tbody>{liste?.map((e) => (
          <tr key={e.id} className={e.aktiv === false ? 'bleibt' : ''}>
            <td>{e.name}{e.aktiv === false ? ' (entfernt)' : ''}</td><td>{e.dienststelle}</td><td>{e.telefon}</td><td>{e.email}</td>
            <td>{e.anmeldename}</td><td>{e.ist_standard ? '✓' : ''}</td>
            <td className="aktionen-zelle">
              <button className="leise-knopf klein" aria-label={`${e.name} bearbeiten`} onClick={() => { setForm(e); setMeldung(''); }}><Bearbeiten /></button>
              {e.aktiv !== false && <button className="leise-knopf klein" aria-label={`${e.name} entfernen`}
                onClick={() => schreiben(mandant, `${B}/ersteller/${e.id}`, 'DELETE', undefined)
                  .then(() => { setMeldung(`„${e.name}“ entfernt – erzeugte Dokumente bleiben unverändert.`); laden(); })
                  .catch((x: Error) => setFehler(x.message))}><Schliessen /></button>}
            </td></tr>))}
          {!liste && !fehler && <LeerZeile spalten={7}><Laedt /></LeerZeile>}
          {liste && !liste.length && <LeerZeile spalten={7}>Noch keine Ersteller – „Neuer Ersteller“ legt den ersten an. Ohne Ersteller steht im Schriftfeld der Name aus der Anmeldung.</LeerZeile>}</tbody>
      </table></div>
      {form && (
        <Formular titel={form.id ? `Ersteller ${form.name} bearbeiten` : 'Neuer Ersteller'} speichern={speichern} abbrechen={() => setForm(null)}>
          <div className="formular">
            {feld('name', 'Name', true)}{feld('dienststelle', 'Dienststelle')}{feld('telefon', 'Telefon')}{feld('email', 'E-Mail')}
            {feld('anmeldename', 'Anmeldename')}
            <label className="zeile"><input type="checkbox" checked={form.ist_standard}
              onChange={(e) => setForm({ ...form, ist_standard: e.target.checked })} /> Standard (vorgewählt)</label>
          </div>
        </Formular>)}
    </Rahmen>
  );
}

// --- Vertragsarten -----------------------------------------------------------------------------------------------
type Vertragsart = { code: string; bezeichnung: string; aktiv: boolean; anzahl_vertraege: number; version: string };

export function VertragsartenSeite({ mandant }: { mandant: string }) {
  const { liste, fehler, setFehler, laden } = useListe<Vertragsart>(mandant, '/vertragsarten');
  const [neu, setNeu] = useState('');
  const [form, setForm] = useState<Vertragsart | null>(null);
  const [meldung, setMeldung] = useState('');
  const tun = (p: Promise<unknown>, text: string) => p.then(() => { setMeldung(text); setFehler(''); laden(); })
    .catch((e: Error) => setFehler(e.message));
  const schieben = (i: number, d: number) => {
    if (!liste) return;
    const codes = liste.map((x) => x.code);
    [codes[i], codes[i + d]] = [codes[i + d], codes[i]];
    tun(schreiben(mandant, `${B}/vertragsarten-reihenfolge`, 'PUT', { codes }), 'Reihenfolge gespeichert.');
  };
  return (
    <Rahmen titel="Vertragsarten" fehler={fehler} meldung={meldung} text="Die Vertragsart wird im Vertrag gewählt. Inaktive Arten
      sind für neue Verträge nicht mehr wählbar; löschen lässt sich nur eine Art, die kein Vertrag verwendet.">
      <form className="werkzeuge" onSubmit={(e) => { e.preventDefault(); if (neu.trim()) tun(schreiben(mandant, `${B}/vertragsarten`, 'POST', { bezeichnung: neu.trim() }), `„${neu.trim()}“ angelegt.`).then(() => setNeu('')); }}>
        <label htmlFor="va-neu">Neue Vertragsart</label>
        <input id="va-neu" value={neu} onChange={(e) => setNeu(e.target.value)} placeholder="Bezeichnung" />
        <button type="submit" className="haupt-knopf" disabled={!neu.trim()}>Anlegen</button>
      </form>
      <div className="tabelle-rahmen"><table className="tabelle">
        <thead><tr><th>Bezeichnung</th><th>Kürzel</th><th className="rechts">Verträge</th><th>aktiv</th><th /></tr></thead>
        <tbody>{liste?.map((a, i) => (
          <tr key={a.code} className={a.aktiv ? '' : 'bleibt'}>
            <td>{a.bezeichnung}</td><td>{a.code}</td><td className="rechts">{a.anzahl_vertraege}</td><td>{a.aktiv ? 'ja' : 'nein'}</td>
            <td className="aktionen-zelle">
              <button className="leise-knopf klein" disabled={i === 0} aria-label={`${a.bezeichnung} nach oben`} onClick={() => schieben(i, -1)}>↑</button>
              <button className="leise-knopf klein" disabled={i === liste.length - 1} aria-label={`${a.bezeichnung} nach unten`} onClick={() => schieben(i, 1)}>↓</button>
              <button className="leise-knopf klein" aria-label={`${a.bezeichnung} bearbeiten`} onClick={() => setForm(a)}><Bearbeiten /></button>
              <button className="leise-knopf klein" aria-label={`${a.bezeichnung} löschen`} disabled={a.anzahl_vertraege > 0}
                onClick={() => tun(schreiben(mandant, `${B}/vertragsarten/${a.code}`, 'DELETE', undefined), `„${a.bezeichnung}“ gelöscht.`)}><Schliessen /></button>
            </td></tr>))}
          {!liste && !fehler && <LeerZeile spalten={5}><Laedt /></LeerZeile>}
          {liste && !liste.length && <LeerZeile spalten={5}>Noch keine Vertragsarten.</LeerZeile>}</tbody>
      </table></div>
      {form && (
        <Formular titel={`Vertragsart ${form.code} bearbeiten`} abbrechen={() => setForm(null)} speichern={() => tun(
          schreiben(mandant, `${B}/vertragsarten/${form.code}`, 'PUT', { bezeichnung: form.bezeichnung, aktiv: form.aktiv, version: form.version }),
          'Gespeichert.').then(() => setForm(null))}>
          <div className="formular">
            <div className="feld breit"><label htmlFor="va-bez">Bezeichnung *</label>
              <input id="va-bez" value={form.bezeichnung} onChange={(e) => setForm({ ...form, bezeichnung: e.target.value })} /></div>
            <label className="zeile"><input type="checkbox" checked={form.aktiv} onChange={(e) => setForm({ ...form, aktiv: e.target.checked })} /> aktiv</label>
          </div>
        </Formular>)}
    </Rahmen>
  );
}

// --- Nutzungsarten -----------------------------------------------------------------------------------------------
type Nutzungsart = { code?: string; bezeichnung: string; standard_preis_ha: number; ueberlagernd: boolean; aktiv: boolean;
  beschreibung: string | null; herkunft?: string; quelle?: string; anzahl_lose?: number; version?: string };

export function NutzungsartenSeite({ mandant }: { mandant: string }) {
  const { liste, fehler, setFehler, laden } = useListe<Nutzungsart>(mandant, '/nutzungsarten');
  const [inaktive, setInaktive] = useState(false);
  const [form, setForm] = useState<Nutzungsart | null>(null);
  const [meldung, setMeldung] = useState('');
  const speichern = async () => {
    if (!form) return;
    try {
      if (form.code) await schreiben(mandant, `${B}/nutzungsarten/${form.code}`, 'PUT', { daten: form, version: form.version });
      else await schreiben(mandant, `${B}/nutzungsarten`, 'POST', { daten: form });
      setForm(null); setMeldung(`„${form.bezeichnung}“ gespeichert.`); setFehler(''); laden();
    } catch (e) { setFehler((e as Error).message); }
  };
  const sichtbar = (liste ?? []).filter((n) => inaktive || n.aktiv);
  return (
    <Rahmen titel="Nutzungsarten" fehler={fehler} meldung={meldung} text="Standard sind die Nutzungsarten aus ALKIS; eigene lassen
      sich ergänzen. Der Standardpreis wird für neue Pachtlose vorgeschlagen. „Überlagernd“ (z. B. Jagd) darf andere Lose
      überlagern. ALKIS-Arten lassen sich nur deaktivieren.">
      <div className="werkzeuge">
        <button className="haupt-knopf" onClick={() => setForm({ bezeichnung: '', standard_preis_ha: 0, ueberlagernd: false, aktiv: true, beschreibung: '' })}>
          Neue Nutzungsart</button>
        <label className="zeile"><input type="checkbox" checked={inaktive} onChange={(e) => setInaktive(e.target.checked)} /> inaktive zeigen</label>
      </div>
      <div className="tabelle-rahmen"><table className="tabelle">
        <thead><tr><th>Bezeichnung</th><th>Kürzel</th><th>Herkunft</th><th className="rechts">Standardpreis (€/ha)</th>
          <th>überlagernd</th><th className="rechts">Lose</th><th>aktiv</th><th /></tr></thead>
        <tbody>{sichtbar.map((n) => (
          <tr key={n.code} className={n.aktiv ? '' : 'bleibt'}>
            <td>{n.bezeichnung}</td><td>{n.code}</td><td>{n.herkunft}</td><td className="rechts">{betrag(n.standard_preis_ha)}</td>
            <td>{n.ueberlagernd ? 'ja' : ''}</td><td className="rechts">{n.anzahl_lose}</td><td>{n.aktiv ? 'ja' : 'nein'}</td>
            <td className="aktionen-zelle">
              <button className="leise-knopf klein" aria-label={`${n.bezeichnung} bearbeiten`} onClick={() => setForm(n)}><Bearbeiten /></button>
              {n.quelle !== 'ALKIS' && (
                <button className="leise-knopf klein" aria-label={`${n.bezeichnung} löschen`} disabled={Boolean(n.anzahl_lose)}
                  onClick={() => schreiben(mandant, `${B}/nutzungsarten/${n.code}`, 'DELETE', undefined)
                    .then(() => { setMeldung(`„${n.bezeichnung}“ gelöscht.`); laden(); }).catch((e: Error) => setFehler(e.message))}><Schliessen /></button>)}
            </td></tr>))}
          {!liste && !fehler && <LeerZeile spalten={8}><Laedt /></LeerZeile>}
          {liste && !sichtbar.length && <LeerZeile spalten={8}>Keine Nutzungsarten{inaktive ? '' : ' (inaktive ausgeblendet)'}.</LeerZeile>}</tbody>
      </table></div>
      {form && (
        <Formular titel={form.code ? `Nutzungsart ${form.bezeichnung} bearbeiten` : 'Neue Nutzungsart'} speichern={speichern} abbrechen={() => setForm(null)}>
          <div className="formular">
            <div className="feld breit"><label htmlFor="na-bez">Bezeichnung *</label>
              <input id="na-bez" value={form.bezeichnung} onChange={(e) => setForm({ ...form, bezeichnung: e.target.value })} /></div>
            <div className="feld"><label htmlFor="na-preis">Standardpreis (€/ha)</label>
              <input id="na-preis" type="number" min={0} step="0.01" value={form.standard_preis_ha}
                onChange={(e) => setForm({ ...form, standard_preis_ha: Number(e.target.value) })} /></div>
            <div className="feld breit"><label htmlFor="na-besch">Beschreibung</label>
              <input id="na-besch" value={form.beschreibung ?? ''} onChange={(e) => setForm({ ...form, beschreibung: e.target.value })} /></div>
            <label className="zeile"><input type="checkbox" checked={form.ueberlagernd} onChange={(e) => setForm({ ...form, ueberlagernd: e.target.checked })} />
              {' '}darf andere Pachtlose überlagern (z. B. Jagd)</label>
            {form.code && <label className="zeile"><input type="checkbox" checked={form.aktiv} onChange={(e) => setForm({ ...form, aktiv: e.target.checked })} />
              {' '}aktiv (für neue Pachtlose wählbar)</label>}
          </div>
        </Formular>)}
    </Rahmen>
  );
}

// --- Einstellungen: Pachtzins, Pachtflächen, Aufgaben ------------------------------------------------------------
type Einst = { pachtzins_berechnet: boolean; leere_lose: 'beenden' | 'loeschen';
  aufgaben: { vorlauf_tage: number; vorschlaege: string[]; kategorien: string[] } };

function useEinstellungen(mandant: string) {
  const [e, setE] = useState<Einst | null>(null);
  const [fehler, setFehler] = useState('');
  const [meldung, setMeldung] = useState('');
  useEffect(() => { api<Einst>(mandant, `${B}/einstellungen`).then(setE).catch((x: Error) => setFehler(x.message)); }, [mandant]);
  const speichern = (teil: Partial<Einst>) => {
    setE((x) => (x ? { ...x, ...teil } : x));  // sofort zeigen; die Antwort bestätigt bzw. bei Fehler neu laden
    return schreiben<Einst>(mandant, `${B}/einstellungen`, 'PUT', { daten: teil })
      .then((r) => { setE(r); setMeldung('Gespeichert.'); setFehler(''); })
      .catch((x: Error) => { setFehler(x.message); api<Einst>(mandant, `${B}/einstellungen`).then(setE).catch(() => undefined); });
  };
  return { e, setE, fehler, meldung, setMeldung, speichern };
}

export function PachtzinsSeite({ mandant }: { mandant: string }) {
  const { e, fehler, meldung, speichern } = useEinstellungen(mandant);
  if (!e) return <Ladezustand fehler={fehler} />;
  return (
    <Rahmen titel="Pachtzins" fehler={fehler} meldung={meldung} text="Ohne Berechnung gilt die am Vertrag erfasste Jahrespacht; mit
      Berechnung ergibt sie sich aus der Summe der Pachtlose (Fläche × Hektarpreis), sofern am Vertrag keine Pauschalpacht
      eingetragen ist.">
      <fieldset className="auswahl-gruppe"><legend>Pachtzinsberechnung</legend>
        <label><input type="radio" name="pachtzins" checked={!e.pachtzins_berechnet} onChange={() => speichern({ pachtzins_berechnet: false })} />
          {' '}Keine Berechnung – es gilt die am Vertrag erfasste Jahrespacht</label>
        <label><input type="radio" name="pachtzins" checked={e.pachtzins_berechnet} onChange={() => speichern({ pachtzins_berechnet: true })} />
          {' '}Aus den Pachtlosen berechnen; eine Pauschalpacht am Vertrag hat Vorrang</label>
      </fieldset>
    </Rahmen>
  );
}

export function PachtflaechenSeite({ mandant }: { mandant: string }) {
  const { e, fehler, meldung, speichern } = useEinstellungen(mandant);
  if (!e) return <Ladezustand fehler={fehler} />;
  return (
    <Rahmen titel="Pachtflächen" fehler={fehler} meldung={meldung} text="Beim Aufteilen eines Flurstücks können Pachtlose leer
      ausgehen. Welche Nutzungsarten andere Lose überlagern dürfen, legen Sie unter „Nutzungsarten“ fest.">
      <fieldset className="auswahl-gruppe"><legend>Leer ausgehende Pachtlose</legend>
        <label><input type="radio" name="leere" checked={e.leere_lose === 'beenden'} onChange={() => speichern({ leere_lose: 'beenden' })} />
          {' '}beenden (bleiben in der Historie)</label>
        <label><input type="radio" name="leere" checked={e.leere_lose === 'loeschen'} onChange={() => speichern({ leere_lose: 'loeschen' })} />
          {' '}löschen</label>
      </fieldset>
    </Rahmen>
  );
}

function Liste({ id, titel, werte, setze }: { id: string; titel: string; werte: string[]; setze: (w: string[]) => void }) {
  const [neu, setNeu] = useState('');
  return (
    <fieldset className="vorschlags-liste"><legend>{titel}</legend>
      <ul>{werte.map((w, i) => (
        <li key={`${w}-${i}`}><span>{w}</span>
          <button type="button" className="leise-knopf klein" aria-label={`${w} entfernen`} onClick={() => setze(werte.filter((_, j) => j !== i))}><Schliessen /></button></li>))}
        {!werte.length && <li className="leise">keine</li>}</ul>
      <div className="werkzeuge">
        <input id={id} aria-label={`${titel}: neuer Eintrag`} value={neu} onChange={(e) => setNeu(e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Enter' && neu.trim()) { e.preventDefault(); setze([...werte, neu.trim()]); setNeu(''); } }} />
        <button type="button" className="leise-knopf" disabled={!neu.trim()} onClick={() => { setze([...werte, neu.trim()]); setNeu(''); }}>Hinzufügen</button>
      </div>
    </fieldset>
  );
}

export function AufgabenSeite({ mandant }: { mandant: string }) {
  const { e, setE, fehler, meldung, setMeldung, speichern } = useEinstellungen(mandant);
  const [geaendert, setGeaendert] = useState(false);
  useUngespeichert(geaendert);
  if (!e) return <Ladezustand fehler={fehler} />;
  const a = e.aufgaben;
  const setze = (teil: Partial<Einst['aufgaben']>) => { setE({ ...e, aufgaben: { ...a, ...teil } }); setGeaendert(true); setMeldung(''); };
  return (
    <Rahmen titel="Aufgaben" fehler={fehler} meldung={meldung} text="Vorgaben für neue Aufgaben. Zuständige wählen Sie aus den
      Erstellern; dort ordnet der Anmeldename „meine Aufgaben“ zu.">
      <div className="formular">
        <div className="feld"><label htmlFor="au-vorlauf">Standard-Vorlauf (Tage)</label>
          <input id="au-vorlauf" type="number" min={0} max={365} value={a.vorlauf_tage}
            onChange={(x) => setze({ vorlauf_tage: Number(x.target.value) })} /></div>
      </div>
      <Liste id="au-vorschlag" titel="Vorschläge für Titel" werte={a.vorschlaege} setze={(w) => setze({ vorschlaege: w })} />
      <Liste id="au-kategorie" titel="Kategorien" werte={a.kategorien} setze={(w) => setze({ kategorien: w })} />
      <div className="knoepfe">
        <button className="haupt-knopf" disabled={!geaendert} onClick={() => speichern({ aufgaben: a }).then(() => setGeaendert(false))}>
          Speichern</button>
      </div>
    </Rahmen>
  );
}

// --- Teil 2: Dokumente und Abläufe -------------------------------------------------------------------------------
function useStand<T>(mandant: string, pfad: string) {
  const [s, setS] = useState<T | null>(null);
  const [fehler, setFehler] = useState('');
  const [meldung, setMeldung] = useState('');
  const laden = useCallback(() => { api<T>(mandant, `${B}${pfad}`).then(setS).catch((x: Error) => setFehler(x.message)); }, [mandant, pfad]);
  useEffect(laden, [laden]);
  const speichern = (methode: 'PUT' | 'POST', rumpf: unknown, text = 'Gespeichert.') =>
    schreiben<T>(mandant, `${B}${pfad}`, methode, rumpf).then((r) => { setS(r); setMeldung(text); setFehler(''); return r; })
      .catch((x: Error) => { setFehler(x.message); setMeldung(''); return null; });
  return { s, setS, fehler, meldung, setMeldung, speichern, laden };
}

type Ablage = { art: 'DB' | 'DATEISYSTEM'; pfad: string; server_erreichbar: boolean | null; zuordnung_eingerichtet: boolean };

export function AblageSeite({ mandant }: { mandant: string }) {
  const { s, setS, fehler, meldung, setMeldung, speichern } = useStand<Ablage>(mandant, '/ablage');
  if (!s) return <Ladezustand fehler={fehler} />;
  return (
    <Rahmen titel="Dokumentablage" fehler={fehler} meldung={meldung} text="Wo neue Dokumente gespeichert werden. Bereits
      abgelegte Dokumente bleiben, wo sie sind. Die Einstellung gilt für das Plugin und das Web.">
      <fieldset className="auswahl-gruppe"><legend>Ablage</legend>
        <label><input type="radio" name="ablage" checked={s.art === 'DB'} onChange={() => { setS({ ...s, art: 'DB' }); setMeldung(''); }} />
          {' '}In der Datenbank (empfohlen – gesichert und überall verfügbar)</label>
        <label><input type="radio" name="ablage" checked={s.art === 'DATEISYSTEM'} onChange={() => { setS({ ...s, art: 'DATEISYSTEM' }); setMeldung(''); }} />
          {' '}Im Dateisystem bzw. auf einem Netzlaufwerk (Verweis in der Datenbank)</label>
      </fieldset>
      {s.art === 'DATEISYSTEM' && (
        <div className="formular">
          <div className="feld breit"><label htmlFor="ab-pfad">Basisverzeichnis (Sicht der Arbeitsplätze, z. B. Z:\Pacht) *</label>
            <input id="ab-pfad" value={s.pfad} onChange={(e) => { setS({ ...s, pfad: e.target.value }); setMeldung(''); }} /></div>
        </div>)}
      {s.art === 'DATEISYSTEM' && s.server_erreichbar === false && (
        <p className="hinweis" role="status">Der Server erreicht dieses Verzeichnis nicht – in der Web-Anwendung lassen sich
          dann keine Dokumente hochladen oder ansehen. Der Betrieb richtet dafür die Pfadzuordnung ein (PACHT_ABLAGE_ZUORDNUNG).</p>)}
      {s.art === 'DATEISYSTEM' && s.server_erreichbar && <p className="erfolg">✓ Der Server erreicht das Verzeichnis.</p>}
      <div className="knoepfe">
        <button className="haupt-knopf" onClick={() => speichern('PUT', { art: s.art, pfad: s.pfad })}>Speichern</button>
      </div>
    </Rahmen>
  );
}

type Sonstige = { endungen: string[]; max_mb: number; vorschlaege: string[] };

export function SonstigeDokumenteSeite({ mandant }: { mandant: string }) {
  const { s, setS, fehler, meldung, setMeldung, speichern } = useStand<Sonstige>(mandant, '/sonstige-dokumente');
  const [endungen, setEndungen] = useState<string | null>(null);
  if (!s) return <Ladezustand fehler={fehler} />;
  const text = endungen ?? s.endungen.join(', ');
  return (
    <Rahmen titel="Sonstige Dokumente" fehler={fehler} meldung={meldung} text="Welche Dateien sich als sonstiges Dokument
      ablegen lassen, wie groß sie sein dürfen (gilt auch für Scans und den Dokumentenordner) und welche Bezeichnungen
      vorgeschlagen werden.">
      <div className="formular">
        <div className="feld breit"><label htmlFor="so-end">Zugelassene Dateitypen *</label>
          <input id="so-end" value={text} onChange={(e) => { setEndungen(e.target.value); setMeldung(''); }} /></div>
        <div className="feld"><label htmlFor="so-mb">Höchstgröße (MB) *</label>
          <input id="so-mb" type="number" min={1} step="1" value={s.max_mb} onChange={(e) => { setS({ ...s, max_mb: Number(e.target.value) }); setMeldung(''); }} /></div>
      </div>
      <Liste id="so-vorschlag" titel="Vorschläge für Bezeichnungen" werte={s.vorschlaege} setze={(w) => { setS({ ...s, vorschlaege: w }); setMeldung(''); }} />
      <div className="knoepfe">
        <button className="haupt-knopf" onClick={() => speichern('PUT', { daten: { ...s, endungen: text } }).then((r) => { if (r) setEndungen(null); })}>
          Speichern</button>
      </div>
    </Rahmen>
  );
}

type Ocr = { kann_ocr: boolean; kann_lesen: boolean; pdfium: boolean; pdfium_version: string; tesseract: boolean;
  tesseract_version: string; deutsch: boolean; sprachen: string[] };

export function TexterkennungSeite({ mandant }: { mandant: string }) {
  const { s, fehler, laden } = useStand<Ocr>(mandant, '/texterkennung');
  if (!s) return <Ladezustand fehler={fehler} />;
  const z = (ok: boolean, text: string) => <li className={ok ? 'erfolg' : 'warnung'}>{ok ? '✓' : '✗'} {text}</li>;
  return (
    <Rahmen titel="Texterkennung" fehler={fehler} meldung="" text="Die Texterkennung für Vertragsscans und Dokumentenordner läuft
      auf dem Server der Web-Anwendung; es werden keine Daten an Dritte übertragen.">
      <ul className="statusliste">
        {z(s.pdfium, s.pdfium ? `PDF-Bibliothek pypdfium2 ${s.pdfium_version}` : 'PDF-Bibliothek pypdfium2 fehlt')}
        {z(s.tesseract, s.tesseract ? `Tesseract ${s.tesseract_version}` : 'Tesseract nicht gefunden')}
        {z(s.deutsch, s.deutsch ? 'Deutsches Sprachpaket (deu)' : `Deutsches Sprachpaket fehlt (vorhanden: ${s.sprachen.join(', ') || '–'})`)}
      </ul>
      <p><strong>{s.kann_ocr ? 'Eingescannte Verträge werden gelesen und ausgewertet.'
        : s.kann_lesen ? 'PDF mit Textebene werden gelesen; Scans ohne Textebene nicht.' : 'Es ist kein Werkzeug zum Lesen von PDF verfügbar.'}</strong></p>
      <button className="leise-knopf" onClick={laden}>Erneut prüfen</button>
    </Rahmen>
  );
}

type Kategorie = { code: string; titel: string; erklaerung: string; eigene: string[]; eingebaut: string[] };
type Probe = { nachname_oder_firma: string; vorname: string; anrede: string; art_text: string; strasse_hausnr: string;
  plz: string; ort: string; ansprechpartner: string; weitere_namen: string[] };
const BEISPIEL = 'Angelverein Petri Heil Musterstadt e. V.\nvertreten durch den Vorsitzenden Paul Probe\nAm See 2\n48143 Musterstadt';

export function NamensregelnSeite({ mandant }: { mandant: string }) {
  const { s, setS, fehler, meldung, setMeldung, speichern } = useStand<{ kategorien: Kategorie[] }>(mandant, '/namensregeln');
  const [text, setText] = useState(BEISPIEL);
  const [probe, setProbe] = useState<Probe | null>(null);
  const eigene = s ? Object.fromEntries(s.kategorien.map((k) => [k.code, k.eigene])) : null;
  const eigeneText = JSON.stringify(eigene);
  useEffect(() => {
    if (!eigene) return undefined;
    const t = window.setTimeout(() => {
      schreiben<Probe>(mandant, `${B}/namensregeln/probe`, 'POST', { eigene, text }).then(setProbe).catch(() => undefined);
    }, 300);
    return () => window.clearTimeout(t);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mandant, text, eigeneText]);
  if (!s) return <Ladezustand fehler={fehler} />;
  const setze = (code: string, w: string[]) => {
    setS({ kategorien: s.kategorien.map((k) => (k.code === code ? { ...k, eigene: w } : k)) }); setMeldung('');
  };
  return (
    <Rahmen titel="Namenserkennung" fehler={fehler} meldung={meldung} text="Beim Einlesen von Vertragsscans und Dokumentenordnern
      erkennt ein Regelwerk den Pächter: Artikel und Anreden sind kein Name, Firmen zeigen sich an der Rechtsform, Vereine
      und Einrichtungen an ihrer Bezeichnung; hinter „vertreten durch“ steht nicht der Pächter. Die eingebauten Listen
      ergänzen Sie hier um eigene Einträge – etwa örtliche Vereine.">
      {s.kategorien.map((k) => (
        <section key={k.code} className="regel-kategorie">
          <h3>{k.titel}</h3>
          <p className="leise klein">{k.erklaerung}</p>
          <Liste id={`nr-${k.code}`} titel={`Eigene Einträge: ${k.titel}`} werte={k.eigene} setze={(w) => setze(k.code, w)} />
          <details><summary>Eingebaut ({k.eingebaut.length} Einträge)</summary><p className="leise klein">{k.eingebaut.join(', ')}</p></details>
        </section>))}
      <div className="knoepfe">
        <button className="haupt-knopf" onClick={() => speichern('PUT', { eigene })}>Speichern</button>
      </div>
      <h3>Ausprobieren</h3>
      <div className="probe-raster">
        <div className="feld"><label htmlFor="nr-probe">Parteiblock aus einem Dokument</label>
          <textarea id="nr-probe" rows={5} value={text} onChange={(e) => setText(e.target.value)} /></div>
        <div className="probe-ergebnis" role="status" aria-live="polite">
          {probe && (probe.nachname_oder_firma ? (
            <>
              <p><strong>{probe.art_text}:</strong> {probe.nachname_oder_firma}{probe.vorname ? `, Vorname: ${probe.vorname}` : ''}</p>
              {probe.ansprechpartner && <p><strong>Ansprechpartner:</strong> {probe.ansprechpartner}</p>}
              {probe.weitere_namen.length > 0 && <p><strong>außerdem genannt:</strong> {probe.weitere_namen.join('; ')}</p>}
              {(probe.strasse_hausnr || probe.ort) && <p><strong>Anschrift:</strong> {[probe.strasse_hausnr, `${probe.plz} ${probe.ort}`.trim()].filter(Boolean).join(', ')}</p>}
            </>) : <p className="warnung">Kein Pächtername erkannt.</p>)}
        </div>
      </div>
    </Rahmen>
  );
}

type Vertraege = { sortierung: string; sortierungen: { code: string; titel: string }[];
  felder: { code: string; titel: string; hinweis: string }[]; gewaehlt: string[] };

export function VertraegeSeite({ mandant }: { mandant: string }) {
  const { s, setS, fehler, meldung, setMeldung, speichern } = useStand<Vertraege>(mandant, '/vertraege');
  if (!s) return <Ladezustand fehler={fehler} />;
  return (
    <Rahmen titel="Verträge" fehler={fehler} meldung={meldung} text="Sortierung der Verträge in Auswahllisten und welche Angaben
      beim Kopieren eines Vertrags vorgewählt sind.">
      <fieldset className="auswahl-gruppe"><legend>Verträge in Auswahllisten sortieren</legend>
        {s.sortierungen.map((x) => (
          <label key={x.code}><input type="radio" name="sortierung" checked={s.sortierung === x.code}
            onChange={() => { setS({ ...s, sortierung: x.code }); setMeldung(''); }} /> {x.titel}</label>))}
      </fieldset>
      <fieldset className="auswahl-gruppe"><legend>Beim Kopieren übernehmen (Vorwahl)</legend>
        {s.felder.map((f) => (
          <label key={f.code}><input type="checkbox" checked={s.gewaehlt.includes(f.code)}
            onChange={(e) => { setS({ ...s, gewaehlt: e.target.checked ? [...s.gewaehlt, f.code] : s.gewaehlt.filter((c) => c !== f.code) }); setMeldung(''); }} />
            {' '}{f.titel}{f.hinweis ? <span className="leise klein"> – {f.hinweis}</span> : null}</label>))}
      </fieldset>
      <div className="knoepfe">
        <button className="haupt-knopf" onClick={() => speichern('PUT', { daten: { sortierung: s.sortierung, gewaehlt: s.gewaehlt } })}>Speichern</button>
      </div>
    </Rahmen>
  );
}

type Aktion = { code: string; bezeichnung: string; ebene: string; ebene_text: string; begruendung: string; aenderbar: boolean };

export function VorgaengeSeite({ mandant }: { mandant: string }) {
  const { s, fehler, meldung, setMeldung, speichern } = useStand<{ aktionen: Aktion[]; regeln: { code: string; titel: string }[] }>(mandant, '/aktionskatalog');
  const [aenderung, setAenderung] = useState<Record<string, Partial<Aktion>>>({});
  if (!s) return <Ladezustand fehler={fehler} />;
  const wert = (a: Aktion) => ({ ...a, ...aenderung[a.code] });
  const setze = (code: string, teil: Partial<Aktion>) => { setAenderung((x) => ({ ...x, [code]: { ...x[code], ...teil } })); setMeldung(''); };
  const n = Object.keys(aenderung).length;
  return (
    <Rahmen titel="Vorgänge" fehler={fehler} meldung={meldung} text="Aktionskatalog der Vorgänge: Bezeichnung und ob eine
      Begründung Pflicht, optional oder nicht vorgesehen ist. Pflicht-Begründungen verlangt die Datenbank selbst –
      im Web und im Plugin. Technische Einträge entstehen ohne Dialog.">
      <div className="tabelle-rahmen" tabIndex={0} role="region" aria-label="Aktionskatalog"><table className="tabelle">
        <thead><tr><th>Aktion</th><th>Ebene</th><th>Bezeichnung</th><th>Begründung</th></tr></thead>
        <tbody>{s.aktionen.map((a) => {
          const w = wert(a);
          return (
            <tr key={a.code}><td><code>{a.code}</code></td><td>{a.ebene_text}</td>
              <td><input aria-label={`Bezeichnung ${a.code}`} value={w.bezeichnung} onChange={(e) => setze(a.code, { bezeichnung: e.target.value })} /></td>
              <td><select aria-label={`Begründung ${a.code}`} value={w.begruendung} disabled={!a.aenderbar}
                onChange={(e) => setze(a.code, { begruendung: e.target.value })}>
                {s.regeln.map((r) => <option key={r.code} value={r.code}>{r.titel}</option>)}</select></td></tr>);
        })}</tbody>
      </table></div>
      <div className="knoepfe">
        <button className="haupt-knopf" disabled={!n} onClick={() => speichern('PUT', {
          eintraege: Object.entries(aenderung).map(([code, x]) => ({ code, ...x })) }, `${n} Änderung(en) gespeichert.`)
          .then((r) => { if (r) setAenderung({}); })}>{n ? `${n} Änderung(en) speichern` : 'Keine Änderungen'}</button>
      </div>
    </Rahmen>
  );
}
