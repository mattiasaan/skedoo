# Comandi utili per il debug

Tutti i comandi vanno lanciati **sul Raspberry, dalla cartella `~/skedoo/deploy`**. Installazione e configurazione
sono in [README.md](README.md).

## Stato generale

```bash
docker compose ps                     # container accesi: api e ocr-gemini devono essere "healthy"
docker stats --no-stream              # CPU e memoria di ogni container
docker system df                      # spazio occupato da immagini, volumi e cache di Docker
df -h /                               # spazio libero sulla scheda SD / sul disco
vcgencmd measure_temp                 # temperatura del Pi (sopra 80 °C rallenta da solo)
```

## Log

`-f` segue il log dal vivo (si esce con Ctrl+C), `--tail 100` mostra le ultime 100 righe e `--since 1h` l'ultima ora.

```bash
docker compose logs -f api                  # API: richieste, errori, notifiche push
docker compose logs -f worker               # bacheca ClasseViva -> OCR -> variazioni
docker compose logs -f ocr-gemini           # OCR con Gemini (profilo ocr-gemini)
docker compose logs -f db                   # PostgreSQL
docker compose logs -f caddy                # HTTPS (profilo https)
docker compose logs -f cloudflared          # Cloudflare Tunnel (profilo tunnel)

docker compose logs --since 1h api worker   # più servizi insieme, ultima ora
docker compose logs --tail 200 api | grep -iE "error|warning|exception"   # solo i problemi
```

## API

```bash
curl -s -H "Host: $(grep ^API_DOMAIN .env | cut -d= -f2)" http://127.0.0.1:8000/health   # {"status":"ok"} dal Pi
curl -s https://$(grep ^API_DOMAIN .env | cut -d= -f2)/health                            # {"status":"ok"} da internet
docker compose restart api                  # riavvio (le sessioni sono in memoria: gli utenti rifanno il login)
```

## Richieste a ClasseViva

Tutte le richieste a ClasseViva partono dall'IP di questo Pi, per tutti gli utenti, e ClasseViva è dietro Akamai
(anti-bot). L'API ha dei limiti propri e, ogni 5 minuti, scrive una riga con quello che è successo (nessun dato
personale). Spiegazione completa: [ARCHITETTURA.md, §6](../backend/docs/ARCHITETTURA.md#limiti-verso-classeviva-upstreampy).

```bash
docker compose logs --since 2h api | grep "ClasseViva"     # le righe dei contatori, pause e blocchi
docker compose logs --since 24h api | grep -E "BLOCCATO|429|non risponde"   # solo i problemi
```

Una riga tipica: `ClasseViva: 4xx=2 cache_mancante=40 cache_usata=95 login=12 ok=118 richieste=120`.

| Voce | Cosa conta (negli ultimi 5 minuti) |
|---|---|
| `richieste` | richieste HTTP partite verso ClasseViva (un login ne fa 3) |
| `login` | login iniziati |
| `ok`, `4xx`, `5xx` | esito delle risposte (`4xx` comprende le sessioni scadute, normali) |
| `429`, `bloccate` | ClasseViva ci limita / Akamai ci blocca: l'API si mette in pausa da sola |
| `errori_rete` | timeout e connessioni fallite |
| `rifiutate` | richieste non partite: pausa in corso oppure oltre i limiti (gli utenti ricevono `503`) |
| `sessioni_lunghe_ok` | chiamate fatte con una sessione di più di 90 minuti: ognuna è un login risparmiato (o più) |
| `sessioni_scadute` | sessioni che ClasseViva aveva già chiuso: si è rifatto il login e riprovato una volta |
| `cache_usata`, `cache_vecchia`, `cache_mancante` | risposte dalla cache, dalla copia vecchia (ClasseViva non rispondeva), da ClasseViva |
| `voti_invariati`, `voti_cambiati` | con l'overview attivo: voti dell'anno dalla cache perché l'overview non vede cambiamenti / richiesti di nuovo perché li vede |

Se compare `in pausa ancora N s (...)` l'API non sta chiamando ClasseViva: le app mostrano i dati in cache o
"ClasseViva non risponde". La pausa finisce da sola.

**Se compare "ClasseViva BLOCCATO"** (Akamai rifiuta l'IP del Pi):

1. riavviare l'API non aiuta: la pausa riparte da capo e tutti rifanno il login;
2. per vedere se il sito risponde dal Pi: `curl -s -o /dev/null -w "%{http_code}\n" -A "Mozilla/5.0" https://web.spaggiari.eu/home/app/default/login.php`
   (curl può essere respinto anche quando l'API funziona: fa fede soprattutto la riga dei contatori);
3. se il blocco si ripete, si abbassano `UPSTREAM_RATE_PER_SECOND` e `UPSTREAM_LOGINS_PER_MINUTE` in `.env` e si applica
   con `docker compose up -d`, la sera, quando nessuno usa l'app.

Se invece `rifiutate` cresce senza 429 né blocchi, i limiti sono troppo stretti per il traffico e vanno alzati poco alla volta.

**Durata delle sessioni ClasseViva.** Ogni volta che ClasseViva aveva già chiuso una sessione il log dice dopo quanto:

```bash
docker compose logs --since 7d api | grep "chiusa da ClasseViva dopo" | grep -o "dopo [0-9]* minuti" | sort | uniq -c | sort -k2 -n
```

- quasi nessuna riga e tanti `sessioni_lunghe_ok`: le sessioni durano più di `CLASSEVIVA_SESSION_MAX_MINUTES`, che si
  può alzare (per esempio a 480);
- tante righe "tenuta oltre i 90 della libreria" con pochi minuti in più di 90: le sessioni durano poco, e ogni
  tentativo a vuoto costa una richiesta: meglio `CLASSEVIVA_SESSION_MAX_MINUTES=90` (come la libreria).

### Overview (agenda, lezioni, voti e assenze recenti in una richiesta)

`CLASSEVIVA_OVERVIEW=true` fa leggere con una richiesta sola, dagli ultimi 30 giorni ai prossimi 30: l'agenda (Home,
Compiti, materia e i giorni passati dell'Agenda), le lezioni di oggi e le assenze degli ultimi 30 giorni (Profilo e
Home). Serve anche a capire se ci sono voti nuovi: finché non ce ne sono, la pagina Voti non richiede la lista
dell'anno (al massimo ogni 6 ore sì). È spento finché non si verifica, con un account vero, che l'overview di ClasseViva
contenga le stesse voci. La verifica si fa sul computer di sviluppo, dalla cartella `backend`:

```bash
python -m scripts.check_overview --username S1234567X     # chiede la password; stampa solo conteggi e id
```

Se dice "Tutto uguale" in più giorni di scuola (meglio nel pomeriggio, con compiti in agenda e lezioni firmate), si
attiva con `CLASSEVIVA_OVERVIEW=true` in `.env` e `docker compose up -d`, la sera. Se in produzione l'overview risponde
in modo inatteso, il log dice "Overview di ClasseViva non utilizzabile" e per un'ora si torna alle richieste separate.
Se `voti_cambiati` è sempre vicino a `voti_invariati` (o più alto), l'overview scrive qualche campo dei voti in modo
diverso dalla lista: lo script, rilanciato, dice quale.

## Notifiche push

```bash
# sono attive? deve comparire "notifiche push attive: controllo ogni 60s"
docker compose logs api | grep -i push

# notifiche consegnate e problemi dei servizi push
docker compose logs --since 24h api | grep -iE "notifiche push|servizio push|invio push"

# classi con dispositivi iscritti
docker compose exec api python -m scripts.send_test_push --elenco

# notifica di prova all'ultimo dispositivo iscritto della classe (di solito quello di chi fa la prova)
docker compose exec api python -m scripts.send_test_push 5J
# ... a tutti i dispositivi della classe, con un testo a scelta
docker compose exec api python -m scripts.send_test_push 5J --tutti --testo "Prova delle notifiche"
```

Esito della notifica di prova:

| Messaggio | Significato |
|---|---|
| `consegnata al servizio push` | Partita: se non arriva, il problema è nelle impostazioni di notifica del telefono o nel "Non disturbare" |
| `iscrizione scaduta (404/410)` | Il dispositivo ha revocato l'iscrizione: va riattivato l'interruttore nel Profilo |
| `403` | Chiavi VAPID cambiate dopo l'iscrizione: va spento e riacceso l'interruttore nel Profilo |
| `Notifiche push spente` | Mancano `VAPID_PUBLIC_KEY` / `VAPID_PRIVATE_KEY` nel `.env`: `./init-env.sh`, poi `docker compose up -d` |

```bash
# le chiavi ci sono? (deve dare 2; non stampa le chiavi)
grep -cE "^VAPID_P(UBLIC|RIVATE)_KEY=.+" .env

# iscrizioni e variazioni già notificate, direttamente nel database
docker compose exec db psql -U skedoo -c "select id, class_id, created_at, last_sent_at from push_subscriptions order by created_at desc;"
docker compose exec db psql -U skedoo -c "select class_id, data, sent_at from push_sent order by sent_at desc limit 20;"

# far ripartire le notifiche di una classe (al prossimo giro, entro 60 s, rimanda le variazioni di oggi e dei giorni futuri)
docker compose exec db psql -U skedoo -c "delete from push_sent where class_id = '5J';"
```

Tra `PUSH_QUIET_START` e `PUSH_QUIET_END` (default 22:00-06:30) le variazioni vere non partono; la notifica di prova sì.

## Bacheca, OCR e variazioni

Il worker gira all'avvio e poi ogni `BACHECA_FETCH_INTERVAL_SECONDS` (15 minuti di default).

```bash
docker compose restart worker               # giro subito (scarica la bacheca e rilegge i cartelloni nuovi)

# variazioni lette dall'OCR (il file che usano /changes e le notifiche)
docker compose exec api python -m json.tool /app/data/dati-bacheca/data.json | less

# variazioni di una classe, come le vede l'app
docker compose exec api python -c "from app.changes import build_changes; [print(c.data, c.tipo, c.testo, c.orario or '') for c in build_changes('5J')]"

# l'OCR è raggiungibile dal worker? (stato e token)
docker compose exec worker python -c "import os,urllib.request as u; print(u.urlopen(os.environ['OCR_URL']+'/health').read())"
curl -s http://127.0.0.1:8090/health        # dal Pi dell'OCR: {"status":"ok"} ("starting" finché la chiave Gemini non è verificata)

# cartelloni già letti (cache dell'OCR): cancellandola, al prossimo giro vengono riletti tutti
docker compose exec worker ls /app/data/bacheca_fetch/ocr
docker compose exec worker sh -c 'rm -f /app/data/bacheca_fetch/ocr/*.json' && docker compose restart worker
```

Con Gemini ogni cartellone riletto costa una richiesta della quota gratuita: la cache va svuotata solo se serve.

### Da remoto: `GET /debug/ocr`

Lo stesso, senza entrare nel Pi: un endpoint privato che risponde solo con il token della settimana. Il backend lo
ricava da `JWT_SECRET` e lo cambia da solo ogni 7 giorni; per leggerlo (stampa anche i comandi pronti):

```bash
docker compose exec api python -m scripts.debug_token
curl -s -H "X-Debug-Token: <token>" https://<API_DOMAIN>/debug/ocr | python3 -m json.tool | less
```

Dal browser va anche `https://<API_DOMAIN>/debug/ocr?token=<token>`, ma così il token finisce nel log delle
richieste dell'API (resta sul Pi e scade comunque entro 7 giorni). Senza il token giusto la risposta è un 404 qualsiasi.

| Campo | Cosa contiene |
|---|---|
| `worker` | l'ultimo giro: inizio e fine, esito della bacheca (con l'errore), esito dell'OCR, pausa notturna |
| `rapporto` | ogni comunicazione e ogni immagine: la lettura completa dell'OCR, le voci con `sopra_la_soglia` (rispetto a `BACHECA_OCR_MIN_AFFIDABILITA`) e `mostrata`, il `motivo` delle immagini ignorate (data incerta), la `nota` di quelle sostituite da una comunicazione più recente o di un giorno passato, gli `errore` dell'OCR, e un `riepilogo` con i conteggi |
| `mostrato` | `data.json`, cioè le variazioni che vedono gli utenti |

## Database

```bash
docker compose exec db psql -U skedoo                       # console SQL (si esce con \q)
docker compose exec db psql -U skedoo -c "\dt"              # tabelle
docker compose exec db psql -U skedoo -c "select count(*) from classes;"   # classi importate
docker compose exec db psql -U skedoo -c "select * from lessons where class_id = '5J' order by giorno, inizio;"
```

## Configurazione

```bash
docker compose config --services            # servizi attivi con i COMPOSE_PROFILES del .env
grep -E "^(COMPOSE_PROFILES|API_DOMAIN|CORS_ORIGINS|OCR_URL)=" .env      # impostazioni principali (niente segreti)
docker compose exec api env | grep -E "^(ENVIRONMENT|ALLOWED_HOSTS|PUSH_|UPSTREAM_|VAPID_SUBJECT|TZ)"   # cosa vede l'API
```

L'output completo di `docker compose config` o di `env` contiene i segreti: non va incollato in chat o negli issue.

## Aggiornare e riavviare

```bash
git pull && docker compose up -d --build    # aggiornare il codice
docker compose up -d                        # applicare un .env modificato
docker compose restart api worker           # riavviare senza ricostruire
docker compose down                         # fermare tutto (i dati restano nei volumi)
docker image prune -f                       # cancellare le immagini vecchie dopo un aggiornamento
```
