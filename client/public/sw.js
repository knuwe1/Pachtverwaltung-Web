// Service Worker der Pachtverwaltung (Phase 5, #397): hält nur die App-Hülle vor – index.html und die Bausteine unter
// /assets/ (Dateinamen mit Prüfsumme, also unveränderlich). Fachdaten, Anmeldung und Kartenkacheln laufen nie über
// den Zwischenspeicher; ohne Netz startet die App aus der Hülle und zeigt die Außendienst-Pakete des Geräts (#398).
const HUELLE = 'pacht-huelle-v1';

self.addEventListener('install', (e) => {
  // Startseite und alle Programmdateien, die sie nennt – damit die App auch ohne Netz startet (Außendienst-Paket, #398)
  e.waitUntil(caches.open(HUELLE).then(async (c) => {
    await c.addAll(['/index.html', '/manifest.webmanifest']);
    const html = await (await c.match('/index.html')).text();
    const dateien = [...new Set(html.match(/\/assets\/[^"'\s)]+/g) || [])];
    await Promise.all(dateien.map((d) => c.add(d).catch(() => undefined)));
  }).then(() => self.skipWaiting()));
});

self.addEventListener('activate', (e) => {
  e.waitUntil(caches.keys()
    .then((namen) => Promise.all(namen.filter((n) => n.startsWith('pacht-huelle-') && n !== HUELLE).map((n) => caches.delete(n))))
    .then(() => self.clients.claim()));
});

self.addEventListener('fetch', (e) => {
  const anfrage = e.request;
  if (anfrage.method !== 'GET') return;
  const url = new URL(anfrage.url);
  if (url.origin !== self.location.origin || url.pathname.startsWith('/api/') || url.pathname.startsWith('/auth/')) return;
  // Seitenaufrufe: zuerst das Netz (neue Version), ohne Netz die gespeicherte Hülle
  if (anfrage.mode === 'navigate') {
    e.respondWith(fetch(anfrage).then((antwort) => {
      if (antwort.ok) { const kopie = antwort.clone(); caches.open(HUELLE).then((c) => c.put('/index.html', kopie)); }
      return antwort;
    }).catch(() => caches.match('/index.html')));
    return;
  }
  // Bausteine mit Prüfsumme im Namen: aus dem Speicher, sonst laden und ablegen
  if (url.pathname.startsWith('/assets/') || url.pathname.startsWith('/icons/')) {
    e.respondWith(caches.match(anfrage).then((gespeichert) => gespeichert || fetch(anfrage).then((antwort) => {
      if (antwort.ok) { const kopie = antwort.clone(); caches.open(HUELLE).then((c) => c.put(anfrage, kopie)); }
      return antwort;
    })));
  }
});
