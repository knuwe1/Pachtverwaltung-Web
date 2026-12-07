// Kartendienste in den Stammdaten (#341, #423): welche Hintergründe und Überlagerungen die Kommune in Karte, Lageplan
// und Kartenkopie nutzt. basemap.de steht immer zur Verfügung, Dienste aus der Steuerdatenbank richtet der Betrieb
// ein; freie Dienste (Bund, Länder) und Esri schaltet die Kommune hier ein – Standard: aus, mit Hinweis zur Lizenz.
// Eigene Dienste (WMS, WMTS, ArcGIS-REST) legt die Fachadministration selbst an: Der Server liest die Beschreibung,
// bietet die Ebenen an und speichert erst nach einem Probebild. Interne Server gibt der Betrieb frei.
import { useEffect, useId, useState } from 'react';
import { api } from '../anmeldung';
import { schreiben } from '../bearbeiten/schreiben';
import { Rahmen } from './Stammdaten';
import { Ladezustand } from '../zustand';

type Art = 'hintergrund' | 'ueberlagerung';
type Typ = 'wms' | 'wmts' | 'arcgis';
type Dienst = { id: string; titel: string; typ: Typ; quelle: string; art: Art;
  herkunft: 'standard' | 'betrieb' | 'optional' | 'eigen'; an?: boolean; hinweis?: string; gruppe?: string;
  url?: string; layer?: string; matrixset?: string; format?: string };
type Antwort = { dienste: Dienst[]; erlaubte_server: string[]; meldung?: string };
type Ebene = { name: string; titel: string; passt: boolean; matrixsets?: string[] };
type Erkundet = { titel: string; quelle: string; ebenen: Ebene[]; url: string };

const B = '/stammdaten/kartendienste';
const HERKUNFT = { standard: 'immer verfügbar', betrieb: 'vom Betrieb eingerichtet' };
const TYPEN: [Typ, string, string][] = [
  ['wms', 'WMS', 'Adresse des Dienstes, z. B. https://…/wms'],
  ['wmts', 'WMTS', 'Adresse der Beschreibung, z. B. https://…/WMTSCapabilities.xml'],
  ['arcgis', 'ArcGIS-REST', 'Adresse des MapServers, z. B. https://…/rest/services/…/MapServer'],
];
const ART_TEXT: Record<Art, string> = { hintergrund: 'Hintergrund', ueberlagerung: 'Überlagerung' };

const zeile = (d: Dienst) => `${d.typ.toUpperCase()} · ${ART_TEXT[d.art] ?? 'Hintergrund'}${d.quelle ? ` · ${d.quelle}` : ''}`;

export function KartendiensteSeite({ mandant }: { mandant: string }) {
  const [daten, setDaten] = useState<Antwort | null>(null);
  const [fehler, setFehler] = useState('');
  const [meldung, setMeldung] = useState('');
  const [form, setForm] = useState<Dienst | 'neu' | null>(null);
  const [loeschen, setLoeschen] = useState<Dienst | null>(null);
  useEffect(() => {
    api<Antwort>(mandant, B).then(setDaten).catch((e: Error) => setFehler(e.message));
  }, [mandant]);
  if (!daten) return <Ladezustand fehler={fehler} />;
  const dienste = daten.dienste;

  const ergebnis = (r: Antwort, text: string) => { setDaten(r); setFehler(''); setMeldung(text); };
  const schalten = (d: Dienst, an: boolean) => {
    const vorher = daten;
    setDaten({ ...daten, dienste: dienste.map((x) => (x.id === d.id ? { ...x, an } : x)) });  // sofort zeigen
    const text = `„${d.titel}“ ${an ? 'eingeschaltet' : 'ausgeschaltet'}.`;
    const anfrage = d.herkunft === 'eigen'
      ? schreiben<Antwort>(mandant, `${B}/eigen/${d.id}/aktiv`, 'PUT', { an })
      : schreiben<Antwort>(mandant, B, 'PUT', { an: dienste.filter((x) => x.herkunft === 'optional'
        && (x.id === d.id ? an : x.an)).map((x) => x.id) });
    anfrage.then((r) => ergebnis(r, text)).catch((e: Error) => { setDaten(vorher); setFehler(e.message); setMeldung(''); });
  };
  const entfernen = (d: Dienst) => {
    schreiben<Antwort>(mandant, `${B}/eigen/${d.id}`, 'DELETE', undefined)
      .then((r) => { ergebnis(r, `„${d.titel}“ gelöscht.`); setLoeschen(null); })
      .catch((e: Error) => setFehler(e.message));
  };

  const fest = dienste.filter((d) => d.herkunft === 'standard' || d.herkunft === 'betrieb');
  const optional = dienste.filter((d) => d.herkunft === 'optional');
  const gruppen = [...new Set(optional.map((d) => d.gruppe || 'Weitere'))]
    .sort((a, b) => (a === 'Bund' ? -1 : b === 'Bund' ? 1 : a === 'Weitere' ? 1 : b === 'Weitere' ? -1 : a.localeCompare(b, 'de')));
  const eigene = dienste.filter((d) => d.herkunft === 'eigen');
  // der gemeinsame Hinweis der freien Dienste steht einmal über der Liste, abweichende (Esri) beim Dienst
  const zaehlung = new Map<string, number>();
  optional.forEach((d) => d.hinweis && zaehlung.set(d.hinweis, (zaehlung.get(d.hinweis) ?? 0) + 1));
  const gemeinsam = [...zaehlung.entries()].sort((x, y) => y[1] - x[1])[0]?.[0] ?? '';

  const schalter = (d: Dienst) => (
    <li key={d.id}>
      <label className="kd-schalter"><input type="checkbox" checked={Boolean(d.an)}
        onChange={(e) => schalten(d, e.target.checked)} aria-describedby={`kd-${d.id}`} />
        {' '}<strong>{d.titel}</strong></label>
      <p id={`kd-${d.id}`} className="leise">{zeile(d)} · {d.an ? 'eingeschaltet' : 'ausgeschaltet'}</p>
      {d.hinweis && d.hinweis !== gemeinsam && <p className="hinweis">{d.hinweis}</p>}
    </li>);

  return (
    <Rahmen titel="Kartendienste" fehler={fehler} meldung={meldung} text="Hintergründe und Überlagerungen für die Karte
      und Kartenebenen für Lageplan und Kartenkopie. Eingeschaltete Dienste stehen allen Benutzerinnen und Benutzern
      dieser Kommune zur Wahl; ausgeschaltete erscheinen nirgends.">
      <h3>Immer verfügbar</h3>
      <ul className="kd-liste">
        {fest.map((d) => (
          <li key={d.id}><strong>{d.titel}</strong>
            <p className="leise">{zeile(d)} · {HERKUNFT[d.herkunft as 'standard' | 'betrieb']}</p></li>))}
      </ul>

      <h3>Freie Kartendienste</h3>
      <p className="leise">Dienste von Bund und Ländern mit offener Lizenz, dazu das Esri-Luftbild. Einschalten, was für
        Ihre Kommune passt – die Luftbilder der Länder decken nur das jeweilige Land ab.</p>
      {gemeinsam && <p className="hinweis">{gemeinsam}</p>}
      {gruppen.map((g) => {
        const teil = optional.filter((d) => (d.gruppe || 'Weitere') === g);
        const an = teil.filter((d) => d.an).length;
        return (
          <details key={g} className="kd-gruppe" open={an > 0 || g === 'Bund' || g === 'Weitere'}>
            <summary>{g}{an > 0 && <span className="leise"> · {an} eingeschaltet</span>}</summary>
            <ul className="kd-liste">{teil.map(schalter)}</ul>
          </details>);
      })}

      <h3>Eigene Kartendienste</h3>
      <p className="leise">WMS, WMTS oder ArcGIS-REST-Dienste, z. B. ein Luftbild oder Bebauungspläne Ihrer Kommune.
        {daten.erlaubte_server.length
          ? ` Interne Server, die der Betrieb freigegeben hat: ${daten.erlaubte_server.join(', ')}.`
          : ' Möglich sind öffentliche Dienste mit https://; interne Server der Kommune gibt der Betrieb frei.'}</p>
      {eigene.length > 0 && (
        <ul className="kd-liste">{eigene.map((d) => (
          <li key={d.id}>
            <label className="kd-schalter"><input type="checkbox" checked={Boolean(d.an)}
              onChange={(e) => schalten(d, e.target.checked)} aria-describedby={`kd-${d.id}`} />
              {' '}<strong>{d.titel}</strong></label>
            <p id={`kd-${d.id}`} className="leise">{zeile(d)} · {d.an ? 'eingeschaltet' : 'ausgeschaltet'}</p>
            <p className="leise kd-adresse">{d.url}{d.layer ? ` · Ebene ${d.layer}` : ''}</p>
            {loeschen?.id === d.id ? (
              <div className="rueckfrage" role="group" aria-label={`${d.titel} löschen`}>
                <p>„{d.titel}“ löschen? Lagepläne und Kartenkopien nutzen ihn danach nicht mehr.</p>
                <div className="knoepfe">
                  <button type="button" className="haupt-knopf" onClick={() => entfernen(d)}>Löschen</button>
                  <button type="button" className="leise-knopf" onClick={() => setLoeschen(null)}>Abbrechen</button>
                </div>
              </div>
            ) : (
              <div className="knoepfe">
                <button type="button" className="leise-knopf klein" onClick={() => setForm(d)}
                  aria-label={`${d.titel} bearbeiten`}>Bearbeiten …</button>
                <button type="button" className="leise-knopf klein" onClick={() => setLoeschen(d)}
                  aria-label={`${d.titel} löschen`}>Löschen …</button>
              </div>)}
          </li>))}
        </ul>)}
      {form ? (
        <DienstFormular mandant={mandant} dienst={form === 'neu' ? null : form}
          fertig={(r) => { setForm(null); ergebnis(r, r.meldung ?? 'Gespeichert.'); }}
          abbrechen={() => setForm(null)} />
      ) : <p><button type="button" className="leise-knopf" onClick={() => { setForm('neu'); setMeldung(''); }}>
        Kartendienst hinzufügen …</button></p>}
      <p className="leise">Welche Kartenebenen im Lageplan und in der Kartenkopie gedruckt werden, legen Sie unter
        „Lageplan“ fest.</p>
    </Rahmen>
  );
}

function DienstFormular({ mandant, dienst, fertig, abbrechen }: { mandant: string; dienst: Dienst | null;
  fertig: (r: Antwort) => void; abbrechen: () => void }) {
  const id = useId();
  const [typ, setTyp] = useState<Typ>(dienst?.typ ?? 'wms');
  const [url, setUrl] = useState(dienst?.url ?? '');
  const [erkundet, setErkundet] = useState<Erkundet | null>(null);
  const [layer, setLayer] = useState(dienst?.layer ?? '');
  const [titel, setTitel] = useState(dienst?.titel ?? '');
  const [quelle, setQuelle] = useState(dienst?.quelle ?? '');
  const [art, setArt] = useState<Art>(dienst?.art ?? 'hintergrund');
  const [bestaetigt, setBestaetigt] = useState(false);
  const [fehler, setFehler] = useState('');
  const [laeuft, setLaeuft] = useState('');

  const lesen = () => {
    setFehler(''); setLaeuft('Die Beschreibung des Dienstes wird gelesen …');
    api<Erkundet>(mandant, `${B}/erkunden`, { method: 'POST', body: JSON.stringify({ typ, url }) })
      .then((e) => {
        setErkundet(e);
        if (e.url) setUrl(e.url);
        const erste = e.ebenen.find((x) => x.passt);
        if (!layer && erste && typ !== 'arcgis') setLayer(erste.name);
        if (!titel) setTitel(e.titel || erste?.titel || '');
        if (!quelle && e.quelle && !/^(none|keine)$/i.test(e.quelle)) setQuelle(e.quelle.slice(0, 200));
        if (typ !== 'arcgis' && !e.ebenen.some((x) => x.passt)) {
          setFehler('Keine Ebene des Dienstes liefert in EPSG:25832 – er lässt sich hier nicht nutzen.');
        }
      })
      .catch((e: Error) => { setErkundet(null); setFehler(e.message); })
      .finally(() => setLaeuft(''));
  };
  const ebene = erkundet?.ebenen.find((x) => x.name === layer);
  const speichern = () => {
    setFehler(''); setLaeuft('Der Dienst wird mit einem Probebild geprüft …');
    const daten = { typ, url, layer, titel, quelle, art, bestaetigt,
      matrixset: typ === 'wmts' ? (ebene?.matrixsets?.[0] ?? dienst?.matrixset ?? '') : '', aktiv: dienst?.an ?? true };
    const anfrage = dienst
      ? schreiben<Antwort>(mandant, `${B}/eigen/${dienst.id}`, 'PUT', { daten })
      : schreiben<Antwort>(mandant, `${B}/eigen`, 'POST', { daten });
    anfrage.then(fertig).catch((e: Error) => setFehler(e.message)).finally(() => setLaeuft(''));
  };
  const hilfe = TYPEN.find(([t]) => t === typ)?.[2] ?? '';

  return (
    <form className="ordner-kasten stammdaten-formular kd-formular" aria-label={dienst ? `${dienst.titel} bearbeiten`
      : 'Kartendienst hinzufügen'} onSubmit={(e) => { e.preventDefault(); speichern(); }}>
      <h3>{dienst ? `${dienst.titel} bearbeiten` : 'Kartendienst hinzufügen'}</h3>
      <fieldset>
        <legend>Art des Dienstes</legend>
        {TYPEN.map(([t, text]) => (
          <label key={t} className="kd-wahl"><input type="radio" name={`${id}-typ`} checked={typ === t}
            onChange={() => { setTyp(t); setErkundet(null); setLayer(''); }} /> {text}</label>))}
      </fieldset>
      <label htmlFor={`${id}-url`}>Adresse</label>
      <div className="werkzeuge">
        <input id={`${id}-url`} type="url" value={url} onChange={(e) => { setUrl(e.target.value); setErkundet(null); }}
          aria-describedby={`${id}-url-hilfe`} required spellCheck={false} className="kd-url" />
        <button type="button" className="leise-knopf" onClick={lesen} disabled={!url.trim() || Boolean(laeuft)}>
          Dienst lesen</button>
      </div>
      <p id={`${id}-url-hilfe`} className="leise">{hilfe}</p>
      {erkundet && typ !== 'arcgis' && (
        <>
          <label htmlFor={`${id}-ebene`}>Ebene</label>
          <select id={`${id}-ebene`} value={layer} onChange={(e) => setLayer(e.target.value)} required>
            <option value="">– bitte wählen –</option>
            {erkundet.ebenen.map((x) => (
              <option key={x.name} value={x.name} disabled={!x.passt}>
                {x.titel}{x.titel !== x.name ? ` (${x.name})` : ''}{x.passt ? '' : ' – nicht in EPSG:25832'}</option>))}
          </select>
        </>)}
      {erkundet && typ === 'arcgis' && (
        <p className="leise">ArcGIS-Dienst gelesen: {erkundet.ebenen.length} Ebene(n); gezeigt werden alle.</p>)}
      {!erkundet && dienst && layer && <p className="leise">Ebene: {layer} – „Dienst lesen“ zeigt die Auswahl.</p>}
      <label htmlFor={`${id}-titel`}>Titel</label>
      <input id={`${id}-titel`} value={titel} maxLength={80} onChange={(e) => setTitel(e.target.value)} required />
      <label htmlFor={`${id}-quelle`}>Quellenvermerk</label>
      <input id={`${id}-quelle`} value={quelle} maxLength={200} onChange={(e) => setQuelle(e.target.value)} required
        aria-describedby={`${id}-quelle-hilfe`} />
      <p id={`${id}-quelle-hilfe`} className="leise">Wie vom Anbieter verlangt, z. B. „© GeoBasis-DE / LGL-BW
        (dl-de/by-2-0)“. Er steht in jedem Lageplan und jeder Kartenkopie.</p>
      <fieldset>
        <legend>Verwendung</legend>
        <label className="kd-wahl"><input type="radio" name={`${id}-art`} checked={art === 'hintergrund'}
          onChange={() => setArt('hintergrund')} /> Hintergrund – deckend, z. B. Luftbild oder Karte</label>
        <label className="kd-wahl"><input type="radio" name={`${id}-art`} checked={art === 'ueberlagerung'}
          onChange={() => setArt('ueberlagerung')} /> Überlagerung – durchsichtig über dem Hintergrund, z. B.
          Bebauungspläne oder Schutzgebiete</label>
      </fieldset>
      <label className="kd-schalter"><input type="checkbox" checked={bestaetigt}
        onChange={(e) => setBestaetigt(e.target.checked)} required />
        {' '}Die Nutzungsbedingungen des Dienstes erlauben die Verwendung in Karten und Drucken. In der Karte ruft der
        Browser die Bilder direkt beim Anbieter ab – der Anbieter sieht dabei die IP-Adresse und den Kartenausschnitt.</label>
      {laeuft && <p className="leise" role="status">{laeuft}</p>}
      {fehler && <p className="warnung" role="alert">{fehler}</p>}
      <div className="knoepfe">
        <button type="submit" className="haupt-knopf" disabled={Boolean(laeuft)}>Prüfen und speichern</button>
        <button type="button" className="leise-knopf" onClick={abbrechen}>Abbrechen</button>
      </div>
    </form>
  );
}
