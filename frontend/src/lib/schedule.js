import { dateKey, minutesOf, normalizeText, realTeachers } from './format.js'

const DAY_KEYS = ['domenica', 'lunedi', 'martedi', 'mercoledi', 'giovedi', 'venerdi', 'sabato']

/** Lezioni (singole ore) della classe nel giorno della settimana di `date`. */
export function lessonsOfDay(schedule, date) {
	const key = DAY_KEYS[date.getDay()]
	return schedule?.giorni?.find((day) => day.giorno === key)?.lezioni ?? []
}

const CANCEL_LABELS = {
	entrata_posticipata: 'Entrata posticipata',
	uscita_anticipata: 'Uscita anticipata',
	senza_lezioni_pomeridiane: 'Niente lezioni pomeridiane',
}

/**
 * Variazioni del giorno (cambi aula, entrate posticipate, uscite anticipate) applicate alle singole ore.
 * Per entrate e uscite `ore` elenca le sole ore annullate: un'entrata alle 15:20 salta la 8ª ma non la
 * mattina, un'uscita alle 11:45 salta il resto della mattina ma non il pomeriggio.
 */
function applyChanges(lessons, changes) {
	return lessons.map((lesson) => {
		let roomChange = null
		let cancelled = null
		for (const change of changes) {
			if (lesson.ora == null) continue
			const hours = change.ore ?? []
			// i cambi aula delle risposte più vecchie hanno solo `ora`
			const roomHours = hours.length ? hours : [change.ora]
			if (change.tipo === 'cambio_aula' && change.nuova_aula && roomHours.includes(lesson.ora)) roomChange = change.nuova_aula
			if (CANCEL_LABELS[change.tipo] && hours.includes(lesson.ora)) cancelled = CANCEL_LABELS[change.tipo]
		}
		return { ...lesson, roomChange, cancelled }
	})
}

function sameBlock(first, second) {
	return first.materia === second.materia
		&& first.aula === second.aula
		&& first.roomChange === second.roomChange
		&& first.cancelled === second.cancelled
		&& first.docenti.join('|') === second.docenti.join('|')
}

/**
 * Lezioni del giorno pronte da mostrare: variazioni applicate e ore consecutive
 * della stessa materia unite in un blocco (es. 4ª–5ª ora di Informatica).
 */
export function buildDayLessons(schedule, date, changes = []) {
	const key = dateKey(date)
	const todayChanges = changes.filter((change) => !change.data || change.data === key)
	const lessons = applyChanges(lessonsOfDay(schedule, date), todayChanges)
	const blocks = []
	for (const lesson of lessons) {
		const previous = blocks.at(-1)
		if (previous && sameBlock(previous, lesson)) {
			previous.fine = lesson.fine
			previous.ore.push(lesson.ora)
			continue
		}
		blocks.push({ ...lesson, ore: [lesson.ora], id: `${key}-${lesson.inizio}` })
	}
	return blocks.map((block) => ({
		...block,
		teachers: realTeachers(block.docenti),
		room: block.roomChange ?? block.aula ?? null,
		date: key,
	}))
}

export function periodLabel(lesson) {
	const hours = (lesson.ore ?? []).filter((hour) => hour != null)
	if (!hours.length) return ''
	return hours.length === 1 ? `${hours[0]}ª ora` : `${hours[0]}ª–${hours.at(-1)}ª ora`
}

/** done | current | upcoming, in base all'ora attuale (solo per il giorno di oggi). */
export function lessonStatus(lesson, now, isToday) {
	if (!isToday) return 'upcoming'
	const start = minutesOf(lesson.inizio)
	const end = minutesOf(lesson.fine)
	if (end != null && now >= end) return 'done'
	if (start != null && now >= start) return 'current'
	return 'upcoming'
}

/**
 * Stato della giornata per la card "Prossima lezione":
 * lezione in corso, prossima lezione (con eventuale intervallo) oppure giornata finita.
 */
export function dayProgress(lessons, now) {
	const active = lessons.filter((lesson) => !lesson.cancelled)
	const current = active.find((lesson) => minutesOf(lesson.inizio) <= now && now < minutesOf(lesson.fine))
	if (current) {
		const start = minutesOf(current.inizio)
		const end = minutesOf(current.fine)
		return { mode: 'current', lesson: current, remaining: end - now, progress: (now - start) / (end - start) }
	}
	const nextIndex = active.findIndex((lesson) => minutesOf(lesson.inizio) > now)
	if (nextIndex >= 0) {
		const next = active[nextIndex]
		const start = minutesOf(next.inizio)
		const previous = active[nextIndex - 1]
		const gapStart = previous ? minutesOf(previous.fine) : Math.min(now, start - 30)
		const span = Math.max(1, start - gapStart)
		return {
			mode: previous ? 'break' : 'before',
			lesson: next,
			remaining: start - now,
			progress: Math.min(1, Math.max(0, (now - gapStart) / span)),
		}
	}
	return { mode: active.length ? 'finished' : 'empty', lesson: null, remaining: 0, progress: 1 }
}

// parole comuni a molte materie: da sole non bastano a dire che due nomi indicano la stessa materia
const GENERIC_WORDS = new Set(['lingua', 'letteratura', 'scienze', 'sperimentali', 'tecnologie', 'tecnol', 'discipline', 'educazione', 'laboratorio', 'storia'])

/** Gli eventi dell'agenda che riguardano la materia della lezione (es. verifica di Fisica). */
export function subjectMatches(lessonSubject, eventSubject) {
	const lesson = normalizeText(lessonSubject)
	const event = normalizeText(eventSubject)
	if (!lesson || !event) return false
	if (lesson === event || lesson.includes(event) || event.includes(lesson)) return true
	// "Scienze sperimentali (FISICA)" <-> "FISICA", "Lingua e letteratura italiana" <-> "ITALIANO"
	const meaningful = (text) => text.split(' ').filter((word) => word.length > 4 && !GENERIC_WORDS.has(word))
	const lessonWords = meaningful(lesson)
	const eventWords = meaningful(event)
	return lessonWords.some((word) => eventWords.some((other) => word.slice(0, 5) === other.slice(0, 5)))
}

// parole che non dicono nulla della materia ("di", "e", "ed" sono già scartate perché corte)
const STOP_WORDS = new Set(['del', 'della', 'delle', 'dei', 'degli', 'dell', 'per', 'con', 'tra'])

/** Quanto due parole indicano la stessa cosa: 1 uguali, 0.75 abbreviate ("prog." / "progettazione") o con la stessa radice. */
function wordSimilarity(a, b) {
	if (a === b) return 1
	const [short, long] = a.length <= b.length ? [a, b] : [b, a]
	if (long.startsWith(short) || (short.length >= 5 && short.slice(0, 5) === long.slice(0, 5))) return 0.75
	return 0
}

/**
 * Quanto due nomi indicano la stessa materia: 0 se subjectMatches li tiene distinti, 3 se uguali, altrimenti
 * fino a 1, di più quante più parole hanno in comune da entrambe le parti. Serve a scegliere tra materie simili:
 * "TECNOLOGIE E PROGETTAZIONE DI SISTEMI INFORMATICI…" e "GESTIONE PROGETTO…" si somigliano (progettazione,
 * progetto) ma "Tec. Prog. Sistemi Inf." dell'orario è molto più vicino alla prima.
 * Che un nome sia dentro l'altro non conta di più: "Storia" è dentro "Disegno e storia dell'arte".
 */
export function subjectScore(first, second) {
	if (!subjectMatches(first, second)) return 0
	const a = normalizeText(first)
	const b = normalizeText(second)
	if (a === b) return 3
	const words = (text) => text.split(' ').filter((word) => word.length >= 3 && !STOP_WORDS.has(word))
	const aWords = words(a)
	const bWords = words(b)
	// quota delle parole di `from` che si ritrovano in `to`
	const coverage = (from, to) => (from.length
		? from.reduce((sum, word) => sum + Math.max(0, ...to.map((other) => wordSimilarity(word, other))), 0) / from.length
		: 0)
	// un minimo anche se le parole non combaciano ("fisica" dentro "geofisica"): per subjectMatches si somigliano
	return Math.max(0.01, (coverage(aWords, bWords) + coverage(bWords, aWords)) / 2)
}
