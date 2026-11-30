// Copia sul dispositivo delle ultime risposte del server, una per utente (`skedoo:dati:<utente>`): all'avvio le
// schermate mostrano subito quelle mentre arrivano le nuove (useApi.js). Si cancella quando si esce dall'account o la
// sessione scade; le risposte più vecchie di MAX_AGE_MS si scartano.

const PREFIX = 'skedoo:dati:'
// da cambiare quando cambia la forma delle risposte dell'API: le copie salvate prima vengono ignorate
const VERSION = 1
// come la sessione: dopo 7 giorni senza usare l'app si rifà il login (e la copia si cancella)
export const MAX_AGE_MS = 7 * 24 * 60 * 60 * 1000
// le chiavi con una data (registro di un giorno, mesi dell'agenda) si accumulano: si tengono le più recenti
export const MAX_ENTRIES = 40

function storageKey(userId) {
	return `${PREFIX}${String(userId).toLowerCase()}`
}

/** Copia vuota: `entries` chiave -> { data, time }, `latest` famiglia -> ultima chiave arrivata (vedi useApi). */
export function emptySaved() {
	return { entries: {}, latest: {} }
}

/** Solo le risposte ancora utili: più giovani di MAX_AGE_MS e al massimo `limit`, le più recenti. */
export function pruneSaved(saved, now = Date.now(), limit = MAX_ENTRIES) {
	const entries = Object.entries(saved?.entries ?? {})
		.filter(([, entry]) => entry && entry.data !== undefined && Number.isFinite(entry.time) && now - entry.time < MAX_AGE_MS)
		.sort(([, first], [, second]) => second.time - first.time)
		.slice(0, limit)
	const kept = Object.fromEntries(entries)
	const latest = Object.fromEntries(Object.entries(saved?.latest ?? {}).filter(([, key]) => Object.hasOwn(kept, key)))
	return { entries: kept, latest }
}

export function readSaved(userId, now = Date.now()) {
	if (!userId) return emptySaved()
	try {
		const value = JSON.parse(localStorage.getItem(storageKey(userId)) ?? 'null')
		return value?.v === VERSION ? pruneSaved(value, now) : emptySaved()
	} catch {
		return emptySaved()
	}
}

/** Salva la copia; se lo spazio non basta riprova con metà delle risposte (le più recenti), poi rinuncia. */
export function writeSaved(userId, saved, now = Date.now()) {
	if (!userId) return
	let value = pruneSaved(saved, now)
	for (let attempt = 0; attempt < 3; attempt += 1) {
		try {
			localStorage.setItem(storageKey(userId), JSON.stringify({ v: VERSION, ...value }))
			return
		} catch {
			value = pruneSaved(value, now, Math.floor(Object.keys(value.entries).length / 2))
		}
	}
	deleteSaved(userId)
}

export function deleteSaved(userId) {
	if (!userId) return
	try {
		localStorage.removeItem(storageKey(userId))
	} catch {
		// storage non disponibile: non c'è niente da cancellare
	}
}
