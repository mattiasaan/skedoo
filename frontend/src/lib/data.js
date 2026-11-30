import { useCallback, useEffect, useMemo, useState } from 'react'
import { api } from './api.js'
import { UPCOMING_WINDOW_DAYS, flattenAgenda, monthRange, recentRange, upcomingRange, withinDays } from './agenda.js'
import { readJson, writeJson } from './session.js'
import { useApi } from './useApi.js'

// Ogni hook ha una chiave di cache: due schermate che chiedono gli stessi dati fanno una sola richiesta.

export function useSchedule(classId) {
	return useApi(classId ? `schedule:${classId}` : null, () => api.schedule(classId))
}

/** Variazioni della classe (cambi aula, entrate/uscite). Se il file della bacheca manca, nessuna variazione. */
export function useChanges(classId) {
	return useApi(classId ? `changes:${classId}` : null, () =>
		api.changes(classId).catch((error) => {
			if (error.status === 503) return []
			throw error
		}),
	)
}

/** Agenda tra due date (YYYY-MM-DD) con gli eventi già pronti per le card. `options`: vedi useApi. */
export function useAgendaRange(da, a, options) {
	const result = useApi(`agenda:${da}:${a}`, () => api.agenda(da, a), options)
	const items = useMemo(() => flattenAgenda(result.data), [result.data])
	return { ...result, items }
}

/** Prossimi `days` giorni (Home 14, Compiti e dettaglio materia 30): stessa richiesta per tutti, vedi UPCOMING_WINDOW_DAYS. */
export function useUpcomingAgenda(days = 14) {
	const range = upcomingRange(new Date(), Math.max(days, UPCOMING_WINDOW_DAYS))
	// l'intervallo parte da oggi: alla prima apertura del giorno, finché arriva quello nuovo, si mostra quello di ieri
	const result = useAgendaRange(range.da, range.a, { family: 'agenda-prossimi-giorni' })
	// a mezzanotte cambia l'intervallo, quindi anche result.items: il filtro si ricalcola con la data nuova
	const items = useMemo(() => withinDays(result.items, new Date(), days), [result.items, days])
	return { ...result, items }
}

export function useMonthAgenda(date) {
	const range = monthRange(date)
	return { ...useAgendaRange(range.da, range.a), range }
}

/**
 * Registro di classe di un giorno (YYYY-MM-DD): lezioni firmate e argomenti. `date` null = nessuna richiesta
 * (giorni futuri: non c'è ancora niente di firmato). Fuori dall'anno scolastico il registro è semplicemente vuoto.
 */
export function useLessons(date) {
	return useApi(date ? `lessons:${date}` : null, () =>
		api.lessons(date).catch((error) => {
			if (error.status === 422) return { data: date, lezioni: [] }
			throw error
		}),
	)
}

export const useGrades = () => useApi('grades', api.grades)
/** Assenze, ritardi e uscite di tutto l'anno (la pagina Presenze). */
export const useAbsences = () => useApi('absences', api.absences)

/** Solo gli ultimi RECENT_DAYS giorni (Profilo e Home): arrivano con l'overview, senza una richiesta in più. */
export function useRecentAbsences() {
	const range = recentRange(new Date())
	return useApi(`absences:${range.da}:${range.a}`, () => api.recentAbsences(range.da, range.a), { family: 'assenze-recenti' })
}
export const useBoard = () => useApi('board', api.board)
export const useDidactics = () => useApi('didactics', api.didactics)

/** Ora corrente aggiornata ogni `interval` ms (per lezione in corso, countdown...). */
export function useNow(interval = 30000) {
	const [now, setNow] = useState(() => new Date())
	useEffect(() => {
		const timer = setInterval(() => setNow(new Date()), interval)
		return () => clearInterval(timer)
	}, [interval])
	return now
}

/** Insieme di id salvato sul dispositivo (compiti completati, verifiche salvate, avvisi chiusi). */
export function usePersistentFlags(key) {
	const [flags, setFlags] = useState(() => readJson(key, {}))
	const toggle = useCallback((id, value) => {
		setFlags((current) => {
			const next = { ...current, [id]: value ?? !current[id] }
			if (!next[id]) delete next[id]
			writeJson(key, next)
			return next
		})
	}, [key])
	return [flags, toggle]
}
