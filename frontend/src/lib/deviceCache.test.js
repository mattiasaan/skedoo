import { beforeEach, describe, expect, it, vi } from 'vitest'
import { MAX_AGE_MS, MAX_ENTRIES, deleteSaved, pruneSaved, readSaved, writeSaved } from './deviceCache.js'

const now = Date.UTC(2026, 10, 30, 7)
const hour = 60 * 60 * 1000

let data
let quota

beforeEach(() => {
	data = new Map()
	quota = Infinity
	vi.stubGlobal('localStorage', {
		getItem: (key) => (data.has(key) ? data.get(key) : null),
		setItem: (key, value) => {
			if (String(value).length > quota) throw new DOMException('pieno', 'QuotaExceededError')
			data.set(key, String(value))
		},
		removeItem: (key) => data.delete(key),
	})
})

describe('copia dei dati sul dispositivo', () => {
	it("si rilegge per l'utente che l'ha salvata, senza distinguere maiuscole e minuscole", () => {
		writeSaved('S1234567X', { entries: { grades: { data: { media: 7 }, time: now - hour } }, latest: {} }, now)
		expect(readSaved('s1234567x', now).entries.grades).toEqual({ data: { media: 7 }, time: now - hour })
		expect(readSaved('G1234567X', now).entries).toEqual({})
	})

	it('scarta le risposte troppo vecchie e tiene le più recenti', () => {
		const entries = { vecchia: { data: 1, time: now - MAX_AGE_MS - 1 } }
		for (let index = 0; index < MAX_ENTRIES + 5; index += 1) entries[`k${index}`] = { data: index, time: now - index * hour }
		const pruned = pruneSaved({ entries, latest: { agenda: 'vecchia', voti: 'k0' } }, now)
		expect(Object.keys(pruned.entries)).toHaveLength(MAX_ENTRIES)
		expect(pruned.entries.vecchia).toBeUndefined()
		expect(pruned.entries[`k${MAX_ENTRIES}`]).toBeUndefined()
		expect(pruned.latest).toEqual({ voti: 'k0' }) // la famiglia della risposta scartata non punta più a niente
	})

	it('con lo spazio pieno tiene metà delle risposte (le più recenti), poi rinuncia', () => {
		const entries = Object.fromEntries(Array.from({ length: 8 }, (_, index) => [`k${index}`, { data: 'x'.repeat(100), time: now - index }]))
		quota = 600
		writeSaved('S1X', { entries, latest: {} }, now)
		expect(Object.keys(readSaved('S1X', now).entries)).toEqual(['k0', 'k1', 'k2', 'k3'])

		quota = 10
		writeSaved('S1X', { entries, latest: {} }, now)
		expect(data.size).toBe(0) // niente copia piuttosto che una vecchia
	})

	it("si cancella all'uscita dall'account", () => {
		writeSaved('S1X', { entries: { grades: { data: 1, time: now } }, latest: {} }, now)
		deleteSaved('S1X')
		expect(readSaved('S1X', now).entries).toEqual({})
	})

	it('ignora copie illeggibili o di un formato vecchio', () => {
		data.set('skedoo:dati:s1x', '{non json')
		expect(readSaved('S1X', now).entries).toEqual({})
		data.set('skedoo:dati:s1x', JSON.stringify({ v: 0, entries: { grades: { data: 1, time: now } } }))
		expect(readSaved('S1X', now).entries).toEqual({})
	})
})
