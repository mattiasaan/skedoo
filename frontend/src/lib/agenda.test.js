import { describe, expect, it } from 'vitest'
import { RECENT_DAYS, UPCOMING_WINDOW_DAYS, flattenAgenda, monthRange, recentRange, toAgendaItem, upcomingRange, withinDays } from './agenda.js'
import { parseRoute, subjectPath } from './routes.js'

describe('agenda', () => {
	it('riconosce verifiche, compiti ed eventi', () => {
		expect(toAgendaItem({ id: 1, tipo: 'annotazione', materia: 'MATEMATICA', testo: 'Verifica scritta sui limiti' }, '2026-11-19'))
			.toMatchObject({ kind: 'verifica', label: 'VERIFICA', tone: 'danger', title: 'Verifica di Matematica' })
		expect(toAgendaItem({ id: 2, tipo: 'compito', materia: 'ITALIANO', testo: 'Leggere il canto V' }, '2026-11-18'))
			.toMatchObject({ kind: 'compito', title: 'Compiti di Italiano', key: 'agenda-2-2026-11-18' })
		expect(toAgendaItem({ id: 3, tipo: 'evento', materia: null, testo: 'Assemblea di istituto. In aula magna' }, '2026-11-20'))
			.toMatchObject({ kind: 'evento', title: 'Assemblea di istituto' })
	})

	it('appiattisce i giorni', () => {
		const items = flattenAgenda({ giorni: [{ data: '2026-11-18', eventi: [{ id: 1, tipo: 'compito', testo: 'x' }] }] })
		expect(items).toHaveLength(1)
		expect(items[0].date).toBe('2026-11-18')
		expect(flattenAgenda(undefined)).toEqual([])
	})

	it('intervalli: mese da lunedì a domenica, prossimi giorni', () => {
		const range = monthRange(new Date(2026, 10, 17))
		expect(range.da).toBe('2026-10-26') // lunedì della settimana del 1° novembre
		expect(range.a).toBe('2026-12-06') // domenica della settimana del 30 novembre
		expect(upcomingRange(new Date(2026, 10, 17), 14)).toEqual({ da: '2026-11-17', a: '2026-11-30' })
	})

	it('prossimi giorni: una richiesta per tutte le schermate, ognuna tiene i suoi giorni', () => {
		const today = new Date(2026, 10, 17)
		expect(upcomingRange(today, UPCOMING_WINDOW_DAYS)).toEqual({ da: '2026-11-17', a: '2026-12-16' })
		const items = ['2026-11-17', '2026-11-30', '2026-12-01', '2026-12-16'].map((date) => ({ date }))
		expect(withinDays(items, today, 14).map((item) => item.date)).toEqual(['2026-11-17', '2026-11-30'])
		expect(withinDays(items, today, 30)).toHaveLength(4)
	})

	it("prossimi giorni dalla risposta di ieri (salvata sul dispositivo): niente eventi già passati", () => {
		const items = ['2026-11-16', '2026-11-17', '2026-11-30'].map((date) => ({ date }))
		expect(withinDays(items, new Date(2026, 10, 17), 14).map((item) => item.date)).toEqual(['2026-11-17', '2026-11-30'])
	})

	it('assenze degli ultimi 30 giorni: la parte passata della finestra dell\'overview, dentro l\'anno scolastico', () => {
		// stessa finestra del backend (app/overview.py window): dal 18 ottobre per il 17 novembre
		expect(recentRange(new Date(2026, 10, 17, 9))).toEqual({ da: '2026-10-18', a: '2026-11-17' })
		expect(recentRange(new Date(2026, 8, 10, 9))).toEqual({ da: '2026-09-01', a: '2026-09-10' }) // non prima del 1° settembre
		expect(recentRange(new Date(2027, 6, 15, 9))).toEqual({ da: '2027-06-15', a: '2027-06-30' }) // estate: fino al 30 giugno
		expect(recentRange(new Date(2027, 7, 20, 9))).toEqual({ da: '2027-06-30', a: '2027-06-30' })
		expect(RECENT_DAYS).toBe(30)
	})
})

describe('route', () => {
	it.each([
		['#voti', { path: 'voti', tab: 'voti' }],
		['#profilo/assenze', { path: 'profilo/assenze', tab: 'profilo' }],
		['#HOME/BACHECA', { path: 'home/bacheca', tab: 'home' }],
		['#qualcosa', { path: 'home', tab: 'home' }],
		['', { path: 'home', tab: 'home' }],
		['#agenda/materia/Scienze%20sperimentali%20(FISICA)', { path: 'materia', tab: 'agenda', subject: 'Scienze sperimentali (FISICA)' }],
		['#VOTI/materia/MATEMATICA', { path: 'materia', tab: 'voti', subject: 'MATEMATICA' }],
		['#agenda/materia/', { path: 'home', tab: 'home' }],
		['#bacheca/materia/Fisica', { path: 'home', tab: 'home' }],
		['#agenda/materia/%E0%A4%A', { path: 'home', tab: 'home' }], // codifica non valida
	])('%s', (hash, expected) => {
		expect(parseRoute(hash)).toEqual(expected)
	})

	it('la dashboard della materia si apre dentro la tab corrente', () => {
		expect(subjectPath('agenda', 'Lingua e letteratura italiana')).toBe('agenda/materia/Lingua%20e%20letteratura%20italiana')
		expect(subjectPath('profilo/materiali', 'Fisica')).toBe('home/materia/Fisica')
		expect(parseRoute(`#${subjectPath('voti', 'Storia & Geografia')}`)).toMatchObject({ tab: 'voti', subject: 'Storia & Geografia' })
	})
})
