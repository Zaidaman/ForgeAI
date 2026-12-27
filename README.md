# ForgeAI
ForgeAI è un tool AI per la trasformazione del linguaggio naturale in WorkFlow e Pipeline ApacheHop

## Obiettivo
ForgeAI è un chatbot che permette di generare Workflow e Pipeline Apache Hop da linguaggio naturale.
La macchina verrà allenata sulla documentazione di Apache Hop, progetti di esempio creati ad hoc e progetti reali utilizzati in azienda.

Il primo obiettivo sarà quello di creare Pipeline e Workflow semplici con istruzioni semplici.
Il secondo obiettivo sarà quello di gestire Pipeline e Workflow più complessi con istruzioni e gestioni custom.
L'obiettivo finale sarà quello di creare Workflow completi con Pipeline innestati.

L'input principale sarà linguaggio naturale, ma potrebbe anche riceve in input un Workflow/Pipeline parziale o completo in formato XML, la macchina dovrà poi controllare la richiesta e modificare il flusso allegato secondo le richieste.

## Apache Hop

Apache Hop è un framework open source per la progettazione e l'esecuzione di pipeline di trasformazione dati e workflow.

Un progetto Apache Hop è costituito da questi elementi:

- **Pipeline** (`.hpl`): sequenza di *transform* collegati da *hop* (frecce). Ogni transform esegue un'operazione sui dati (lettura, filtro, join, scrittura...). L'esecuzione è tipicamente parallela e orientata agli stream.

- **Workflow** (`.hwf`): sequenza di *action* collegate da *hop* condizionali (successo/fallimento). Servono per orchestrare più pipeline, controllare file, inviare notifiche, gestire errori.

Entrambi i tipi di file sono serializzati in XML, la struttura base è:
  ```xml
  <pipeline>
    <info> ... </info>        <!-- metadati -->
    <order> ... </order>      <!-- hop: connessioni tra transform -->
    <transform> ... </transform>  <!-- definizione di ogni step -->
  </pipeline>
  ```

## DataSet
Il dataset è stato costruito ad hoc per questo progetto, è costituito da coppie `(istruzione naturale → file XML Apache Hop atteso)`, ogni casistica è stata progettata per coprire pattern reali.

La difficoltà è distribuita su tre livelli:

- **Easy**: pipeline lineari con 1-2 transform, nessuna logica condizionale
- **Medium**: pipeline con filtri, lookup, aggregazioni, o workflow semplici
- **Hard**: pattern avanzati (job queue, multi-sorgente, notifiche con gestione errori)

Il dataset contiene solo 18 casistiche, è stato deciso un approccio dove il dataset ha una minore mole di dati ma di migliore qualità.

## Struttura del progetto

```
ForgeAI.ipynb                 # punto di ingresso: dataset, sistema, valutazione
config/eval_config.json       # esperimenti di valutazione
config/eval_config_schema.json# schema di validazione della configurazione
src/fewshot.py                # selezione few-shot (similarita' / fissa, leave-one-out)
src/hop_metrics.py            # parsing XML Hop, controlli strutturali, metriche
src/evaluate.py               # esecuzione esperimenti con cache, statistiche
data/                         # dataset (istruzione -> XML atteso)
results/                      # generazioni, metriche e grafici della valutazione
```

## Installazione

Testato su Windows 11 con Python 3.13. Serve una connessione internet: l'installazione
scarica circa 2 GB (PyTorch e' una dipendenza di sentence-transformers) e il notebook usa la
documentazione online di Apache Hop, il modello di embedding da Hugging Face e l'API Groq.

Da PowerShell, nella cartella del progetto:

```
py -3.13 -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env        # e inserire la GROQ_API_KEY
jupyter notebook ForgeAI.ipynb
```

Se PowerShell blocca `Activate.ps1`, eseguire prima
`Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass`.

Le generazioni della valutazione sono gia' salvate in `results/generations/`: eseguendo il
notebook dall'inizio le metriche vengono ricalcolate da quei file, e l'unica chiamata all'API
e' quella della demo nella sezione 3.

## Valutazione

Il confronto con l'XML atteso avviene sulla struttura e non sul testo: XML ben formato,
tipo corretto (pipeline/workflow), validita' strutturale, precision/recall/F1 sui tipi di
transform/action e sugli hop, recall delle entita' citate nell'istruzione.
Il protocollo e' leave-one-out: il caso in test non viene mai usato come esempio few-shot.
Il sistema completo (RAG + few-shot) viene confrontato con una baseline zero-shot dello stesso
modello (sezione 4 del notebook).
