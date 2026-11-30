# Documentazione legale di Skedoo

Indice dei documenti su privacy e GDPR, stato degli adempimenti e regole sui dati personali nel repository.

| Documento | Pubblico? | Dove |
|---|---|---|
| Informativa privacy | Sì | [frontend/src/legal/privacy.md](../frontend/src/legal/privacy.md), nell'app su `#privacy` |
| Cookie policy | Sì | [frontend/src/legal/cookie.md](../frontend/src/legal/cookie.md), nell'app su `#cookie` |
| Termini di servizio | Sì | [frontend/src/legal/termini.md](../frontend/src/legal/termini.md), nell'app su `#termini` |
| Registro dei trattamenti | **No** | [registro-trattamenti.md](registro-trattamenti.md) |
| Procedura data breach | **No** | [procedura-data-breach.md](procedura-data-breach.md) |
| Valutazione d'impatto (DPIA) | **No** | [dpia.md](dpia.md) |

- **Documenti pubblici**: sono i file Markdown mostrati dall'app; a ogni modifica va aggiornata la data "Ultimo aggiornamento".
- **Documenti interni**: esclusi da git (`.gitignore`) perché il repository è pubblico. Esistono solo in locale e
  vanno quindi conservati con un backup separato (per esempio un cloud privato).

> I documenti sono allineati al codice del 25/11/2026 e **non sono una consulenza legale**. Prima dell'apertura al
> pubblico è prevista la rilettura da parte di un professionista (anche uno sportello gratuito, ad esempio quello di
> un'associazione di consumatori o di un ordine degli avvocati).

## Regola per il repository (pubblico)

**Mai dati personali di persone reali** nel repository, neanche nei test: immagini dei cartelloni, PDF o JSON
dell'orario, risposte vere di ClasseViva, nomi di docenti o studenti. Nei test si usano nomi inventati
(ROSSI Mario, BIANCHI Anna, ...). Immagini e orario servono solo in locale e sono in `.gitignore`.

## Stato prima della pubblicazione

- [x] Titolare indicato (Mattia Santomaso). Contatto: issue su GitHub.
- [ ] **Gemini API e minorenni.** I termini di Google (Gemini API Additional Terms, in vigore dal 23/03/2026) vietano di
  usare le API in un servizio "rivolto o che probabilmente sarà usato da minori di 18 anni" e, per utenti nello SEE,
  permettono solo i servizi a pagamento. Skedoo è usato da studenti minorenni: con Gemini (anche a pagamento) il
  servizio viola il contratto con Google, che può revocare la chiave. Serve un OCR diverso: locale sul server (come la
  V4) oppure un fornitore i cui termini ammettano servizi usati da minori, con un accordo sul trattamento (art. 28).
- [ ] Nome del collaboratore al posto di `[NOME E COGNOME DEL COLLABORATORE]` nel registro dei trattamenti.
- [ ] **Consigliato:** un indirizzo email dedicato a Skedoo come contatto privacy al posto degli issue di GitHub, che
  sono pubblici: chi vuole esercitare un diritto non dovrebbe dover scrivere in pubblico (oggi l'informativa chiede di
  indicare solo il tipo di richiesta e di proseguire su un canale privato).
- [ ] Autorizzazione firmata dal collaboratore (modello in fondo al registro).
- [ ] **Condizioni d'uso di ClasseViva/Spaggiari da verificare.** È il rischio legale più grande: se vietano l'accesso
  tramite app di terze parti o la cessione delle credenziali, Spaggiari può bloccare il servizio o contestarlo, e
  nessuna informativa protegge da questo. Un riconoscimento del progetto da parte della scuola ridurrebbe il rischio.
- [ ] **Consenso della scuola** a mostrare in Skedoo gli orari con i nomi dei docenti e le variazioni della bacheca
  (è la scuola il titolare di quei dati).
- [ ] Sul Raspberry: `deploy/journald-skedoo.conf` installato (log a 30 giorni, vedi `deploy/README.md`).

## Già applicato nel codice (25/11/2026)

- Log al massimo 30 giorni (journald); nessun access log su Caddy; nei login falliti uno pseudonimo al posto del codice personale.
- Google Fonts eliminato: il font è servito dall'app (CSP `font-src 'self'`).
- Motivo delle giustificazioni (dato sulla salute) scartato appena arriva da ClasseViva.
- Sessioni e cache in memoria ripulite ogni 30 secondi: le durate dell'informativa valgono anche senza nuovi login.
- Orari, variazioni e notifiche push accessibili solo agli utenti dell'ITT Galilei (controllo anche sul server).
- Immagini dei cartelloni e letture OCR cancellate dopo 30 giorni; si leggono solo le comunicazioni degli ultimi 14.
- Immagini dei cartelloni, PDF dell'orario e nomi reali dei docenti tolti dal repository e dalla sua storia.

## Modifiche che richiedono di aggiornare i documenti

- **Cambio di hosting** (per esempio niente più Cloudflare, oppure un VPS fuori dall'Italia): punto 5 dell'informativa
  e registro dei trattamenti.
- **Analytics, account o salvataggi sul server, o cambi a ciò che ricevono i servizi esterni** (push, OCR): le policy
  vanno aggiornate **prima** della modifica (alcune di queste cose richiedono il consenso).
