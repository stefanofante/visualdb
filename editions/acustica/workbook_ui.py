from nicegui import ui
from openpyxl.utils import get_column_letter
from dbvisual.i18n import t


from dbvisual.app.notebook_store import free_name, notebook_url, save_notebook
from dbvisual.app.state import get_state
from dbvisual.app.workspace import navigate
from dbvisual.notebook.document import Notebook, Cell


def tab_definition(state, anchor, prefix, number):
    """Stable read-only projection of a source tab including formulas and coordinates."""
    from dbvisual.app.catalog import binding
    from dbvisual.app.report_service import ReportSpec
    from editions.acustica.workbooks import BOOKS

    if prefix and prefix not in {b.key + "_" for b in BOOKS}:
        raise ValueError(prefix)
    parent = state.store.get_definition(anchor)
    cid = binding(parent)["connection_id"]
    spec = ReportSpec(
        connection_id=cid,
        source="custom",
        key_fields=["row_no", "col_no"],
        custom_sql=f'SELECT row_no,col_no,value,formula FROM "{prefix}workbook_cells" WHERE sheet={int(number)} ORDER BY row_no,col_no',
    )
    saved = spec.to_json()
    for item in state.store.list_definitions():
        if (
            item["app_id"] == parent["app_id"]
            and item["kind"] == "report"
            and item["queryspec_json"] == saved
        ):
            return item["id"]
    label = f"{t('workspace.nb_tab')} · {prefix}{number}"
    return state.store.create_definition_in(parent["app_id"], "report", label, saved)


def python_button(kind, target):
    """Open the saved definition. A new notebook only contains unexecuted source."""

    def open_dialog():
        with ui.dialog() as dialog, ui.card().classes("w-[460px] max-w-full"):
            ui.label(t("workspace.nb_new")).classes("text-lg")
            ui.label(t("workspace.nb_all"))
            source = "data = dbv.read()\ndata"
            ui.code(source, language="python").classes("w-full")
            name = ui.input(t("designer.label"), value=free_name("Notebook")).classes(
                "w-full"
            )
            error = ui.label().classes("text-negative")

            def create():
                try:
                    from dbvisual.app.notebook_store import check_name, exists

                    title = check_name(name.value)
                    if exists(title):
                        name.set_value(free_name(title))
                        error.set_text(t("workspace.nb_conflict"))
                        return
                    did = target() if callable(target) else target
                    save_notebook(
                        title,
                        Notebook(
                            source={"kind": kind, "definition_id": did},
                            cells=[Cell(source=source)],
                        ),
                    )
                except (ValueError, OSError) as exc:
                    error.set_text(str(exc))
                    return
                dialog.close()
                navigate(notebook_url(title))

            with ui.row():
                ui.button(t("common.save"), on_click=create).props(
                    "data-testid=workbook-new"
                )
                ui.button(t("common.cancel"), on_click=dialog.close).props("flat")
        dialog.on("hide", dialog.delete)
        dialog.open()

    ui.button(t("workspace.nb_data"), icon="terminal", on_click=open_dialog).props(
        "dense flat no-caps data-testid=workbook-python"
    )


def workbook_tabs(engine, book, shared_demo=False, anchor=None):
    """Keep sheet names visible above the calculation and read source cells on demand."""
    prefix = book.key + "_" if shared_demo else ""
    with engine.connect() as conn:
        sheets = list(
            conn.exec_driver_sql(
                f"SELECT id,title,kind FROM {prefix}workbook_sheets ORDER BY id"
            )
        )
    with (
        ui.tabs()
        .classes("w-full")
        .props("align=left outside-arrows mobile-arrows") as tabs
    ):
        ui.tab("live", label=t("acustica.calculation"))
        for idx, title, kind in sheets:
            ui.tab(
                str(idx), label=title, icon="show_chart" if kind == "chart" else None
            )
    with ui.tab_panels(tabs, value="live").classes("w-full"):
        active = ui.tab_panel("live").classes("w-full p-0")
        hosts = {
            str(idx): ui.tab_panel(str(idx)).classes("w-full p-0")
            for idx, _, _ in sheets
        }
    loaded = set()

    def show():
        key = str(tabs.value)
        if key == "live" or key not in hosts:
            return
        host = hosts[key]
        if key in loaded:
            return
        _, title, kind = next(s for s in sheets if str(s[0]) == key)
        with host, engine.connect() as conn:
            if kind == "chart":
                from editions.acustica.tonal_chart import options

                spectrum = list(
                    conn.exec_driver_sql("SELECT * FROM spettro_tonale").mappings()
                )
                result = list(conn.exec_driver_sql("SELECT * FROM toni").mappings())
                ui.echart(options(title, spectrum, result)).classes("w-full h-96")
                return
            loaded.add(key)
            cells = conn.exec_driver_sql(
                f"SELECT row_no,col_no,value,formula FROM {prefix}workbook_cells WHERE sheet=? ORDER BY row_no,col_no",
                (int(key),),
            )
            rows, formulas, columns = {}, {}, set()
            for row, col, value, formula in cells:
                letter = get_column_letter(col)
                columns.add(col)
                rows.setdefault(row, {"row": row})[letter] = value
                if formula:
                    formulas[row, letter] = formula
            initial = str(t("acustica.source_cell"))
            if formulas:
                (row, col), formula = next(iter(formulas.items()))
                initial = f"{col}{row}    {formula}"
            with ui.row().classes("w-full items-center gap-2"):
                search = (
                    ui.input(t("workspace.nb_filter"))
                    .props("dense clearable")
                    .classes("grow")
                )
                if anchor:
                    python_button(
                        "report",
                        lambda: tab_definition(get_state(), anchor, prefix, key),
                    )
            formula_bar = ui.label(initial).classes(
                "ac-source-cell font-mono break-all"
            )
            grid = ui.aggrid(
                {
                    "columnDefs": [
                        {
                            "field": "row",
                            "headerName": "",
                            "pinned": "left",
                            "width": 68,
                        }
                    ]
                    + [
                        {"field": get_column_letter(c), "width": 115}
                        for c in sorted(columns)
                    ],
                    "rowData": list(rows.values()),
                }
            ).classes("w-full h-96")

            def inspect(event):
                row, col = event.args["data"]["row"], event.args.get("colId")
                if col != "row":
                    value = formulas.get((row, col), rows[row].get(col))
                    formula_bar.set_text(
                        f"{col}{row}    {value if value is not None else '—'}"
                    )

            grid.on("cellClicked", inspect)

            def filter_rows(event):
                term = (event.value or "").strip().casefold()
                found = [
                    record
                    for i, record in rows.items()
                    if not term
                    or any(
                        term
                        in f"{col}{i} {value} {formulas.get((i, col), '')}".casefold()
                        for col, value in record.items()
                        if col != "row"
                    )
                ]
                grid.run_grid_method("setGridOption", "rowData", found)

            search.on_value_change(filter_rows)

    tabs.on_value_change(show)
    return active
