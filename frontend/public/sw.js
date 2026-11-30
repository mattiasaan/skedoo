// Service worker di Skedoo: notifiche push e copia dei file dell'app, per aprirla senza scaricarli ogni volta.
//
// Copia dei file: SOLO quelli della build (index.html e assets/), mai le risposte dell'API (i dati hanno la loro copia
// in src/lib/useApi.js). index.html arriva prima dalla rete: si usa la copia solo se la rete non risponde entro
// HTML_TIMEOUT_MS, così l'app non resta bloccata su una versione vecchia. I file in assets/ hanno l'hash nel nome, quindi
// non cambiano mai: dalla copia. L'elenco lo scrive la build al posto del null qui sotto (plugin skedoo-sw in
// vite.config.js); in sviluppo resta null e il service worker non tocca nessuna richiesta.
//
// Il contenuto delle notifiche lo prepara il backend (backend/app/push_sender.py):
//   { "title": "...", "body": "...", "tag": "variazioni-4A-2026-11-26", "url": "./#home" }

const BUILD = /* skedoo:build */ null // { version, precache: [...], files: [...] }
const CACHE_PREFIX = 'skedoo-app-'
const CACHE = BUILD ? `${CACHE_PREFIX}${BUILD.version}` : null
const HTML_TIMEOUT_MS = 3000
const FILES = new Set(BUILD?.files ?? [])

const scoped = (path) => new URL(path, self.registration.scope).href

// percorso relativo alla cartella dell'app ('index.html', 'assets/index-abc.js'), null fuori dall'app
function appPath(url) {
	const { origin, pathname } = new URL(url)
	const href = origin + pathname
	return href.startsWith(self.registration.scope) ? href.slice(self.registration.scope.length) : null
}

async function precache() {
	const cache = await caches.open(CACHE)
	await Promise.all(BUILD.precache.map(async (path) => {
		const url = scoped(path)
		// i file con l'hash nel nome già scaricati da una versione precedente non si riscaricano
		const old = path.startsWith('assets/') ? await caches.match(url) : undefined
		// index.html dalla rete, non dalla cache HTTP (GitHub Pages la tiene 10 minuti); gli altri non cambiano mai
		const response = old ?? await fetch(url, { cache: path.startsWith('assets/') ? 'default' : 'reload' })
		if (!response.ok) throw new Error(`${path}: ${response.status}`)
		await cache.put(url, response)
	}))
	// i file scaricati solo quando servono (i font) passano alla versione nuova se ci sono ancora
	await Promise.all(BUILD.files.filter((path) => !BUILD.precache.includes(path)).map(async (path) => {
		const old = await caches.match(scoped(path))
		if (old) await cache.put(scoped(path), old)
	}))
}

self.addEventListener('install', (event) => {
	self.skipWaiting()
	if (BUILD) event.waitUntil(precache())
})

self.addEventListener('activate', (event) => event.waitUntil((async () => {
	// la rete per index.html parte mentre il service worker si avvia
	if (BUILD) await self.registration.navigationPreload?.enable()
	const names = await caches.keys()
	await Promise.all(names.filter((name) => name.startsWith(CACHE_PREFIX) && name !== CACHE).map((name) => caches.delete(name)))
	await self.clients.claim()
})()))

// index.html: dalla rete; dalla copia se la rete non risponde o tarda (la copia non si aggiorna da qui, solo
// all'installazione di una versione nuova, così resta allineata ai file in assets/ della stessa versione)
async function page(event) {
	const network = (async () => (await event.preloadResponse) ?? fetch(event.request))()
	network.catch(() => {}) // se vince la copia, l'errore della rete non deve finire nella console
	const timeout = new Promise((resolve) => setTimeout(resolve, HTML_TIMEOUT_MS))
	try {
		const response = await Promise.race([network, timeout])
		if (response?.ok) return response
	} catch {
		// rete assente: si prova con la copia
	}
	const copy = await caches.match(scoped('index.html'), { cacheName: CACHE })
	return copy ?? network
}

async function file(request, path) {
	const cache = await caches.open(CACHE)
	const copy = await cache.match(scoped(path))
	if (copy) return copy
	const response = await fetch(request)
	if (response.ok) await cache.put(scoped(path), response.clone())
	return response
}

self.addEventListener('fetch', (event) => {
	const { request } = event
	if (!BUILD || request.method !== 'GET') return
	const path = appPath(request.url)
	if (request.mode === 'navigate') {
		if (path === '' || path === 'index.html') event.respondWith(page(event))
		return
	}
	if (path && path !== 'index.html' && FILES.has(path)) event.respondWith(file(request, path))
})

function readMessage(data) {
	if (!data) return {}
	try {
		return data.json() ?? {}
	} catch {
		return { body: data.text() }
	}
}

self.addEventListener('push', (event) => {
	const message = readMessage(event.data)
	event.waitUntil(self.registration.showNotification(message.title || 'Skedoo', {
		body: message.body || '',
		// stesso tag = stessa giornata: la notifica nuova sostituisce la vecchia ma suona di nuovo
		tag: message.tag || undefined,
		renotify: Boolean(message.tag),
		icon: 'icons/icon-192.png',
		// Android: iconcina nella barra di stato e nel cerchio della notifica. Conta solo la trasparenza
		// (sagoma bianca su fondo trasparente): con un'immagine piena il sistema mostra un'icona di ripiego
		badge: 'icons/badge-96.png',
		lang: 'it',
		data: { url: message.url || './#home' },
	}))
})

self.addEventListener('notificationclick', (event) => {
	event.notification.close()
	const target = new URL(event.notification.data?.url || './#home', self.registration.scope).href
	event.waitUntil((async () => {
		const windows = await self.clients.matchAll({ type: 'window', includeUncontrolled: true })
		const open = windows.find((client) => client.url.startsWith(self.registration.scope))
		if (!open) return self.clients.openWindow(target)
		await open.focus()
		try {
			await open.navigate(target)
		} catch {
			// finestra non controllata da questo service worker: basta portarla in primo piano
		}
	})())
})
