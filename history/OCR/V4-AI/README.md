# Estrattore orari bacheca con Qwen3-VL (V4, archiviato)

> Versione archiviata: il progetto usa [helper/OCR/V5-Gemini](../../../helper/OCR/V5-Gemini/README.md), che contiene
> una copia di segmentazione, parser e validatori di questa cartella. Vedi [history/README.md](../../README.md).

Legge le immagini dei cartelloni della bacheca (entrate/uscite, cambi aula, note) e produce un JSON in cui
**ogni voce ha un'affidabilità** (`alta` / `media` / `bassa`) con i motivi: nessun dato dubbio passa come buono.

## Cosa viene letto

Titolo/data, entrate, uscite, senza lezioni pomeridiane, cambi aula, con le note dei riquadri (`posticipa/anticipa`,
marcatori `*`/`°`). Gli unici dati opzionali sono i **riquadri informativi** (FSL, viaggi, docenti assenti, ...):
con `"leggi_note_libere": false` in `config.json` vengono saltati (una lettura in meno per riquadro); con `true`
finiscono in `note[]` e contano per `stato` e `da_verificare` come gli altri dati.

**Regola d'uso:** solo le voci con `affidabilita == "alta"` sono usabili in automatico; `media`/`bassa` vanno
controllate o escluse. Con un solo lettore il 100% non è garantito (vedi [Limiti noti](#limiti-noti-senza-un-secondo-lettore)):
lo si ottiene con questa regola più il controllo delle voci non `alta`.

## Pipeline

1. **OpenCV** divide l'immagine in riquadri (taglio sullo sfondo in legno + colore) e il pannello rosso in righe.
2. **Un solo motore: Qwen3-VL (Ollama), una sola passata.** Il modello trascrive soltanto, non decide nulla.
   (RapidOCR e Tesseract sono stati rimossi: nei test sbagliavano nel 100% dei dissensi.)
3. Il codice interpreta il testo (`orario/parse.py`) e lo controlla con **validatori** (`orario/validazione.py`, `orario/pipeline.py`):
   - formato di classi, aule, orari; orario inizio < fine
   - **griglia degli orari** (`orari_noti`): un orario fuori griglia = errore (es. `09.50` letto `11:09`, `10.55` letto `21:10`)
   - **elenchi** di classi e aule (`elenchi/`)
   - colore del riquadro coerente con ENTRA/ESCE/NO LEZ.
   - titolo: giorno della settimana coerente con la data (e calcolo di `data_iso`)
   - note `posticipa/anticipa N° a M° (aula)`: ore sensate (posticipa = ora più tardi) e aula esistente
   - testo libero: caratteri sospetti (es. `★` al posto di `*`)
   - **tra voci**: pannello in ordine alfabetico di classe, stessa classe in due aule con orari sovrapposti,
     righe duplicate, classe sia in entrata che in uscita alla stessa ora, classe "senza lezioni pomeridiane" con cambio aula pomeridiano
4. Il risultato è un JSON pensato per essere letto da un altro programma (il worker del backend).

### Casi particolari gestiti

- **Righe senza classe**: il pannello stampa la classe solo sulla prima riga. Le righe successive ricevono
  `classe_dedotta` (dalla riga precedente) e restano almeno `media` (`classe_dedotta_da_riga_precedente`).
- **Aule composte** (`AULA D204/5`, `AULA B309+LAB. A306`): il campo `aula` resta il testo letto, `aule` è
  la lista separata; affidabilità `media` (`aula_composta`).
- **Titolo con data di un altro anno** (immagini d'archivio): `data_iso` usa l'anno che fa tornare il
  giorno della settimana, con avviso `data_di_altro_anno:AAAA` (media); `--anno` lo fissa.
- Note con "al" (`posticipa 1° al 3°`) riconosciute.

## Uso

```
python main.py test_images --out output
python main.py immagine.jpg --anno 2026     # immagine di un anno diverso da quello corrente
python main.py immagine.jpg --html          # (opzionale) pagina di revisione manuale
```

Per ogni immagine in `output/`: `<nome>.json`, `<nome>_ritagli/`, `riepilogo.json` (e `<nome>_revisione.html` con `--html`).
Codice di uscita: `2` se almeno un'immagine è andata in errore, altrimenti `0`.

> Il controllo giorno/data usa l'anno **più vicino a oggi**. Per le immagini d'archivio serve `--anno`
> (o `"anno"` in `config.json`), altrimenti il titolo risulta `bassa` con motivo `giorno_settimana_incoerente_con_data`.

## Il JSON (schema_versione 2, `schema/orario.schema.json`)

Rispetto al formato precedente sono state **aggiunte** `schema_versione`, `data_iso`, `affidabilita`, `motivi`,
`da_verificare` e i contatori.

```
schema_versione, _source, estratto_il, motore{modello,scala}
giorno, data, data_numero, mese, data_iso            titolo (+ titolo_affidabilita, titolo_motivi)
entrate[]  / uscite[]   {unit_id, ora, classi[], note, marcatori?, affidabilita, motivi[], verifica}
senza_lezioni_pomeridiane[] {unit_id, classi[], note, marcatori?, ...}
cambi_aula[]            {unit_id, classe, orario "HH:MM - HH:MM", aula, marcatore?, ...}
note[]                  {unit_id, tipo, testo, ...}
avvisi[]                messaggi di coerenza (stringhe)
da_verificare[]         {id, tipo, affidabilita, motivi[], letto[], ritaglio}  media + bassa, le basse per prime
n_voci, n_alta, n_media, n_bassa, n_da_verificare, stato ("completo" | "da_verificare")
```

Significato dei campi per chi legge il JSON:

- `affidabilita == "alta"` → usabile senza controllo (`verifica == "ok"`, campo mantenuto per compatibilità).
- `media` → formalmente valido ma anomalo (classe/aula non in elenco, riga stimata, ordine alfabetico rotto, …): usabile con cautela.
- `bassa` → non affidabile: classe assente, orario fuori griglia, lettura fallita, …
- `stato == "completo"` solo se **tutto** è `alta`.
- `classe` è `null` quando nell'immagine manca o il modello non la legge (sempre `bassa`).
- `data_iso` è `null` se giorno e data non tornano.

## Configurazione (`config.json`)

- `ollama`: `host`, `model`, `scale` (ingrandimento del ritaglio), `num_ctx`, `timeout_s`, `keep_alive`, `think`.
- `anno`: anno delle immagini (`null` = più vicino a oggi).
- `orari_noti`: griglia degli orari; **fuori griglia = `bassa`**. Va aggiornata se la scuola cambia orario.
- `classi_file`, `aule_file`, `aule_nominali`: elenchi ammessi; fuori elenco = `media`.
  - `elenchi/classi.json`: elenco ufficiale delle classi. **Se è di un altro anno scolastico molte classi vere
    risultano `media`.**
  - `elenchi/aule.json`: elenco delle aule; le aule nuove che risultano `media` (`aula_fuori_elenco`) si aggiungono a mano.

## Modelli Ollama

| Modello | Tempo per immagine | Tempo per ritaglio |
|---|---|---|
| `qwen3-vl:2b-instruct` | ~2 minuti | 8-10 s |
| `qwen3-vl:4b-instruct` | ~3,5 minuti | 15-20 s |
| `qwen3-vl:8b-instruct` | ~10 minuti | ~50 s |
| `qwen3-vl:30b-instruct` | non testato | — |

Si scaricano con `ollama pull <modello>`.

## Limiti noti (senza un secondo lettore)

- Un valore **sbagliato ma valido e coerente** (es. `1I` letto `1D`, con entrambe in elenco e ordine rispettato) non è riconoscibile:
  in una simulazione con ~10% di letture sbagliate 3 errori su 85 sono rimasti `alta`. Elenchi aggiornati restringono lo spazio di questi errori.
- Il testo libero (nomi, FSL, viaggi) è controllato solo su caratteri e struttura, non sui nomi.
- Le voci `media` dipendono soprattutto da `elenchi/classi.json` (classi mancanti = `media`) e `elenchi/aule.json`.
- Una sola passata: il modello è deterministico (temperature 0), rileggere non aggiungerebbe informazione.

## Test

```
python -m unittest discover -s tests -v          # nessun modello necessario
python main.py test_images --out output          # lettura vera delle immagini di prova (serve Ollama)
```
