// Scrollbare Tabellenrahmen per Tastatur erreichbar machen (WCAG 2.1.1, axe „scrollable-region-focusable“, #363):
// Nur Rahmen, die wirklich waagerecht scrollen, werden fokussierbar (dann mit Pfeiltasten verschiebbar) und bekommen
// Rolle und Namen der Tabelle – sonst entstünden überflüssige Tab-Stopps. Beobachtet Änderungen und Größen zentral.
import { useEffect } from 'react';

const AUSWAHL = '.tabelle-rahmen';

function pruefen(el: HTMLElement) {
  const scrollt = el.scrollWidth > el.clientWidth + 1 || el.scrollHeight > el.clientHeight + 1;
  if (scrollt && el.getAttribute('tabindex') !== '0') {
    const tabelle = el.querySelector('table');
    const name = tabelle?.getAttribute('aria-label') || tabelle?.querySelector('caption')?.textContent || 'Tabelle';
    el.setAttribute('tabindex', '0');
    el.setAttribute('role', 'region');
    el.setAttribute('aria-label', `${name} (scrollbar)`);
  } else if (!scrollt && el.getAttribute('tabindex') === '0') {
    el.removeAttribute('tabindex');
    el.removeAttribute('role');
    el.removeAttribute('aria-label');
  }
}

export function useScrollbereiche() {
  useEffect(() => {
    const groesse = new ResizeObserver((eintraege) => eintraege.forEach((e) => pruefen(e.target as HTMLElement)));
    const bekannt = new WeakSet<Element>();
    const suchen = () => {
      document.querySelectorAll<HTMLElement>(AUSWAHL).forEach((el) => {
        if (!bekannt.has(el)) { bekannt.add(el); groesse.observe(el); }
        pruefen(el);
      });
    };
    suchen();
    const aenderung = new MutationObserver(suchen);
    aenderung.observe(document.body, { childList: true, subtree: true });
    return () => { aenderung.disconnect(); groesse.disconnect(); };
  }, []);
}
