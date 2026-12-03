# Previsione edilizia

Aprire **Previsione edilizia per bande**. Le tre schede “Esempio” contengono ingressi sintetici completi. Per ripetere una prova, cambiare un ingresso nella maschera, salvare e riaprire lo spettro previsto.

## Pareti

Definire l’elemento separatore e i percorsi laterali Df, Fd e Ff per ogni bordo pertinente. La superficie dei componenti diretti deve coincidere con quella di separazione. Nella scheda delle prestazioni inserire il potere fonoisolante in opera R(f) per ciascun elemento. Per il diretto si aggiunge il miglioramento ΔR. Per ogni percorso aereo indicare il miglioramento complessivo ΔRij. Inserire esplicitamente zero per un rivestimento assente.

Si può abilitare **stima massa** per un elemento compatibile con la relazione empirica del foglio originale per parete in CLS. In mancanza di R(f) viene usato 18 log₁₀(m′ f) − 44, con m′ in kg/m² e f in Hz. Un valore di banda inserito manualmente ha precedenza. Per doppi paramenti, serramenti e componenti leggeri usare prestazioni specifiche. Rw e massa da soli non identificano lo spettro.

## Facciate

Inserire superficie totale vista dall’interno, area opaca netta, superfici degli infissi e rispettivi R(f). Per ogni piccolo elemento tecnico usare una riga di ruolo “piccolo” e il suo Dn,e(f). Ogni sua riga rappresenta un elemento e ha area di riferimento 10 m². Compilare il volume ricevente, T₀ e ΔLfs(f). Dichiarare il numero di percorsi laterali inclusi. Il valore per banda è D₂m,nT. Nei due casi importati l’area opaca deriva dalla differenza fra 16,20 m² di facciata e 6,24 m² di infissi.

## Solai

Per il solaio separatore inserire Ln in opera, attenuazione del pavimento ΔL e del controsoffitto ΔLd. Per i percorsi dal solaio alle superfici riceventi servono anche Ri e Rj, il miglioramento ΔRj sul lato ricevente e l’accoppiamento del giunto. I livelli dei percorsi si sommano in energia. Nel prospetto “Solaio 3” la sottrazione globale 63 − 24 dà 39 dB per il solo contributo diretto stimato. Il valore dichiarato per l’intero edificio è 50,5 dB.

## Giunti e accoppiamento

Specificare le superfici dei due elementi i e j. Il metodo **Dv** usa la differenza di livello di velocità mediata sulle due direzioni, in opera e per banda. **K** usa Kij, la lunghezza del giunto e le lunghezze di assorbimento equivalenti ai e aj per banda. Le opzioni **T** e **croce** stimano Kij dalle relazioni empiriche per giunti rigidi di elementi massivi omogenei. Richiedono direzione del percorso, massa dell’elemento perpendicolare e massa di i. Per altri giunti o costruzioni usare valori caratterizzati. Con i metodi K, T e croce la conversione in Dv è Kij − 10 log₁₀(lij/√(ai aj)). Usare dati in opera coerenti; l’applicazione non converte automaticamente risultati di laboratorio per tempi di riverberazione strutturali diversi.

## Lettura dei risultati

**Contributi dei percorsi laterali** mostra Kij, Dv e la prestazione del singolo percorso. **Spettro previsto** somma i contributi e indica gli ingressi incompleti. **Indici previsti** usa le sedici bande 100–3150 Hz e uno spostamento a passi interi della curva di riferimento. Le schede originali, comprese le loro curve traslate a mezzi decibel, sono consultabili in **Pareti, facciate e solai**. Il report della stima globale diretta usa esclusivamente l’indice dell’elemento e il miglioramento globale dichiarato.

## Riferimenti del modello

- ISO 12354-1:2017, trasmissione aerea fra ambienti; ISO 12354-2:2017, calpestio; ISO 12354-3:2017, facciate.
- NRC, *Guide to Calculating Airborne Sound Transmission in Buildings*, RR-331, 4a edizione, capitolo 1.
- *Use of the ISO 12354 Standard for the Prediction of the Sound Insulation of Timber Buildings*, BSA 2019, equazioni 4–6 per la trasmissione del calpestio.
- ANIT, *Manuale di progettazione acustica in edilizia*, giunti rigidi a T e a croce. Le relazioni implementate sono quelle empiriche del manuale.
- ISO 717-1 e ISO 717-2, valutazione mediante curve di riferimento.
