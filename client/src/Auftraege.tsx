// Hintergrundaufgaben (#272): starten, Fortschritt live verfolgen, abbrechen, Ergebnis ansehen.
// Meldungen (#415): ein verständlicher Satz je Art, Ergebnisse direkt aufrufbar (Herunterladen bzw. zur Ansicht),
// beendete Meldungen lassen sich ausblenden (auf dem Server gespeichert, also auf jedem Gerät gleich).
import { useEffect, useState, type MouseEvent } from 'react';
import { api, datei, ereignisse, speichern } from './anmeldung';
import { Badge, type BadgeArt } from './badge';
import { Einblenden, Herunterladen, Kritisch, Laeuft, Neutral, Ok, Schliessen, Wiederholen } from './symbole';
import { adresse } from './zeilenlink';

type Art = { art: string; titel: string };
export type Auftrag = {
  id: number; art: string; titel: string; status: 'wartend' | 'laeuft' | 'fertig' | 'fehler' | 'abgebrochen';
  fortschritt_i: number; fortschritt_n: number; fortschritt_text: string; abbrechen: boolean;
  parameter?: Record<string, unknown>;
  ergebnis: Record<string, unknown> | null; fehler: string | null; angelegt_am: string; begonnen_am?: string | null;
  beendet_am: string | null; ausgeblendet_am?: string | null;
};

const STATUS: Record<Auftrag['status'], [BadgeArt, string]> = {
  wartend: ['neutral', 'Wartet'], laeuft: ['info', 'Läuft'], fertig: ['erfolg', 'Fertig'],
  fehler: ['warnung', 'Fehlgeschlagen'], abgebrochen: ['neutral', 'Abgebrochen'],
};
const ENDE = ['fertig', 'fehler', 'abgebrochen'];
const ANZEIGEN = 8;

const zahl = (v: unknown) => Number(v ?? 0).toLocaleString('de-DE');
const mehrzahl = (n: unknown, eins: string, viele: string) => `${zahl(n)} ${Number(n) === 1 ? eins : viele}`;
const groesse = (b: unknown) => {
  const n = Number(b ?? 0);
  return n >= 1024 * 1024 ? `${(n / 1024 / 1024).toLocaleString('de-DE', { maximumFractionDigits: 1 })} MB`
    : `${Math.max(1, Math.round(n / 1024)).toLocaleString('de-DE')} KB`;
};

/** Ein Satz zum Ergebnis bzw. Fehler – ohne interne Kennungen. */
export function zusammenfassung(a: Auftrag): string {
  if (a.status === 'fehler') return a.fehler && !/^[A-Z][A-Za-z]+Error$/.test(a.fehler) ? a.fehler
    : 'Unerwarteter Fehler bei der Ausführung. Bitte noch einmal versuchen; bleibt der Fehler, bitte die Verwaltung informieren.';
  if (a.status === 'abgebrochen') return 'Abgebrochen – Änderungen wurden verworfen.';
  if (a.status !== 'fertig' || !a.ergebnis) return '';
  const e = a.ergebnis;
  switch (a.art) {
    case 'integritaet_pruefen':
      return e.ok ? `Prüfsummenkette in Ordnung: ${e.versiegelt} Einträge versiegelt, ${e.offen} offen.`
        : `${e.befunde_anzahl} Befund(e) – bitte im Vorgangsjournal prüfen.`;
    case 'dokumentenordner_pruefen': case 'dokumentenordner_ausfuehren': case 'eingangsordner_verarbeiten': {
      const z = (e.zahlen ?? {}) as Record<string, number>;
      return a.art === 'dokumentenordner_pruefen'
        ? `${z.pdf} PDF geprüft, ${z.klassifiziert} klassifiziert, ${z.bleiben} bleiben liegen.`
        : `${z.erledigt ?? 0} Dokument(e) abgelegt, ${z.fehler ?? 0} mit Fehler, ${z.bleiben ?? 0} nicht klassifiziert.`;
    }
    case 'vertragsscan_analysieren': return `${e.dateiname}: ${e.seiten} Seite(n) gelesen.`;
    case 'dokumente_erschliessen':
      return `${e.geprueft} geprüft, ${e.erschlossen} erschlossen (davon ${e.davon_texterkennung ?? 0} per Texterkennung).`;
    case 'aussendienst_paket':
      return `Paket mit ${mehrzahl(e.vertraege, 'Vertrag', 'Verträgen')}, ${groesse(e.groesse)}, `
        + `${mehrzahl(e.kacheln, 'Kartenkachel', 'Kartenkacheln')} (${Number(e.km2 ?? 0).toLocaleString('de-DE')} km²)`
        + (Number(e.dokumente_fehlen) ? ` – ${mehrzahl(e.dokumente_fehlen, 'Dokument fehlt', 'Dokumente fehlen')}.` : '.');
    case 'sicherung_erstellen': return `Sicherung ${e.dateiname} erstellt (${groesse(e.groesse)}).`;
    case 'sicherung_einspielen':
      return `Sicherung ${e.quelle ?? ''} eingespielt.` + (Number(e.pruefkette_befunde)
        ? ` ${mehrzahl(e.pruefkette_befunde, 'Befund', 'Befunde')} in der Prüfsummenkette.` : '');
    case 'serien_lageplaene':
      if (e.pruefung) return `Prüflauf: ${zahl(e.erstellt)} von ${mehrzahl(e.anzahl, 'Lageplan', 'Lageplänen')} würden gelingen`
        + (Array.isArray(e.fehler) && e.fehler.length ? `, ${e.fehler.length} mit Fehler.` : '.');
      return `${zahl(e.erstellt)} von ${mehrzahl(e.anzahl, 'Lageplan', 'Lageplänen')} erstellt`
        + (Array.isArray(e.fehler) && e.fehler.length ? `, ${e.fehler.length} mit Fehler.` : '.');
    case 'statistik_bericht':
      return `Bericht mit ${mehrzahl(e.auswertungen, 'Auswertung', 'Auswertungen')} (${groesse(e.groesse)}).`;
    case 'paechter_paket':
      return `${mehrzahl(e.erstellt, 'Paket', 'Pakete')} erstellt, ${zahl(e.versendet)} versendet.`;
    case 'dokumente_pruefen':
      return Number(e.anzahl) ? `${mehrzahl(e.anzahl, 'Befund', 'Befunde')} – Prüfliste als Aufgabe angelegt.`
        : 'Keine Befunde – alle Verträge haben die nötigen Dokumente.';
    case 'gliederung_pruefen':
      return Number(e.anzahl) || Number(e.doppelt)
        ? `${mehrzahl(e.anzahl, 'Befund', 'Befunde')}, ${mehrzahl(e.doppelt, 'Flurstück', 'Flurstücke')} doppelt verpachtet.`
        : 'Keine Befunde – die Gliederung ist in Ordnung.';
    case 'paechter_doubletten':
      return Number(e.anzahl) ? `${mehrzahl(e.anzahl, 'mögliche Doublette', 'mögliche Doubletten')} gefunden.`
        : 'Keine Doubletten gefunden.';
    case 'excel_pruefen': {
      const z = (e.zaehler ?? {}) as Record<string, number>;
      return `${mehrzahl(z.zeilen, 'Zeile', 'Zeilen')} geprüft: ${zahl(z.gruen)} grün, ${zahl(z.gelb)} gelb, ${zahl(z.rot)} rot.`;
    }
    case 'excel_import': case 'excel_import_ersetzen':
      return 'Excel-Import abgeschlossen' + (Array.isArray(e.nacharbeit) && e.nacharbeit.length
        ? ` – ${mehrzahl(e.nacharbeit.length, 'Zeile braucht', 'Zeilen brauchen')} Nacharbeit.` : '.');
    case 'alkis_pruefen': case 'alkis_import':
      return `${e.dateiname}: ${zahl(e.hinzu)} neu, ${zahl(e.entfallen)} entfallen, ${zahl(e.fortgefuehrt)} fortgeführt`
        + (Number(e.fortfuehrungen_offen) ? ` – ${mehrzahl(e.fortfuehrungen_offen, 'Fortführung', 'Fortführungen')} offen.` : '.');
    case 'probelauf': return `${mehrzahl(e.schritte, 'Schritt', 'Schritte')} gezählt.`;
  }
  return Object.entries(e).filter(([k, v]) => typeof v !== 'object' && !/(^|_)id$/.test(k))
    .map(([k, v]) => `${k.replace(/_/g, ' ')}: ${typeof v === 'number' ? zahl(v) : v}`).join(', ');
}

type Ziel = { text: string; bereich: string; rest: string[] } | { text: string; datei: string };

/** Was sich aus der Meldung heraus aufrufen lässt. */
export function ziele(a: Auftrag): Ziel[] {
  const e = a.ergebnis ?? {};
  const fertig = a.status === 'fertig';
  switch (a.art) {
    case 'aussendienst_paket': return [{ text: 'Zum Auftrag', bereich: 'aussendienst', rest: ['auftraege'] }];
    case 'sicherung_erstellen':
      return fertig ? [{ text: 'Herunterladen (.gpkg)', datei: `/sicherung/${a.id}.gpkg` }] : [];
    case 'sicherung_einspielen': case 'excel_import_ersetzen':
      return fertig && e.vorher ? [{ text: 'Stand vorher herunterladen (.gpkg)', datei: `/sicherung/${a.id}.gpkg?teil=vorher` },
        ...(a.art === 'excel_import_ersetzen' && Array.isArray(e.nacharbeit) && e.nacharbeit.length
          ? [{ text: 'Nacharbeitsliste (.csv)', datei: `/import/excel/${a.id}/nacharbeit.csv` }] : [])] : [];
    case 'serien_lageplaene':
      return [{ text: e.pruefung ? 'Zum Ergebnis des Prüflaufs' : 'Zum Ergebnis', bereich: 'vertraege',
        rest: ['serien-lageplaene', String(a.id)] },
      ...(fertig && e.datei_id ? [{ text: 'Herunterladen (.zip)', datei: `/serien-lageplaene/${a.id}.zip` }] : [])];
    case 'statistik_bericht': return fertig ? [{ text: 'PDF herunterladen', datei: `/statistik/bericht/${a.id}.pdf` }] : [];
    case 'paechter_paket':
      return fertig ? [
        ...(e.paket_datei_id ? [{ text: 'Pakete (.zip)', datei: `/paechter-paket/${a.id}/pakete` }] : []),
        ...(e.passwort_datei_id ? [{ text: 'Passwörter (.csv)', datei: `/paechter-paket/${a.id}/passwoerter` }] : []),
      ] : [];
    case 'dokumente_pruefen':
      return fertig && e.aufgabe_id ? [{ text: 'Zur Prüfliste', bereich: 'vertraege', rest: ['dokumentpruefung', String(e.aufgabe_id)] }] : [];
    case 'gliederung_pruefen': return fertig && (Number(e.anzahl) || Number(e.doppelt)) ? [{ text: 'Zu den Befunden', bereich: 'flurstuecke', rest: ['pruefen'] }] : [];
    case 'paechter_doubletten':
      return fertig && Number(e.anzahl) ? [{ text: 'Zu den Doubletten', bereich: 'paechter', rest: ['doubletten'] }] : [];
    case 'integritaet_pruefen':
      return fertig && !e.ok ? [{ text: 'Zum Vorgangsjournal', bereich: 'auswertungen', rest: ['journal'] }] : [];
    case 'excel_pruefen': return [{ text: 'Zum Excel-Import', bereich: 'verwaltung', rest: ['excel-import'] }];
    case 'excel_import':
      return fertig && Array.isArray(e.nacharbeit) && e.nacharbeit.length
        ? [{ text: 'Nacharbeitsliste (.csv)', datei: `/import/excel/${a.id}/nacharbeit.csv` }] : [];
    case 'alkis_pruefen': return [{ text: 'Zum ALKIS-Import', bereich: 'verwaltung', rest: ['alkis-import'] }];
    case 'alkis_import':
      return fertig && Number(e.fortfuehrungen_offen)
        ? [{ text: 'Zu den Fortführungen', bereich: 'flurstuecke', rest: ['fortfuehrungen'] }] : [];
    case 'dokumentenordner_pruefen': case 'dokumentenordner_ausfuehren':
      return [{ text: 'Zum Ergebnis', bereich: 'vertraege', rest: ['ordner', String(a.id)] }];
    case 'eingangsordner_verarbeiten': return [{ text: 'Zum Dokumentenordner', bereich: 'vertraege', rest: ['ordner'] }];
    case 'vertragsscan_analysieren':
      return fertig && e.datei_id ? [{ text: 'Zum Vertragsscan', bereich: 'vertraege', rest: ['scan', String(e.datei_id)] }] : [];
  }
  return [];
}

function zeit(iso: string | null | undefined): string {
  if (!iso) return '';
  const d = new Date(iso);
  const heute = new Date();
  const gestern = new Date(heute.getFullYear(), heute.getMonth(), heute.getDate() - 1);
  const uhr = d.toLocaleTimeString('de-DE', { hour: '2-digit', minute: '2-digit' });
  if (d.toDateString() === heute.toDateString()) return `heute ${uhr}`;
  if (d.toDateString() === gestern.toDateString()) return `gestern ${uhr}`;
  return `${d.toLocaleDateString('de-DE', { day: '2-digit', month: '2-digit', year: d.getFullYear() === heute.getFullYear() ? undefined : 'numeric' })} ${uhr}`;
}

function dauer(a: Auftrag): string {
  if (!a.begonnen_am || !a.beendet_am) return '';
  const s = Math.round((new Date(a.beendet_am).getTime() - new Date(a.begonnen_am).getTime()) / 1000);
  return s < 60 ? `dauerte ${Math.max(s, 1)} s` : s < 3600 ? `dauerte ${Math.round(s / 60)} min`
    : `dauerte ${(s / 3600).toLocaleString('de-DE', { maximumFractionDigits: 1 })} h`;
}

const STATUS_SYMBOL: Record<Auftrag['status'], JSX.Element> = {
  wartend: <Neutral />, laeuft: <Laeuft />, fertig: <Ok />, fehler: <Kritisch />, abgebrochen: <Neutral />,
};

export function Auftraege({ mandant, gehe }: { mandant: string; gehe: (bereich: string, rest: string[]) => void }) {
  const [arten, setArten] = useState<Art[]>([]);
  const [liste, setListe] = useState<Auftrag[]>([]);
  const [versteckt, setVersteckt] = useState(0);
  const [zeigeVersteckte, setZeigeVersteckte] = useState(false);
  const [versteckte, setVersteckte] = useState<Auftrag[]>([]);
  const [fehler, setFehler] = useState('');
  const [meldung, setMeldung] = useState('');

  const aktualisiere = (a: Auftrag) =>
    setListe((alt) => [a, ...alt.filter((x) => x.id !== a.id)].sort((x, y) => y.id - x.id));

  const verfolge = (a: Auftrag) => {
    if (ENDE.includes(a.status)) return;
    ereignisse<Auftrag>(mandant, `/auftraege/${a.id}/verlauf`, aktualisiere).catch((e: Error) => setFehler(e.message));
  };

  const zaehle = () => api<{ anzahl: number }>(mandant, '/auftraege-ausgeblendet').then((r) => setVersteckt(r.anzahl))
    .catch(() => undefined);

  useEffect(() => {
    Promise.all([api<Art[]>(mandant, '/aufgaben-arten'), api<Auftrag[]>(mandant, '/auftraege?ausgeblendete=ohne')])
      .then(([a, l]) => {
        setArten(a);
        setListe(l);
        l.forEach(verfolge);
      })
      .catch((e: Error) => setFehler(e.message));
    zaehle();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mandant]);

  useEffect(() => {
    if (!zeigeVersteckte) return;
    api<Auftrag[]>(mandant, '/auftraege?ausgeblendete=nur').then(setVersteckte).catch((e: Error) => setFehler(e.message));
  }, [mandant, zeigeVersteckte, versteckt]);

  const starte = async (art: string, parameter: Record<string, unknown> = {}) => {
    setFehler('');
    try {
      const a = await api<Auftrag>(mandant, '/auftraege', { method: 'POST', body: JSON.stringify({ art, parameter }) });
      aktualisiere(a);
      verfolge(a);
    } catch (e) {
      setFehler((e as Error).message);
    }
  };
  const abbrechen = (a: Auftrag) =>
    api<Auftrag>(mandant, `/auftraege/${a.id}/abbrechen`, { method: 'POST' }).then(aktualisiere)
      .catch((e: Error) => setFehler(e.message));

  const ausblenden = async (a: Auftrag, aus: boolean) => {
    setFehler('');
    try {
      const neu = await api<Auftrag>(mandant, `/auftraege/${a.id}/ausblenden`, { method: 'POST', body: JSON.stringify({ aus }) });
      if (aus) {
        setListe((alt) => alt.filter((x) => x.id !== a.id));
        setMeldung(`Meldung „${a.titel}“ ausgeblendet.`);
      } else {
        aktualisiere(neu);
        setMeldung(`Meldung „${a.titel}“ wieder eingeblendet.`);
      }
      zaehle();
    } catch (e) {
      setFehler((e as Error).message);
    }
  };
  const erledigteAusblenden = async () => {
    setFehler('');
    try {
      const r = await api<{ ausgeblendet: number }>(mandant, '/auftraege/erledigte-ausblenden', { method: 'POST' });
      setListe((alt) => alt.filter((x) => !['fertig', 'abgebrochen'].includes(x.status)));
      setMeldung(`${mehrzahl(r.ausgeblendet, 'Meldung', 'Meldungen')} ausgeblendet.`);
      zaehle();
    } catch (e) {
      setFehler((e as Error).message);
    }
  };
  const herunterladen = async (pfad: string) => {
    setFehler('');
    try {
      const d = await datei(mandant, pfad);
      speichern(d.blob, d.name);
    } catch (e) {
      setFehler((e as Error).message);
    }
  };

  if (!arten.length && !liste.length && !versteckt) return null;
  const direkt = new Set(arten.map((a) => a.art));
  const erledigt = liste.filter((a) => ['fertig', 'abgebrochen'].includes(a.status)).length;

  const karte = (a: Auftrag, ausgeblendet: boolean) => {
    const [art, text] = STATUS[a.status];
    const satz = zusammenfassung(a);
    const z = ziele(a);
    const nochmal = a.status === 'fehler' && direkt.has(a.art);
    const zeitpunkt = zeit(a.beendet_am ?? a.angelegt_am);
    return (
      <li key={a.id} data-status={a.status} aria-labelledby={`auftrag-${a.id}`}>
        <div className="auftrag-kopf">
          <span className={`auftrag-symbol auftrag-${a.status}`}>{STATUS_SYMBOL[a.status]}</span>
          <strong id={`auftrag-${a.id}`}>{a.titel}</strong>
          <Badge art={art}>{text}</Badge>
          <span className="leise auftrag-zeit">{zeitpunkt}{dauer(a) && ` · ${dauer(a)}`}</span>
          {!ENDE.includes(a.status) && (
            <button className="leise-knopf" disabled={a.abbrechen} onClick={() => abbrechen(a)}>
              {a.abbrechen ? 'wird abgebrochen …' : 'Abbrechen'}</button>
          )}
          {ENDE.includes(a.status) && !ausgeblendet && (
            <button type="button" className="symbol-knopf auftrag-weg" onClick={() => ausblenden(a, true)}
              aria-label={`Meldung ausblenden: ${a.titel}, ${text}, ${zeitpunkt}`} title="Meldung ausblenden">
              <Schliessen /></button>
          )}
        </div>
        {a.status === 'laeuft' && (
          <div className="fortschritt">
            <progress max={a.fortschritt_n || 1} value={a.fortschritt_i}
              aria-label={`${a.titel}: ${a.fortschritt_i} von ${a.fortschritt_n}`} />
            <span className="leise">{a.fortschritt_text}</span>
          </div>
        )}
        {satz && <p className={a.status === 'fehler' ? 'ergebnis warnung' : 'ergebnis'}>{satz}</p>}
        {(z.length > 0 || nochmal || ausgeblendet) && (
          <div className="knoepfe auftrag-ziele">
            {z.map((ziel) => 'datei' in ziel ? (
              <button key={ziel.text} type="button" className="leise-knopf" onClick={() => herunterladen(ziel.datei)}>
                <Herunterladen />{ziel.text}</button>
            ) : (
              <a key={ziel.text} className="knopf-link" href={adresse(mandant, ziel.bereich, ...ziel.rest)}
                onClick={(ev: MouseEvent<HTMLAnchorElement>) => {
                  if (ev.button !== 0 || ev.ctrlKey || ev.metaKey || ev.shiftKey || ev.altKey) return;
                  ev.preventDefault();
                  gehe(ziel.bereich, ziel.rest);
                }}>{ziel.text}</a>
            ))}
            {nochmal && (
              <button type="button" className="leise-knopf" onClick={() => starte(a.art, a.parameter ?? {})}>
                <Wiederholen />Noch einmal</button>
            )}
            {ausgeblendet && (
              <button type="button" className="leise-knopf" onClick={() => ausblenden(a, false)}>
                <Einblenden />Wieder einblenden</button>
            )}
          </div>
        )}
      </li>
    );
  };

  return (
    <section className="auftraege" aria-labelledby="auftraege-titel">
      <h2 id="auftraege-titel">Hintergrundaufgaben</h2>
      {arten.length > 0 && (
        <div className="knoepfe">
          {arten.map((a) => <button key={a.art} className="leise-knopf" onClick={() => starte(a.art)}>{a.titel}</button>)}
        </div>
      )}
      {fehler && <p className="warnung" role="alert">{fehler}</p>}
      <p className="sr-only" role="status">{meldung}</p>
      {liste.length > 0 ? (
        <ul className="auftrag-liste">{liste.slice(0, ANZEIGEN).map((a) => karte(a, false))}</ul>
      ) : <p className="leise">Keine Meldungen.</p>}
      <div className="knoepfe auftrag-verwalten">
        {erledigt > 0 && (
          <button type="button" className="leise-knopf" onClick={erledigteAusblenden}>
            Erledigte ausblenden ({erledigt})</button>
        )}
        {versteckt > 0 && (
          <button type="button" className="leise-knopf" aria-expanded={zeigeVersteckte}
            onClick={() => setZeigeVersteckte((v) => !v)}>
            {zeigeVersteckte ? 'Ausgeblendete verbergen' : `Ausgeblendete zeigen (${versteckt})`}</button>
        )}
      </div>
      {zeigeVersteckte && versteckte.length > 0 && (
        <>
          <h3 className="auftrag-unter">Ausgeblendete Meldungen</h3>
          <ul className="auftrag-liste ausgeblendet">{versteckte.map((a) => karte(a, true))}</ul>
        </>
      )}
    </section>
  );
}
