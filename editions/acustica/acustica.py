"""Acoustic model definitions for the DBVisual demo catalog."""
from __future__ import annotations
from functools import lru_cache
from pathlib import Path
from editions.acustica.workbooks import BOOKS, groups_for, register_math
import sqlite3
from editions.acustica.localization import definition_name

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
    saved = store.list_connections()
    cid = next((x['id'] for x in saved if x["dialect"] == "sqlite"
                and x.get('database') == str(db)), None)
    if cid is None:
        taken = {item["name"].casefold() for item in saved}
        base = "ACUSTICA · " + db.stem
        name, number = base, 1
        while name.casefold() in taken:
            number += 1
            name = f"{base} {number}"
        cid = store.create_connection(name, 'sqlite', database=str(db))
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
