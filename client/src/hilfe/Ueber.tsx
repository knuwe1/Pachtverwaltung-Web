// „Über die Pachtverwaltung“ und „Was ist neu“ (#409), wie der Info-Dialog des Plugins: Programm, Version,
// Beschreibung, Mitwirkende, Kartenquellen, verwendete Open-Source-Komponenten, Lizenz und Systemangaben zum Kopieren.
// Adresse: /{mandant}/hilfe/ueber bzw. /{mandant}/hilfe/neu
import { useEffect, useState } from 'react';
import changelog from '../../CHANGELOG.md?raw';
import { api } from '../anmeldung';
import { geraetName } from '../aussendienst/laden';
import { Markdown } from './markdown';

export const PROGRAMM = 'Kommunale Pachtverwaltung';

const BESCHREIBUNG = 'Verwaltung kommunaler Pachtverträge auf PostgreSQL/PostGIS – im Browser ohne Installation, '
  + 'mit denselben Fachdiensten wie das QGIS-Plugin: Pächter, Verträge und Pachtlose auf Basis des amtlichen '
  + 'Liegenschaftskatasters (ALKIS), Teilflächen und Gliederung geteilter Flurstücke, Übernahme von '
  + 'Katasterfortführungen, Dokumente, Lagepläne und Vertragstexte, räumliche Abfragen, Statistik, Aufgaben und '
  + 'der Außendienst auf dem Tablet, auch ohne Netz.';

/** wie im Plugin (ui/info_dialog.py) */
const MITWIRKENDE: [string, string][] = [['Knut Wehr', 'Software Engineer'], ['Jens Rieso', 'Product Owner']];

/** wesentliche Open-Source-Komponenten mit Lizenz */
const KOMPONENTEN: [string, string, string][] = [
  ['React', 'Oberfläche', 'MIT'],
  ['OpenLayers', 'Karten', 'BSD-2-Clause'],
  ['TipTap', 'Editor für Vertragstexte', 'MIT'],
  ['FastAPI', 'Server', 'MIT'],
  ['Shapely', 'Geometrie', 'BSD-3-Clause'],
  ['WeasyPrint', 'PDF-Satz', 'BSD-3-Clause'],
  ['PostgreSQL', 'Datenbank', 'PostgreSQL License'],
  ['PostGIS', 'Raumbezug in der Datenbank', 'GPL-2.0-or-later'],
  ['Keycloak', 'Anmeldung (mitgeliefert, austauschbar)', 'Apache-2.0'],
];

type Info = { version: string; kern: string; kommune: string; mandant: string; postgresql: string; postgis: string | null;
  migration: string | null; kartenquellen: string[] };

export function systemText(info: Info | null, mandant: string): string {
  return [
    `${PROGRAMM} (Web-Anwendung)`,
    `Version: ${info?.version ?? 'unbekannt'} (Kern ${info?.kern ?? 'unbekannt'})`,
    `Kommune: ${info ? `${info.kommune} (${info.mandant})` : mandant}`,
    `Browser: ${geraetName()}`,
    `PostgreSQL / PostGIS: ${info ? `${info.postgresql} / ${info.postgis ?? '–'}` : 'unbekannt'}`,
    `Datenbankschema (Web): ${info?.migration ?? 'unbekannt'}`,
  ].join('\n');
}

export function Ueber({ mandant, zuAbschnitt }: { mandant: string; zuAbschnitt: (id: string) => void }) {
  const [info, setInfo] = useState<Info | null>(null);
  const [fehler, setFehler] = useState('');
  const [meldung, setMeldung] = useState('');
  useEffect(() => {
    api<Info>(mandant, '/info').then(setInfo).catch((e: Error) => setFehler(e.message));
  }, [mandant]);
  const text = systemText(info, mandant);
  const kopieren = () => {
    navigator.clipboard?.writeText(text).then(() => setMeldung('Systemangaben kopiert.'),
      () => setMeldung('Kopieren ging nicht – bitte den Text markieren und kopieren.'));
  };
  return (
    <div className="ueber">
      <div className="ueber-kopf">
        <img src="/icons/symbol-192.png" alt="" width={64} height={64} />
        <div>
          <p className="ueber-name">{PROGRAMM}</p>
          <p className="leise">Version {info?.version ?? '…'} · Web-Anwendung</p>
        </div>
      </div>
      <p>{BESCHREIBUNG}</p>

      <h3>Mitwirkende</h3>
      <table className="tabelle statisch schmal">
        <caption className="sr-only">Mitwirkende</caption>
        <tbody>{MITWIRKENDE.map(([name, rolle]) => <tr key={name}><th scope="row">{name}</th><td>{rolle}</td></tr>)}</tbody>
      </table>

      <h3>Kartengrundlagen</h3>
      <ul>
        <li>Flurstücke, Buchungen und Eigentümer: amtliches Liegenschaftskataster (ALKIS) der Vermessungsverwaltung,
          eingespielt von Ihrer Kommune</li>
        {(info?.kartenquellen ?? []).map((q) => <li key={q}>Hintergrundkarten: {q}</li>)}
      </ul>

      <h3>Open-Source-Komponenten</h3>
      <div className="tabelle-rahmen">
        <table className="tabelle statisch">
          <caption className="sr-only">Verwendete Open-Source-Komponenten mit Lizenz</caption>
          <thead><tr><th scope="col">Komponente</th><th scope="col">wofür</th><th scope="col">Lizenz</th></tr></thead>
          <tbody>{KOMPONENTEN.map(([k, wofuer, lizenz]) => (
            <tr key={k}><td>{k}</td><td>{wofuer}</td><td>{lizenz}</td></tr>))}</tbody>
        </table>
      </div>

      <h3>Lizenz</h3>
      <p>Copyright 2026 Knut Wehr und Jens Rieso. Lizenziert unter der Apache License 2.0.</p>
      <ul>
        <li><a href="/LICENSE.txt" target="_blank" rel="noopener">Lizenztext (Apache License 2.0)</a></li>
        <li><a href="/NOTICE.txt" target="_blank" rel="noopener">Hinweise zu Urhebern und Ursprung (NOTICE)</a></li>
        <li><a href="/THIRD-PARTY-NOTICES.txt" target="_blank" rel="noopener">Lizenzen der Komponenten Dritter
          in dieser Oberfläche</a></li>
      </ul>

      <h3>Systemangaben</h3>
      <p className="leise">Bei Fragen oder Fehlermeldungen bitte mitschicken.</p>
      {fehler && <p className="warnung" role="alert">{fehler}</p>}
      <pre className="systemangaben" aria-label="Systemangaben">{text}</pre>
      <div className="knoepfe">
        <button type="button" className="leise-knopf" onClick={kopieren}>Systemangaben kopieren</button>
        <button type="button" className="leise-knopf" onClick={() => zuAbschnitt('neu')}>Was ist neu …</button>
        <button type="button" className="leise-knopf" onClick={() => zuAbschnitt('barrierefreiheit')}>Barrierefreiheit</button>
      </div>
      {meldung && <p role="status">{meldung}</p>}
    </div>
  );
}

/** Abschnitte „## …“ des Changelogs: der unveröffentlichte Stand und die letzte Version. */
export function neuigkeiten(md: string, anzahl = 2): { titel: string; text: string }[] {
  return md.split(/^## /m).slice(1, 1 + anzahl).map((teil) => {
    const [kopf, ...rest] = teil.split('\n');
    return { titel: kopf.trim() === 'Unveröffentlicht' ? 'Seit der letzten Version' : `Version ${kopf.trim()}`,
      text: rest.join('\n').trim() };
  });
}

export function WasIstNeu({ zuAbschnitt }: { zuAbschnitt: (id: string) => void }) {
  return (
    <div className="neuigkeiten">
      {neuigkeiten(changelog).map((a, i) => (
        <section key={a.titel} aria-labelledby={`neu-${i}`}>
          <h3 id={`neu-${i}`}>{a.titel}</h3>
          <Markdown text={a.text} verweis={zuAbschnitt} code="code" />
        </section>))}
    </div>
  );
}
