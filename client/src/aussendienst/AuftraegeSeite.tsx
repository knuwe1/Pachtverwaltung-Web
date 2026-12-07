// Außendienst-Aufträge und Pakete (#398): Auftrag anlegen (Gebiet, Verträge oder Aufgabenliste), Umfang prüfen, Paket
// packen (Hintergrundaufgabe), auf dieses Gerät laden (mit PIN, wenn die Kommune ohne Geräteverwaltung arbeitet),
// widerrufen, erledigen. Dazu die Pakete auf diesem Gerät: öffnen, löschen; widerrufene und abgelaufene löscht das
// Gerät beim nächsten Kontakt. Adresse: /{mandant}/aussendienst/auftraege
import { useEffect, useState, type FormEvent } from 'react';
import { api } from '../anmeldung';
import { schreiben } from '../bearbeiten/schreiben';
import { datum, zahl, zeitpunkt } from '../format';
import { Karte } from '../karte/Karte';
import { Fortschritt, verfolgen, laeuft, type Auftrag as Job } from '../verwaltung/Sicherung';
import { Laedt } from '../zustand';
import { abgleichen, aufsGeraet, uebertragen, uebertragungText } from './laden';
import * as speicher from './speicher';

type Paket = { id: number; status: 'packt' | 'fertig' | 'auf_geraet' | 'widerrufen' | 'fehler'; gueltig_bis: string;
  groesse: number; geraet: string; heruntergeladen_am: string | null; job_id: number | null };
type Auftrag = { id: number; titel: string; termin: string | null; zustaendig_kennung: string; zustaendig_name: string;
  art: 'gebiet' | 'vertraege' | 'aufgabe'; auswahl: Record<string, unknown>; hintergrund: string; weitere_dokumente: boolean;
  paket: Paket | null };
type Umfang = { vertraege: number; km2: number; kacheln: number; dokumente: number; flurstuecke: number;
  groesse_geschaetzt: number; probleme: string[] };
type Einst = { sicherheit: speicher.Sicherheit; gueltig_tage: number; max_mb: number; max_pakete_geraet: number;
  pin_min?: number };

const mb = (b: number) => `${zahl(b / 1024 / 1024, b < 10 * 1024 * 1024 ? 1 : 0)} MB`;
const ART: Record<Auftrag['art'], string> = { gebiet: 'Gebiet', vertraege: 'Verträge', aufgabe: 'Aufgabenliste' };
const HINTERGRUND: [string, string][] = [['basemap_grau', 'Grundkarte (grau)'], ['basemap_farbe', 'Grundkarte (farbig)'],
  ['', 'ohne Hintergrundkarte']];

function auswahlText(a: Auftrag): string {
  const w = a.auswahl;
  if (a.art === 'vertraege') return (w.nummern as string[]).join(', ');
  if (a.art === 'aufgabe') return `Aufgabe ${String(w.aufgabe_id)}`;
  return w.gebiet_id ? `gespeichertes Gebiet ${String(w.gebiet_id)}` : 'Kartenausschnitt';
}

type Props = { mandant: string; oeffne: (m: speicher.PaketMeta) => void };

export function AuftraegeSeite({ mandant, oeffne }: Props) {
  const [einst, setEinst] = useState<Einst | null>(null);
  const [liste, setListe] = useState<Auftrag[] | null>(null);
  const [nurMeine, setNurMeine] = useState(true);
  const [stand, setStand] = useState(0);
  const [geraet, setGeraet] = useState<speicher.PaketMeta[]>([]);
  const [meldung, setMeldung] = useState('');
  const [fehler, setFehler] = useState('');
  const [neu, setNeu] = useState(false);
  const [jobs, setJobs] = useState<Record<number, Job>>({});
  const [laden, setLaden] = useState<{ auftrag: number; paket: number } | null>(null);
  const [offen, setOffen] = useState<Record<number, number>>({});
  const [frage, setFrage] = useState<string | null>(null);

  // Netz unterwegs weg (#401): die Pakete auf dem Gerät bleiben erreichbar, Aufträge kommen, sobald es wieder da ist
  const [netz, setNetz] = useState(navigator.onLine);
  useEffect(() => {
    const an = () => { setNetz(true); setStand((s) => s + 1); };
    const aus = () => setNetz(false);
    window.addEventListener('online', an);
    window.addEventListener('offline', aus);
    return () => { window.removeEventListener('online', an); window.removeEventListener('offline', aus); };
  }, []);
  const ladeFehler = (e: Error) => { if (navigator.onLine) setFehler(e.message); };
  useEffect(() => { api<Einst>(mandant, '/aussendienst/einstellungen').then(setEinst).catch(ladeFehler); }, [mandant, stand]);  // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    api<Auftrag[]>(mandant, `/aussendienst/auftraege?nur_meine=${nurMeine}`).then((l) => { setListe(l); setFehler(''); })
      .catch(ladeFehler);
  }, [mandant, nurMeine, stand]);  // eslint-disable-line react-hooks/exhaustive-deps
  const geraetLaden = () => speicher.pakete().then(async (l) => {
    const liste = l.filter((p) => p.vollstaendig);
    setGeraet(liste);
    setOffen(Object.fromEntries(await Promise.all(liste.map(async (p) => [p.id, await speicher.anzahlErfassungen(p.id)]))));
  });
  useEffect(() => {
    (async () => {
      if (!navigator.onLine) return;
      const t = await abgleichen(mandant).catch(() => '');
      // mit Geräteverwaltung liegt der Schlüssel auf dem Gerät: Erfassungen gleich übertragen (#400)
      const texte = [t];
      for (const p of await speicher.pakete()) {
        if (p.mandant !== mandant || p.sicherheit !== 'mdm' || !await speicher.anzahlErfassungen(p.id)) continue;
        const o = await speicher.oeffnen(p.id, null);
        if ('schluessel' in o) texte.push(uebertragungText(await uebertragen(mandant, p.id, o.schluessel)));
      }
      const m = texte.filter(Boolean).join(' ');
      if (m) setMeldung(m);
    })().catch(() => undefined).finally(() => { void geraetLaden(); });
  }, [mandant, stand]);
  useEffect(() => { document.title = 'Aufträge und Pakete – Außendienst – Pachtverwaltung'; }, []);

  const neuLaden = () => setStand((s) => s + 1);
  const aktion = (p: Promise<unknown>, text: string) => p.then(() => { setMeldung(text); setFehler(''); neuLaden(); })
    .catch((e: Error) => { setFehler(e.message); setMeldung(''); });
  const packen = async (a: Auftrag) => {
    setFehler(''); setMeldung('');
    try {
      const r = await schreiben<{ paket_id: number; auftrag: Job }>(mandant, `/aussendienst/auftraege/${a.id}/paket`, 'POST', undefined);
      await verfolgen(mandant, r.auftrag, (j) => setJobs((x) => ({ ...x, [a.id]: j })));
      neuLaden();
    } catch (e) { setFehler((e as Error).message); }
  };

  if ((!einst || !liste) && netz && !fehler) return <Laedt />;
  return (
    <div className="aussendienst-auftraege">
      {meldung && <p className="erfolg" role="status">{meldung}</p>}
      {fehler && <p className="warnung" role="alert">{fehler}</p>}

      <section className="tafel" aria-labelledby="geraet-titel">
        <h2 id="geraet-titel">Pakete auf diesem Gerät</h2>
        {!geraet.length ? <p className="leise">Keine. Ein Paket kommt aus einem Auftrag („Auf dieses Gerät laden“).</p> : (
          <ul className="geraet-pakete">{geraet.map((p) => (
            <li key={p.id}>
              <div><strong>{p.titel}</strong>{p.mandant !== mandant ? <span className="leise"> ({p.mandant})</span> : null}
                <br /><span className="leise">{p.abgelaufen ? 'abgelaufen – nur noch die Erfassungen' : `Stand ${zeitpunkt(p.stand)} · gültig bis ${zeitpunkt(p.gueltig_bis)} · ${mb(p.groesse)}`}
                  {p.sicherheit === 'pin' ? ' · mit PIN' : ''}</span>
                {offen[p.id] ? <><br /><span className="badge badge-hinweis">{offen[p.id]} Erfassung(en) noch nicht übertragen</span>
                  {p.sicherheit === 'pin' && <span className="leise"> – zum Übertragen das Paket öffnen (PIN)</span>}</> : null}</div>
              {frage === `geraet-${p.id}` ? (
                <div className="knoepfe" role="group" aria-label={`Paket ${p.titel} löschen?`}>
                  <span className="warnung-text">{offen[p.id] ? `${offen[p.id]} Erfassung(en) gehen dabei verloren.` : 'Wirklich löschen?'}</span>
                  <button type="button" className="haupt-knopf gefahr" onClick={() => speicher.loeschen(p.id).then(() => {
                    setFrage(null); setMeldung(`„${p.titel}“ vom Gerät gelöscht.`); void geraetLaden(); })}>Löschen</button>
                  <button type="button" className="leise-knopf" onClick={() => setFrage(null)}>Behalten</button>
                </div>
              ) : (
                <div className="knoepfe">
                  <button type="button" className="haupt-knopf" onClick={() => oeffne(p)}
                    aria-label={`Paket ${p.titel} öffnen`}>Öffnen</button>
                  <button type="button" className="leise-knopf" aria-label={`Paket ${p.titel} vom Gerät löschen`}
                    onClick={() => setFrage(`geraet-${p.id}`)}>Vom Gerät löschen</button>
                </div>)}
            </li>))}</ul>)}
        {einst && <p className="leise">Höchstens {einst.max_pakete_geraet} Pakete je Gerät; ein Paket gilt {einst.gueltig_tage} Tage.
          {einst.sicherheit === 'pin' ? ' Pakete sind mit einer PIN geschützt.' : ' Das Gerät ist über die Geräteverwaltung geschützt.'}</p>}
      </section>

      {!einst || !liste ? (!netz && <p className="hinweis" role="status">Ohne Netz – die Aufträge erscheinen wieder, sobald
        das Gerät Verbindung hat. Die Pakete auf diesem Gerät lassen sich trotzdem öffnen.</p>) : (
      <section aria-labelledby="auftraege-titel">
        <div className="werkzeuge">
          <h2 id="auftraege-titel">Außendienst-Aufträge</h2>
          <label><input type="checkbox" checked={nurMeine} onChange={(e) => setNurMeine(e.target.checked)} /> nur meine</label>
          {!neu && <button type="button" className="haupt-knopf" onClick={() => setNeu(true)}>Neuer Auftrag …</button>}
        </div>
        {neu && <NeuerAuftrag mandant={mandant} abbrechen={() => setNeu(false)}
          fertig={(a) => { setNeu(false); setMeldung(`Auftrag „${a.titel}“ angelegt.`); neuLaden(); }} />}
        {!liste.length ? <p className="leise">Keine offenen Aufträge.</p> : (
          <ul className="auftrag-karten">{liste.map((a) => {
            const job = jobs[a.id];
            const p = a.paket;
            const gueltig = p && Date.parse(p.gueltig_bis) > Date.now();
            return (
              <li key={a.id} className="tafel">
                <h3>{a.titel}</h3>
                <p className="leise">{a.termin ? `Termin ${datum(a.termin)} · ` : ''}{a.zustaendig_name} · {ART[a.art]}:
                  {' '}{auswahlText(a)} · {a.hintergrund ? HINTERGRUND.find(([k]) => k === a.hintergrund)?.[1] : 'ohne Hintergrundkarte'}</p>
                <p role="status">{!p ? 'noch kein Paket'
                  : p.status === 'packt' ? 'Paket wird gepackt …'
                    : p.status === 'fertig' ? (gueltig ? `Paket bereit (${mb(p.groesse)}) – gültig bis ${zeitpunkt(p.gueltig_bis)}` : 'Paket abgelaufen')
                      : p.status === 'auf_geraet' ? `Paket auf einem Gerät (${p.geraet || 'unbekannt'}, ${zeitpunkt(p.heruntergeladen_am)}) – gültig bis ${zeitpunkt(p.gueltig_bis)}`
                        : p.status === 'widerrufen' ? 'Paket widerrufen' : 'Packen fehlgeschlagen'}</p>
                {job && laeuft(job) && <Fortschritt a={job} />}
                {job?.status === 'fehler' && <p className="warnung" role="alert">{job.fehler}</p>}
                <div className="knoepfe">
                  <button type="button" className="leise-knopf" disabled={laeuft(job ?? null)} onClick={() => void packen(a)}>
                    {p && p.status !== 'widerrufen' ? 'Neu packen' : 'Paket packen'}</button>
                  {p?.status === 'fertig' && gueltig && (
                    <button type="button" className="haupt-knopf" onClick={() => setLaden({ auftrag: a.id, paket: p.id })}>
                      Auf dieses Gerät laden …</button>)}
                  {p && ['fertig', 'auf_geraet'].includes(p.status) && frage !== `widerruf-${p.id}` && (
                    <button type="button" className="leise-knopf" onClick={() => setFrage(`widerruf-${p.id}`)}>Paket widerrufen …</button>)}
                  <button type="button" className="leise-knopf"
                    onClick={() => aktion(schreiben(mandant, `/aussendienst/auftraege/${a.id}/erledigt`, 'POST', undefined),
                      `Auftrag „${a.titel}“ erledigt.`)}>Auftrag erledigt</button>
                </div>
                {p && frage === `widerruf-${p.id}` && (
                  <div className="tafel" role="group" aria-label="Paket widerrufen?">
                    <p>Das Gerät löscht das Paket beim nächsten Kontakt mit dem Server – <strong>auch Erfassungen, die noch
                      nicht übertragen sind</strong>. Richtig bei Verlust des Geräts; sonst die Erfassungen vorher übertragen lassen.</p>
                    <div className="knoepfe">
                      <button type="button" className="haupt-knopf gefahr" onClick={() => { setFrage(null);
                        void aktion(schreiben(mandant, `/aussendienst/pakete/${p.id}/widerrufen`, 'POST', undefined),
                          'Paket widerrufen – das Gerät löscht es beim nächsten Kontakt.'); }}>Widerrufen</button>
                      <button type="button" className="leise-knopf" onClick={() => setFrage(null)}>Abbrechen</button>
                    </div>
                  </div>)}
                {laden?.auftrag === a.id && (
                  <AufsGeraet mandant={mandant} paketId={laden.paket} einst={einst} abbrechen={() => setLaden(null)}
                    fertig={(m) => { setLaden(null); setMeldung(`„${m.titel}“ ist auf diesem Gerät – auch ohne Netz.`); neuLaden(); }} />)}
              </li>);
          })}</ul>)}
      </section>)}
    </div>
  );
}

function AufsGeraet({ mandant, paketId, einst, abbrechen, fertig }: { mandant: string; paketId: number; einst: Einst;
  abbrechen: () => void; fertig: (m: speicher.PaketMeta) => void }) {
  const [pin, setPin] = useState('');
  const [pin2, setPin2] = useState('');
  const [fehler, setFehler] = useState('');
  const [stand, setStand] = useState<{ geladen: number; gesamt: number } | null>(null);
  const mitPin = einst.sicherheit === 'pin';
  const pinMin = Math.max(speicher.MIN_PIN, einst.pin_min ?? speicher.PIN_STANDARD);
  const los = async (ev: FormEvent) => {
    ev.preventDefault();
    const f = mitPin ? speicher.pinPruefen(pin, pin2, pinMin) : '';
    if (f) { setFehler(f); document.getElementById(speicher.pinPruefen(pin, undefined, pinMin) ? 'neu-pin' : 'neu-pin2')?.focus(); return; }
    setFehler('');
    setStand({ geladen: 0, gesamt: 1 });
    try {
      fertig(await aufsGeraet(mandant, paketId, mitPin ? pin : null, einst.max_pakete_geraet,
        (geladen, gesamt) => setStand({ geladen, gesamt })));
    } catch (e) {
      setFehler((e as Error).message);
      setStand(null);
    }
  };
  return (
    <form className="tafel aufs-geraet" onSubmit={los} noValidate aria-label="Paket auf dieses Gerät laden">
      {mitPin ? (
        <>
          <p>Bitte eine PIN mit mindestens {pinMin} Ziffern festlegen. Ohne sie lässt sich das Paket nicht
            öffnen; nach {speicher.MAX_FEHLVERSUCHE} falschen Eingaben wird es gelöscht. Die PIN wird nirgends gespeichert.</p>
          <div className="formular">
            <div className="feld"><label htmlFor="neu-pin">PIN *</label>
              <input id="neu-pin" type="password" inputMode="numeric" autoComplete="new-password" value={pin}
                aria-invalid={Boolean(fehler) && Boolean(speicher.pinPruefen(pin, undefined, pinMin))} aria-describedby={fehler ? 'laden-fehler' : undefined}
                onChange={(e) => setPin(e.target.value.replace(/\D/g, ''))} /></div>
            <div className="feld"><label htmlFor="neu-pin2">PIN wiederholen *</label>
              <input id="neu-pin2" type="password" inputMode="numeric" autoComplete="new-password" value={pin2}
                aria-invalid={Boolean(fehler) && pin !== pin2} aria-describedby={fehler ? 'laden-fehler' : undefined}
                onChange={(e) => setPin2(e.target.value.replace(/\D/g, ''))} /></div>
          </div>
        </>) : <p>Das Paket wird auf diesem Gerät gespeichert; geschützt ist es über die Geräteverwaltung.</p>}
      {stand && (
        <>
          <progress max={stand.gesamt} value={stand.geladen} aria-label="Herunterladen" />
          <p role="status">{mb(stand.geladen)} von {mb(stand.gesamt)} geladen …</p>
        </>)}
      {fehler && <p id="laden-fehler" className="warnung" role="alert">{fehler}</p>}
      <div className="knoepfe">
        <button type="submit" className="haupt-knopf" disabled={Boolean(stand)}>Laden</button>
        <button type="button" className="leise-knopf" onClick={abbrechen} disabled={Boolean(stand)}>Abbrechen</button>
      </div>
    </form>);
}

function NeuerAuftrag({ mandant, abbrechen, fertig }: { mandant: string; abbrechen: () => void;
  fertig: (a: Auftrag) => void }) {
  const [titel, setTitel] = useState('');
  const [termin, setTermin] = useState('');
  const [art, setArt] = useState<Auftrag['art']>('vertraege');
  const [nummern, setNummern] = useState('');
  const [gebietArt, setGebietArt] = useState<'ausschnitt' | 'gespeichert'>('ausschnitt');
  const [bbox, setBbox] = useState<[number, number, number, number] | null>(null);
  const [gebietId, setGebietId] = useState('');
  const [aufgabeId, setAufgabeId] = useState('');
  const [hintergrund, setHintergrund] = useState('basemap_grau');
  const [weitere, setWeitere] = useState(false);
  const [gebiete, setGebiete] = useState<{ id: number; name: string }[]>([]);
  const [aufgaben, setAufgaben] = useState<{ id: number; titel: string }[]>([]);
  const [umfang, setUmfang] = useState<Umfang | null>(null);
  const [fehler, setFehler] = useState('');
  const [laeuftJetzt, setLaeuft] = useState(false);
  useEffect(() => {
    api<{ gebiete: { id: number; name: string }[] }>(mandant, '/raum/vorgaben').then((v) => setGebiete(v.gebiete)).catch(() => undefined);
    api<{ eintraege: { id: number; titel: string }[] }>(mandant, '/aufgaben?ansicht=offen&groesse=200')
      .then((r) => setAufgaben(r.eintraege)).catch(() => undefined);
  }, [mandant]);
  const auswahl = () => (art === 'vertraege' ? { nummern: nummern.split(/[;,\s]+/).filter(Boolean) }
    : art === 'aufgabe' ? { aufgabe_id: Number(aufgabeId) || null }
      : gebietArt === 'gespeichert' ? { gebiet_id: Number(gebietId) || null } : { bbox });
  const daten = () => ({ titel: titel.trim(), termin: termin || null, art, auswahl: auswahl(), hintergrund,
    weitere_dokumente: weitere });
  const schluessel = JSON.stringify({ ...daten(), titel: '', termin: '' });
  useEffect(() => { setUmfang(null); }, [schluessel]);
  const pruefen = () => {
    setFehler('');
    api<Umfang>(mandant, '/aussendienst/umfang', { method: 'POST', body: JSON.stringify(daten()) })
      .then(setUmfang).catch((e: Error) => setFehler(e.message));
  };
  const anlegen = async (ev: FormEvent) => {
    ev.preventDefault();
    if (!titel.trim()) { setFehler('Bitte einen Titel angeben.'); document.getElementById('ad-titel')?.focus(); return; }
    setLaeuft(true);
    try {
      fertig(await schreiben<Auftrag>(mandant, '/aussendienst/auftraege', 'POST', daten()));
    } catch (e) { setFehler((e as Error).message); } finally { setLaeuft(false); }
  };
  return (
    <form className="tafel neuer-auftrag" onSubmit={anlegen} noValidate aria-labelledby="neu-titel">
      <h3 id="neu-titel">Neuer Außendienst-Auftrag</h3>
      <div className="formular">
        <div className="feld"><label htmlFor="ad-titel">Titel *</label>
          <input id="ad-titel" value={titel} maxLength={200} onChange={(e) => setTitel(e.target.value)}
            placeholder="z. B. Begehung Westacker" aria-invalid={fehler === 'Bitte einen Titel angeben.'} /></div>
        <div className="feld"><label htmlFor="ad-termin">Termin</label>
          <input id="ad-termin" type="date" value={termin} onChange={(e) => setTermin(e.target.value)} /></div>
      </div>
      <fieldset>
        <legend>Was soll ins Paket?</legend>
        {(['vertraege', 'gebiet', 'aufgabe'] as const).map((x) => (
          <label key={x} className="zeile"><input type="radio" name="ad-art" checked={art === x} onChange={() => setArt(x)} />
            {' '}{x === 'vertraege' ? 'bestimmte Verträge' : x === 'gebiet' ? 'alle aktiven Verträge in einem Gebiet' : 'die Verträge einer Aufgabenliste'}</label>))}
        {art === 'vertraege' && (
          <div className="feld"><label htmlFor="ad-nummern">Vertragsnummern</label>
            <input id="ad-nummern" value={nummern} onChange={(e) => setNummern(e.target.value)} aria-describedby="ad-nummern-hilfe" />
            <p id="ad-nummern-hilfe" className="leise">mehrere mit Komma oder Semikolon trennen</p></div>)}
        {art === 'aufgabe' && (
          <div className="feld"><label htmlFor="ad-aufgabe">Aufgabe</label>
            <select id="ad-aufgabe" value={aufgabeId} onChange={(e) => setAufgabeId(e.target.value)}>
              <option value="">– bitte wählen –</option>
              {aufgaben.map((a) => <option key={a.id} value={a.id}>{a.titel}</option>)}
            </select></div>)}
        {art === 'gebiet' && (
          <>
            <label className="zeile"><input type="radio" name="ad-gebiet" checked={gebietArt === 'ausschnitt'}
              onChange={() => setGebietArt('ausschnitt')} /> sichtbarer Kartenausschnitt</label>
            <label className="zeile"><input type="radio" name="ad-gebiet" checked={gebietArt === 'gespeichert'}
              disabled={!gebiete.length} onChange={() => setGebietArt('gespeichert')} /> gespeichertes Gebiet
              {!gebiete.length ? ' (keins vorhanden)' : ''}</label>
            {gebietArt === 'gespeichert' ? (
              <div className="feld"><label htmlFor="ad-gebiet-id">Gebiet</label>
                <select id="ad-gebiet-id" value={gebietId} onChange={(e) => setGebietId(e.target.value)}>
                  <option value="">– bitte wählen –</option>
                  {gebiete.map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}
                </select></div>
            ) : (
              <div className="ad-karte"><Karte mandant={mandant} standort onAusschnitt={setBbox} /></div>)}
          </>)}
      </fieldset>
      <div className="formular">
        <div className="feld"><label htmlFor="ad-hintergrund">Hintergrund ohne Netz</label>
          <select id="ad-hintergrund" value={hintergrund} onChange={(e) => setHintergrund(e.target.value)}>
            {HINTERGRUND.map(([k, t]) => <option key={k} value={k}>{t}</option>)}
          </select></div>
      </div>
      <label className="zeile"><input type="checkbox" checked={weitere} onChange={(e) => setWeitere(e.target.checked)} />
        {' '}auch die übrigen Dokumente der Verträge mitnehmen (sonst nur Lageplan und Vertragsscan)</label>
      <div className="knoepfe">
        <button type="button" className="leise-knopf" onClick={pruefen}>Umfang prüfen</button>
      </div>
      {umfang && (
        <div role="status" className="umfang">
          <p>{umfang.vertraege} Vertrag/Verträge · Karte {zahl(umfang.km2, 2)} km² · {umfang.kacheln} Kartenkacheln ·
            {' '}{umfang.dokumente} Dokument(e) · etwa {mb(umfang.groesse_geschaetzt)}</p>
          {umfang.probleme.length > 0 && <ul className="warnung">{umfang.probleme.map((p) => <li key={p}>{p}</li>)}</ul>}
        </div>)}
      {fehler && <p className="warnung" role="alert">{fehler}</p>}
      <div className="knoepfe">
        <button type="submit" className="haupt-knopf" disabled={laeuftJetzt}>Auftrag anlegen</button>
        <button type="button" className="leise-knopf" onClick={abbrechen}>Abbrechen</button>
      </div>
    </form>);
}
