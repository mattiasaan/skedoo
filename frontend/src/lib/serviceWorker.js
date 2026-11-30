// Il service worker (public/sw.js) tiene in copia i file dell'app, così si apre senza riscaricarli, e mostra le
// notifiche push (push.js).

export const SW_URL = 'sw.js' // relativo alla pagina: funziona anche sotto un percorso (GitHub Pages)

/** Solo nella build: in sviluppo la copia dei file non c'è (Vite li serve sempre nuovi). */
export function registerServiceWorker() {
	if (!import.meta.env.PROD || !('serviceWorker' in navigator)) return
	// dopo il caricamento della pagina: i file da copiare non rubano rete all'avvio
	const register = () => navigator.serviceWorker.register(SW_URL, { scope: './' }).catch(() => {})
	if (document.readyState === 'complete') register()
	else window.addEventListener('load', register, { once: true })
}
