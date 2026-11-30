import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { api } from './api.js'

/** fetch che non risponde mai, finché la richiesta non viene annullata (come un server appeso). */
function hangingFetch() {
	return vi.fn((url, { signal }) => new Promise((resolve, reject) => {
		signal.addEventListener('abort', () => reject(new DOMException('Annullata', 'AbortError')))
	}))
}

describe('attesa massima delle richieste', () => {
	beforeEach(() => {
		vi.useFakeTimers()
	})

	afterEach(() => {
		vi.useRealTimers()
		vi.unstubAllGlobals()
	})

	it('dopo 30 secondi senza risposta dà un errore invece di restare in attesa', async () => {
		vi.stubGlobal('fetch', hangingFetch())
		const request = api.classes()
		const outcome = expect(request).rejects.toMatchObject({ code: 'timeout', status: 0 })
		await vi.advanceTimersByTimeAsync(29_999)
		await vi.advanceTimersByTimeAsync(1)
		await outcome
	})

	it('i download aspettano di più prima di arrendersi', async () => {
		vi.stubGlobal('fetch', hangingFetch())
		let settled = false
		const request = api.material(1).finally(() => { settled = true })
		const outcome = expect(request).rejects.toMatchObject({ code: 'timeout' })
		await vi.advanceTimersByTimeAsync(60_000)
		expect(settled).toBe(false)
		await vi.advanceTimersByTimeAsync(30_000)
		await outcome
	})

	it('senza rete resta l\'errore di connessione', async () => {
		vi.stubGlobal('fetch', vi.fn(() => Promise.reject(new TypeError('Failed to fetch'))))
		await expect(api.classes()).rejects.toMatchObject({ code: 'network_error' })
	})

	it('una risposta arrivata in tempo non viene annullata', async () => {
		vi.stubGlobal('fetch', vi.fn(() => Promise.resolve(new Response('[{"id":"4A"}]', { status: 200 }))))
		await expect(api.classes()).resolves.toEqual([{ id: '4A' }])
	})
})
