// Lageplan-Einstellungen in den Stammdaten (#340): Inhalt, Übersichtsfenster, Logo im Schriftfeld und Kartenebenen
// (Luftbild, Hintergrundkarten) – Ersatz für die Zusatzlayer des QGIS-Projekts. Welche Kartendienste es gibt, legt der
// Betrieb je Kommune fest; hier wird nur ausgewählt, geordnet, die Deckkraft gesetzt und ein Dienst ausprobiert.
import { useCallback, useEffect, useRef, useState } from 'react';
import { api, datei } from '../anmeldung';
import { hochladen, schreiben } from '../bearbeiten/schreiben';
import { Rahmen } from './Stammdaten';
import { Ladezustand } from '../zustand';
import { useUngespeichert } from '../ungespeichert';

type Dienst = { id: string; titel: string; typ: 'wms' | 'wmts'; quelle: string };
type Ebene = { id: string; deckkraft: number };
type Logo = { name: string; breite: number; hoehe: number; ausrichtung: string; bytes: number };
type Stand = { inhalt: string; inhalte: { code: string; text: string }[]; uebersicht: boolean; logo: Logo | null;
  logo_max_mb: number; logo_endungen: string[]; ebenen: Ebene[]; dienste: Dienst[] };

const B = '/stammdaten/lageplan';
const DECKKRAFT = [1, 0.8, 0.6, 0.4, 0.2];
const groesse = (b: number) => (b < 1024 * 1024 ? `${Math.max(1, Math.round(b / 1024))} KB` : `${(b / 1024 / 1024).toFixed(1).replace('.', ',')} MB`);

export function LageplanSeite({ mandant }: { mandant: string }) {
  const [s, setS] = useState<Stand | null>(null);
  const [entwurf, setEntwurf] = useState<Pick<Stand, 'inhalt' | 'uebersicht' | 'ebenen'> | null>(null);
  const [fehler, setFehler] = useState('');
  const [meldung, setMeldung] = useState('');
  const [neu, setNeu] = useState('');
  const [proben, setProben] = useState<Record<string, { ok: boolean; meldung: string } | 'laeuft'>>({});
  const [logoBild, setLogoBild] = useState('');
  const dateiwahl = useRef<HTMLInputElement>(null);

  const uebernehmen = (x: Stand) => { setS(x); setEntwurf({ inhalt: x.inhalt, uebersicht: x.uebersicht, ebenen: x.ebenen }); };
  useEffect(() => { api<Stand>(mandant, B).then(uebernehmen).catch((e: Error) => setFehler(e.message)); }, [mandant]);

  // Vorschau der Logozeile wie im Druck (vom Server als PNG – auch bei SVG-Logos)
  const logoName = s?.logo ? `${s.logo.name}|${s.logo.bytes}` : '';
  const ladeLogo = useCallback(() => {
    let url = '';
    if (logoName) {
      datei(mandant, `${B}/logozeile.png`).then((d) => { url = URL.createObjectURL(d.blob); setLogoBild(url); })
        .catch(() => setLogoBild(''));
    } else setLogoBild('');
    return () => { if (url) URL.revokeObjectURL(url); };
  }, [mandant, logoName]);
  useEffect(ladeLogo, [ladeLogo]);

  useUngespeichert(Boolean(s && entwurf && JSON.stringify(entwurf)
    !== JSON.stringify({ inhalt: s.inhalt, uebersicht: s.uebersicht, ebenen: s.ebenen })));
  if (!s || !entwurf) return <Ladezustand fehler={fehler} />;
  const geaendert = JSON.stringify(entwurf) !== JSON.stringify({ inhalt: s.inhalt, uebersicht: s.uebersicht, ebenen: s.ebenen });
  const setze = (x: Partial<typeof entwurf>) => { setEntwurf({ ...entwurf, ...x }); setMeldung(''); };
  const dienst = (id: string) => s.dienste.find((d) => d.id === id);
  const frei = s.dienste.filter((d) => !entwurf.ebenen.some((e) => e.id === d.id));
  const verschieben = (i: number, um: number) => {
    const l = [...entwurf.ebenen];
    [l[i], l[i + um]] = [l[i + um], l[i]];
    setze({ ebenen: l });
  };
  const fertig = (x: Stand | null, text: string) => { if (x) { uebernehmen(x); setMeldung(text); setFehler(''); } };
  const fehlgeschlagen = (e: Error) => { setFehler(e.message); setMeldung(''); };

  const speichern = () => schreiben<Stand>(mandant, B, 'PUT', { daten: entwurf }).then((x) => fertig(x, 'Gespeichert.'))
    .catch(fehlgeschlagen);
  const logoHochladen = (f: File | undefined) => {
    if (!f) return;
    hochladen<Stand>(mandant, `${B}/logo`, f, { dateiname: f.name }).then((x) => fertig(x, 'Logo übernommen.'))
      .catch(fehlgeschlagen).finally(() => { if (dateiwahl.current) dateiwahl.current.value = ''; });
  };
  const logoEntfernen = () => schreiben<Stand>(mandant, `${B}/logo`, 'DELETE', undefined)
    .then((x) => fertig(x, 'Logo entfernt.')).catch(fehlgeschlagen);
  const pruefen = (id: string) => {
    setProben((p) => ({ ...p, [id]: 'laeuft' }));
    schreiben<{ ok: boolean; meldung: string }>(mandant, `${B}/dienst-pruefen`, 'POST', { dienst: id })
      .then((r) => setProben((p) => ({ ...p, [id]: r })))
      .catch((e: Error) => setProben((p) => ({ ...p, [id]: { ok: false, meldung: e.message } })));
  };

  return (
    <Rahmen titel="Lageplan" fehler={fehler} meldung={meldung} text="Was der Lageplan zeigt – im Web wie im Plugin.
      Die Kartenebenen gelten nur für Lagepläne aus dem Web; das Plugin druckt die Zusatzlayer seines QGIS-Projekts.">
      <fieldset className="auswahl-gruppe"><legend>Inhalt des Lageplans</legend>
        {s.inhalte.map((x) => (
          <label key={x.code}><input type="radio" name="lp-inhalt" checked={entwurf.inhalt === x.code}
            onChange={() => setze({ inhalt: x.code })} />{' '}{x.text}</label>))}
        <label><input type="checkbox" checked={entwurf.uebersicht} onChange={(e) => setze({ uebersicht: e.target.checked })} />
          {' '}Übersichtsfenster unten links: Umriss der Gemarkung mit rotem Marker an der Lage der Pachtflächen (ohne Text)</label>
      </fieldset>

      <h3 id="lp-ebenen-titel">Kartenebenen</h3>
      <p className="leise">Luftbild oder Hintergrundkarte unter den ALKIS-Flurstücken, die der Lageplan immer zeigt. Wie in
        der Karte liegt die oberste Ebene der Liste oben. Welche Kartendienste zur Verfügung stehen, steht unter „Kartendienste“.
        Antwortet ein Dienst beim Drucken nicht, entsteht der Lageplan ohne diese Ebene mit einem Hinweis.</p>
      {!entwurf.ebenen.length ? <p className="leise">Keine Kartenebenen – der Lageplan zeigt nur die Flurstücke.</p> : (
        <ol className="lp-ebenen" aria-labelledby="lp-ebenen-titel">
          {entwurf.ebenen.map((e, i) => ({ e, i })).reverse().map(({ e, i }) => {
            const d = dienst(e.id);
            const titel = d?.titel ?? e.id;
            const probe = proben[e.id];
            return (
              <li key={e.id}>
                <div className="lp-ebene">
                  <span className="lp-ebene-titel">{titel}{d ? <span className="leise"> · {d.typ.toUpperCase()}{d.quelle ? ` · ${d.quelle}` : ''}</span>
                    : <span className="warnung"> · steht nicht mehr zur Verfügung</span>}</span>
                  <label className="lp-deckkraft">Deckkraft{' '}
                    <select value={e.deckkraft} aria-label={`Deckkraft ${titel}`} onChange={(x) => setze({
                      ebenen: entwurf.ebenen.map((y) => (y.id === e.id ? { ...y, deckkraft: Number(x.target.value) } : y)) })}>
                      {[...new Set([...DECKKRAFT, e.deckkraft])].sort((a, b) => b - a).map((k) => (
                        <option key={k} value={k}>{Math.round(k * 100)} %</option>))}
                    </select></label>
                  <button type="button" className="leise-knopf klein" disabled={i === entwurf.ebenen.length - 1}
                    aria-label={`${titel} höher legen`} onClick={() => verschieben(i, 1)}>↑</button>
                  <button type="button" className="leise-knopf klein" disabled={i === 0}
                    aria-label={`${titel} tiefer legen`} onClick={() => verschieben(i, -1)}>↓</button>
                  {d && <button type="button" className="leise-knopf klein" disabled={probe === 'laeuft'}
                    onClick={() => pruefen(e.id)} aria-label={`${titel} prüfen`}>Prüfen</button>}
                  <button type="button" className="leise-knopf klein" aria-label={`${titel} entfernen`}
                    onClick={() => setze({ ebenen: entwurf.ebenen.filter((y) => y.id !== e.id) })}>Entfernen</button>
                </div>
                {probe && <p className={probe === 'laeuft' ? 'leise' : probe.ok ? 'erfolg' : 'warnung'} role="status">
                  {probe === 'laeuft' ? 'Dienst wird abgefragt …' : `${probe.ok ? '✓' : '✗'} ${probe.meldung}`}</p>}
              </li>);
          })}
        </ol>)}
      {frei.length > 0 && (
        <div className="lp-neu">
          <label htmlFor="lp-neu">Kartenebene hinzufügen</label>
          <select id="lp-neu" value={neu} onChange={(e) => setNeu(e.target.value)}>
            <option value="">– Dienst wählen –</option>
            {frei.map((d) => <option key={d.id} value={d.id}>{d.titel}</option>)}
          </select>
          <button type="button" className="leise-knopf" disabled={!neu}
            onClick={() => { setze({ ebenen: [...entwurf.ebenen, { id: neu, deckkraft: 1 }] }); setNeu(''); }}>Hinzufügen</button>
          <span className="leise">(kommt oben auf)</span>
        </div>)}
      <div className="knoepfe">
        <button className="haupt-knopf" disabled={!geaendert} onClick={speichern}>Speichern</button>
        {geaendert && <button className="leise-knopf" onClick={() => uebernehmen(s)}>Verwerfen</button>}
      </div>

      <h3>Logo im Schriftfeld</h3>
      <p className="leise">Erscheint in einer eigenen Zeile über dem Schriftfeld, so groß wie möglich und mit gleichem
        Seitenverhältnis – Hoch- und Querformat gehen. PNG, JPG oder SVG, höchstens {s.logo_max_mb} MB. Gilt sofort, auch
        im Plugin.</p>
      {s.logo ? (
        <div className="lp-logo">
          {logoBild ? <img src={logoBild} alt={`Logozeile im Lageplan mit ${s.logo.name}`} /> : <p className="leise">Vorschau wird erstellt …</p>}
          <p>{s.logo.name} · {s.logo.ausrichtung} ({s.logo.breite} × {s.logo.hoehe}) · {groesse(s.logo.bytes)}</p>
        </div>) : <p className="leise">Kein Logo – das Schriftfeld hat keine Logozeile.</p>}
      <div className="knoepfe">
        <input ref={dateiwahl} type="file" id="lp-logo-datei" className="sr-only" tabIndex={-1} aria-hidden="true"
          accept={s.logo_endungen.map((e) => `.${e}`).join(',')} onChange={(e) => logoHochladen(e.target.files?.[0])} />
        <button type="button" className="leise-knopf" onClick={() => dateiwahl.current?.click()}>
          {s.logo ? 'Anderes Logo wählen …' : 'Logo wählen …'}</button>
        {s.logo && <button type="button" className="leise-knopf" onClick={logoEntfernen}>Logo entfernen</button>}
      </div>
    </Rahmen>
  );
}
