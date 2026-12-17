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
from editions.acustica.localization import label as localized_label, definition_name
from dbvisual import __version__
from dbvisual.i18n import t

PROFILE = user_data_path("DBVisual-ACUSTICA", appauthor=False)
# Use the stored definition names as database keys in every UI language.
GROUPS = [
    (definition_name("acustica.group0"), [
        ("rt_scenario", definition_name("acustica.rt_scenario")),
        ("rt_surface", definition_name("acustica.rt_surface")),
        ("rt_surface_band", definition_name("acustica.rt_surface_band")),
        ("rt_band", definition_name("acustica.rt_band")),
        ("rt_occupancy", definition_name("acustica.rt_occupancy")),
        ("rt_source", definition_name("acustica.rt_source")),
        ("rt_distance", definition_name("acustica.rt_distance")),
        ("rt_calibration", definition_name("acustica.rt_calibration")),
    ], [
        ("riverbero", definition_name("acustica.riverbero")),
        ("campo_sonoro", definition_name("acustica.campo_sonoro")),
        ("calibrazione", definition_name("acustica.calibrazione")),
    ]),
    (definition_name("acustica.group1"), [
        ("strati", definition_name("acustica.strati")),
    ], [
        ("potere_fonoisolante", definition_name("acustica.potere_fonoisolante")),
        ("massa_frequenza", definition_name("acustica.massa_frequenza")),
    ]),
    (definition_name("acustica.group2"), [
        ("geometria_barriera", definition_name("acustica.geometria_barriera")),
        ("spettro_barriera", definition_name("acustica.spettro_barriera")),
    ], [
        ("diffrazione", definition_name("acustica.diffrazione")),
        ("livelli_barriera", definition_name("acustica.livelli_barriera")),
    ]),
    (definition_name("acustica.group3"), [
        ("sala", definition_name("acustica.sala")),
    ], [
        ("modi", definition_name("acustica.modi")),
        ("conteggio_modale", definition_name("acustica.conteggio_modale")),
        ("intervalli_modali", definition_name("acustica.intervalli_modali")),
        ("dimensionamento_sala", definition_name("acustica.dimensionamento_sala")),
    ]),
    (definition_name("acustica.group4"), [
        ("spettro_tonale", definition_name("acustica.spettro_tonale")),
    ], [
        ("toni", definition_name("acustica.toni")),
    ]),
    (definition_name("acustica.group5"), [
        ("spettri_edilizia", definition_name("acustica.spettri_edilizia")),
    ], [
        ("prospetti", definition_name("acustica.prospetti")),
        ("elementi_edilizia", definition_name("acustica.elementi_edilizia")),
        ("verifica_spettri", definition_name("acustica.verifica_spettri")),
        ("indici_spettri", definition_name("acustica.indici_spettri")),
    ]),
    (definition_name("acustica.group6"), [
        ("pr_caso", definition_name("acustica.pr_caso")),
        ("pr_elemento", definition_name("acustica.pr_elemento")),
        ("pr_prestazione", definition_name("acustica.pr_prestazione")),
        ("pr_giunto", definition_name("acustica.pr_giunto")),
        ("pr_accoppiamento", definition_name("acustica.pr_accoppiamento")),
        ("pr_forma", definition_name("acustica.pr_forma")),
        ("pr_rivestimento", definition_name("acustica.pr_rivestimento")),
    ], [
        ("pr_spettro_elemento", definition_name("acustica.pr_spettro_elemento")),
        ("pr_trasmissioni", definition_name("acustica.pr_trasmissioni")),
        ("pr_previsione", definition_name("acustica.pr_previsione")),
        ("pr_indici", definition_name("acustica.pr_indici")),
        ("pr_diretto_globale", definition_name("acustica.pr_diretto_globale")),
    ]),
    (definition_name("acustica.group7"), [
        ("misure_livelli", definition_name("acustica.misure_livelli")),
        ("propagazione", definition_name("acustica.propagazione")),
        ("livelli_banda", definition_name("acustica.livelli_banda")),
        ("periodi", definition_name("acustica.periodi")),
        ("percentile", definition_name("acustica.percentile")),
    ], [
        ("operazioni_livelli", definition_name("acustica.operazioni_livelli")),
        ("conversioni", definition_name("acustica.conversioni")),
        ("medie_periodi", definition_name("acustica.medie_periodi")),
        ("indicatori_giornalieri", definition_name("acustica.indicatori_giornalieri")),
        ("livello_percentile", definition_name("acustica.livello_percentile")),
        ("ponderati", definition_name("acustica.ponderati")),
        ("totali_ponderati", definition_name("acustica.totali_ponderati")),
    ]),
]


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
            from editions.acustica.prediction import migrate_legacy_database
            migrate_legacy_database(legacy)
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
        raise RuntimeError(t("acustica.already_running")) from None
    try:
        install_math()
        catalogue = setup(PROFILE)
        from dbvisual.app import workspace
        from dbvisual.app.catalog import binding
        from dbvisual.app.state import get_state
        workspace.catalogue = "/acustica"
        for book, ids, _, _ in catalogue.values():
            definition = get_state().store.get_definition(next(iter(ids.values())))
            workspace.register_workbook(binding(definition)["connection_id"], book.source, "/acustica/" + book.key)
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
                    ui.label(f'DBVisual ACUSTICA {__version__}').classes('text-2xl font-bold').props('data-testid=acustica-version')
                    ui.button(t("acustica.ui0"),icon='power_settings_new',on_click=app.shutdown).props('flat')
                ui.link(t("acustica.ui3"),"/modelli-edilizi")
                with ui.grid().classes('w-full grid-cols-1 lg:grid-cols-2 gap-4'):
                    for book in BOOKS:
                        with ui.column().classes('gap-0'):
                            ui.link(book.source, '/acustica/' + book.key).classes('text-lg')
                            ui.label(localized_label(GROUPS[book.group][0])).classes('text-sm')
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
            row = get_state().store.get_connection(binding(get_state().store.get_definition(
                next(iter(ids.values()))))["connection_id"])
            get_state().store.record_open(row)
            groups = groups_for(book, GROUPS)
            group = next((g for g in groups if g[1][0][0] == section), groups[0])
            with frame():
                with ui.row():
                    if book.key == 'tonale':
                        ui.link(t('help.4cf84b3175b7'), notebook_url(tonal_notebook))
                    for g in groups:
                        if g != group:
                            ui.link(localized_label(g[0]), f'/acustica/{book.key}?section={g[1][0][0]}')
                worksheet(group, ids, engine, metadata, book)
        @ui.page('/modelli-edilizi')
        def building_model_help():
            with frame():
                ui.label(t("acustica.ui3")).classes("text-2xl font-bold")
                for i in range(5):
                    ui.label(t(f"acustica.guide{i}_0")).classes("text-lg font-semibold")
                    ui.markdown(str(t(f"acustica.guide{i}_1"))).classes("max-w-3xl whitespace-pre-line")
                ui.markdown(str(t("acustica.model_references")))
        main.bootstrap=lambda: None
        main.TITLE='DBVisual ACUSTICA'
        with closing(socket.socket()) as s:
            s.bind(('127.0.0.1',0))
            port=s.getsockname()[1]
        import webview  # noqa: F401 - Load the native backend before opening the window.
        main.run(mode='desktop',port=port)
    finally:
        lock.release()

