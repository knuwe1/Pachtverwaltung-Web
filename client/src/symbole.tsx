// Symbole (#363): Outline-Icons aus lucide-react (ISC-Lizenz, im Bundle, kein CDN) statt Zeichen und Emoji.
// Symbole sind immer schmückend (aria-hidden); die Bedeutung steht als Text daneben, als sr-only-Text oder als
// aria-label des Knopfs – nie nur im Symbol und nie nur in der Farbe (WCAG 1.1.1, 1.4.1).
import {
  AlertTriangle, ArrowDown, ArrowUp, Bell, Check, ChevronsLeft, ChevronsRight, Circle, CircleAlert, ClipboardCheck,
  CopyCheck, Download, Eye, FileText, Loader2, RotateCcw, Files, FileSignature, Info, LayoutDashboard, Map, MapPinned, Paperclip, Pencil, ScrollText,
  Settings, Trash2, Users, X, XCircle, BarChart3, HelpCircle, ListTodo, Navigation, type LucideIcon,
} from 'lucide-react';

function symbol(Icon: LucideIcon) {
  return function Symbol({ groesse = 16 }: { groesse?: number }) {
    return <Icon className="symbol" size={groesse} strokeWidth={2} aria-hidden="true" focusable="false" />;
  };
}

export const Schliessen = symbol(X);
export const Bearbeiten = symbol(Pencil);
export const Loeschen = symbol(Trash2);
export const Warnung = symbol(AlertTriangle);
export const Kritisch = symbol(CircleAlert);
export const Faellig = symbol(Bell);
export const Klon = symbol(CopyCheck);
export const Ok = symbol(Check);
export const NichtOk = symbol(XCircle);
export const Hinweis = symbol(Info);
export const Neutral = symbol(Circle);
export const Aufsteigend = symbol(ArrowUp);
export const Absteigend = symbol(ArrowDown);
export const Einklappen = symbol(ChevronsLeft);
export const Ausklappen = symbol(ChevronsRight);
export const Pruefen = symbol(ClipboardCheck);
export const Herunterladen = symbol(Download);
export const Einblenden = symbol(Eye);
export const Laeuft = symbol(Loader2);
export const Wiederholen = symbol(RotateCcw);

/** Symbole der Dokumentarten in Listen */
export const DOKUMENT: Record<string, ReturnType<typeof symbol>> = {
  LAGEPLAN: symbol(Map), VERTRAG_SCAN: symbol(FileText), VERTRAGSTEXT: symbol(FileSignature),
};
export const Dokument = symbol(Paperclip);

/** Symbole der Bereiche in der Seitenleiste */
export const BEREICH: Record<string, ReturnType<typeof symbol>> = {
  start: symbol(LayoutDashboard), vertraege: symbol(ScrollText), paechter: symbol(Users), flurstuecke: symbol(MapPinned),
  aufgaben: symbol(ListTodo), aussendienst: symbol(Navigation), auswertungen: symbol(BarChart3), verwaltung: symbol(Settings), hilfe: symbol(HelpCircle),
  dokumente: symbol(Files),
};
