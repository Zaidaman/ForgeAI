# Descrizione
Nella cartella `data` troviamo i dati che il nostro modello andrà ad utilizzare: 18 casistiche, numerate da 00 a 17.

Ogni cartella rappresenta un caso distinto e contenuto, seguirà il seguente formato:
- NomeCartella: NN_[Nome_Casistica], es: 00_Print_Log
- File:
    - input.txt, istruzione naturale di esempio
    - output.[hpl/hwf], risultato atteso: .hpl per le pipeline, .hwf per i workflow
    - metadata.json, contiene i tag, difficoltà e tipologia di casistica
    - eventuali file di supporto, es: le pipeline richiamate da un workflow (process_item.hpl) o un CSV di prova (prodotti.csv). Non vengono usati nel few-shot né nella valutazione

Contenuto di metadata.json
- id, Numero Casistica
- difficulty, difficoltà casistica: easy, medium, hard
- type, tipologia dell' output: pipeline, workflow
- tags, tag descrittivi della casistica per una migliore identificazione
- description, descrizione della casistica

Infine dataset.json manterrà i metadata in maniera aggregata per una migliore fruizione delle casistiche, aggiungendo i percorsi di input (input_file) e output (output_files). Un caso il cui file di output non esiste ancora viene escluso da few-shot e valutazione.
