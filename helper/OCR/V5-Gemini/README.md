# Estrattore orari bacheca con Gemini (V5)

Servizio OCR in uso nel progetto: legge i cartelloni delle variazioni pubblicati nella bacheca ClasseViva e produce
un JSON (schema_versione 2) in cui ogni voce ha un'affidabilità `alta`/`media`/`bassa`. Il formato è lo stesso della
[V4](../../../history/OCR/V4-AI/README.md), ma i ritagli li legge l'API Gemini di Google AI Studio (piano gratuito)
invece di Qwen3-VL su Ollama: sul Raspberry non gira nessun modello, la CPU fa solo la segmentazione con OpenCV
(pochi secondi).

## Come funziona
1. **Segmentazione della V4** (`orario/segment.py`): riquadri e righe del pannello CAMBIO AULA,
   con gli stessi `unit_id` della V4.
2. **Una sola richiesta a Gemini per cartellone**: tutti i ritagli insieme (`u01`, `u02`, ...), risposta JSON
   vincolata da `responseSchema`. Il modello trascrive soltanto.
3. **Interpretazione e validatori della V4** (`parse.py`, `validazione.py`, controlli tra voci di `pipeline.py`):
   affidabilità `alta`/`media`/`bassa`, `da_verificare`, `stato`, come prima.

La cartella è autosufficiente: `orario/` (segmentazione, parser, validatori), `elenchi/` e `schema/` sono una
copia di quelli della V4, che ora è archiviata in [`history/OCR/V4-AI`](../../../history/OCR/V4-AI) e non è più usata.
Regole, elenchi di classi/aule e griglia degli orari si modificano **qui** (`config.json`, `elenchi/`).
`tests/test_pipeline.py` controlla che, a parità di testo letto, il JSON della pipeline Gemini sia identico a
quello della pipeline originale della V4 (`orario/pipeline.py`).

Differenze rispetto alla V4: `motore.modello` (es. `gemini-flash-latest`) e `motore.scala`; i titoli con il giorno
abbreviato (`MER. 25 NOVEMBRE`) vengono riconosciuti; per i riquadri NO LEZ. POM. il colore non conta (la scuola li
stampa sia bianchi sia gialli), mentre per ENTRA/ESCE il controllo del colore resta.
I ritagli che Gemini salta vengono richiesti una seconda volta, da soli (una richiesta in più, solo in quel caso): il
worker mette in cache il risultato di un cartellone e non lo rilegge. Se mancano ancora diventano voci `bassa`
(`lettura_fallita`), come un errore di lettura nella V4.

Correzioni alla segmentazione e al titolo (valgono anche per `orario/pipeline.py`, quindi il confronto con la V4 resta
alla pari):
- se il taglio X-Y spezza il pannello CAMBIO AULA (due righe nere attaccate, con accanto solo legno), i pezzi allineati,
  attaccati e con i bordi laterali rossi vengono riuniti. Prima il pezzo sotto, quasi tutto nero, finiva tra i
  riquadri informativi e le sue righe andavano perse senza nessun avviso (cartellone del 2 dicembre: 2B e 3L).
  Le distanze sono relative all'immagine e i frammenti rimasti dentro il pannello riunito si scartano;
- un riquadro con i lati rossi è un pannello CAMBIO AULA anche se il colore mediano è scuro o arancio (tante righe
  nere o gialle). Prima l'intero pannello poteva finire tra gli informativi (2 dicembre ricompresso in JPEG);
- un secondo riquadro blu che non è un titolo leggibile (es. ATTIVITÀ MODULARE) non sostituisce un titolo già letto;
- un riquadro rosso al centro ma non sui lati (es. "CLASSI IN F.S.L." beige con la scritta su una fascia rossa) non è
  un pannello CAMBIO AULA: è informativo e non viene inviato. Prima le sue "righe" diventavano voci `bassa`;
- due riquadri chiari attaccati, separati solo dal bordo nero sottile (14 maggio: ESCE ALLE 11.45 e 12.35), vengono
  divisi su una linea scura da bordo a bordo spessa almeno 2 px. Se comunque un'altra intestazione (ENTRA/ESCE ALLE,
  NO LEZ.) finisce nella nota di un riquadro, la voce è `bassa` (`altro_riquadro_nella_nota`), non più `alta`;
- un riquadro chiaro che per forma o colore non può essere ENTRA/ESCE/NO LEZ. è informativo (non letto, non inviato):
  largo più di 0.6 dell'immagine (DOCENTI ASSENTI), alto più di 0.25 (tabelle), giallo spento (S o V ≤ 200) o bianco
  non pieno (S ≥ 25 o V ≤ 245). I riquadri veri stanno su una colonna (0.45-0.49), sono alti al massimo 0.14 e hanno
  colori pieni. Informativi con forma e colore di un riquadro vero vengono comunque inviati;
- "TUTTE LE CLASSI" sotto un'intestazione vale per tutte le classi dell'elenco (`media`, `tutte_le_classi`).

I riquadri informativi (FSL, viaggi, docenti assenti) con `"leggi_note_libere": false` (default della V4)
non vengono letti e quindi **non vengono inviati a Google**. Vengono inviati solo titolo, riquadri
ENTRA/ESCE/NO LEZ. e righe dei cambi aula.

## Chiave API e quote
La chiave si crea su <https://aistudio.google.com/apikey> (piano gratuito, senza carta) e va in `GEMINI_API_KEY`
(nel deploy: `deploy/.env`).

Il piano gratuito ha limiti bassi e variabili per modello (richieste al minuto e al giorno, visibili nella
pagina *Rate limit* di AI Studio). Per questo:
- un cartellone = **una** richiesta (fino a `max_unita_per_richiesta` ritagli);
- i limiti al minuto (429) e i 503 di Google ("model is overloaded", frequenti sul piano gratuito) vengono ritentati (5s, 10s, 20s); se il modello resta non disponibile si passa al successivo;
- quando la quota **giornaliera** di un modello è finita si passa al successivo di `models`;
- il backend mette in cache i risultati: un'immagine già letta non viene più inviata.

> Sul piano gratuito Google può usare i contenuti inviati per migliorare i suoi prodotti. I ritagli contengono
> classi, aule e orari (e le note dei riquadri ENTRA/ESCE); con un progetto a pagamento questo non avviene.

## Uso da riga di comando
```
pip install -r requirements.txt
$env:GEMINI_API_KEY="..."            # PowerShell   (Linux: export GEMINI_API_KEY=...)
python main.py test_images --out output
python main.py immagine.jpg --anno 2026 --html
python main.py immagine.jpg --modello gemini-flash-lite-latest
```
Output come la V4: `<nome>.json`, `<nome>_ritagli/`, `riepilogo.json`, `<nome>_revisione.html` con `--html`.

## Servizio HTTP (container)
`service.py` ha la stessa interfaccia del servizio della V4, il worker del backend non cambia:
`POST /ocr?nome=<file>` con `Authorization: Bearer <OCR_TOKEN>`, `GET /health`.
Tiene in memoria gli ultimi 32 risultati: se il worker richiede di nuovo la stessa immagine (es. dopo un
riavvio durante la lettura) la risposta è immediata e non consuma quota. All'avvio verifica la chiave con l'elenco dei modelli (non consuma quota); finché non è valida `/health`
risponde `starting` e `/ocr` 503.

| Codice | Quando |
|--------|--------|
| 200 | JSON del cartellone |
| 401 / 411 / 413 / 422 | token, lunghezza, dimensione, immagine non valida |
| 502 | Gemini ha rifiutato la richiesta |
| 503 | chiave non ancora verificata, quota esaurita per tutti i modelli, oppure Gemini sovraccarico/irraggiungibile su tutti i modelli (`Retry-After`) |

Nel deploy: profilo `ocr-gemini` in `deploy/compose.yaml` (vedi `deploy/README.md`).
L'immagine si costruisce con contesto questa cartella: `docker build helper/OCR/V5-Gemini`.

Variabili: `OCR_TOKEN`, `GEMINI_API_KEY`, `GEMINI_MODELS` (es. `gemini-flash-latest,gemini-flash-lite-latest`),
`OCR_MAX_IMAGE_MB`.

## Configurazione (`config.json`)
- `anno`: anno delle immagini (`null` = più vicino a oggi).
- `orari_noti`: griglia degli orari; **fuori griglia = `bassa`**. Va aggiornata se la scuola cambia orario
  (insieme a `backend/app/changes.py`).
- `classi_file`, `aule_file`, `aule_nominali`: elenchi ammessi; fuori elenco = `media`.
  - `elenchi/classi.json`: elenco ufficiale delle classi; se è di un altro anno scolastico molte classi vere
    risultano `media`.
  - `elenchi/aule.json`: elenco delle aule; le aule nuove che risultano `media` (`aula_fuori_elenco`) si aggiungono a mano.
- `leggi_note_libere`: `false` = i riquadri informativi non vengono letti né inviati a Google.
- `gemini.models`: modelli in ordine di preferenza. Gli alias `*-latest` seguono l'ultima versione di Google;
  una versione precisa (elenco nella documentazione di Gemini) evita cambi di comportamento inattesi.
- `gemini.scale`: ingrandimento dei ritagli prima dell'invio (2).
- `gemini.max_unita_per_richiesta` (40), `max_tentativi` (4), `max_attesa_s` (90), `timeout_s` (90).
- `gemini.generation_config`: campi aggiunti a `generationConfig`, ad esempio
  `{"temperature": 0}` o `{"thinkingConfig": {"thinkingBudget": 0}}` (dipendono dal modello: un campo non
  supportato fa rifiutare la richiesta con 400).

## Test
```
python -m unittest discover -s tests -v     # nessuna rete e nessuna chiave necessaria
python main.py test_images                  # lettura vera (serve GEMINI_API_KEY)
```
