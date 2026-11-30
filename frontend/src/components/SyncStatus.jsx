import { dataAgeLabel } from '../lib/format.js'
import { retryApi, useApiStatus } from '../lib/useApi.js'
import { Icon } from './Icon.jsx'

/**
 * Stato dei dati nella barra in alto. "Aggiornamento…" mentre al posto dei dati salvati sul dispositivo arrivano
 * quelli nuovi; "Dati delle 14:32" quando il server non risponde e restano visibili quelli di prima (toccandolo si
 * riprova). `idle`: cosa mostrare quando è tutto aggiornato (niente, o il badge "Sincronizzato" della Home).
 */
export function SyncStatus({ idle = null }) {
	const { syncing, failedSince } = useApiStatus()

	if (failedSince != null) {
		const label = dataAgeLabel(failedSince)
		return (
			<button
				aria-label={`Dati non aggiornati, ${label}. Tocca per riprovare`}
				className="badge badge--pill badge--amber sync-status"
				onClick={retryApi}
				type="button"
			>
				<Icon name="refresh" size={12} strokeWidth={2.2} />
				Dati {label}
			</button>
		)
	}

	if (syncing) {
		return (
			<span className="badge badge--pill sync-status sync-status--syncing">
				<span aria-hidden="true" className="sync-status__dot" />
				Aggiornamento…
			</span>
		)
	}

	return idle
}
