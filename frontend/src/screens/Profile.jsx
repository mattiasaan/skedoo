import { useMemo, useState } from 'react'
import { MaterialCard } from '../components/Files.jsx'
import { Icon } from '../components/Icon.jsx'
import { ErrorMessage, LinkButton, SectionHeading, Skeleton, StateMessage } from '../components/ui.jsx'
import { useApp } from '../lib/appContext.js'
import { useDidactics, useRecentAbsences } from '../lib/data.js'
import { flattenMaterials, materialDetails } from '../lib/didactics.js'
import { enablePush, pushSupport } from '../lib/push.js'
import { classLabel, dateKey, formatDateTime, schoolDisplayName, schoolYear, titleCase } from '../lib/format.js'
import { accountTypeLabel, readJson, writeJson } from '../lib/session.js'
import { readAccent, setAccent } from '../lib/theme.js'
import { useToast } from '../lib/toast.js'
import { clearApiCache } from '../lib/useApi.js'

const PREVIEW_MATERIALS = 3

/** Nome breve dell'altro account per i pulsanti: "genitore", "studente" o il nome. */
function otherLabel(other) {
	return other?.tipo ?? (titleCase(other?.nome?.split(' ')[0] ?? '') || other?.id || 'altro account')
}

function ProfileCard() {
	const { user, classId, otherAccount, onSwitchAccount } = useApp()
	// ultimi 30 giorni: un'assenza va giustificata entro 5 giorni di scuola dal rientro, quindi bastano
	const absences = useRecentAbsences()
	const pending = absences.data?.riepilogo?.da_giustificare ?? 0
	const school = user?.scuola
	const schoolLine = [
		school ? `${schoolDisplayName(school)}${school.provincia ? ` (${school.provincia})` : ''}` : null,
		classId ? classLabel(classId).replace(/ª /, 'ª Sezione ') : null,
	].filter(Boolean).join(' • ')

	return (
		<article className="card profile-card">
			<div className="profile-card__head">
				<div className="profile-card__identity">
					<h1 id="profile-heading">{titleCase([user?.nome, user?.cognome].filter(Boolean).join(' ')) || 'Studente'}</h1>
					{schoolLine && <p className="profile-card__school">{schoolLine}</p>}
				</div>
				{otherAccount && onSwitchAccount ? (
					<button className="profile-card__linked profile-card__switch" onClick={onSwitchAccount} type="button">
						<Icon name="swap" size={14} />
						<span className="visually-hidden">Passa all'account </span>{titleCase(otherLabel(otherAccount))}
					</button>
				) : (
					<span className="profile-card__linked" title="Account collegato a Spaggiari ClasseViva">
						<span className="status-dot" aria-hidden="true" />ClasseViva
					</span>
				)}
			</div>
			<div className="profile-card__meta">
				{accountTypeLabel(user) && (
					<>
						<span>{accountTypeLabel(user)}</span>
						<i aria-hidden="true">•</i>
					</>
				)}
				<span>Cod. CV: <strong>{user?.id ?? '—'}</strong></span>
				<i aria-hidden="true">•</i>
				<span>A.S. {schoolYear()}</span>
				<i aria-hidden="true">•</i>
				{absences.data
					? <span className={pending ? 'tone-text--amber' : 'tone-text--good'}><span className="status-dot" aria-hidden="true" />{pending ? `${pending} da giustificare` : 'Stato Regolare'}</span>
					: <span>Stato in verifica</span>}
			</div>
		</article>
	)
}

function AttendanceSection() {
	const { navigate } = useApp()
	const absences = useRecentAbsences()
	const events = absences.data?.eventi ?? []
	const summary = absences.data?.riepilogo
	const byType = (type) => events.filter((event) => event.tipo === type)
	const absent = byType('assenza')
	const justified = absent.filter((event) => event.giustificata).length
	const exitsPending = byType('uscita').filter((event) => !event.giustificata).length
	const latePending = byType('ritardo').filter((event) => !event.giustificata).length

	return (
		<section className="profile-section" aria-labelledby="attendance-heading">
			<SectionHeading aside={<LinkButton onClick={() => navigate('profilo/assenze')}>Dettagli</LinkButton>} icon="pulse" id="attendance-heading" title="Presenze & Assenze" />
			{absences.loading && <Skeleton height={130} lines={1} />}
			{absences.error && !absences.data && <ErrorMessage error={absences.error} onRetry={absences.reload} title="Presenze non disponibili" />}
			{summary && (
				<div className="attendance-grid">
					<article className="attendance-card">
						<div><span>Assenze</span><Icon name="calendar" size={16} /></div>
						<p><strong>{summary.assenze}</strong> gg</p>
						<small className={absent.length - justified ? 'attendance-card__tag attendance-card__tag--amber' : 'attendance-card__tag'}>
							{justified} giustif. • {absent.length - justified} da giust.
						</small>
					</article>
					<article className="attendance-card">
						<div><span>Ritardi</span><Icon name="clock" size={16} /></div>
						<p><strong>{summary.ritardi}</strong> {summary.ritardi === 1 ? 'volta' : 'volte'}</p>
						<small className={latePending ? 'attendance-card__tag attendance-card__tag--amber' : 'attendance-card__tag'}>
							{latePending ? `${latePending} da giustificare` : 'Entrate posticipate'}
						</small>
					</article>
					<article className="attendance-card">
						<div><span>Uscite</span><Icon name="logout" size={16} /></div>
						<p><strong>{summary.uscite}</strong> {summary.uscite === 1 ? 'volta' : 'volte'}</p>
						<small className={exitsPending ? 'attendance-card__tag attendance-card__tag--amber' : 'attendance-card__tag attendance-card__tag--blue'}>
							{exitsPending ? `${exitsPending} da giustificare` : 'Uscite anticipate'}
						</small>
					</article>
				</div>
			)}
			{summary && <p className="card-hint">Ultimi 30 giorni. Tutto l'anno è in Dettagli.</p>}
		</section>
	)
}

function MaterialsSection() {
	const { navigate } = useApp()
	const didactics = useDidactics()
	const materials = useMemo(() => flattenMaterials(didactics.data), [didactics.data])
	const visible = materials.slice(0, PREVIEW_MATERIALS)

	return (
		<section className="profile-section" aria-labelledby="materials-heading">
			<SectionHeading
				aside={materials.length > PREVIEW_MATERIALS && (
					<LinkButton onClick={() => navigate('profilo/materiali')}>Vedi tutti ({materials.length})</LinkButton>
				)}
				icon="book"
				id="materials-heading"
				title="Didattica & Materiali Condivisi"
			/>
			{didactics.loading && <Skeleton height={68} lines={3} />}
			{didactics.error && !didactics.data && <ErrorMessage error={didactics.error} onRetry={didactics.reload} title="Materiali non disponibili" />}
			{didactics.data && (materials.length ? (
				<ul className="material-list">
					{visible.map((material) => <MaterialCard details={materialDetails(material)} key={material.key} material={material} />)}
				</ul>
			) : (
				<StateMessage icon="book" text="I docenti non hanno ancora condiviso materiali." title="Nessun materiale" />
			))}
		</section>
	)
}

/** Secondo account: si aggiunge una volta, poi si passa dall'uno all'altro senza password. */
function AccountRow() {
	const { user, otherAccount, onSwitchAccount, onAddAccount } = useApp()
	if (otherAccount && onSwitchAccount) {
		return (
			<button className="settings-row" onClick={onSwitchAccount} type="button">
				<span className="settings-row__icon"><Icon name="swap" size={18} /></span>
				<span className="settings-row__copy">
					<strong>Passa all'account {otherLabel(otherAccount)}</strong>
					<small>Cod. CV {otherAccount.id} • senza rifare il login</small>
				</span>
				<Icon className="settings-row__chevron" name="chevron" size={18} />
			</button>
		)
	}
	const target = user?.tipo === 'studente' ? 'genitore' : user?.tipo === 'genitore' ? 'studente' : null
	return (
		<button className="settings-row" onClick={onAddAccount} type="button">
			<span className="settings-row__icon"><Icon name="users" size={18} /></span>
			<span className="settings-row__copy">
				<strong>{target ? `Aggiungi account ${target}` : 'Aggiungi un secondo account'}</strong>
				<small>Passa da un account all'altro senza rifare il login</small>
			</span>
			<Icon className="settings-row__chevron" name="chevron" size={18} />
		</button>
	)
}

const PUSH_HINTS = {
	ok: "Avvisa delle variazioni d'orario della tua classe anche ad app chiusa (mai tra le 22 e le 6:30)",
	denied: 'Notifiche bloccate: riattivale dalle impostazioni del browser per questo sito',
	'needs-install': "Su iPhone e iPad: Condividi → Aggiungi alla schermata Home, poi apri Skedoo dall'icona",
	unsupported: 'Questo browser non supporta le notifiche push',
}

function pushErrorMessage(error) {
	if (error?.code === 'denied') return 'Permesso negato: le notifiche restano spente'
	if (error?.code === 'push_disabled') return 'Le notifiche push non sono ancora attive sul server'
	return error?.message || 'Non è stato possibile attivare le notifiche, riprova'
}

/** Notifiche push del dispositivo: il permesso si chiede solo qui, dopo il clic. */
function PushRow() {
	const { classId, pushOn, setPushOn } = useApp()
	const toast = useToast()
	const [busy, setBusy] = useState(false)
	const support = pushSupport()
	const available = support === 'ok'

	async function toggle(value) {
		if (!value) {
			setPushOn(false) // la disiscrizione la fa DashboardShell (syncPush)
			toast('Notifiche push disattivate su questo dispositivo', { tone: 'info' })
			return
		}
		setBusy(true)
		try {
			await enablePush(classId)
			setPushOn(true)
			toast(`Notifiche attive: ti avvisiamo quando cambia l'orario della ${classLabel(classId)}`)
		} catch (error) {
			toast(pushErrorMessage(error), { tone: 'error' })
		} finally {
			setBusy(false)
		}
	}

	return (
		<label className={`settings-row${available ? '' : ' settings-row--disabled'}`}>
			<span className="settings-row__icon settings-row__icon--plain"><Icon name="bell" size={19} /></span>
			<span className="settings-row__copy">
				<strong>Notifiche Push su Questo Dispositivo</strong>
				<small>{PUSH_HINTS[support]}</small>
			</span>
			<input
				checked={available && pushOn}
				className="switch__input"
				disabled={!available || busy}
				onChange={(event) => toggle(event.target.checked)}
				type="checkbox"
			/>
			<span className="switch" aria-hidden="true"><span /></span>
		</label>
	)
}

function SettingsSection() {
	const { isGalilei, classId, onChangeClass, alertsOn, setAlertsOn } = useApp()
	const toast = useToast()
	const [lastSync, setLastSync] = useState(() => readJson('last-sync', null))
	const [accent, setAccentState] = useState(readAccent)

	function toggleAlerts(value) {
		setAlertsOn(value)
		toast(value ? 'Avvisi attivati' : 'Avvisi disattivati: la campanella non mostrerà il contatore', { tone: 'info' })
	}

	function syncNow() {
		const date = new Date()
		const now = `${dateKey(date)}T${date.toTimeString().slice(0, 5)}`
		// svuotando la cache ogni schermata richiede di nuovo i dati quando viene mostrata
		clearApiCache()
		setLastSync(now)
		writeJson('last-sync', now)
		toast('Dati in aggiornamento da ClasseViva')
	}

	function chooseAccent(value) {
		setAccentState(value)
		setAccent(value)
	}

	const syncLabel = lastSync ? `Ultimo sync: ${formatDateTime(lastSync)}` : 'Aggiorna voti, agenda, assenze e bacheca'

	return (
		<section className="profile-section" aria-labelledby="settings-heading">
			<SectionHeading icon="gear" id="settings-heading" title="Impostazioni & Notifiche" />
			<div className="settings-card">
				<AccountRow />
				<label className="settings-row">
					<span className="settings-row__icon settings-row__icon--plain"><Icon name="swap" size={19} /></span>
					<span className="settings-row__copy">
						<strong>Avvisi su cambi d'orario e supplenze</strong>
						<small>Mostra il badge delle notifiche quando cambia l'orario o arriva una circolare</small>
					</span>
					<input checked={alertsOn} className="switch__input" onChange={(event) => toggleAlerts(event.target.checked)} type="checkbox" />
					<span className="switch" aria-hidden="true"><span /></span>
				</label>
				{isGalilei && <PushRow />}
				<div className="settings-row settings-row--static">
					<span className="settings-row__icon"><Icon name="palette" size={18} /></span>
					<span className="settings-row__copy">
						<strong>Colore dell'app</strong>
						<small>Cambia il colore di pulsanti ed evidenziazioni</small>
					</span>
					<div aria-label="Colore dell'app" className="accent-picker" role="radiogroup">
						{[['blue', 'Blu'], ['green', 'Verde']].map(([value, label]) => (
							<button
								aria-checked={accent === value}
								className={`accent-picker__option accent-picker__option--${value}`}
								key={value}
								onClick={() => chooseAccent(value)}
								role="radio"
								type="button"
							>
								<span aria-hidden="true" className="accent-picker__swatch" />
								{label}
							</button>
						))}
					</div>
				</div>
				{isGalilei && (
					<button className="settings-row" onClick={onChangeClass} type="button">
						<span className="settings-row__icon"><Icon name="users" size={18} /></span>
						<span className="settings-row__copy">
							<strong>Classe: {classLabel(classId)}</strong>
							<small>Cambia la classe usata per orario e variazioni</small>
						</span>
						<Icon className="settings-row__chevron" name="chevron" size={18} />
					</button>
				)}
				<button className="settings-row" onClick={syncNow} type="button">
					<span className="settings-row__icon"><Icon name="refresh" size={18} /></span>
					<span className="settings-row__copy">
						<strong>Sincronizza Dati ClasseViva Ora</strong>
						<small>{syncLabel}</small>
					</span>
					<Icon className="settings-row__chevron" name="chevron" size={18} />
				</button>
			</div>
		</section>
	)
}

function Profile() {
	const { openDetail } = useApp()

	return (
		<div className="page page--profile" aria-labelledby="profile-heading">
			<div className="profile-layout">
				<div className="profile-layout__main">
					<ProfileCard />
					<AttendanceSection />
				</div>
				<div className="profile-layout__side">
					<MaterialsSection />
					<SettingsSection />
					<button className="logout-button" onClick={() => openDetail({ type: 'logout' })} type="button">
						<Icon name="logout" size={18} />
						Logout dal Profilo
					</button>
					<nav className="profile-legal" aria-label="Documenti legali">
						<a href="#privacy">Privacy</a>
						<span aria-hidden="true">•</span>
						<a href="#cookie">Cookie</a>
						<span aria-hidden="true">•</span>
						<a href="#termini">Termini di servizio</a>
					</nav>
				</div>
			</div>
		</div>
	)
}

export default Profile
