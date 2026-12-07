import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { App } from './App';
import './styles.css';

createRoot(document.getElementById('app')!).render(<StrictMode><App /></StrictMode>);

// installierbare App (#397): Service Worker für die App-Hülle – nur im fertigen Build und über https bzw. localhost
if ('serviceWorker' in navigator && import.meta.env.PROD && window.isSecureContext) {
  window.addEventListener('load', () => { navigator.serviceWorker.register('/sw.js').catch(() => undefined); });
}
