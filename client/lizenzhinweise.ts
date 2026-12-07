// Lizenzhinweise der ausgelieferten Oberfläche (Vite-Plugin, nur beim Build).
// Legt LICENSE.txt, NOTICE.txt und THIRD-PARTY-NOTICES.txt neben index.html. Die dritte Datei nennt jedes npm-Paket,
// von dem Code im Bundle steht, mit Version, Lizenz laut package.json und dem Lizenztext aus dem Paket. Fehlt eine
// Lizenzangabe oder ein Lizenztext, steht dort „[UNKLAR: Lizenz manuell prüfen]“, und der Build meldet es.
// Die eigenen Dateien kommen aus dem Wurzelverzeichnis des Repositorys (im Docker-Build: /LICENSE, /NOTICE),
// ergänzte Lizenztexte für Pakete ohne eigenen aus client/lizenztexte/.
import { existsSync, readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import type { Plugin } from 'vite';

const UNKLAR = '[UNKLAR: Lizenz manuell prüfen]';
const LIZENZDATEI = /^(licen[cs]e|copying|notice)([.-].*)?$/i;

type Paket = { name: string; version: string; lizenz: string; texte: [string, string][] };

/** Lizenztexte für Pakete, deren npm-Paket keinen mitbringt: aus dem Repository des Projekts, Datei unter
 * client/lizenztexte/. Bei einer neuen Hauptversion die Quelle erneut prüfen. */
const ERGAENZT: { muster: RegExp; datei: string; quelle: string }[] = [
  { muster: /^@tiptap\//, datei: 'tiptap-LICENSE.md',
    quelle: 'LICENSE.md aus https://github.com/ueberdosis/tiptap (Tag @tiptap/core@2.27.2); dem npm-Paket liegt kein Lizenztext bei' },
];

/** Wurzel des npm-Pakets, aus dem ein Modul stammt (letztes node_modules im Pfad, mit Scope). */
export function paketwurzel(id: string): string | null {
  const pfad = id.replace(/^\0/, '').split('?')[0].replace(/\\/g, '/');
  const i = pfad.lastIndexOf('/node_modules/');
  if (i < 0) return null;
  const teile = pfad.slice(i + '/node_modules/'.length).split('/');
  const name = teile[0].startsWith('@') ? `${teile[0]}/${teile[1]}` : teile[0];
  return `${pfad.slice(0, i)}/node_modules/${name}`;
}

function lizenzAngabe(pkg: Record<string, unknown>): string {
  const l = pkg.license ?? pkg.licenses;
  if (typeof l === 'string' && l.trim()) return l.trim();
  if (l && typeof l === 'object' && !Array.isArray(l) && typeof (l as { type?: unknown }).type === 'string') {
    return (l as { type: string }).type;
  }
  if (Array.isArray(l)) {
    const typen = l.map((x) => (x && typeof x === 'object' ? (x as { type?: unknown }).type : x))
      .filter((x): x is string => typeof x === 'string');
    if (typen.length) return typen.join(' OR ');
  }
  return UNKLAR;
}

function paketLesen(wurzel: string, ergaenzungen: string): Paket {
  const pkg = JSON.parse(readFileSync(join(wurzel, 'package.json'), 'utf-8')) as Record<string, unknown>;
  const name = String(pkg.name);
  const texte = readdirSync(wurzel).filter((d) => LIZENZDATEI.test(d)).sort()
    .map((d): [string, string] => [d, readFileSync(join(wurzel, d), 'utf-8').trim()]);
  const e = ERGAENZT.find((x) => x.muster.test(name));
  if (!texte.length && e) texte.push([e.quelle, readFileSync(join(ergaenzungen, e.datei), 'utf-8').trim()]);
  return { name, version: String(pkg.version), lizenz: lizenzAngabe(pkg), texte };
}

/** Text der THIRD-PARTY-NOTICES.txt aus den Paketen (sortiert nach Name). */
export function hinweistext(pakete: Paket[]): string {
  const kopf = [
    'Kommunale Pachtverwaltung – Web-Anwendung (Pachtverwaltung-Web)',
    'Komponenten Dritter in der ausgelieferten Oberfläche',
    '',
    'Die folgenden npm-Pakete sind ganz oder teilweise im JavaScript-Bundle dieser Oberfläche enthalten.',
    'Angegeben sind Version, Lizenz laut package.json und die Lizenztexte, die dem Paket beiliegen.',
    'Lizenz und Hinweise der Pachtverwaltung selbst: LICENSE.txt und NOTICE.txt.',
    '',
    'Übersicht:',
    ...pakete.map((p) => `  ${p.name} ${p.version} – ${p.lizenz}`),
  ];
  const teile = pakete.map((p) => [
    '',
    '='.repeat(78),
    `${p.name} ${p.version}`,
    `Lizenz: ${p.lizenz}`,
    '='.repeat(78),
    ...(p.texte.length ? p.texte.flatMap(([datei, text]) => ['', `--- ${datei} ---`, '', text])
      : ['', `Dem Paket liegt kein Lizenztext bei. ${UNKLAR}`]),
  ].join('\n'));
  return `${[...kopf, ...teile].join('\n')}\n`;
}

/** repo: Verzeichnis mit LICENSE und NOTICE; lizenztexte: ergänzte Lizenztexte (client/lizenztexte/) */
export function lizenzhinweise(repo: string, lizenztexte: string): Plugin {
  return {
    name: 'pacht-lizenzhinweise',
    apply: 'build',
    generateBundle(_optionen, bundle) {
      const wurzeln = new Set<string>();
      for (const teil of Object.values(bundle)) {
        if (teil.type !== 'chunk') continue;
        for (const [id, modul] of Object.entries(teil.modules)) {
          const w = paketwurzel(id);
          if (w && modul.renderedLength > 0) wurzeln.add(w);
        }
      }
      // Hilfsmodule von Vite (z. B. vite/preload-helper) haben keine Datei unter node_modules
      const pakete = [...wurzeln].filter((w) => existsSync(join(w, 'package.json'))).map((w) => paketLesen(w, lizenztexte));
      const eindeutig = [...new Map(pakete.map((p) => [`${p.name}@${p.version}`, p])).values()]
        .sort((a, b) => a.name.localeCompare(b.name) || a.version.localeCompare(b.version));
      for (const p of eindeutig) {
        if (p.lizenz === UNKLAR || !p.texte.length) {
          this.warn(`Lizenzhinweise: ${p.name} ${p.version} ohne ${p.lizenz === UNKLAR ? 'Lizenzangabe' : 'Lizenztext'}`);
        }
      }
      this.emitFile({ type: 'asset', fileName: 'THIRD-PARTY-NOTICES.txt', source: hinweistext(eindeutig) });
      for (const name of ['LICENSE', 'NOTICE']) {
        const datei = join(repo, name);
        if (!existsSync(datei)) this.error(`Lizenzhinweise: ${datei} fehlt (Docker-Build: COPY ${name} /${name}).`);
        this.emitFile({ type: 'asset', fileName: `${name}.txt`, source: readFileSync(datei, 'utf-8') });
      }
    },
  };
}
