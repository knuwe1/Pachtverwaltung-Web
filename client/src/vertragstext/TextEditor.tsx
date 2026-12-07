// Texteditor des Vertragsgenerators im Web (#310, TipTap): Absatzformate, fett/kursiv/unterstrichen/durchgestrichen,
// Farbe, Ausrichtung, Listen, Tabellen, Seitenumbruch, Bild, Platzhalter «Gruppe.Feld» – Auswahl mit Suche und
// Autovervollständigung nach „{“, farbig hervorgehoben (unbekannte bzw. hier unzulässige rot).
// Das Ergebnis ist HTML im Web-Format (der Server bereinigt es beim Speichern noch einmal).
import { useEffect, useMemo, useRef, useState } from 'react';
import { EditorContent, useEditor, type Editor } from '@tiptap/react';
import { Extension } from '@tiptap/core';
import StarterKit from '@tiptap/starter-kit';
import Underline from '@tiptap/extension-underline';
import TextAlign from '@tiptap/extension-text-align';
import TextStyle from '@tiptap/extension-text-style';
import Color from '@tiptap/extension-color';
import Table from '@tiptap/extension-table';
import TableRow from '@tiptap/extension-table-row';
import TableHeader from '@tiptap/extension-table-header';
import TableCell from '@tiptap/extension-table-cell';
import Image from '@tiptap/extension-image';
import Suggestion, { type SuggestionKeyDownProps, type SuggestionProps } from '@tiptap/suggestion';
import { Plugin, PluginKey } from '@tiptap/pm/state';
import { Decoration, DecorationSet } from '@tiptap/pm/view';
import type { Node as PmNode } from '@tiptap/pm/model';
import { Schliessen } from '../symbole';

export type Platzhalter = { schluessel: string; text: string };
export type Bereich = 'text' | 'kopf_fuss';
type Katalog = { liste: Platzhalter[]; nurKopfFuss: string[] };

const PLATZHALTER_RE = /«([A-Za-zÄÖÜäöüß]+\.[A-Za-zÄÖÜäöüß0-9]+)»/g;

function zulaessig(k: Katalog, s: string, bereich: Bereich): boolean {
  return k.liste.some((p) => p.schluessel === s) && (bereich === 'kopf_fuss' || !k.nurKopfFuss.includes(s));
}

/** Seitenumbruch vor einem Absatz bzw. einer Überschrift (wie im Plugin: page-break-before). */
const Seitenumbruch = Extension.create({
  name: 'seitenumbruch',
  addGlobalAttributes() {
    return [{
      types: ['paragraph', 'heading'],
      attributes: {
        seitenumbruch: {
          default: false,
          parseHTML: (el: HTMLElement) => /page-break-before:\s*always|break-before:\s*page/.test(el.getAttribute('style') ?? ''),
          renderHTML: (a: Record<string, unknown>) => (a.seitenumbruch ? { style: 'page-break-before: always' } : {}),
        },
      },
    }];
  },
});

/** Platzhalter hervorheben (Dekoration, ändert das Dokument nicht). */
function hervorheben(k: () => Katalog, bereich: Bereich) {
  const finden = (doc: PmNode) => {
    const deko: Decoration[] = [];
    doc.descendants((node, pos) => {
      if (!node.isText || !node.text) return;
      for (const m of node.text.matchAll(PLATZHALTER_RE)) {
        const ok = zulaessig(k(), m[1], bereich);
        deko.push(Decoration.inline(pos + m.index!, pos + m.index! + m[0].length, {
          class: ok ? 'platzhalter' : 'platzhalter falsch',
          title: ok ? (k().liste.find((p) => p.schluessel === m[1])?.text ?? '') : 'unbekannter oder hier unzulässiger Platzhalter',
        }));
      }
    });
    return DecorationSet.create(doc, deko);
  };
  return new Plugin({
    key: new PluginKey('platzhalter-hervorheben'),
    state: { init: (_c, { doc }) => finden(doc), apply: (tr, alt) => (tr.docChanged ? finden(tr.doc) : alt) },
    props: { decorations(state) { return this.getState(state); } },
  });
}

type Vorschlag = { props: SuggestionProps<Platzhalter> | null; index: number };

function platzhalterErweiterung(k: () => Katalog, bereich: Bereich, melden: (v: Vorschlag) => void,
  zustand: { current: Vorschlag }) {
  return Extension.create({
    name: 'platzhalter',
    addProseMirrorPlugins() {
      return [
        hervorheben(k, bereich),
        Suggestion<Platzhalter>({
          editor: this.editor,
          char: '{',
          allowSpaces: true,
          items: ({ query }) => {
            const w = query.toLowerCase().split(/\s+/).filter(Boolean);
            return k().liste.filter((p) => zulaessig(k(), p.schluessel, bereich))
              .filter((p) => w.every((x) => `${p.schluessel} ${p.text}`.toLowerCase().includes(x))).slice(0, 12);
          },
          command: ({ editor, range, props }) => {
            editor.chain().focus().insertContentAt(range, `«${props.schluessel}»`).run();
          },
          render: () => ({
            onStart: (p) => { zustand.current = { props: p, index: 0 }; melden(zustand.current); },
            onUpdate: (p) => { zustand.current = { props: p, index: 0 }; melden(zustand.current); },
            onKeyDown: ({ event }: SuggestionKeyDownProps) => {
              const z = zustand.current;
              if (!z.props) return false;
              const n = z.props.items.length;
              if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
                zustand.current = { ...z, index: (z.index + (event.key === 'ArrowDown' ? 1 : n - 1)) % Math.max(n, 1) };
                melden(zustand.current);
                return true;
              }
              if (event.key === 'Enter' || event.key === 'Tab') {
                const item = z.props.items[z.index];
                if (item) z.props.command(item);
                return Boolean(item);
              }
              if (event.key === 'Escape') {
                zustand.current = { props: null, index: 0 };
                melden(zustand.current);
                return true;
              }
              return false;
            },
            onExit: () => { zustand.current = { props: null, index: 0 }; melden(zustand.current); },
          }),
        }),
      ];
    },
  });
}

type Props = { html: string; aendern: (html: string) => void; katalog: Katalog; bereich?: Bereich; titel: string;
  kompakt?: boolean; nurLesen?: boolean };

export function TextEditor({ html, aendern, katalog, bereich = 'text', titel, kompakt, nurLesen }: Props) {
  const katalogRef = useRef(katalog);
  katalogRef.current = katalog;
  const [vorschlag, setVorschlag] = useState<Vorschlag>({ props: null, index: 0 });
  const zustand = useRef<Vorschlag>({ props: null, index: 0 });
  const [auswahlOffen, setAuswahlOffen] = useState(false);
  const aendernRef = useRef(aendern);
  aendernRef.current = aendern;

  const erweiterungen = useMemo(() => [
    StarterKit.configure({ heading: { levels: [1, 2, 3, 4] }, code: false, codeBlock: false, blockquote: false,
      horizontalRule: false }),
    Underline, TextStyle, Color, Seitenumbruch,
    TextAlign.configure({ types: ['heading', 'paragraph'], alignments: ['left', 'center', 'right', 'justify'] }),
    Table.configure({ resizable: false }), TableRow, TableHeader, TableCell,
    Image.configure({ allowBase64: true, inline: true }),
    platzhalterErweiterung(() => katalogRef.current, bereich, setVorschlag, zustand),
  // eslint-disable-next-line react-hooks/exhaustive-deps
  ], [bereich]);

  const editor = useEditor({
    extensions: erweiterungen,
    content: html,
    editable: !nurLesen,
    editorProps: { attributes: { class: `te-inhalt${kompakt ? ' kompakt' : ''}`, role: 'textbox', 'aria-multiline': 'true',
      'aria-label': titel } },
    onUpdate: ({ editor: e }) => aendernRef.current(e.getHTML()),
  }, [erweiterungen]);

  // Inhalt von außen (anderer Abschnitt, neu geladen) übernehmen, ohne die eigene Eingabe zu stören
  useEffect(() => {
    if (editor && html !== editor.getHTML()) editor.commands.setContent(html, false);
  }, [editor, html]);

  if (!editor) return null;
  return (
    <div className={`texteditor${kompakt ? ' kompakt' : ''}`}>
      {!nurLesen && <Werkzeugleiste editor={editor} kompakt={kompakt} platzhalter={() => setAuswahlOffen(true)} />}
      <EditorContent editor={editor} />
      {vorschlag.props && vorschlag.props.items.length > 0 && (
        <ul className="te-vorschlaege" role="listbox" aria-label="Platzhalter"
          style={{ left: Math.max(8, Math.min(vorschlag.props.clientRect?.()?.left ?? 0, window.innerWidth - 340)),
            top: (vorschlag.props.clientRect?.()?.bottom ?? 0) + 4 }}>
          {vorschlag.props.items.map((p, i) => (
            <li key={p.schluessel} role="option" aria-selected={i === vorschlag.index}
              onMouseDown={(e) => { e.preventDefault(); vorschlag.props!.command(p); }}>
              <strong>«{p.schluessel}»</strong> <span className="leise">{p.text}</span></li>))}
        </ul>)}
      {auswahlOffen && <PlatzhalterAuswahl katalog={katalog} bereich={bereich} schliessen={() => setAuswahlOffen(false)}
        einfuegen={(s) => { editor.chain().focus().insertContent(`«${s}»`).run(); setAuswahlOffen(false); }} />}
    </div>
  );
}

function Knopf({ titel, aktiv, onClick, children, deaktiviert }: { titel: string; aktiv?: boolean; onClick: () => void;
  children: React.ReactNode; deaktiviert?: boolean }) {
  return (
    <button type="button" className={`te-knopf${aktiv ? ' aktiv' : ''}`} title={titel} aria-label={titel}
      aria-pressed={aktiv === undefined ? undefined : aktiv} disabled={deaktiviert}
      onMouseDown={(e) => e.preventDefault()} onClick={onClick}>{children}</button>
  );
}

/** rgb(r, g, b) aus dem Browser als #rrggbb (Vergleich mit der Farbauswahl). */
function hex(farbe: string): string {
  const m = /^rgb\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)$/.exec(farbe);
  return m ? `#${m.slice(1).map((x) => Number(x).toString(16).padStart(2, '0')).join('')}` : farbe;
}

const FARBEN = [{ wert: '', titel: 'Standard' }, { wert: '#7f7f7f', titel: 'Grau (Hinweis)' },
  { wert: '#b3261e', titel: 'Rot' }, { wert: '#0b6bcb', titel: 'Blau' }];

function Werkzeugleiste({ editor, platzhalter, kompakt }: { editor: Editor; platzhalter: () => void; kompakt?: boolean }) {
  const [, neu] = useState(0);
  useEffect(() => {
    const f = () => neu((x) => x + 1);
    editor.on('selectionUpdate', f);
    editor.on('transaction', f);
    return () => { editor.off('selectionUpdate', f); editor.off('transaction', f); };
  }, [editor]);
  const kette = () => editor.chain().focus();
  const format = editor.isActive('heading', { level: 1 }) ? 'h1' : editor.isActive('heading', { level: 2 }) ? 'h2'
    : editor.isActive('heading', { level: 3 }) ? 'h3' : editor.isActive('heading', { level: 4 }) ? 'h4' : 'p';
  const blockTyp = editor.isActive('heading') ? 'heading' : 'paragraph';
  const umbruch = Boolean(editor.getAttributes(blockTyp).seitenumbruch);
  const inTabelle = editor.isActive('table');
  const bildWahl = useRef<HTMLInputElement>(null);

  const bild = (datei: File) => {
    const leser = new FileReader();
    leser.onload = () => kette().setImage({ src: String(leser.result), alt: datei.name }).run();
    leser.readAsDataURL(datei);
  };

  return (
    <div className="te-leiste" role="toolbar" aria-label="Format">
      <Knopf titel="Rückgängig (Strg+Z)" onClick={() => kette().undo().run()} deaktiviert={!editor.can().undo()}>↶</Knopf>
      <Knopf titel="Wiederholen (Strg+Y)" onClick={() => kette().redo().run()} deaktiviert={!editor.can().redo()}>↷</Knopf>
      {!kompakt && (
        <select aria-label="Absatzformat" value={format} onChange={(e) => {
          const w = e.target.value;
          if (w === 'p') kette().setParagraph().run();
          else kette().setHeading({ level: Number(w[1]) as 1 | 2 | 3 | 4 }).run();
        }}>
          <option value="p">Text</option><option value="h1">Überschrift 1</option>
          <option value="h2">Überschrift 2</option><option value="h3">Überschrift 3</option>
          <option value="h4">Überschrift 4</option>
        </select>)}
      <Knopf titel="Fett (Strg+B)" aktiv={editor.isActive('bold')} onClick={() => kette().toggleBold().run()}><strong>F</strong></Knopf>
      <Knopf titel="Kursiv (Strg+I)" aktiv={editor.isActive('italic')} onClick={() => kette().toggleItalic().run()}><em>K</em></Knopf>
      <Knopf titel="Unterstrichen (Strg+U)" aktiv={editor.isActive('underline')} onClick={() => kette().toggleUnderline().run()}><u>U</u></Knopf>
      <Knopf titel="Durchgestrichen" aktiv={editor.isActive('strike')} onClick={() => kette().toggleStrike().run()}><s>S</s></Knopf>
      <select aria-label="Schriftfarbe" value={hex(editor.getAttributes('textStyle').color ?? '')}
        onChange={(e) => (e.target.value ? kette().setColor(e.target.value).run() : kette().unsetColor().run())}>
        {FARBEN.map((f) => <option key={f.wert} value={f.wert}>{f.titel}</option>)}
      </select>
      <span className="te-trenner" />
      {(['left', 'center', 'right', 'justify'] as const).map((a) => (
        <Knopf key={a} titel={{ left: 'Linksbündig', center: 'Zentriert', right: 'Rechtsbündig', justify: 'Blocksatz' }[a]}
          aktiv={editor.isActive({ textAlign: a })} onClick={() => kette().setTextAlign(a).run()}>
          {{ left: '⇤', center: '↔', right: '⇥', justify: '☰' }[a]}</Knopf>))}
      {!kompakt && (
        <>
          <span className="te-trenner" />
          <Knopf titel="Aufzählung" aktiv={editor.isActive('bulletList')} onClick={() => kette().toggleBulletList().run()}>•≡</Knopf>
          <Knopf titel="Nummerierung" aktiv={editor.isActive('orderedList')} onClick={() => kette().toggleOrderedList().run()}>1≡</Knopf>
          <Knopf titel="Seitenumbruch vor diesem Absatz" aktiv={umbruch}
            onClick={() => kette().updateAttributes(blockTyp, { seitenumbruch: !umbruch }).run()}>⤓ Seite</Knopf>
          <span className="te-trenner" />
          <Knopf titel="Tabelle einfügen (3 × 3 mit Kopfzeile)" onClick={() => kette().insertTable({ rows: 3, cols: 3, withHeaderRow: true }).run()}>▦</Knopf>
          {inTabelle && (
            <>
              <Knopf titel="Zeile darunter einfügen" onClick={() => kette().addRowAfter().run()}>+ Zeile</Knopf>
              <Knopf titel="Spalte rechts einfügen" onClick={() => kette().addColumnAfter().run()}>+ Spalte</Knopf>
              <Knopf titel="Zeile löschen" onClick={() => kette().deleteRow().run()}>− Zeile</Knopf>
              <Knopf titel="Spalte löschen" onClick={() => kette().deleteColumn().run()}>− Spalte</Knopf>
              <Knopf titel="Tabelle löschen" onClick={() => kette().deleteTable().run()}><Schliessen /> Tabelle</Knopf>
            </>)}
        </>)}
      <Knopf titel="Bild einfügen (PNG, JPEG)" onClick={() => bildWahl.current?.click()}>🖼</Knopf>
      <input ref={bildWahl} type="file" hidden accept="image/png,image/jpeg" aria-label="Bild wählen"
        onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ''; if (f) bild(f); }} />
      <span className="te-trenner" />
      <Knopf titel="Platzhalter einfügen … (oder im Text „{“ tippen)" onClick={platzhalter}>«…» Platzhalter</Knopf>
    </div>
  );
}

function PlatzhalterAuswahl({ katalog, bereich, einfuegen, schliessen }: { katalog: Katalog; bereich: Bereich;
  einfuegen: (s: string) => void; schliessen: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [suche, setSuche] = useState('');
  useEffect(() => { dialog.current?.showModal(); }, []);
  const w = suche.toLowerCase().split(/\s+/).filter(Boolean);
  const treffer = katalog.liste.filter((p) => zulaessig(katalog, p.schluessel, bereich)
    && w.every((x) => `${p.schluessel} ${p.text}`.toLowerCase().includes(x)));
  const gruppen = [...new Set(treffer.map((p) => p.schluessel.split('.')[0]))];
  return (
    <dialog ref={dialog} className="vorschau platzhalter-auswahl" aria-label="Platzhalter einfügen" onClose={schliessen}>
      <div className="vorschau-kopf"><strong>Platzhalter einfügen</strong>
        <button className="leise-knopf" onClick={() => dialog.current?.close()} aria-label="Schließen"><Schliessen /></button></div>
      <input type="search" autoFocus value={suche} onChange={(e) => setSuche(e.target.value)} aria-label="Platzhalter suchen"
        placeholder="Suchen, z. B. „pächter name“ oder „fläche“"
        onKeyDown={(e) => { if (e.key === 'Enter' && treffer[0]) einfuegen(treffer[0].schluessel); }} />
      <div className="platzhalter-liste">
        {gruppen.map((g) => (
          <section key={g}><h3>{g}</h3>
            <ul>{treffer.filter((p) => p.schluessel.startsWith(`${g}.`)).map((p) => (
              <li key={p.schluessel}><button type="button" className="verweis-knopf" onClick={() => einfuegen(p.schluessel)}>
                «{p.schluessel}»</button> <span className="leise">{p.text}</span></li>))}</ul>
          </section>))}
        {!treffer.length && <p className="leise">Kein passender Platzhalter.</p>}
      </div>
    </dialog>
  );
}
