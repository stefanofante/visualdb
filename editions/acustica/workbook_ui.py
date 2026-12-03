from nicegui import ui
from openpyxl.utils import get_column_letter
from dbvisual.i18n import t


def workbook_tabs(engine, book, shared_demo=False):
    """Keep sheet names visible above the calculation and read source cells on demand."""
    prefix = book.key + '_' if shared_demo else ''
    with engine.connect() as conn:
        sheets = list(conn.exec_driver_sql(f'SELECT id,title,kind FROM {prefix}workbook_sheets ORDER BY id'))
    with ui.tabs().classes('w-full').props('align=left outside-arrows mobile-arrows') as tabs:
        ui.tab('live', label=t('acustica.calculation'))
        for idx, title, kind in sheets:
            ui.tab(str(idx), label=title, icon='show_chart' if kind == 'chart' else None)
    with ui.tab_panels(tabs, value='live').classes('w-full') as panels:
        active = ui.tab_panel('live').classes('w-full p-0')
        hosts = {str(idx): ui.tab_panel(str(idx)).classes('w-full p-0') for idx, _, _ in sheets}
    def show():
        key = str(tabs.value)
        if key == 'live' or key not in hosts:
            return
        host = hosts[key]
        host.clear()
        _, title, kind = next(s for s in sheets if str(s[0]) == key)
        with host, engine.connect() as conn:
            if kind == 'chart':
                from editions.acustica.tonal_chart import options
                spectrum = list(conn.exec_driver_sql('SELECT * FROM spettro_tonale').mappings())
                result = list(conn.exec_driver_sql('SELECT * FROM toni').mappings())
                ui.echart(options(title,spectrum,result)).classes('w-full h-96')
                return
            cells = conn.exec_driver_sql(f'SELECT row_no,col_no,value,formula FROM {prefix}workbook_cells WHERE sheet=? ORDER BY row_no,col_no',(int(key),))
            rows, formulas, columns = {}, {}, set()
            for row, col, value, formula in cells:
                letter = get_column_letter(col)
                columns.add(col)
                rows.setdefault(row, {'row': row})[letter] = value
                if formula:
                    formulas[row,letter] = formula
            initial = str(t('acustica.source_cell'))
            if formulas:
                (row, col), formula = next(iter(formulas.items()))
                initial = f'{col}{row}    {formula}'
            formula_bar = ui.label(initial).classes('ac-source-cell font-mono break-all')
            grid = ui.aggrid({'columnDefs': [{'field':'row','headerName':'','pinned':'left','width':68}] +
                         [{'field':get_column_letter(c),'width':115} for c in sorted(columns)],
                         'rowData':list(rows.values())}).classes('w-full h-96')
            def inspect(event):
                row, col = event.args['data']['row'], event.args.get('colId')
                if col != 'row':
                    value = formulas.get((row,col), rows[row].get(col))
                    formula_bar.set_text(f'{col}{row}    {value if value is not None else "—"}')
            grid.on('cellClicked',inspect)
    tabs.on_value_change(show)
    return active
