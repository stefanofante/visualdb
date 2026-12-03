"""DBVisual ACUSTICA, native desktop edition."""
from __future__ import annotations
from functools import lru_cache
from pathlib import Path
import os
from editions.acustica.workbooks import BOOKS, groups_for, install_book, register_math
import socket
import sqlite3
from platformdirs import user_data_path
from contextlib import closing
from editions.acustica.lingua_acustica import label as traduci
from dbvisual.i18n import t

HERE = Path(__file__).resolve().parent
PROFILE = user_data_path("DBVisual-ACUSTICA", appauthor=False)
GROUPS = [
 ("Riverberazione e trattamento", [("rt_scenario","Ambienti"),("rt_surface","Superfici"),("rt_surface_band","Coefficienti di assorbimento"),("rt_band","Bande e assorbimento delle sedute"),("rt_occupancy","Occupazione"),("rt_source","Sorgente"),("rt_distance","Distanze"),("rt_calibration","Calibrazione")], [("riverbero","T60 e obiettivo per banda"),("campo_sonoro","Livello a distanza"),("calibrazione","Pressione e potenza")]),
 ("Potere fonoisolante per massa", [("strati","Materiali e spessori")],[("potere_fonoisolante","Rw secondo i sei metodi"),("massa_frequenza","Isolamento per frequenza")]),
 ("Barriera acustica",[("geometria_barriera","Geometria e correzioni"),("spettro_barriera","Spettro della sorgente")],[("diffrazione","Diffrazione per banda"),("livelli_barriera","Livello globale con e senza barriera")]),
 ("Modi della sala rettangolare",[("sala","Dimensioni e velocità del suono")],[("modi","Frequenze e spaziatura dei modi"),("conteggio_modale","Numero di modi per terzo di ottava"),("intervalli_modali","Intervalli e coincidenze"),("dimensionamento_sala","Dimensioni per rapporto geometrico")]),
 ("Ricerca della componente tonale",[("spettro_tonale","Livelli in terzi di ottava")],[("toni","Picchi e confronto delle due isofoniche")]),
 ("Pareti, facciate e solai",[("spettri_edilizia","Spettri per prospetto")],[("prospetti","Indici e adattamenti originali"),("elementi_edilizia","Stratigrafie dei prospetti"),("verifica_spettri","Scarti dalla curva di riferimento"),("indici_spettri","Indici ricalcolati dagli spettri")]),
 ("Previsione edilizia per bande",[("pr_caso","Casi e geometria"),("pr_elemento","Elementi, superfici e masse"),("pr_prestazione","Prestazioni e rivestimenti per banda"),("pr_giunto","Percorsi e giunti"),("pr_accoppiamento","Dati di accoppiamento per banda"),("pr_forma","Forma di facciata per banda"),("pr_rivestimento","Rivestimenti dei prospetti")],[("pr_spettro_elemento","Spettri impiegati nel calcolo"),("pr_trasmissioni","Contributi dei percorsi laterali"),("pr_previsione","Spettro previsto e stato degli ingressi"),("pr_indici","Indici previsti su 16 bande"),("pr_diretto_globale","Stima diretta dai dati globali del prospetto")]),
 ("Operazioni sui livelli",[("misure_livelli","Livelli, orari e durate"),("propagazione","Distanza, sorgente e fondo"),("livelli_banda","Spettro da ponderare"),("periodi","Orari dei periodi"),("percentile","Percentuale di superamento")],[("operazioni_livelli","Somma energetica, media e Leq"),("conversioni","Propagazione e conversioni"),("medie_periodi","Leq giorno, sera e notte"),("indicatori_giornalieri","Lden e CNEL"),("livello_percentile","Livello di superamento"),("ponderati","Livelli A e C per banda"),("totali_ponderati","Livelli globali A e C")])
]
NOTES = {"Previsione edilizia per bande":"Aprire un caso o uno dei tre esempi. Usare R e Ln in opera per banda. Indicare 0 per una correzione nulla. Per il giunto scegliere Dv in opera, K con lunghezze di assorbimento, oppure T/croce rigidi per elementi massivi. La stima di massa è facoltativa e usa la formula del foglio per parete in CLS. Il report dello spettro segnala i dati mancanti.","Barriera acustica":"Inserire le distanze orizzontali dai due lati della barriera. Il livello schermato è disponibile quando il bordo intercetta la linea sorgente–ricettore.",
"Pareti, facciate e solai":"Selezionare il prospetto tramite il suo ID. Il ricalcolo usa i livelli di banda e trasla la curva del prospetto a passi di 1 dB. Stratigrafie e termini di adattamento sono valori del documento originale.",
"Ricerca della componente tonale":"Confronto fra i due metodi del foglio. Il controllo vale 1 se nessuna banda supera la curva al decimo di dB.",
"Modi della sala rettangolare":"Il calcolo usa le 999 terne di indici del modello originale."}
@lru_cache(maxsize=1)
def install_math():
    from sqlalchemy import event
    from sqlalchemy.engine import Engine
    filenames = {b.key + ".sqlite" for b in BOOKS} | {"ACUSTICA.sqlite", "DBVisual_Demo.sqlite"}
    @event.listens_for(Engine, 'connect')
    def sql_math(conn, _record):
        if not isinstance(conn,sqlite3.Connection):
            return
        filename = conn.execute("PRAGMA database_list").fetchone()[2]
        if Path(filename).name in filenames:
            register_math(conn)

def register_book(state, book, db, application=None):
    from dbvisual.app.definitions import validated_json
    from dbvisual.app.form_service import FormSpec, FieldConfig
    from dbvisual.app.report_service import ReportSpec
    from dbvisual.app.query_builder import build_queryspec
    from dbvisual.app.sheet_service import resolve_saved_engine, SheetSpec
    store = state.store
    cid = next((x['id'] for x in store.list_connections() if x.get('database') == str(db)), None)
    if cid is None:
        cid = store.create_connection(db.stem, 'sqlite', database=str(db))
    engine, meta = resolve_saved_engine(store.get_connection(cid), state.secrets, refresh=True)
    app_id = store.get_or_create_application(application or book.source)
    ids = {(r['kind'],r['name']):r['id'] for r in store.list_definitions(app_id)}
    for _, forms, reports in groups_for(book, GROUPS):
        for kind,items in [('form',forms),('report',reports),('sheet',forms)]:
            for table,label in items:
                if kind == "sheet":
                    label = "Sheet · " + label
                if (kind,label) in ids: continue
                if kind=='form':
                    cols=list(meta.tables[table].columns.keys())
                    model=FormSpec(connection_id=cid,spec=build_queryspec(meta,table,cols,[]),fields=[FieldConfig(field=c,label=c.replace('_',' ').capitalize(),width=6) for c in cols])
                elif kind == 'sheet':
                    model = SheetSpec(connection_id=cid, spec=build_queryspec(meta,table,list(meta.tables[table].columns.keys()),[]))
                else:
                    model=ReportSpec(connection_id=cid,source='custom',custom_sql='SELECT * FROM '+table)
                data=validated_json(kind,model.model_dump(mode='json'),store)
                ids[kind,label]=store.create_definition_in(app_id,kind,label,data)
    return book, ids, engine, meta

def setup(profile):
    from filelock import FileLock
    from dbvisual.app.state import init_state
    profile.mkdir(exist_ok=True,parents=True)
    state=init_state(profile/'catalogo.sqlite',use_keyring=False,data_dir=profile)
    catalogue = {}
    with FileLock(str(profile/'catalogo.lock')):
        legacy = profile/'ACUSTICA.sqlite'
        if legacy.exists():
            from editions.acustica.previsione import aggiorna
            aggiorna(legacy)
        for book in BOOKS:
            db = install_book(book, GROUPS, profile)
            catalogue[book.key] = register_book(state, book, db)
    return catalogue

def run():
    from nicegui import ui,app
    from filelock import FileLock,Timeout
    from dbvisual.app import main
    from dbvisual.app.shell import frame
    PROFILE.mkdir(parents=True, exist_ok=True)
    lock = FileLock(str(PROFILE / "native-running.lock"))
    try:
        lock.acquire(timeout=0)
    except Timeout:
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes

            user32 = ctypes.windll.user32
            user32.FindWindowW.restype = wintypes.HWND
            window = user32.FindWindowW(None, "DBVisual ACUSTICA")
            if window:
                user32.ShowWindow(wintypes.HWND(window), 9)  # SW_RESTORE
                if user32.SetForegroundWindow(wintypes.HWND(window)):
                    return
        raise RuntimeError("DBVisual ACUSTICA è già in esecuzione. Controllare la finestra nella barra delle applicazioni.")
    try:
        install_math()
        catalogue = setup(PROFILE)
        from dbvisual.demo.workbook_samples import ensure_tonal_notebook
        from dbvisual.app.notebook_store import notebook_url
        tonal_notebook = 'ACUSTICA - ISO 226'
        ensure_tonal_notebook(catalogue['tonale'][1], PROFILE, tonal_notebook)
        from editions.acustica.worksheet import worksheet
        from dbvisual.app.pages import forms as forms_page
        form_routes = {ids['form', name]: (group, table, book, ids, engine, metadata)
                       for book, ids, engine, metadata in catalogue.values()
                       for group in groups_for(book, GROUPS) for table, name in group[1]}
        def open_acoustic_form(definition_id):
            entry = form_routes.get(definition_id)
            if entry is None:
                return False
            group, table, book, ids, engine, metadata = entry
            worksheet(group, ids, engine, metadata, book, input_table=table)
            return True
        forms_page.open_acoustic_form = open_acoustic_form
        @ui.page('/acustica')
        def home():
            with frame():
                if os.environ.get("DBVISUAL_NATIVE_TEST"):
                    async def check_native_window():
                        ready = await ui.run_javascript("Boolean(window.pywebview?.api) && document.title.includes('ACUSTICA')", timeout=10)
                        if ready:
                            Path(os.environ["DBVISUAL_NATIVE_TEST"]).write_text(f"{len(catalogue)} {port}", encoding="ascii")
                    ui.timer(1, check_native_window)
                with ui.row().classes('items-center justify-between w-full'):
                    ui.label('DBVisual ACUSTICA').classes('text-2xl font-bold')
                    ui.button(traduci('Chiudi applicazione'),icon='power_settings_new',on_click=app.shutdown).props('flat')
                ui.link(traduci("Istruzioni e riferimenti per la previsione edilizia"),"/modelli-edilizi")
                with ui.grid().classes('w-full grid-cols-1 lg:grid-cols-2 gap-4'):
                    for book in BOOKS:
                        with ui.column().classes('gap-0'):
                            ui.link(book.source, '/acustica/' + book.key).classes('text-lg')
                            ui.label(traduci(GROUPS[book.group][0])).classes('text-sm')
        @ui.page('/acustica/{calculation}')
        def calculation_page(calculation: str, section: str = ''):
            from fastapi import HTTPException
            legacy_routes = {group[1][0][0]: (book.key, group[1][0][0])
                             for book in reversed(BOOKS) for group in groups_for(book, GROUPS)}
            if calculation not in catalogue and calculation in legacy_routes:
                calculation, section = legacy_routes[calculation]
            if calculation not in catalogue:
                raise HTTPException(404)
            book, ids, engine, metadata = catalogue[calculation]
            groups = groups_for(book, GROUPS)
            group = next((g for g in groups if g[1][0][0] == section), groups[0])
            with frame():
                with ui.row():
                    if book.key == 'tonale':
                        ui.link(t('help.4cf84b3175b7'), notebook_url(tonal_notebook))
                    for g in groups:
                        if g != group:
                            ui.link(traduci(g[0]), f'/acustica/{book.key}?section={g[1][0][0]}')
                worksheet(group, ids, engine, metadata, book)
        @ui.page('/modelli-edilizi')
        def istruzioni():
            with frame():
                ui.label(traduci("Istruzioni e riferimenti per la previsione edilizia")).classes("text-2xl font-bold")
                for i in range(5):
                    ui.label(t(f"acustica.guide{i}_0")).classes("text-lg font-semibold")
                    ui.markdown(str(t(f"acustica.guide{i}_1"))).classes("max-w-3xl whitespace-pre-line")
                ui.markdown((HERE/"guida_modelli.md").read_text(encoding="utf-8").split("## Riferimenti del modello")[1])
        main.bootstrap=lambda: None
        main.TITLE='DBVisual ACUSTICA'
        with closing(socket.socket()) as s:
            s.bind(('127.0.0.1',0))
            port=s.getsockname()[1]
        import webview  # required for the native window
        main.run(mode='desktop',port=port)
    finally:
        lock.release()

