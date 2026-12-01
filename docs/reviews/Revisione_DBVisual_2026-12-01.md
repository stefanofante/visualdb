# DBVisual · Revisione tecnica del 1° dicembre 2026

[Sorgente esaminato](https://github.com/stefanofante/visualdb/commit/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80) · `master` · `0a6a9c1e45ff`

## Esito

Terrei sospesi gli installer. Il primo intervento deve proteggere ciò che si salva. In SQLite il database di lavoro ha accettato un record orfano. Una chiave primaria chiamata `__id__` viene sostituita nella copia usata per gli aggiornamenti. Nel master–detail cambiare record ha scartato una bozza senza avviso. Il calcolo dei totali può perdere centesimi presenti nei dati originali. Nel rapporto figurano 9 rilievi a priorità alta, 18 media e 4 bassa. La priorità tiene conto del danno e del contesto, separatamente dalla prova disponibile.

Il commit con Browse e Menu è su master. Il ramo release e l’ultimo tag verificati puntano a v1.2.1.0, commit 5bf3399. La revisione non ha promosso la candidata né prodotto pacchetti.

## Che cosa è stato verificato

- Inventario confrontato con git ls-files sullo SHA indicato. Sono 112 file tracciati, 99 Python, per 16.550 righe complessive. I riferimenti nelle sezioni successive puntano alla revisione esaminata. Le osservazioni sui test distinguono il contratto che verificano dai percorsi che lasciano scoperti.
- Python 3.12.14, SQLite e DuckDB locali. Suite di progetto con 203 test superati e 5 saltati. Mancavano quattro DSN server e il driver SQLCipher. Le prove esplorative sono separate dalla suite del repository.
- Copertura delle istruzioni Python del pacchetto misurata con coverage.py durante pytest. 2.558 su 5.260 (48,6%). Per le pagine UI 164 su 1.678 (9,8%), per i componenti UI 171 su 893 (19,1%). Le sessioni Chromium successive sono escluse da questa metrica.
- Chromium ha verificato apertura, annullamento, connessione SQLite e DuckDB, lettura dello schema, rimozione e permanenza del file. La verifica di larghezza ha aperto nove pagine principali a 320, 360, 640, 785, 901, 1024 e 1366 pixel senza overflow orizzontale del documento. Le 63 aperture riguardano le pagine principali, non tutti i dialoghi e tutti gli stati degli editor.
- Ruff e Bandit hanno fornito candidati da controllare nel codice. Tra i risultati Ruff ci sono 28 catture generiche e 17 funzioni con complessità superiore a 10. Il candidato SQL di Bandit nel catalogo DuckDB usa una clausola interna costante e un parametro bindato per lo schema. Non è stato contato come vulnerabilità.
- pip-audit ha interrogato il servizio PyPI per le 72 versioni risolte della chiusura runtime Linux con i driver aggiuntivi, senza advisory segnalati o pacchetti saltati. Questa misura esclude le specificità native dei due futuri installer, i runtime di sistema e le vulnerabilità ancora prive di advisory.
- Nessuna esecuzione su server PostgreSQL, MySQL, SQL Server o Oracle, nessun invio AI o webhook a un destinatario reale. I rischi che dipendono da configurazioni esterne sono esplicitamente condizionali.

## Riscontri e prove di accettazione

### A01 · Integrità referenziale disattivata sui database degli utenti

**Alta · prova SQLite.** L’engine dei metadati abilita le FK. L’engine che apre il file selezionato dall’utente non le abilita. In un file di prova il pragma valeva 0 e l’inserimento di un dipendente con reparto inesistente è riuscito. L’utente può vedere la relazione in Browse schema e salvare dati che la violano.

**Correzione e verifica.** Abilitare le FK su ogni nuova connessione SQLite di lavoro prima dell’apertura della transazione. Verificare su due connessioni distinte inserimento orfano, cancellazione del genitore e azioni CASCADE dichiarate. Per file preesistenti distinguere i problemi storici dai nuovi scritti. [dbvisual/core/connections.py, riga 128](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/core/connections.py#L128)

### A02 · La griglia può sostituire la chiave reale di una riga

**Alta · prova sul modello di scrittura.** Una colonna del database chiamata `__id__` viene sovrascritta dall’identificatore sintetico della griglia prima di acquisire l’originale. La normale preparazione della riga con PK ACCOUNT-42 ha prodotto una copia per il salvataggio con PK 0. A seconda dei dati una modifica può fallire o indirizzarsi a un’altra riga. Anche `__err__` e `__newRow` entrano nello spazio dei nomi del database.

**Correzione e verifica.** Tenere identità, errori, flag e valori calcolati separati dai dati persistenti. In un test UI usare una tabella con questi nomi e verificare la chiave letta, salvata ed eliminata. [dbvisual/app/components/grid.py, riga 89](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/components/grid.py#L89)

### A03 · Cambiare master perde la bozza

**Alta · prova Chromium.** Con due record, ho modificato il primo e sono passato al secondo. Tornando indietro era ricomparso il valore originale, senza richiesta di conferma. Il render svuota anche le griglie di dettaglio. Sheet e Form proteggono alcuni cambi pagina, ma i link globali del menu navigano direttamente.

**Correzione e verifica.** Introdurre lo stesso controllo sulle modifiche pendenti per record, nuovo master, Back e menu. Provare separatamente dati del master e del dettaglio, inclusi Annulla, Scarta e Salva. [dbvisual/app/pages/master_detail.py, riga 302](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/pages/master_detail.py#L302)

### A04 · Gli aggregati possono cancellare importi monetari reali

**Alta · prova numerica.** Due valori Decimal, 1000000000000000.01 e −1000000000000000.00, hanno dato 0.0 invece di 0.01. La conversione a float precede la somma. Riguarda anche subtotali e pivot che usano questo percorso. La griglia ha una seconda conversione numerica.

**Correzione e verifica.** Preservare Decimal e interi per i totali e scegliere la conversione per il solo disegno dei grafici. Confrontare report, XLSX e griglia con la somma SQL, includendo cancellazione, NULL e colonne numeriche miste. [dbvisual/app/report_service.py, riga 227](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/report_service.py#L227)

### A05 · Un clic sul cestino elimina la definizione e i suoi elementi collegati

**Alta · lettura del percorso di eliminazione.** Sheet, Form, Report e Master-Detail cancellano subito la definizione. Nello store vengono eliminate anche le viste e le configurazioni webhook collegate. La conferma disponibile per rimuovere una connessione non protegge queste quattro pagine.

**Correzione e verifica.** Mostrare nome, tipo e dipendenze prima di confermare. Provare Annulla e verificare che la definizione, le viste e le automazioni rimangano utilizzabili. [dbvisual/app/pages/sheets.py, riga 257](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/pages/sheets.py#L257)

### A06 · Un test elimina preventivamente una tabella con nome fisso

**Alta · test di integrazione, lettura.** Il test effettua DROP sulla tabella dbvisual_it_roundtrip prima di crearla e ignora ogni eccezione iniziale. Puntando per errore un DSN a uno schema già usato, può eliminare una tabella preesistente. Due esecuzioni concorrenti possono cancellare il lavoro l’una dell’altra. I quattro DSN erano assenti, quindi questa prova non è stata lanciata.

**Correzione e verifica.** Generare un nome per esecuzione, registrare l’avvenuta creazione e rimuovere solo la risorsa creata. Verificare con una tabella sentinella preesistente e con due esecuzioni indipendenti. [tests/test_integration_dialects.py, riga 61](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/tests/test_integration_dialects.py#L61)

### A07 · Una query di report in DuckDB può avere accesso oltre il database

**Alta se si accettano definizioni di terzi · analisi statica.** Il controllo dell’albero SQL e la transazione read-only proteggono dalle scritture ordinarie. DuckDB espone anche letture di risorse esterne attraverso query. L’engine usato da DBVisual non applica una politica per file, rete ed estensioni. Una definizione custom salvata può essere eseguita all’apertura del report. L’API richiede già un token locale fidato per scrivere definizioni. Nessun accesso esterno è stato tentato.

**Correzione e verifica.** Distinguere il motore per i report da quello per l’editing. Limitare le capacità esterne del primo e documentare il confine di fiducia delle definizioni importate. Verificare la configurazione effettiva del motore e mantenere funzionanti i report sulle tabelle locali. [dbvisual/core/readonly.py, riga 27](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/core/readonly.py#L27)

### A08 · L’identità per RLS è dichiarata dall’utente locale

**Alta per impieghi multiutente · analisi statica.** Connections e Settings consentono di cambiare l’email passata alle sessioni PostgreSQL. Anche le viste private sono filtrate in base a questa preferenza, con identità vuote equivalenti. Una policy che si affida soltanto a questa email non autentica la persona. Il comportamento reale dipende da ruolo, policy e modalità di distribuzione. Gli editor già aperti continuano ad avere l’engine acquisito all’apertura.

**Correzione e verifica.** Descrivere il modello desktop fidato. Per autorizzazioni tra persone usare un’identità attestata dal server. Invalidare le sessioni che dipendono da un cambio identità. Verificare con ruoli PostgreSQL reali, incluso BYPASSRLS, e due editor aperti. [dbvisual/app/identity.py, riga 20](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/identity.py#L20)

### A09 · Lo snapshot del report può includere righe escluse dalla griglia

**Alta nel flusso di esportazione · prova Chromium e XLSX.** I filtri delle colonne AG Grid vivono nel browser. Lo snapshot rilegge le righe caricate sul server applicando la ricerca testuale e il raggruppamento. Non legge i filtri di colonna o l’ordinamento corrente. Con due reparti ho applicato un filtro di colonna e verificato che nella griglia rimanesse soltanto Sales. Ho scaricato Snapshot Excel e riaperto il file. Conteneva Sales e Service.

**Correzione e verifica.** Definire esattamente il perimetro di Snapshot ed esportare lo stesso insieme ordinato, oppure rendere esplicita la scelta. Confrontare chiavi e conteggi tra griglia filtrata, HTML e XLSX. [dbvisual/app/pages/reports.py, riga 463](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/pages/reports.py#L463)

### M01 · Gli alias automatici delle tabelle collegate possono coincidere

**Media · prova su SQLite.** Una tabella employee con department_name e la tabella collegata department con colonna name generano entrambe l’etichetta department_name. La lettura del risultato tramite mapping ha sollevato InvalidRequestError.

**Correzione e verifica.** Generare alias univoci anche rispetto alle colonne locali. Validare le definizioni provenienti da REST, conservando compatibilità per quelle già valide. Provare il caso su foglio, form e report. [dbvisual/app/query_builder.py, riga 32](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/query_builder.py#L32)

### M02 · La seconda creazione automatica di Default può fallire

**Media · prova dello store e lettura dei chiamanti.** Diversi editor tentano una nuova insert per Default se l’applicazione non è selezionata. Riaprendo normalmente il dialogo viene preselezionata la prima applicazione. Due dialoghi già aperti senza applicazioni, oppure un retry dopo un errore, tentano invece una seconda insert su Default e producono IntegrityError. Nei report la creazione precede anche la validazione della query, così un errore successivo può lasciare un’applicazione vuota.

**Correzione e verifica.** Riutilizzare l’applicazione esistente, validare prima e salvare applicazione e definizione nella stessa transazione. Provare due dialoghi in parallelo e il tentativo con query non valida. [dbvisual/app/pages/reports.py, riga 146](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/pages/reports.py#L146)

### M03 · Regole data, numero e formato non sono coerenti

**Media · prove su validatore e widget.** Un datetime confrontato con una data minima produce TypeError. NaN passa una soglia minima. Una regex non valida arriva a re e genera un’eccezione durante la compilazione. TIME, TIMESTAMP e DATETIME ricevono tutti un selettore di data.

**Correzione e verifica.** Validare le regole al momento del salvataggio, accettare solo numeri finiti nei confronti e normalizzare i tipi temporali. Dare al widget orario e data/ora il formato del tipo SQL. Provare salvataggio e riapertura di un orario con secondi. [dbvisual/app/validation.py, riga 91](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/validation.py#L91)

### M04 · La cartella degli allegati non identifica univocamente un record

**Media · codice e prova sulla chiave.** Le coppie (A_B,C) e (A,B_C) generano entrambe A_B_C. Anche tabelle diverse nella stessa applicazione possono condividere la cartella. L’UUID di ogni allegato protegge le normali letture puntuali. Una pulizia ricorsiva per record opera invece sull’intera cartella condivisa. Il percorso corrente della revisione usa rimozioni per UUID.

**Correzione e verifica.** Usare connessione, tabella e una codifica non ambigua della PK. Conservare una lettura compatibile delle vecchie directory e verificare due chiavi composte e una cancellazione. [dbvisual/app/sheet_attachments.py, riga 17](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/sheet_attachments.py#L17)

### M05 · Il test del file e l’apertura dal driver sono due operazioni separate

**Media · analisi statica.** Il controllo di esistenza evita il comune errore di battitura. Un file SQLite spostato tra controllo e apertura può tuttavia essere ricreato dal driver perché la connessione ordinaria consente la creazione. Un profilo salvato con :memory: può risultare valido al test e perdere i dati a una nuova apertura.

**Correzione e verifica.** Separare a livello driver apertura di un file esistente, creazione e uso esplicito in memoria. Fare una prova controllata di sostituzione del file tra selezione e apertura. [dbvisual/app/database_files.py, riga 13](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/database_files.py#L13)

### M06 · Un errore nell’import CSV può lasciare la tabella su MySQL

**Media · codice e documentazione del motore.** CREATE TABLE e caricamento delle righe condividono un blocco SQLAlchemy. In MySQL il rollback del chiamante non annulla il CREATE TABLE. Il trattamento specifico di SQLite non vale per tutti i motori. L’eccezione comune orienta verso i privilegi anche per un errore nei dati.

**Correzione e verifica.** Definire il comportamento per dialetto, mostrare eventuale creazione parziale e progettare una compensazione circoscritta alle risorse dell’import. Validare su istanza MySQL dedicata e un import che fallisce dopo la creazione. [dbvisual/core/schema_ddl.py, riga 202](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/core/schema_ddl.py#L202)

### M07 · CSV testuali vengono esportati senza un’opzione sicura per i fogli di calcolo

**Media · analisi statica.** csv.writer conserva i valori originali e le esportazioni AG Grid usano il comportamento standard. Alcuni testi possono essere interpretati come formule dal programma che apre il CSV. Lo snapshot XLSX forza già le stringhe a celle di testo. È un rischio per chi apre dati provenienti da terzi.

**Correzione e verifica.** Distinguere CSV per scambio dati da esportazione per foglio di calcolo e applicare una scelta coerente a tabella, foglio e report. Verificare conservazione dei tipi e dei testi senza aprire contenuti pericolosi. [dbvisual/app/schema_service.py, riga 86](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/schema_service.py#L86)

### M08 · I grandi dataset bloccano l’interfaccia durante attività ordinarie

**Media · analisi statica.** Report e master–detail materializzano tutto il risultato. L’export di una tabella chiama result.all(), e il CSV caricato viene letto integralmente, analizzato nuovamente e trasformato in una lista di record. Diverse operazioni DB e HTTP avvengono in callback sincroni di NiceGUI. Il limite di 500 righe riguarda il pager Sheet/Form.

**Correzione e verifica.** Eseguire I/O bloccante fuori dal ciclo UI, paginare anteprime, usare stream o batch per esportazioni e import integrali. Misurare latenza del menu, memoria e annullamento su file rappresentativi della consulenza di Mario. [dbvisual/app/report_service.py, riga 106](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/report_service.py#L106)

### M09 · Invio webhook senza limiti di concorrenza o chiusura affidabile

**Media · analisi statica.** Una notifica crea un thread daemon per destinatario e per evento. Una modifica massiva può creare molti thread, e l’uscita dall’applicazione può interrompere invii. Test send started non comunica l’esito e il callback di test può assorbire l’errore.

**Correzione e verifica.** Usare una coda limitata con esito per evento e un comportamento definito alla chiusura. Verificare ordine, saturazione, retry e feedback con un poster locale simulato. [dbvisual/app/webhooks.py, riga 142](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/webhooks.py#L142)

### M10 · Metadati e portachiavi possono restare incoerenti

**Media · analisi statica.** La creazione committa il profilo prima di salvare password e passphrase. Un errore del portachiavi lascia un profilo parziale. Nella rimozione avviene l’inverso. La cancellazione di una definizione rimuove le configurazioni webhook dal DB ma non richiama il vault per ripulire i rispettivi URL.

**Correzione e verifica.** Rendere le operazioni ritentabili con compensazione, segnalare l’esito parziale e riconciliare il vault. Provare un portachiavi simulato che fallisce al secondo passo e il successivo retry. [dbvisual/app/pages/connections.py, riga 242](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/pages/connections.py#L242)

### M11 · Un file di impostazioni corrotto impedisce anche l’avvio esplicito da CLI

**Media · prova locale.** Un settings.json troncato ha causato JSONDecodeError in get_startup_mode. Il parser CLI chiama la funzione mentre definisce il valore predefinito, prima di leggere l’eventuale --mode. Nel pacchetto grafico Windows stderr può finire in os.devnull.

**Correzione e verifica.** Conservare il file danneggiato per recupero, fornire un avvio recuperabile e un messaggio diagnostico accessibile. Verificare anche la scelta esplicita di modalità e la conservazione del vault. [dbvisual/app/app_settings.py, riga 37](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/app_settings.py#L37)

### M12 · L’import REST valida la struttura ma accetta definizioni inutilizzabili

**Media · analisi statica.** Vengono verificati modello Pydantic e presenza della connessione. Un ReportSpec custom può omettere il testo SQL, e i vincoli sui parametri master–detail vengono verificati in lettura. Nel compilatore un riferimento related senza FK corrispondente passa al confronto fra colonne, anche se il builder promette una relazione molti-a-uno.

**Correzione e verifica.** Applicare invarianti condivise dai percorsi REST e UI prima del salvataggio. Verificare almeno un 422 per report incompleto e join ambiguo. Conservare ETag e isolamento per applicazione. [dbvisual/app/rest_api.py, riga 98](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/rest_api.py#L98)

### M13 · Il modulo CSV crea tabelle difficili da modificare per chi inizia

**Media · analisi statica.** Le colonne sono inferite come integer o text, senza selezione di una PK. Un import ordinario produce una tabella senza identità stabile. L’editor consente l’anteprima ma non può aggiornare affidabilmente una riga, e la pagina successiva è disabilitata per tabelle senza PK.

**Correzione e verifica.** Durante l’import distinguere consultazione e modifica. Consentire di scegliere una chiave valida o crearla con conferma, preservando codici con zeri iniziali. Verificare un percorso CSV → Sheet → modifica → riapertura. [dbvisual/app/schema_service.py, riga 62](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/schema_service.py#L62)

### M14 · Le credenziali dichiarate per i database server non sempre sono configurabili

**Media · analisi statica.** Il core accetta opzioni del driver, ma il dialogo di connessione non le raccoglie né le salva. La documentazione SQL Server mostra una connessione con driver ODBC esplicito. Un utente con quell’esigenza non può riprodurre dalla GUI la configurazione documentata.

**Correzione e verifica.** Esporre le opzioni pertinenti al motore e validare il profilo salvato con un server reale. Tenere questi controlli fuori dal flusso SQLite e DuckDB. [dbvisual/app/pages/connections.py, riga 202](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/pages/connections.py#L202)

### M15 · Le modifiche e l’esito del salvataggio possono divergere nelle definizioni

**Media · analisi statica.** Se in riconciliazione tutte le operazioni vengono omesse perché il record è stato eliminato o si tiene la versione DB, la funzione restituisce True. Gli editor mostrano Changes saved anche quando il secondo tentativo non ha scritto alcun dato.

**Correzione e verifica.** Distinguere commit, nessuna modifica applicata e annullamento. Verificare il messaggio mostrando che cosa è rimasto nel database. [dbvisual/app/components/change_review.py, riga 48](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/components/change_review.py#L48)

### M16 · Il modulo DDL comunica in modo incompleto cosa viene inviato al provider AI

**Media · fonte e interfaccia.** La finestra di creazione tabella parla della descrizione. La richiesta include anche i nomi di tutte le tabelle e colonne riflesse. Settings dà un avviso più completo, ma la scelta avviene nel dialogo. Il modello risponde con SQL libero mostrato per conferma.

**Correzione e verifica.** Mostrare il perimetro inviato al momento della richiesta e ridurre lo schema alle tabelle necessarie. Per un comando denominato Create table, limitare l’operazione proposta a quel compito. [dbvisual/app/pages/schema.py, riga 290](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/pages/schema.py#L290)

### M17 · Applications è una destinazione principale che porta a un vicolo cieco

**Media · prova Chromium.** La pagina mostra Coming soon benché le applicazioni esistano già nello store e siano richieste da fogli, report e token REST. Chi cerca gli oggetti creati dal menu incontra un messaggio contraddittorio.

**Correzione e verifica.** Mostrare applicazioni e relativi oggetti con azioni di apertura, oppure rimuovere la voce finché non offre una funzione utilizzabile. Verificare partendo da un’applicazione creata da New sheet. [dbvisual/app/pages/applications.py, riga 11](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/pages/applications.py#L11)

### M18 · Il README di master indica installer di una release sospesa

**Media · stato GitHub verificato.** Il sorgente è 1.2.2.0, ma i link pubblici con quel tag anticipano gli asset. Il download helper adotta intenzionalmente la versione del checkout. Durante la sospensione un nuovo utente può seguire un link inesistente. Il commit che aggiunge questo rapporto a master corregge anche il README. I collegamenti agli installer puntano agli asset dell’ultima release pubblicata.

**Correzione e verifica.** Dal README generale indirizzare ai binari pubblicati e distinguere la versione dei sorgenti. Continuare a validare versione e data del changelog prima del prossimo tag. [README.md, riga 37](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/README.md#L37)

### B01 · I commenti di lavorazione oscurano il contratto del codice

**Bassa · analisi statica.** Task 1, Phase 4, This is the heart of dbvisual e no DB logic is duplicated rinviano alla storia della lavorazione. La docstring di Operation descrive expected come update only mentre il delete lo usa. L’avvertenza S310 (local app) accompagna una richiesta a provider remoti. La provenienza dei commenti non è deducibile dal testo.

**Correzione e verifica.** Eliminare le etichette di fase nei moduli di produzione e riscrivere gli invarianti falsi. Conservare i motivi tecnici su transazioni DuckDB, handle Windows e lettura dei vecchi allegati. [dbvisual/app/sheet_attachments.py, riga 1](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/sheet_attachments.py#L1)

### B02 · Callback estesi e duplicazione rendono fragile correggere gli stessi flussi

**Bassa · analisi strutturale.** Ruff rileva 17 funzioni oltre complessità 10. schema_page vale 38, report_viewer 32, form_editor 27. I builder duplicano caricamento schema, scelta applicazione e gestione errori. La conferma di rimozione introdotta per Connections non copre gli altri editor.

**Correzione e verifica.** Estrarre per prima la transazione applicazione/definizione e il controllo bozze, entrambi collegati a difetti verificati. Non suddividere le funzioni solo per abbassare una metrica. [dbvisual/app/pages/schema.py, riga 86](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/pages/schema.py#L86)

### B03 · Controlli inattivi o poco riconoscibili non danno un esito utile

**Bassa · analisi statica.** Il cestino resta attivo per una vista locked. Lo store restituisce zero e il dialogo aggiorna la lista senza spiegazioni. Le frecce del master e diversi cestini hanno solo un’icona. In caso di connessione fallita test_connection trasforma l’errore del driver in un generico False.

**Correzione e verifica.** Disabilitare le azioni indisponibili, dare un nome accessibile alle icone e distinguere file errato, server irraggiungibile e driver mancante con messaggi privi di segreti. [dbvisual/app/components/views_ui.py, riga 65](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/components/views_ui.py#L65)

### B04 · Diagnostica di rilascio incompleta

**Bassa · analisi statica.** Lo smoke avvia l’eseguibile congelato in modalità web e guida un browser. Verifica pagine, menu e Web picker. La finestra nativa e il selettore pywebview non vengono aperti da quel test. Il test di unità usa AsyncMock. Le dipendenze hanno intervalli di versione e i due pacchetti non hanno un inventario risolto comune.

**Correzione e verifica.** Prima di un futuro rilascio annotare versioni risolte per OS e verificare Apri, Annulla e riapertura nei due pacchetti installati. Il collaudo del prodotto installato spetta a Stefano come concordato. [scripts/smoke_desktop.py, riga 143](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/scripts/smoke_desktop.py#L143)

## Fonti tecniche per i rilievi di sicurezza e portabilità

- Il controllo delle chiavi esterne va abilitato separatamente per ogni connessione SQLite. [SQLite, Foreign Key Support](https://www.sqlite.org/foreignkeys.html)
- Il modello di sicurezza DuckDB comprende filesystem, rete, estensioni e limiti di accesso per SQL non fidato. [DuckDB, Securing DuckDB](https://duckdb.org/docs/2.0/operations_manual/securing_duckdb/overview)
- PostgreSQL distingue policy, titolare della tabella, superuser e attributo BYPASSRLS. [PostgreSQL, Row Security Policies](https://www.postgresql.org/docs/current/ddl-rowsecurity.html)
- Alcuni DDL comportano commit implicito e il rollback non annulla un CREATE TABLE di InnoDB. [MySQL, Statements That Cause an Implicit Commit](https://dev.mysql.com/doc/refman/8.4/en/implicit-commit.html)
- Il programma che apre un CSV può interpretare i campi testuali come formule. [OWASP, CSV Injection](https://owasp.org/www-community/attacks/CSV_Injection)

## Registro file per file

La colonna «pytest» riporta la percentuale di istruzioni del file eseguite nella suite, arrotondata all’intero. «—» indica file fuori da questa misura. Per i file di test è indicato il numero di funzioni test, prima della parametrizzazione. Un modulo senza istruzioni applicative è indicato come tale.

### Progetto e documentazione

| File | pytest | Osservazione |
|---|---:|---|
| [.gitignore](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/.gitignore) | — | Esclude installer, staging e database .db. Per DuckDB esclude solo il vecchio nome test.duckdb alla radice. Un diverso database di lavoro nel checkout può comparire tra i file da aggiungere. |
| [CHANGELOG.md](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/CHANGELOG.md) | — | La prima voce è datata e versionata. Durante la sospensione descrive il sorgente su master. La data di pubblicazione va riesaminata quando si riprenderà il rilascio. M18. |
| [LICENSE](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/LICENSE) | — | Licenza MIT del progetto presente. Nel testo non ci sono condizioni tecniche per l’installazione. La verifica delle licenze di tutte le distribuzioni transitive non rientra in questo controllo del sorgente. |
| [README.md](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/README.md) | — | Verificati modalità Start, distinzione fra CSV e file DB e destinazione degli installer. I link della versione sospesa non servono chi installa oggi. M14, M18. |
| [docs/packaging.md](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/docs/packaging.md) | — | Descrive correttamente test web dell’eseguibile e collaudo installato separato. Gli eseguibili candidati sono senza identità di firma dell’editore o notarizzazione. B04. |
| [docs/rest-api.md](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/docs/rest-api.md) | — | Documenta confine per applicazione, ETag, token fidato e assenza di API dati. Va aggiunta la distinzione tra import JSON valido e definizione operativamente apribile. M12. |
| [docs/spec.md](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/docs/spec.md) | — | Mescola requisiti attuali, stato storico per fase e conteggi passati. Confrontare le promesse su PK, RLS e allegati con il comportamento verificato. A01, A08, M04, B01. |
| [main.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/main.py) | — | Avvio protetto per multiprocessing. Su Windows windowed gli stream assenti sono diretti a os.devnull, senza diagnostica visibile per una configurazione corrotta. M11. |
| [pyproject.toml](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/pyproject.toml) | — | Gruppi driver, limiti Python e dipendenze native per piattaforma. La maggior parte dei limiti è aperta verso l’alto. L’ambiente analizzato non è una distinta dei futuri binari. B04. |

### Core e metadati

| File | pytest | Osservazione |
|---|---:|---|
| [dbvisual/core/__init__.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/core/__init__.py) | 100% | Esportazioni pubbliche del core. Le correzioni dei driver e delle PK devono mantenere i contratti di queste funzioni per chi le importa. |
| [dbvisual/core/compiler.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/core/compiler.py) | 96% | Valori dei filtri legati ai parametri SQLAlchemy e join di FK composite. Il fallback consente join senza FK dichiarata per specifiche costruite fuori dal builder. M01, M12. |
| [dbvisual/core/connections.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/core/connections.py) | 81% | Connessione SQLite del target priva di attivazione FK. SQLCipher richiede un driver opzionale. Il test di connessione converte molti errori in False. A01, M05, B03. |
| [dbvisual/core/crud.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/core/crud.py) | 91% | Guardie su PK completa e valori attesi, rollback di batch ed eventi dopo commit. Commento su expected in contrasto con il percorso delete. A02, B01. |
| [dbvisual/core/duckdb_catalog.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/core/duckdb_catalog.py) | 86% | Il candidato B608 di Bandit concatena una clausola interna costante. Lo schema è bindato. Nessuna iniezione dimostrata in questo punto. Catalogo e vincoli sono letti separatamente. |
| [dbvisual/core/events.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/core/events.py) | 87% | Isola eccezioni dei dispatcher dagli esiti del commit. L’evento è in memoria e manca una garanzia di consegna dopo un’interruzione del processo. M09. |
| [dbvisual/core/introspect.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/core/introspect.py) | 89% | Risolve nomi completi e rifiuta ambiguità per nome breve. Le FK sono esposte per singola colonna e il chiamante deve ricostruire il vincolo intero, soprattutto nei dettagli. |
| [dbvisual/core/queryspec.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/core/queryspec.py) | 100% | Schema Pydantic tipizza operatori e tipi. Non impone unicità degli alias né integrità fra filtro, parametro e colonna scelta. M01, M12. |
| [dbvisual/core/readonly.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/core/readonly.py) | 76% | Una sola query e controllo transazionale per alcuni dialetti. In SQL Server il ramo specifico di transazione read-only è assente. I limiti dei privilegi vanno esplicitati. A07. |
| [dbvisual/core/schema_ddl.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/core/schema_ddl.py) | 83% | Quoting dei nomi e transazione SQLite esplicita. CREATE TABLE non è reversibile con il medesimo meccanismo in tutti i dialetti. M06. |
| [dbvisual/meta/__init__.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/meta/__init__.py) | 100% | Esporta i due store. Nessuna inizializzazione di rete o portachiavi durante il solo import di questo file. |
| [dbvisual/meta/attachments.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/meta/attachments.py) | 94% | ID limitato a 32 caratteri esadecimali e staging per editor. La normalizzazione del segmento rec_ è molti-a-uno. M04. |
| [dbvisual/meta/local_files.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/meta/local_files.py) | 76% | File temporaneo nella stessa directory, flush, fsync del file e replace. Non viene sincronizzata la directory dopo il rename. Distinguere atomicità della sostituzione e durabilità dopo perdita di alimentazione. |
| [dbvisual/meta/models.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/meta/models.py) | 100% | Nomi connessione/applicazione univoci. Viste e webhook referenziano la definizione con cascata. I riferimenti alle connessioni presenti nel JSON non sono FK del database dei metadati. A05, M02, M10. |
| [dbvisual/meta/secrets.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/meta/secrets.py) | 76% | Lock per il vault fallback e file cifrato. Disponibilità determinata dal tipo del backend. Un vault OS bloccato può generare errori dopo il controllo, e il passaggio fra backend non migra i segreti. M10. |
| [dbvisual/meta/store.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/meta/store.py) | 91% | Confronto condizionale di versione nei metadati e chiavi casuali per evitare riutilizzo. Cancellazioni a cascata, visibilità privata per identità e applicazioni Default. A05, A08, M02, M10. |

### Applicazione e servizi

| File | pytest | Osservazione |
|---|---:|---|
| [dbvisual/__init__.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/__init__.py) | 38% | La versione proviene dai metadati della distribuzione, con fallback al TOML. Un checkout non reinstallato nello stesso interprete può mostrare la versione della distribuzione presente. |
| [dbvisual/app/__init__.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/__init__.py) | — | Solo docstring di pacchetto. Il riferimento storico alle fasi non cambia l’inizializzazione. |
| [dbvisual/app/ai/__init__.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/ai/__init__.py) | — | Solo identificazione del pacchetto AI. Nessun caricamento di provider o invio dati all’importazione. |
| [dbvisual/app/ai/provider.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/ai/provider.py) | 96% | Gli endpoint dei provider sono stabiliti nel codice. Il prompt aggrega schema e richiesta. Il timeout HTTP è di 30 s, il contenuto della risposta viene letto integralmente. M08, M16, B01. |
| [dbvisual/app/ai/settings.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/ai/settings.py) | 100% | Preferenze in JSON, chiavi nel vault. Il salvataggio unifica le impostazioni. Il provider letto dal file è accettato come stringa e un valore sconosciuto fallisce più avanti. |
| [dbvisual/app/ai/ui.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/ai/ui.py) | 17% | Il generatore SQL passa per ensure_readonly prima di consegnare l’output. Generazione e introspezione avvengono nel callback sincrono. A07, M08. |
| [dbvisual/app/app_settings.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/app_settings.py) | 97% | Scritture atomiche sotto lock e controllo del tipo radice. JSON troncato interrompe il lettore usato dal launcher. M11. |
| [dbvisual/app/cli.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/cli.py) | 0% | get_startup_mode viene valutato costruendo le opzioni del parser. Il file corrotto condiziona anche un avvio con modalità esplicita. M11. |
| [dbvisual/app/database_files.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/database_files.py) | 89% | La creazione protegge un nome già esistente e pulisce gli errori. existing_database_path controlla il file prima della successiva apertura. M05. |
| [dbvisual/app/editor_changes.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/editor_changes.py) | 89% | La riconciliazione rilegge la chiave completa. install precede il commit e finish(False) annulla i file copiati. Il cleanup dopo commit è distinto dalla riuscita dei dati. M04, M15. |
| [dbvisual/app/editor_query.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/editor_query.py) | 78% | Pagina limitata a 500, ordine per PK completa. In assenza di PK la prima pagina è un’anteprima limitata e le successive sono precluse. M13. |
| [dbvisual/app/form_service.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/form_service.py) | 72% | Lookup distinti e custom SQL possono materializzare tutte le opzioni. FieldRule e controlli di invio hanno percorsi diversi. M03, M08. |
| [dbvisual/app/formula.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/formula.py) | 59% | Interprete AST con operatori permessi e limiti su dimensione/esponente. Il chiamante della griglia trasforma FormulaError in None, con scarsa diagnostica per l’autore della formula. A02, B02. |
| [dbvisual/app/identity.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/identity.py) | 100% | Email locale scrivibile. La docstring descrive l’identità vuota come RLS inattiva ma gli editor marcati RLS rifiutano di aprirsi. A08, B01. |
| [dbvisual/app/main.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/main.py) | 76% | In modalità web è controllato l’indirizzo loopback. Il desktop usa il percorso NiceGUI nativo. Il vincolo di ascolto locale è distinto dall’identità verificata del singolo utente. A08. |
| [dbvisual/app/master_detail_service.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/master_detail_service.py) | 95% | Guardia FK sui figli esistenti, transazione unica e propagazione della PK generata. Il suggerimento richiede un solo collegamento e un genitore a PK singola. Validazione dei dettagli differita. M12. |
| [dbvisual/app/query_builder.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/query_builder.py) | 85% | Builder esclude self-join e FK ambigue. La concatenazione tabella_colonna non garantisce alias univoci. M01. |
| [dbvisual/app/report_service.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/report_service.py) | 86% | Calcolo aggregati e pivot in float. Il pivot ripercorre tutte le righe per ogni serie e crea celle anche per combinazioni senza dati. A04, M08. |
| [dbvisual/app/rest_api.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/rest_api.py) | 94% | Bearer per applicazione, digest, ETag e scrittura condizionale sono presenti. Il corpo accettato non verifica tutte le invarianti necessarie ai consumatori. M12. |
| [dbvisual/app/rls.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/rls.py) | 100% | Selezione dei soli engine PostgreSQL e impostazioni di sessione quando la definizione lo richiede. Il ruolo e le policy effettivi non vengono verificati dal modulo. A08. |
| [dbvisual/app/schema_service.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/schema_service.py) | 95% | Validazione intestazioni duplicate, righe e interi con zeri iniziali. CSV senza scelta di PK, caricamento in grande e scrittura per foglio di calcolo. M06, M07, M08, M13. |
| [dbvisual/app/sheet_attachments.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/sheet_attachments.py) | 93% | Costruzione della chiave composta per concatenazione. Le funzioni helper di cancellazione per cartella hanno perimetro più ampio della rimozione per ID usata dal save revisionato. M04. |
| [dbvisual/app/sheet_service.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/sheet_service.py) | 81% | La firma dell’engine considera configurazione e credenziali. La cache è globale e ha voci diverse per impostazioni di sessione. Le operazioni usano i nomi e le chiavi forniti dalla vista. A02, A08, M01. |
| [dbvisual/app/shell.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/shell.py) | 17% | Menu visibile e chiudibile da tastiera, sezione corrente evidenziata. I link condivisi navigano direttamente, senza consultare lo stato degli editor. A03. |
| [dbvisual/app/snapshot_service.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/snapshot_service.py) | 100% | Escape dei valori HTML, stringhe esplicite nelle celle Excel e nomi file con UUID. Le righe da includere sono decise dal chiamante. Il file contiene dati in chiaro nella cartella utente. A09. |
| [dbvisual/app/state.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/state.py) | 92% | Bootstrap crea store e secret store e registra il dispatcher globale. db_path, data_dir e configurazione globale hanno ruoli distinti, da rispettare nel test di isolamento. |
| [dbvisual/app/validation.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/validation.py) | 74% | Provati valori non finiti, regex malformata e confronto fra datetime e date. Il controllo è in percorso interattivo per ogni modifica. M03. |
| [dbvisual/app/webhooks.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/webhooks.py) | 87% | Filtro per ID definizione e tabella, recapiti nel vault e log senza URL nel percorso di invio. Nuovo thread per ogni consegna. M09. |

### Pagine e componenti UI

| File | pytest | Osservazione |
|---|---:|---|
| [dbvisual/app/components/__init__.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/components/__init__.py) | — | Solo delimitazione del pacchetto. La registrazione delle route avviene altrove. |
| [dbvisual/app/components/change_review.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/components/change_review.py) | 7% | Preview, rilettura e retry del conflitto conservano una guardia di versione. Il valore di ritorno non distingue tutti i cambi omessi dal commit. La griglia di conflitto ha cinque colonne fisse. M15, B02. |
| [dbvisual/app/components/database_picker.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/components/database_picker.py) | 26% | Selezione singola nativa e selezione locale in web con annullamento conservativo. L’elenco completo ordina directory e file in memoria. Cambiare disco nel browser richiede l’inserimento della cartella se non raggiungibile risalendo. |
| [dbvisual/app/components/editor_query.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/components/editor_query.py) | 10% | Disattiva i salti di pagina con bozze e limita la dimensione. Gli errori caricando opzioni dipendenti hanno un percorso diverso dal caricamento della pagina. Il menu globale non richiama il controllo delle bozze. A03. |
| [dbvisual/app/components/form_field.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/components/form_field.py) | 18% | Scelta del widget per tipo e gestione di upload, lettura e cancellazione. TIME e TIMESTAMP ricevono il calendario. L’upload legge tutto il contenuto in memoria. M03, M08. |
| [dbvisual/app/components/form_layout.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/components/form_layout.py) | 21% | Il salvataggio verifica righe positive, somma delle larghezze e versione della definizione. Conservare il confronto con la versione originaria nelle future modifiche al layout. |
| [dbvisual/app/components/grid.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/components/grid.py) | 27% | Analizzati identità, snapshot, formule, editing, import TSV, totali e CSV. Collisioni tra metadati e colonne. Le formule vengono valutate prima della copia originale. A02, A04, M07. |
| [dbvisual/app/components/views_ui.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/components/views_ui.py) | 15% | La lista applica l’identità locale. La UI offre rimozione anche quando lo store la rifiuta. A08, B03. |
| [dbvisual/app/components/webhooks_ui.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/components/webhooks_ui.py) | 12% | Il pulsante Test avvia il poster su un thread. Il richiamo fallito viene assorbito in _safe_post e non comunicato al dialogo. M09, M10. |
| [dbvisual/app/pages/__init__.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/pages/__init__.py) | — | Solo docstring. Nessuna route viene registrata dal solo import di questo pacchetto. |
| [dbvisual/app/pages/about.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/pages/about.py) | 22% | Riporta la versione installata e offre collegamenti alla guida online e al repository. La guida offline rimane accessibile dall’intestazione. |
| [dbvisual/app/pages/applications.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/pages/applications.py) | 62% | La destinazione è registrata e raggiungibile ma mostra soltanto Coming soon. M17, B01. |
| [dbvisual/app/pages/connections.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/pages/connections.py) | 10% | Provati selezione file, lettura schema e conferma di rimozione. Il salvataggio delle credenziali ha più passaggi e mancano le opzioni avanzate server. M05, M10, M14. |
| [dbvisual/app/pages/forms.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/pages/forms.py) | 10% | Protegge cambio record attraverso il pager. Il pulsante Back naviga direttamente. La cancellazione di una definizione dalla lista è immediata. A03, A05, M02. |
| [dbvisual/app/pages/help.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/pages/help.py) | 40% | La guida offline conserva la bozza quando chiusa. La sezione Applications descrive una pagina placeholder. Le indicazioni sull’identità e sulle viste vanno allineate al modello di fiducia e al perimetro di esportazione. A08, A09, M17. |
| [dbvisual/app/pages/master_detail.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/pages/master_detail.py) | 8% | Cambio master provato nel browser. Caricamento integrale dei master e ricostruzione delle griglie dei dettagli. La scelta dei figli disambigua solo relazioni semplici. A03, A05, M02, M08. |
| [dbvisual/app/pages/reports.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/pages/reports.py) | 6% | Stato separato tra filtri AG Grid, ricerca server, viste e snapshot. Il load iniziale corre anche all’apertura. La creazione può lasciare Default dopo un errore successivo. A07, A09, M02. |
| [dbvisual/app/pages/schema.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/pages/schema.py) | 6% | Review e conferma sono presenti per DDL distruttivo e DDL AI. L’import carica il CSV completo. Il diagramma usa nomi tabella direttamente come identificatori Mermaid, fragili con spazi o punteggiatura. M06, M08, M13, M16. |
| [dbvisual/app/pages/settings.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/pages/settings.py) | 11% | Rotazione token invalida subito quello precedente. Il dialogo mostra il token una volta. Controllare nuova identità con editor esistenti e messaggi sulle policy. A08. |
| [dbvisual/app/pages/sheets.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/dbvisual/app/pages/sheets.py) | 11% | Apertura engine con contesto definizione per webhook, pager con protezione e transazione revisionata. Back e cancellazione dalla lista seguono percorsi diversi. A03, A05, M02. |

### Build, installer e workflow

| File | pytest | Osservazione |
|---|---:|---|
| [.github/workflows/desktop.yml](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/.github/workflows/desktop.yml) | — | Solo il push su release o il dispatch idoneo avviano i due build. L’architettura è esplicita nella matrice. Lo smoke gira in modalità web. B04. |
| [.github/workflows/release.yml](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/.github/workflows/release.yml) | — | Il publish è vincolato al ramo, alla versione e a entrambi gli asset. La procedura manuale cerca un build riuscito per lo stesso SHA. Il titolo Release su master da solo non pubblica. |
| [.github/workflows/tests.yml](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/.github/workflows/tests.yml) | — | La matrice Windows/macOS installa i driver ma non configura i DSN dei quattro server. Un workflow verde può includere quattro test di integrazione saltati. |
| [packaging/build-windows.ps1](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/packaging/build-windows.ps1) | — | Verifica firma Authenticode e soggetto Microsoft del runtime scaricato, poi invoca Inno Setup. La versione indicata dal redirect può cambiare fra due build. B04. |
| [packaging/windows.iss](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/packaging/windows.iss) | — | Installazione per utente, shortcut Start, rilevamento registro e inclusione del runtime offline. La firma Microsoft del runtime è distinta dalla firma dell’installer del prodotto. B04. |
| [scripts/build_desktop.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/scripts/build_desktop.py) | — | Controlla ARM64 sul Mac e specifica hidden imports. La compilazione si appoggia all’ambiente attivo. B04. |
| [scripts/download_installers.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/scripts/download_installers.py) | — | Verifica dimensione e digest prima del replace. Richiede entrambi gli asset per la versione del checkout. Durante la sospensione il 404 del tag è atteso. M18. |
| [scripts/release_notes.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/scripts/release_notes.py) | — | Controlla versione a quattro componenti, intestazione datata e assenza di Unreleased. Non verifica la corrispondenza tra la data scritta e l’effettiva pubblicazione. M18. |
| [scripts/smoke_desktop.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/scripts/smoke_desktop.py) | — | Esegue Chromium/WebKit contro il binario in modalità web. È utilizzabile come prova di layout e selezione web, non collauda la finestra Open File nativa. B04. |

### Test

| File | pytest | Osservazione |
|---|---:|---|
| [tests/__init__.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/tests/__init__.py) | — | Solo inizializzazione del pacchetto di test. Non imposta credenziali, rete o stato globale. |
| [tests/conftest.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/tests/conftest.py) | — | Fixture SQLite in memoria con parent e child. La creazione della FK non controlla che il motore la faccia rispettare. A01. |
| [tests/test_ai.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/tests/test_ai.py) | 12 test | Mock HTTP per provider, parsing e controllo delle query generate. Non verifica il messaggio sui dati trasmessi dal dialogo DDL. M16. |
| [tests/test_app_smoke.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/tests/test_app_smoke.py) | 2 test | Registra route ed esercita bootstrap temporaneo. Il test di registrazione non apre l’editor né verifica il comportamento dei comandi. A03, M17. |
| [tests/test_audit_regressions.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/tests/test_audit_regressions.py) | 8 test | Protegge transazione read-only SQLite, join composito, allegati con rollback, CSV e stringhe XLSX. Mancano collisioni di nome nella proiezione e filtri AG Grid nello snapshot. M01, A09. |
| [tests/test_compiler.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/tests/test_compiler.py) | 5 test | Compila join, IN, filtro assente e valori bindati. Non esercita un alias uguale a una colonna locale. M01. |
| [tests/test_crud.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/tests/test_crud.py) | 5 test | CRUD e rollback del batch SQLite. La prova rollback accetta Exception generica. Aggiungere una verifica separata della reale enforcement delle FK. A01. |
| [tests/test_database_files.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/tests/test_database_files.py) | 5 test | Creazione esclusiva, fallimento senza residui, file spostato e falso SQLite. Il selettore nativo viene simulato. M05, B04. |
| [tests/test_duckdb.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/tests/test_duckdb.py) | 3 test | Apertura memoria e file, introspezione e CRUD. Le prove non attestano le capacità esterne concesse all’engine dei report. A07. |
| [tests/test_editor_release.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/tests/test_editor_release.py) | 7 test | Copre pagina ordinata per PK composta, conflitti, retry, date, incolla TSV e chiavi generate DuckDB. Non tratta la collisione fra `__id__` applicativo e PK della tabella. A02. |
| [tests/test_encryption.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/tests/test_encryption.py) | 7 test | DuckDB cifrato viene esercitato. La prova SQLCipher reale è saltata senza driver. Due assert su Exception generica possono accettare un guasto diverso da quello atteso. |
| [tests/test_forms.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/tests/test_forms.py) | 13 test | Modello, lookup, regole, concorrenza e allegati. Le prove sui servizi non azionano il widget TIME nel browser né simulano uscita dal menu con bozza. A03, M03. |
| [tests/test_integration_dialects.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/tests/test_integration_dialects.py) | 1 test | Quattro server opzionali. Il DROP iniziale di un nome noto precede l’acquisizione della tabella da parte del test. A06. |
| [tests/test_introspect.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/tests/test_introspect.py) | 6 test | Verifica la struttura della FK riflessa e le PK. Il fatto che una relazione sia leggibile non verifica che un inserimento incoerente sia respinto. A01. |
| [tests/test_master_detail.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/tests/test_master_detail.py) | 10 test | Atomicità dei servizi e propagazione della chiave genitore. Registrare la route non esercita i pulsanti avanti e indietro con una modifica pendente. A03. |
| [tests/test_meta_secrets.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/tests/test_meta_secrets.py) | 6 test | Verifica i round-trip del fallback e la cifratura del vault. Il portachiavi reale è esplicitamente escluso e manca la prova di fallimento intermedio. M10. |
| [tests/test_meta_store.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/tests/test_meta_store.py) | 8 test | Verifica vincoli sui nomi, CRUD, ambito viste, lock e cascade. Serve una prova coordinata tra cancellazione della definizione e metadati segreti. M02, M10. |
| [tests/test_packaging_smoke.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/tests/test_packaging_smoke.py) | 5 test | Verifica moduli e driver importabili dall’interprete in uso, gestione di _MEIPASS e directory dati. Non installa i pacchetti di destinazione. B04. |
| [tests/test_reports.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/tests/test_reports.py) | 17 test | Pivot, gruppi, filtri e SQL personalizzato. I dati della suite non fanno emergere la perdita di precisione sulle somme Decimal verificata nella review. A04, A09. |
| [tests/test_rest_api.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/tests/test_rest_api.py) | 2 test | Due prove asincrone per autorizzazione, ETag e import. Aggiungere validazione semantica dei modelli salvati e concorrenza della stessa definizione. M12. |
| [tests/test_rls.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/tests/test_rls.py) | 7 test | Controlla costruzione delle impostazioni e propagazione della configurazione. Non dimostra l’efficacia di una policy su un database PostgreSQL reale con ruoli differenti. A08. |
| [tests/test_schema_ddl.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/tests/test_schema_ddl.py) | 8 test | Verifica composizione e round-trip locali su SQLite e DuckDB. La presenza della FK è rilevata nei metadati. Mancano orfani e DDL con commit implicito su MySQL. A01, M06. |
| [tests/test_schema_service.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/tests/test_schema_service.py) | 4 test | CSV ordinario, inferenza di tipo, generazione DDL simulata e registrazione della pagina. Mancano un’importazione da correggere riga per riga in Sheet e un export per foglio di calcolo. M07, M13. |
| [tests/test_session_settings.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/tests/test_session_settings.py) | 3 test | Verifica generazione dei comandi e comportamento dei dialetti. Non distingue da sola identità autenticata e preferenza locale. A08. |
| [tests/test_settings.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/tests/test_settings.py) | 7 test | Persistenza di preferenze, provider, chiave e modalità di avvio. Mancano recupero del JSON corrotto e fallimento del portachiavi OS durante il salvataggio. M10, M11. |
| [tests/test_sheet_attachments.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/tests/test_sheet_attachments.py) | 5 test | Controlla metadati, upload, rimozione e cascade con chiavi ordinarie. Nessun caso iniziale distingue le due PK composte della prova. M04. |
| [tests/test_sheet_enrichments.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/tests/test_sheet_enrichments.py) | 14 test | Verifica formule consentite, regole di formato e locking. Mancano NaN, data/ora e regex non compilabile. M03. |
| [tests/test_sheets.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/tests/test_sheets.py) | 9 test | Verifica operazioni su tabella principale, colonna correlata non modificabile e rollback. Non copre i nomi tecnici del client come vere colonne DB. A02. |
| [tests/test_snapshots.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/tests/test_snapshots.py) | 6 test | Esercita gli scrittori HTML/XLSX partendo da righe passate direttamente. Non verifica che siano le stesse righe lasciate visibili dai filtri browser. A09. |
| [tests/test_webhooks.py](https://github.com/stefanofante/visualdb/blob/0a6a9c1e45ff4566a50708f37bfe10ffacf36a80/tests/test_webhooks.py) | 8 test | Poster iniettato e prove di rendering, selezione ed errore. Non misura coda, saturazione o spegnimento con notifiche pendenti. M09. |

## Ordine di correzione

1. Proteggere dati e bozze. Chiudere A01–A06, poi M01 e M03–M06. Includere la prova negativa nel modulo di test che oggi lascia passare il difetto.
2. Fissare i confini di accesso e di esportazione. Allineare engine di report, identità, snapshot e import REST ai contratti scelti. Verificare anche la gestione dei segreti quando il secondo passo fallisce.
3. Provare di nuovo il percorso su un portatile. Usare un database SQLite con relazioni e un CSV senza chiave. Partire da Apri, arrivare a una modifica persistita, quindi esportare lo stesso sottoinsieme visualizzato. Misurare il comportamento su un report grande.
4. Ripulire commenti e documenti insieme ai difetti a cui si riferiscono. Aggiornare le informazioni pubbliche di download. Il passaggio a installer e tag resta sospeso.
