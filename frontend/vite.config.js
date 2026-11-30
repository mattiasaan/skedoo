import react from '@vitejs/plugin-react'
import { createHash } from 'node:crypto'
import { readFileSync, writeFileSync } from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { defineConfig, loadEnv } from 'vite'

/** Origine dell'API in produzione (VITE_API_URL), da autorizzare nella Content Security Policy. */
function apiOrigin(url) {
  if (!url) return ''
  try {
    return new URL(url).origin
  } catch {
    return '' // percorso relativo (es. /api): è già coperto da 'self'
  }
}

/**
 * Content Security Policy solo nella build: limita da dove si caricano script, stili e font
 * e dove si può inviare dati. In sviluppo non serve (e Vite usa script inline per l'HMR).
 * Header come frame-ancestors vanno impostati dal server che pubblica il sito.
 */
function contentSecurityPolicy(env) {
  const policy = [
    "default-src 'self'",
    "script-src 'self'",
    "style-src 'self' 'unsafe-inline'",
    "font-src 'self'",
    "img-src 'self' data:",
    `connect-src 'self' ${apiOrigin(env.VITE_API_URL)}`.trim(),
    "worker-src 'self'", // public/sw.js (notifiche push)
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
  ].join('; ')
  return {
    name: 'skedoo-csp',
    apply: 'build',
    transformIndexHtml: () => [{ tag: 'meta', attrs: { 'http-equiv': 'Content-Security-Policy', content: policy }, injectTo: 'head-prepend' }],
  }
}

/**
 * Service worker (public/sw.js): nella build scrive al posto del suo `null` i file dell'app da tenere in copia e una
 * versione (hash di index.html e dei nomi dei file, che hanno l'hash del contenuto). Con codice nuovo cambia la
 * versione, quindi anche sw.js: il browser installa il service worker nuovo, che copia i file nuovi e cancella i vecchi.
 */
function serviceWorkerFiles() {
  const placeholder = '/* skedoo:build */ null'
  let config
  let files = []
  return {
    name: 'skedoo-sw',
    apply: 'build',
    configResolved(resolved) {
      config = resolved
    },
    writeBundle(_, bundle) {
      files = Object.keys(bundle).filter((file) => file === 'index.html' || file.startsWith('assets/')).sort()
    },
    closeBundle() {
      const source = readFileSync(path.join(config.publicDir, 'sw.js'), 'utf8')
      if (!source.includes(placeholder)) throw new Error(`public/sw.js: manca ${placeholder}`)
      const outDir = path.resolve(config.root, config.build.outDir)
      const version = createHash('sha256')
        .update(readFileSync(path.join(outDir, 'index.html')))
        .update(files.join('\n'))
        .digest('hex')
        .slice(0, 12)
      // subito HTML, JS e CSS; i font solo quando servono (di solito il solo latino: gli altri subset mai)
      const precache = files.filter((file) => file === 'index.html' || /\.(js|css)$/.test(file))
      writeFileSync(path.join(outDir, 'sw.js'), source.replace(placeholder, JSON.stringify({ version, precache, files })))
    },
  }
}

// https://vite.dev/config/
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, fileURLToPath(new URL('.', import.meta.url)), '')
  return {
    base: './', // percorsi relativi: funziona anche su GitHub Pages (https://utente.github.io/repo/). Il routing usa l'hash (#home)
    plugins: [react(), contentSecurityPolicy(env), serviceWorkerFiles()],
    server: {
      // /api/* -> backend FastAPI: niente CORS e funziona anche dal telefono (npm run dev -- --host)
      proxy: {
        '/api': {
          target: env.SKEDOO_API_TARGET || 'http://localhost:8000',
          changeOrigin: true,
          rewrite: (path) => path.replace(/^\/api/, ''),
        },
      },
    },
  }
})
