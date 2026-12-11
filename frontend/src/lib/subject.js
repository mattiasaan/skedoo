// Dashboard di una materia: cosa le appartiene tra agenda, orario e materiali della didattica.
// I nomi non coincidono tra le fonti ("Scienze sperimentali (FISICA)" nell'orario, "FISICA" su ClasseViva):
// ogni funzione riceve un `match` (da subjectMatcher) che dice se un nome o un testo è della materia.
import { flattenMaterials } from './didactics.js'
import { normalizeText, realTeachers, titleCase } from './format.js'
import { subjectsForTerm } from './grades.js'
import { subjectMatches, subjectScore } from './schedule.js'

export function matchesAny(names, value) {
	return names.some((name) => subjectMatches(name, value))
}

/**
 * Il riconoscitore della materia chiamata `names`. Un nome può somigliare a più materie ("Gestione progetto"
 * e "Tecnologie e progettazione" hanno in comune "proge…"): se una delle altre materie (`rivals`, i loro nomi
 * su ClasseViva e nell'orario) gli somiglia di più, l'elemento è di quella e non di questa.
 */
export function subjectMatcher(names, rivals = []) {
	return (value) => {
		const score = Math.max(0, ...names.map((name) => subjectScore(name, value)))
		return score > 0 && rivals.every((rival) => subjectScore(rival, value) <= score)
	}
}

const sameName = (a, b) => normalizeText(a) === normalizeText(b)

/** Ogni nome una volta sola ("MATEMATICA" e "Matematica" sono lo stesso), senza i vuoti. */
function uniqueNames(list) {
	const names = new Map()
	for (const name of list) {
		const key = normalizeText(name)
		if (key && !names.has(key)) names.set(key, name)
	}
	return [...names.values()]
}

/**
 * Abbina i nomi dell'orario ("Gestione Progetto", "Tec. Prog. Sistemi Inf.") a quelli di ClasseViva: dalle coppie
 * più simili, e ogni nome di ClasseViva a un solo nome dell'orario. Così se GPOI manca tra i nomi di ClasseViva
 * "Gestione Progetto" resta senza materia invece di prendere "TECNOLOGIE E PROGETTAZIONE…", che somiglia di più
 * a "Tec. Prog. Sistemi Inf.". Restituisce normalizeText(nome dell'orario) -> nome di ClasseViva, o null.
 */
export function linkNames(scheduleNames, classevivaNames) {
	const pairs = scheduleNames
		.flatMap((name) => classevivaNames.map((other) => ({ name, other, score: subjectScore(name, other) })))
		.filter((pair) => pair.score > 0)
		.sort((a, b) => b.score - a.score)
	const links = new Map(scheduleNames.map((name) => [normalizeText(name), null]))
	const taken = new Set()
	for (const { name, other } of pairs) {
		if (links.get(normalizeText(name)) || taken.has(other)) continue
		links.set(normalizeText(name), other)
		taken.add(other)
	}
	return links
}

/** "ROSSI MARIO", "Rossi Mario" e "Mario Rossi" sono la stessa persona. */
export function personKey(value) {
	return normalizeText(value).split(' ').filter(Boolean).sort().join(' ')
}

/** Docenti della materia come li scrive l'orario ("BRUNI Marco"), senza progetti come "PNRR (301)". */
export function scheduleTeachers(schedule, match) {
	const list = (schedule?.giorni ?? []).flatMap((day) => day.lezioni
		.filter((lesson) => match(lesson.materia))
		.flatMap((lesson) => realTeachers(lesson.docenti)))
	return [...new Set(list)]
}

/**
 * Docenti della materia (chiavi di personKey): da ClasseViva (voti), dall'orario e da chi ha scritto in agenda
 * i suoi eventi. Solo eventi con la materia indicata: una nota senza materia può scriverla qualunque docente.
 */
export function subjectTeachers(match, { subject, schedule, items = [] } = {}) {
	const authors = items.filter((item) => item.subject).map((item) => item.autore)
	const values = [...(subject?.docenti ?? []), ...scheduleTeachers(schedule, match), ...authors]
	return new Set(values.map(personKey).filter(Boolean))
}

/**
 * Materiali della materia, dal più recente: quelli dei suoi docenti.
 * Un docente può insegnare più materie (es. Italiano e Storia): una sua cartella col nome di un'altra materia
 * (`otherSubjects`) e non di questa non si mostra. Senza docenti noti si guarda solo il nome della cartella.
 */
export function subjectMaterials(didactics, match, { teachers = new Set(), otherSubjects = [] } = {}) {
	return flattenMaterials(didactics).filter((material) => {
		const ownFolder = Boolean(material.folder) && match(material.folder)
		if (!teachers.size) return ownFolder
		if (!teachers.has(personKey(material.teacher))) return false
		return ownFolder || !material.folder || !matchesAny(otherSubjects, material.folder)
	})
}

/** Quando c'è la materia nella settimana: ore consecutive unite ("Lunedì, 2ª–3ª ora, 09:00–10:50"). */
export function weeklySlots(schedule, match) {
	return (schedule?.giorni ?? []).flatMap((day) => {
		const blocks = []
		for (const lesson of day.lezioni) {
			if (!match(lesson.materia)) continue
			const previous = blocks.at(-1)
			if (previous && lesson.ora != null && previous.hours.at(-1) === lesson.ora - 1) {
				previous.hours.push(lesson.ora)
				previous.fine = lesson.fine
				continue
			}
			blocks.push({
				key: `${day.giorno}-${lesson.inizio}`,
				day: day.etichetta,
				hours: lesson.ora != null ? [lesson.ora] : [],
				inizio: lesson.inizio,
				fine: lesson.fine,
				room: lesson.aula ?? null,
			})
		}
		return blocks
	})
}

/**
 * Eventi dell'agenda della materia in ordine di data, con le verifiche a parte.
 * Le verifiche senza materia (annotazioni del tipo "verifica di fisica giovedì") si riconoscono dal testo.
 */
export function subjectAgenda(items, match) {
	const related = items
		.filter((item) => (item.subject
			? match(item.subject)
			: item.kind === 'verifica' && match(item.description)))
		.sort((a, b) => a.date.localeCompare(b.date) || String(a.ora_inizio ?? '').localeCompare(String(b.ora_inizio ?? '')))
	return {
		tests: related.filter((item) => item.kind === 'verifica'),
		others: related.filter((item) => item.kind !== 'verifica'),
	}
}

/**
 * Tutto quello che mostra la dashboard della materia `name` (il nome con cui la si apre, es. dall'orario).
 * `grades`, `didactics`, `schedule`: risposte dell'API (anche undefined mentre arrivano); `agendaItems`: da flattenAgenda.
 */
export function subjectOverview({ name, grades, agendaItems = [], didactics, schedule, practicalSplit = false }) {
	const subjects = subjectsForTerm(grades, null, { practicalSplit })
	// i nomi di ClasseViva (tutte le materie della classe, anche senza voti, e quelle in agenda) e quelli dell'orario
	const classeviva = uniqueNames([
		...(grades?.elenco_materie ?? []),
		...subjects.map((item) => item.materia),
		...agendaItems.map((item) => item.subject),
	])
	const lessons = uniqueNames((schedule?.giorni ?? []).flatMap((day) => day.lezioni.map((lesson) => lesson.materia)))
	// la materia su ClasseViva: il nome con cui la si apre (da Voti, Agenda) o quello abbinato al nome dell'orario
	const exact = classeviva.find((item) => sameName(item, name))
	const scheduleNames = exact ? lessons : uniqueNames([...lessons, name])
	const links = linkNames(scheduleNames, classeviva)
	const canonical = exact ?? links.get(normalizeText(name)) ?? null
	const subject = canonical ? subjects.find((item) => sameName(item.materia, canonical)) ?? null : null
	// i nomi della materia (quello con cui la si apre, di ClasseViva, dell'orario) e quelli di tutte le altre
	const names = uniqueNames([name, canonical, ...scheduleNames.filter((item) => canonical && links.get(normalizeText(item)) === canonical)])
	const otherSubjects = [...classeviva, ...lessons].filter((item) => !names.some((own) => sameName(own, item)))
	const match = subjectMatcher(names, otherSubjects)
	const { tests, others } = subjectAgenda(agendaItems, match)
	const teachers = subjectTeachers(match, { subject, schedule, items: [...tests, ...others] })
	return {
		subject,
		title: subject?.name ?? titleCase(name),
		tests,
		others,
		slots: weeklySlots(schedule, match),
		teachers,
		teacherNames: subject?.docenti?.length ? realTeachers(subject.docenti) : scheduleTeachers(schedule, match),
		materials: subjectMaterials(didactics, match, { teachers, otherSubjects }),
	}
}
