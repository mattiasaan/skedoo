import { addDays, dateKey, startOfWeek, titleCase } from './format.js'

const TEST_PATTERN = /\b(verific|compito in classe|interrogaz|test\b|prova (scritta|orale|pratica)|simulazione)/i

const KINDS = {
	verifica: { label: 'VERIFICA', tone: 'danger', title: 'Verifica' },
	compito: { label: 'COMPITI', tone: 'blue', title: 'Compiti' },
	evento: { label: 'EVENTO', tone: 'amber', title: 'Evento' },
	annotazione: { label: 'NOTA', tone: 'neutral', title: 'Annotazione' },
}

function kindOf(event) {
	if (TEST_PATTERN.test(event.testo ?? '')) return 'verifica'
	if (event.tipo === 'compito') return 'compito'
	if (event.tipo === 'annotazione') return 'annotazione'
	return 'evento'
}

/** Evento dell'agenda ClasseViva -> elemento pronto per le card (titolo, colore, etichetta). */
export function toAgendaItem(event, date) {
	const kind = kindOf(event)
	const meta = KINDS[kind]
	const subject = event.materia ? titleCase(event.materia) : null
	return {
		...event,
		key: `agenda-${event.id}-${date}`,
		date,
		kind,
		label: meta.label,
		tone: meta.tone,
		subject,
		title: subject ? `${meta.title} di ${subject}` : event.testo?.split(/[.\n]/)[0]?.slice(0, 60) || meta.title,
		description: event.testo ?? '',
	}
}

export function flattenAgenda(agenda) {
	return (agenda?.giorni ?? []).flatMap((day) => day.eventi.map((event) => toAgendaItem(event, day.data)))
}

/** Intervallo da chiedere al backend per il mese di `date`: dal lunedì della prima settimana alla domenica dell'ultima. */
export function monthRange(date) {
	const first = new Date(date.getFullYear(), date.getMonth(), 1, 12)
	const last = new Date(date.getFullYear(), date.getMonth() + 1, 0, 12)
	const start = startOfWeek(first)
	const end = addDays(startOfWeek(last), 6)
	return { da: dateKey(start), a: dateKey(end), start, end }
}

/** Da oggi per `days` giorni (oggi compreso). */
export function upcomingRange(today = new Date(), days = 14) {
	return { da: dateKey(today), a: dateKey(addDays(today, days - 1)) }
}

/**
 * Le schermate dei "prossimi giorni" (Home 14, Compiti e materia 30) chiedono tutte lo stesso intervallo, di
 * UPCOMING_WINDOW_DAYS giorni, e ognuna tiene i giorni che le servono: una sola richiesta a ClasseViva invece di due.
 */
export const UPCOMING_WINDOW_DAYS = 30

/**
 * Profilo e Home mostrano le assenze degli ultimi RECENT_DAYS giorni (la pagina Presenze tutto l'anno): è la parte
 * passata della finestra dell'overview del backend (PAST_DAYS in app/overview.py), che arriva insieme all'agenda.
 */
export const RECENT_DAYS = 30

/** Gli ultimi `days` giorni fino a oggi, senza uscire dall'anno scolastico (1° settembre - 30 giugno). */
export function recentRange(today = new Date(), days = RECENT_DAYS) {
	const year = today.getMonth() >= 8 ? today.getFullYear() : today.getFullYear() - 1
	const first = dateKey(new Date(year, 8, 1, 12))
	const last = dateKey(new Date(year + 1, 5, 30, 12))
	const a = [dateKey(today), last].sort()[0]
	const da = [dateKey(addDays(today, -days)), a].sort()[0]
	return { da: da < first ? first : da, a }
}

/** Gli elementi dell'agenda da oggi ai prossimi `days` giorni (compresi). Anche da una risposta di ieri, già salvata. */
export function withinDays(items, today, days) {
	const { da, a } = upcomingRange(today, days)
	return items.filter((item) => item.date >= da && item.date <= a)
}

/** Chiave stabile di una comunicazione della bacheca (per letta/nascosta). */
export function boardKey(item) {
	return `${item.codice}-${item.id}`
}
