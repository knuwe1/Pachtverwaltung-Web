import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import { fileURLToPath } from 'node:url';
import { lizenzhinweise } from './lizenzhinweise';

// Entwicklung: `npm run dev` leitet /api an die lokal laufende API weiter
export default defineConfig({
  // LICENSE.txt, NOTICE.txt und THIRD-PARTY-NOTICES.txt neben index.html (Lizenzpflichten der Weitergabe)
  plugins: [react(), lizenzhinweise(fileURLToPath(new URL('..', import.meta.url)),
    fileURLToPath(new URL('./lizenztexte', import.meta.url)))],
  // Das Handbuch liegt im Submodul kern/ außerhalb von client/ (Kapitel 3 der Dokumentation)
  server: { proxy: { '/api': 'http://localhost:8000' }, fs: { allow: ['..'] } },
});
