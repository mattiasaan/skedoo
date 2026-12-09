# Dashboard degli utenti

Una pagina con quanti usano Skedoo: **collegati adesso**, **nuovi** e **ricorrenti** di oggi, attivi negli ultimi 7 e
30 giorni, e il grafico degli ultimi 30 giorni. Si apre solo dalla tua tailnet di Tailscale.

```
 browser (tailnet) ──HTTPS──> tailscale serve ──> 127.0.0.1:8787  dashboard.py (sul Pi, fuori da Docker)
                                                        │  Authorization: Bearer STATS_TOKEN
                                                        ▼
                                                 127.0.0.1:8000   api  GET /internal/stats
```

## Cosa conta

| Numero | Significato |
|---|---|
| Collegati adesso | Utenti distinti con almeno una richiesta all'API negli ultimi 5 minuti (anche 15 minuti e 1 ora) |
| Nuovi | Utenti che hanno usato Skedoo per la prima volta quel giorno (primo login) |
| Ricorrenti | Utenti che hanno usato Skedoo quel giorno ed erano già stati visti in un giorno precedente |
| Attivi in 7 / 30 giorni | Utenti distinti con almeno un utilizzo nel periodo |
| Utenti totali | Utenti visti negli ultimi `USAGE_RETENTION_DAYS` giorni (default 365) |
| Sessioni aperte | Sessioni in memoria nell'API (restano fino a 7 giorni di inattività, quindi molte più dei collegati) |

"Usare" vuol dire fare login o aprire l'app con una sessione valida: chi resta collegato per settimane senza rifare il
login conta come ricorrente ogni giorno in cui apre l'app.

Cosa resta nel database (tabelle `usage_users` e `usage_days`, vedi `backend/docs/db-schema.md`): per ogni utente un
HMAC dello username con `JWT_SECRET` e i giorni del primo e dell'ultimo utilizzo; per ogni giorno due numeri. Niente
username, ore, IP o pagine aperte. Lo pseudonimo si cancella dopo `USAGE_RETENTION_DAYS` giorni di inattività.
Senza `STATS_TOKEN` l'API non raccoglie niente.

Attenzione: se cambi `JWT_SECRET` cambiano anche gli pseudonimi, e tutti risulteranno "nuovi" una volta.

## Installazione (sul Pi del backend)

1. **Token e riavvio dell'API.** `init-env.sh` aggiunge `STATS_TOKEN` a un `.env` che non ce l'ha. Il riavvio fa
   rifare il login a tutti: fallo la sera.

   ```bash
   cd ~/skedoo/deploy
   git pull
   sh init-env.sh                       # "STATS_TOKEN generato"
   docker compose up -d --build         # l'API crea da sola le tabelle nuove
   python3 stats/dashboard.py --once    # prova: stampa i numeri
   ```

2. **Servizio** (si riavvia da solo, anche dopo un reboot del Pi):

   ```bash
   mkdir -p ~/.config/systemd/user
   cp ~/skedoo/deploy/stats/skedoo-stats.service ~/.config/systemd/user/
   systemctl --user daemon-reload
   systemctl --user enable --now skedoo-stats
   sudo loginctl enable-linger $USER    # parte all'avvio del Pi, senza bisogno di un accesso SSH
   curl -s http://127.0.0.1:8787/data | head -c 200
   ```

   Il servizio si aspetta il repository in `~/skedoo`: altrimenti cambia il percorso in `ExecStart`.

3. **Tailscale** (se il Pi non è già nella tailnet: `curl -fsSL https://tailscale.com/install.sh | sh` e
   `sudo tailscale up`):

   ```bash
   sudo tailscale serve --bg 8787
   tailscale serve status               # mostra l'indirizzo, es. https://raspberrypi.tuo-tailnet.ts.net/
   ```

   `tailscale serve` (non `funnel`) pubblica la pagina **solo** ai dispositivi della tua tailnet, in HTTPS. Al primo
   uso Tailscale può chiedere di attivare HTTPS per la tailnet dalla console di amministrazione: segui il link che
   stampa. Se la porta 443 del Pi in Tailscale serve già ad altro, usa un'altra porta:
   `sudo tailscale serve --bg --https=8443 8787`. Per toglierla: `sudo tailscale serve --https=443 off`.

## Problemi

| Sintomo | Causa |
|---|---|
| `STATS_TOKEN mancante` | Esegui `sh init-env.sh` in `deploy/` |
| `L'API ha risposto 404` | L'API non ha il token: riavviala dopo averlo aggiunto (`docker compose up -d`) |
| `API non raggiungibile` | L'API è ferma (`docker compose ps`) o `API_PORT` in `.env` è diversa |
| `L'API ha risposto 400` | `ALLOWED_HOSTS`/`API_DOMAIN` in `.env` non corrispondono a quelli dell'API |
| Tutti zero ma l'app è usata | `DATABASE_URL` mancante nell'API (col compose c'è sempre) |

Log del servizio: `journalctl --user -u skedoo-stats -n 50`.

`/internal/stats` risponde 404 senza il token giusto e a ogni richiesta che passa da Caddy o da Cloudflare Tunnel
(hanno `X-Forwarded-For`/`CF-Connecting-IP`): da internet non si vede nemmeno che esiste.
