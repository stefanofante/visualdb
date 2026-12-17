"""Editable worksheet and live results for the acoustic catalogue."""
from decimal import Decimal, InvalidOperation
from math import isfinite
from statistics import mean

from nicegui import ui
from sqlalchemy import String, column, literal_column, select, table as sql_table, update
from sqlalchemy.exc import SQLAlchemyError

from dbvisual.core.events import CrudEvent, emit
from dbvisual.i18n import t
from editions.acustica.localization import field, label

# Each workbench starts with the input and result normally used for a variation.
DEFAULTS = {
    'rt_scenario': ('rt_surface', 'riverbero'),
    'spettri_edilizia': ('spettri_edilizia', 'verifica_spettri'),
    'pr_caso': ('pr_caso', 'pr_previsione'),
}
CHARTS = {
    'diffrazione': ('hz', ['lp_db', 'lp_schermato_db'], 'dB'),
    'riverbero': ('centre_hz', ['t60_s', 'obiettivo_s'], 's'),
    'massa_frequenza': ('hz', ['r_db'], 'dB'),
    'toni': ('hz', ['livello_db', 'curva_2003_db', 'curva_precedente_db'], 'dB'),
    'conteggio_modale': ('hz', ['numero_modi'], ''),
    'verifica_spettri': ('hz', ['livello_db', 'riferimento_originale_db'], 'dB'),
    'pr_previsione': ('hz', ['previsione_db'], 'dB'),
    'ponderati': ('hz', ['lp_db', 'la_db', 'lc_db'], 'dB'),
}
SCOPES = {
    'rt_scenario': ('rt_scenario', 'scenario', 'title'),
    'spettri_edilizia': ('prospetti', 'id', 'file_origine'),
    'pr_caso': ('pr_caso', 'id', 'nome'),
}


def _input_value(raw, kind):
    """Parse edited values without truncating integers or turning "0" into True."""
    if raw in (None, ''):
        return None
    if kind is bool:
        flag = str(raw).strip().lower()
        if flag not in ('true', 'false', '1', '0'):
            raise ValueError(raw)
        return flag in ('true', '1')
    if kind in (float, int, Decimal):
        try:
            number = Decimal(str(raw).strip().replace(',', '.'))
        except InvalidOperation as error:
            raise ValueError(raw) from error
        if not number.is_finite():
            raise ValueError(raw)
        if kind is int and (number != number.to_integral_value() or
                            not -(2**63) <= number < 2**63):
            raise ValueError(raw)
        value = kind(number)
        if kind is float and (not isfinite(value) or (value == 0 and number != 0)):
            raise ValueError(raw)
        return value
    return kind(raw)


def _related_rows(engine, child, link, parent, identifier, scope, key):
    """Select one scenario in the DB, including cases with many thousands of bands."""
    ids = select(parent.c[identifier]).where(parent.c[scope] == key)
    # Calculation views are not necessarily in the reflected input metadata.
    if isinstance(child, str):
        view = sql_table(child, column(link))
        stmt = select(literal_column("*")).select_from(view).where(view.c[link].in_(ids))
    else:
        stmt = select(child).where(child.c[link].in_(ids))
    with engine.connect() as conn:
        return [dict(row) for row in conn.execute(stmt).mappings()]


def worksheet(group, ids, engine, metadata, book, input_table=None, shared_demo=False):
    from editions.acustica.workbook_ui import workbook_tabs
    ui.label(book.source).classes('text-xl font-semibold')
    with workbook_tabs(engine, book, shared_demo, anchor=next(iter(ids.values()))):
        calculation(group, ids, engine, metadata, input_table, book.key if shared_demo else None)


def calculation(group, ids, engine, metadata, input_table, demo_key):
    from editions.acustica.workbook_ui import python_button

    title, inputs, outputs = group
    first = inputs[0][0]
    input_names, output_names = dict(inputs), dict(outputs)
    initial_input, initial_output = DEFAULTS.get(first, (first, outputs[0][0]))
    if input_table in input_names:
        initial_input = input_table
    tables = metadata.tables
    # SQLAlchemy reflects input tables; calculation views are read-only.
    def rows(name, **filters):
        with engine.connect() as conn:
            from sqlalchemy import text
            # Identifiers here come exclusively from the built-in catalogue and schema.
            where = ' AND '.join(f'"{key}" = :{key}' for key in filters)
            query = f'SELECT * FROM "{name}"' + (' WHERE ' + where if where else '')
            return [dict(row) for row in conn.execute(text(query), filters).mappings()]

    ui.label(label(title)).classes('text-lg font-medium')
    case = occupancy = None
    with ui.row().classes('w-full items-center gap-3 flex-wrap'):
        if first in SCOPES:
            table, key, caption = SCOPES[first]
            choices = {r[key]: r[caption] for r in rows(table)}
            default_case = next(iter(choices), None)
            if first == 'pr_caso':
                complete = {r['nome'] for r in rows('pr_indici') if r['indice_db'] is not None}
                default_case = next((k for k, v in choices.items() if v in complete), default_case)
            case = ui.select(choices, value=default_case, label=field(caption)).props('outlined dense').classes('w-56')
        if first == 'rt_scenario':
            choices = {r['occupied_fraction']: f"{r['occupied_fraction']:.0%}" for r in rows('rt_occupancy')}
            occupancy = ui.select(choices, value=next(iter(choices), None), label=t('acustica.rt_occupancy')).props('outlined dense').classes('w-44')
        split = ui.toggle({'auto': t('acustica.auto_layout'), 'stack': t('acustica.stacked_layout')},
                          value='auto').props('dense no-caps')

    def selected_rows(name):
        if not case:
            return rows(name)
        key = case.value
        if key is None:
            return []
        caption = case.options[key]
        if first == 'rt_scenario':
            if name in ('rt_scenario', 'rt_surface'):
                return rows(name, scenario=key)
            if name == 'riverbero':
                return rows(name, scenario_title=caption, occupied_fraction=occupancy.value)
            if name == 'campo_sonoro':
                return rows(name, scenario_title=caption)
            if name == 'rt_surface_band':
                return _related_rows(engine, tables[name], 'surface_id', tables['rt_surface'],
                                     'surface_id', 'scenario', key)
        if first == 'spettri_edilizia':
            if name in ('spettri_edilizia', 'elementi_edilizia'):
                return rows(name, prospetto_id=key)
            return rows(name, file_origine=caption)
        if first == 'pr_caso':
            if name == 'pr_caso':
                return rows(name, id=key)
            if name in ('pr_indici', 'pr_diretto_globale'):
                return rows(name, nome=caption)
            if name in ('pr_prestazione', 'pr_spettro_elemento', 'pr_rivestimento', 'pr_accoppiamento'):
                join = 'giunto' if name == 'pr_accoppiamento' else 'elemento'
                return _related_rows(engine, tables.get(name, name), join, tables['pr_' + join],
                                     'id', 'caso', key)
            return rows(name, caso=key)
        return rows(name)

    def format_number(value):
        return '—' if value is None else f'{value:.2f}'

    def chart(name, data):
        if name not in CHARTS or not data:
            return
        x, ys, unit = CHARTS[name]
        data = sorted(data, key=lambda row: row[x])
        ui.echart({
            'animation': False, 'tooltip': {'trigger': 'axis'}, 'legend': {'top': 0, 'bottom': 'auto'},
            'grid': {'containLabel': True, 'top': 44, 'left': 8, 'right': 36, 'bottom': 10},
            'xAxis': {'type': 'category', 'name': 'Hz', 'data': [r[x] for r in data]},
            'yAxis': {'type': 'value', 'name': unit},
            'series': [{'name': str(field(y)), 'type': 'bar' if name == 'toni' and y == 'livello_db' else 'line', 'data': [r[y] for r in data]} for y in ys],
        }).classes('w-full h-56')

    def grid(data, columns, **options):
        return ui.aggrid({'columnDefs': columns, 'rowData': data,
                          'suppressColumnVirtualisation': True,
                          'defaultColDef': {'width': 132, 'resizable': True, 'sortable': True, 'minWidth': 100},
                          **options}).classes('w-full').style(f'height: {min(310, 75 + len(data) * 44)}px')

    tonal_selection = {'view': 'Grafico2 2003'}

    @ui.refreshable
    def results():
        name = result_select.value
        from editions.acustica.formulas import connection, definitions, open_editor, format_statement
        with connection(engine) as db:
            expression = definitions(db).get(name)
        if expression:
            with ui.row().classes('items-center'):
                show_sql = ui.switch(t('acustica.formulas'), value=False).props('dense')
                ui.button(t('acustica.edit_formula'), icon='edit', on_click=lambda: open_editor(
                    engine,name,{k: str(label(v)) for k,v in outputs},results.refresh, demo_key
                )).props('flat dense no-caps id="edit-acoustic-formula"')
            ui.code(format_statement(expression), language='sql').classes('w-full').style(
                'max-height: 12rem; overflow: auto').bind_visibility_from(show_sql, 'value')
        else:
            ui.label(t('acustica.stored_value'))

        data = selected_rows(name)
        summary = {}
        if first == 'geometria_barriera':
            totals = rows('livelli_barriera')
            summary = totals[0] if totals else {}
        elif first == 'strati':
            estimates = [r['rw_db'] for r in rows('potere_fonoisolante') if r['rw_db'] is not None]
            summary = {'massa_kg_m2': rows('massa')[0]['massa_kg_m2'],
                       'rw_mean': mean(estimates) if estimates else None}
        elif first == 'spettri_edilizia':
            ratings = selected_rows('indici_spettri')
            if ratings:
                summary = {k: ratings[0][k] for k in ('valore_dichiarato_db', 'indice_curva_db')}
        with ui.row():
            for col, value in summary.items():
                heading = t('acustica.rw_mean') if col == 'rw_mean' else field(col)
                ui.label(f'{heading} · {format_number(value)}').classes('font-semibold').mark(col)
        plot = name if name in CHARTS else {
            'strati': 'massa_frequenza', 'sala': 'conteggio_modale',
            'geometria_barriera': 'diffrazione',
        }.get(first)
        if name == 'toni':
            from editions.acustica.tonal_chart import render
            render(rows('spettro_tonale'), data, tonal_selection)
        elif plot:
            chart(plot, data if name == plot else selected_rows(plot))
        from editions.acustica.results import present
        present(first, rows, selected_rows, case, occupancy)
        if data and name not in ('potere_fonoisolante', 'operazioni_livelli'):
            grid(data, [{'field': k, 'headerName': str(field(k))} for k in data[0]])
        ui.link(label(output_names[name]), f"/reports/{ids['report', output_names[name]]}")

    @ui.refreshable
    def inputs_grid():
        name = input_select.value
        table = tables[name]
        data = selected_rows(name)
        bands = {}
        if name == 'rt_surface':
            bands = {f"alpha_{r['band_id']}": r for r in rows('rt_band')}
            cells = {(r['surface_id'], r['band_id']): r['alpha'] for r in selected_rows('rt_surface_band')}
            for r in data:
                r.update({col: cells.get((r['surface_id'], b['band_id'])) for col, b in bands.items()})
        protected = {c.name for c in table.primary_key} | {c.name for c in table.c if c.foreign_keys}
        if case and name == SCOPES[first][0]:
            protected.add(SCOPES[first][2])
        columns = []
        for col in [*table.c.keys(), *bands]:
            if col in protected and col in ('id', 'surface_id', 'scenario', 'caso', 'prospetto_id'):
                continue
            heading = f"α {bands[col]['centre_hz']:g} Hz" if col in bands else str(field(col))
            sizing = {'width': 94, 'minWidth': 82} if col in bands else {}
            if col not in bands and col in table.c and isinstance(table.c[col].type, String):
                sizing = {'width': 172, 'tooltipField': col}
            columns.append({**sizing, 'field': col, 'headerName': heading, 'editable': col not in protected,
                            'headerTooltip': heading, 'wrapHeaderText': True, 'autoHeaderHeight': True})
        scalar = len(data) == 1 and name in ('geometria_barriera','sala','rt_scenario','pr_caso','rt_source','rt_calibration','propagazione','percentile')
        allowed = {c['field'] for c in columns if c['editable']}
        primary = [c.name for c in table.primary_key]
        originals = {tuple(r[k] for k in primary): r for r in data}

        def save_value(col, record):
            if col not in allowed:
                return
            original = originals.get(tuple(record.get(k) for k in primary))
            if original is None:
                return
            target, target_col = table, col
            keys = {k: original[k] for k in primary}
            if col in bands:
                target, target_col = tables['rt_surface_band'], 'alpha'
                keys = {'surface_id': original['surface_id'], 'band_id': bands[col]['band_id']}
            column = target.c[target_col]
            try:
                raw = record[col]
                value = _input_value(raw, column.type.python_type)
                if target_col == 'alpha' and (value is None or not 0 <= value <= 1):
                    raise ValueError('0 ≤ α ≤ 1')
                with engine.begin() as conn:
                    stmt = update(target).where(*(target.c[k] == v for k, v in keys.items()),
                                                column.is_not_distinct_from(original[col]))
                    if conn.execute(stmt.values({target_col: value})).rowcount != 1:
                        raise ValueError(str(t('acustica.changed')))
            except (TypeError, ValueError, OverflowError, SQLAlchemyError) as error:
                ui.notify(str(error), type='negative')
                inputs_grid.refresh()
                results.refresh()
                return
            original[col] = value
            emit(CrudEvent('updated', target.name, {**keys, target_col: value}))
            results.refresh()
        if scalar:
            row = data[0]
            with ui.element('div').classes('grid grid-cols-2 gap-3 w-full'):
                for col in (c['field'] for c in columns if c['editable']):
                    widget = ui.input(str(field(col)), value='' if row[col] is None else str(row[col])).props(
                        'outlined dense').classes(f'w-full ac-input-{col}')
                    def commit(_, key=col, control=widget):
                        raw = control.value
                        if str(row[key]) != str(raw):
                            save_value(key, {**row,key: raw})
                    widget.on('blur', commit)
                    widget.on('keydown.enter', js_handler='e => e.target.blur()')
        else:
            editable = grid(data, columns, singleClickEdit=True, stopEditingWhenCellsLoseFocus=True)
            editable.classes('ac-editable-grid')
            editable.on('cellValueChanged', lambda e: save_value(e.args.get('colId'), e.args['data']))
        with ui.row():
            sheet_id = ids['sheet', 'Sheet · ' + input_names[name]]
            python_button("sheet", sheet_id)
            ui.link(t('acustica.sheet'), f"/sheets/{sheet_id}")
            ui.link(t('acustica.record'), f"/forms/{ids['form', input_names[name]]}?record=true")

    def layout():
        columns = 'repeat(auto-fit, minmax(min(100%, 28rem), 1fr))' if split.value == 'auto' else 'minmax(0, 1fr)'
        panels.style(f'grid-template-columns: {columns}')

    with ui.element('div').classes('grid gap-4 w-full') as panels:
        layout()
        split.on_value_change(layout)
        with ui.column().classes('min-w-0 w-full'):
            input_select = ui.select({k: str(label(v)) for k, v in inputs}, value=initial_input,
                                     label=t('acustica.ui1')).classes('w-full')
            inputs_grid()
            input_select.on_value_change(lambda: inputs_grid.refresh())
        with ui.column().classes('min-w-0 w-full'):
            result_select = ui.select({k: str(label(v)) for k, v in outputs}, value=initial_output,
                                      label=t('acustica.ui2')).classes('w-full')
            results()
            result_select.on_value_change(lambda: results.refresh())
    def change_case():
        inputs_grid.refresh()
        results.refresh()
    if case:
        case.on_value_change(change_case)
    if occupancy:
        occupancy.on_value_change(lambda: results.refresh())
