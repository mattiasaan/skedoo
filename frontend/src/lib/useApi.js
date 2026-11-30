import { useCallback, useEffect, useSyncExternalStore } from 'react'
import { deleteSaved, emptySaved, pruneSaved, readSaved, writeSaved } from './deviceCache.js'

// Cache in memoria condivisa da tutte le schermate: cambiare tab non rifà le richieste
// (il backend limita le chiamate a ClasseViva a 20 al minuto per utente).
// Ogni risposta va anche nella copia sul dispositivo (deviceCache.js): riaprendo l'app le schermate mostrano subito
// i dati dell'ultima volta e intanto chiedono quelli nuovi.
const STALE_MS = 5 * 60 * 1000
const SAVE_DELAY_MS = 1000 // le risposte dell'avvio arrivano quasi insieme: un solo salvataggio
const cache = new Map() // key -> { data, error, time, promise, expired }; `time` = quando è arrivato `data`
const latest = new Map() // famiglia -> chiave dell'ultima risposta arrivata (vedi `family` in useApi)
const visible = new Map() // key -> { count, family }: quello che mostrano le schermate aperte (per useApiStatus)
const listeners = new Set()
let version = 0 // cambia a ogni modifica della cache: fa ridisegnare chi la usa
let generation = 0 // cambia solo quando la cache viene svuotata (logout, cambio di account)
let wakeups = 0 // cambia quando l'app torna in primo piano o torna la rete: si ricontrollano i dati scaduti
let owner = null // utente dei dati in memoria e della copia sul dispositivo
let saved = emptySaved()
let saveTimer = null

function notify() {
	version += 1
	listeners.forEach((listener) => listener())
}

function flushSave() {
	if (saveTimer == null) return
	clearTimeout(saveTimer)
	saveTimer = null
	saved = pruneSaved(saved)
	writeSaved(owner, saved)
}

function remember(key, family, data, time) {
	if (!owner) return
	saved.entries[key] = { data, time }
	if (family) saved.latest[family] = key
	saveTimer ??= setTimeout(flushSave, SAVE_DELAY_MS)
}

// La PWA può restare aperta per ore: riaprendola si ricaricano i dati più vecchi di STALE_MS
// (quelli ancora freschi restano in cache, quindi nessuna richiesta in più a ClasseViva)
function wakeUp() {
	if (document.visibilityState !== 'visible') return
	wakeups += 1
	notify()
}

if (typeof document !== 'undefined') {
	document.addEventListener('visibilitychange', () => {
		if (document.visibilityState === 'hidden') flushSave() // da qui il sistema può chiudere l'app senza avvisare
		else wakeUp()
	})
	window.addEventListener('pagehide', flushSave)
	window.addEventListener('online', wakeUp)
}

function subscribe(listener) {
	listeners.add(listener)
	return () => listeners.delete(listener)
}

function load(key, fetcher, family, force = false) {
	const entry = cache.get(key)
	if (entry?.promise) return entry.promise
	if (!force && entry && !entry.error && !entry.expired && Date.now() - entry.time < STALE_MS) return Promise.resolve(entry.data)

	// una risposta arrivata dopo uno svuotamento (es. logout) non deve tornare in cache:
	// sarebbe visibile al prossimo utente dello stesso dispositivo
	const startedIn = generation
	const promise = fetcher()
		.then((data) => {
			if (startedIn !== generation) return data
			const time = Date.now()
			cache.set(key, { data, error: null, time, promise: null })
			if (family) latest.set(family, key)
			remember(key, family, data, time)
			notify()
			return data
		})
		.catch((error) => {
			if (startedIn !== generation) throw error
			// i dati di prima restano visibili, con l'ora in cui erano arrivati (useApiStatus la mostra)
			cache.set(key, { data: entry?.data, error, time: entry?.time, promise: null })
			notify()
			throw error
		})
	cache.set(key, { ...(entry ?? {}), promise })
	notify()
	return promise
}

/** I dati da mostrare per `key`: i suoi oppure, finché mancano, quelli dell'ultima chiave della stessa famiglia. */
function view(key, family) {
	const entry = cache.get(key)
	if (entry?.data !== undefined) return { data: entry.data, time: entry.time, placeholder: false }
	const previous = family ? cache.get(latest.get(family)) : undefined
	if (previous?.data !== undefined) return { data: previous.data, time: previous.time, placeholder: true }
	return null
}

// Svuota la memoria senza avvisare nessuno: openApiCache lo fa durante il render della dashboard
function reset() {
	flushSave()
	generation += 1
	cache.clear()
	latest.clear()
	owner = null
	saved = emptySaved()
}

/** Svuota la cache in memoria (logout, cambio di account). La copia sul dispositivo resta: vedi forgetApiCache. */
export function clearApiCache() {
	reset()
	notify()
}

/**
 * Dati dell'utente in uso: carica la sua copia dal dispositivo. Va chiamata prima del primo render delle schermate,
 * così mostrano subito i dati dell'ultima volta (e li aggiornano da sole: sono più vecchi di STALE_MS).
 */
export function openApiCache(userId) {
	const id = userId ? String(userId).toLowerCase() : null
	if (id === owner) return
	reset()
	owner = id
	saved = readSaved(id)
	for (const [key, entry] of Object.entries(saved.entries)) {
		cache.set(key, { data: entry.data, error: null, time: entry.time, promise: null })
	}
	for (const [family, key] of Object.entries(saved.latest)) latest.set(family, key)
}

/** Uscita dall'account o sessione scaduta: la sua copia sul dispositivo si cancella. */
export function forgetApiCache(userId) {
	const id = userId ? String(userId).toLowerCase() : null
	if (!id) return
	if (id === owner) {
		clearTimeout(saveTimer)
		saveTimer = null
		owner = null
		saved = emptySaved()
	}
	deleteSaved(id)
}

/** "Sincronizza": i dati restano visibili ma vanno richiesti tutti (subito quelli delle schermate aperte). */
export function refreshApiCache() {
	for (const [key, entry] of cache) {
		if (!entry.promise) cache.set(key, { ...entry, expired: true })
	}
	wakeups += 1
	notify()
}

/** Riprova le richieste fallite delle schermate aperte. */
export function retryApi() {
	wakeups += 1
	notify()
}

/**
 * Stato dei dati delle schermate aperte, per l'indicatore in alto. `syncing`: si stanno aggiornando dati vecchi
 * (dell'ultima apertura, o di oltre STALE_MS fa). `failedSince`: l'ora dei dati più vecchi rimasti visibili dopo una
 * richiesta fallita (null se non ce ne sono).
 */
export function useApiStatus() {
	return useSyncExternalStore(subscribe, statusSnapshot)
}

let status = { syncing: false, failedSince: null }

// stesso oggetto finché lo stato non cambia: useSyncExternalStore ridisegna solo quando serve
function statusSnapshot() {
	const now = Date.now()
	let syncing = false
	let failedSince = null
	for (const [key, { family }] of visible) {
		const entry = cache.get(key)
		const shown = view(key, family)
		if (!shown) continue
		if (entry?.promise) {
			if (shown.placeholder || entry.expired || now - shown.time >= STALE_MS) syncing = true
		} else if (entry?.error) {
			failedSince = Math.min(failedSince ?? Infinity, shown.time)
		}
	}
	if (syncing !== status.syncing || failedSince !== status.failedSince) status = { syncing, failedSince }
	return status
}

/**
 * Dati da un endpoint con cache condivisa.
 * `key` null = richiesta disattivata (es. classe non ancora scelta).
 * `family`: per le chiavi che cambiano ogni giorno (es. agenda da oggi a +30 giorni) finché manca la risposta si
 * mostra l'ultima arrivata con la stessa famiglia. Solo per dati che restano giusti anche spostati di qualche giorno.
 */
export function useApi(key, fetcher, { family } = {}) {
	useSyncExternalStore(subscribe, () => version)
	const currentGeneration = generation
	const currentWakeup = wakeups

	useEffect(() => {
		if (key == null) return undefined
		const current = visible.get(key)
		visible.set(key, { count: (current?.count ?? 0) + 1, family })
		return () => {
			const item = visible.get(key)
			if (item?.count > 1) visible.set(key, { ...item, count: item.count - 1 })
			else visible.delete(key)
			notify() // l'indicatore in alto guarda solo le schermate aperte
		}
	}, [key, family])

	// si (ri)carica quando cambia la chiave, dopo uno svuotamento della cache con la schermata aperta
	// e quando l'app torna in primo piano (solo se i dati sono scaduti: load() lo controlla da sé)
	useEffect(() => {
		if (key == null) return
		load(key, fetcher, family).catch(() => {})
		// fetcher cambia identità a ogni render: la chiave basta a identificare la richiesta
		// eslint-disable-next-line react-hooks/exhaustive-deps
	}, [key, currentGeneration, currentWakeup])

	/** Richiede di nuovo i dati: la promessa vale true se l'aggiornamento è riuscito. */
	const reload = useCallback(() => {
		if (key == null) return Promise.resolve(false)
		return load(key, fetcher, family, true).then(() => true, () => false)
		// eslint-disable-next-line react-hooks/exhaustive-deps
	}, [key])

	const entry = key == null ? null : cache.get(key)
	const shown = key == null ? null : view(key, family)
	return {
		data: shown?.data,
		error: entry?.error ?? null,
		loading: key != null && !shown && (!entry || Boolean(entry.promise)),
		refreshing: Boolean(entry?.promise),
		reload,
	}
}
