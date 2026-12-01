"""Inspect plotted values and their exact source-result rows."""

from nicegui import ui

from dbvisual.app.analysis.charts import field_name
from dbvisual.app.numeric import to_number


def data_table(rows, *, columns=None):
    fields = columns or list(dict.fromkeys(k for row in rows for k in row))
    ui.table(
        columns=[
            {"name": f"c{i}", "label": name, "field": f"c{i}", "align": "left"}
            for i, name in enumerate(fields)
        ],
        rows=[
            {
                f"c{i}": "NULL" if row.get(name) is None else str(row.get(name))
                for i, name in enumerate(fields)
            }
            for row in rows
        ],
        pagination=15,
    ).props("dense flat bordered wrap-cells").classes("w-full")


def contributor_rows(revision, lineage):
    field = lineage["field"]
    invalid = revision.invalid.get(field, {})
    result = []
    for index in lineage["indexes"]:
        row = dict(revision.rows[index])
        reason = invalid.get(index) or (
            "NULL / missing value"
            if row.get(field) is None
            else "Non-numeric value"
            if lineage["operation"] != "count" and to_number(row.get(field)) is None
            else ""
        )
        result.append(
            {
                "Record": revision.keys[index] or f"Revision row {index + 1}",
                "Contribution": "Excluded: " + reason if reason else "Included",
                **row,
            }
        )
    return result


def show_point(
    plot, revision, analysis, point_index, *, source="", locate=None, on_settings=None
):
    if not 0 <= point_index < len(plot.lineage):
        return
    point, lineage = plot.table[point_index], plot.lineage[point_index]
    rows = contributor_rows(revision, lineage)
    valid = sum(row["Contribution"] == "Included" for row in rows)
    with ui.dialog() as dialog, ui.card().classes("w-[1100px] max-w-full gap-2"):
        ui.label("Chart value details").classes("text-lg font-semibold")
        ui.label(source or plot.context[0]).classes("text-sm")
        ui.label(
            " · ".join(
                f"{key} = {value}"
                for key, value in point.items()
                if key in ("series", "x", "y", "share", "bin", "count")
            )
        ).classes("font-semibold")
        ui.label(
            f"{lineage['operation']}({lineage['field']}) · Category = {field_name(analysis.chart.x, analysis)} · {valid} valid contribution(s) of {len(rows)} rows"
        ).classes("text-sm")
        for formula in analysis.formulas:
            ui.label(
                f"{formula.name} = {formula.expression}"
                + (f" [{formula.unit}]" if formula.unit else "")
            ).classes("text-sm font-mono")
        if len(rows) > 1:
            from dbvisual.app.numeric import aggregate

            sums = {
                field: aggregate(
                    [
                        n
                        for n in (to_number(row.get(field)) for row in rows)
                        if n is not None
                    ],
                    "sum",
                )
                for field in revision.fields
            }
            ui.label(
                "Column totals: "
                + " · ".join(
                    f"{f} = {v}"
                    for f, v in sums.items()
                    if any(
                        formula.name == f and formula.unit != "%"
                        for formula in analysis.formulas
                    )
                )
            ).classes("text-sm")
            import ast

            from dbvisual.app.formula import FormulaError, evaluate

            for formula in analysis.formulas:
                try:
                    tree = ast.parse(formula.expression, mode="eval")
                    if isinstance(tree.body, ast.BinOp) and isinstance(
                        tree.body.op, ast.Div
                    ):
                        value = evaluate(formula.expression, sums, missing=True)
                        ui.label(
                            f"{formula.name} over column sums = {value} {formula.unit}"
                        ).classes("text-sm")
                except (SyntaxError, FormulaError):
                    pass
        data_table(rows)
        source_input = getattr(plot, "notebook_input", None)
        links = getattr(plot, "row_keys", [])
        if source_input and links:
            from dbvisual.notebook.wire import decode_rows

            wanted = {
                key for i in lineage["indexes"] if i < len(links) for key in links[i]
            }
            decoded = decode_rows(source_input["fields"], source_input["rows"])
            linked = [
                {"Record": key, **row}
                for key, row in zip(source_input["keys"], decoded)
                if key in wanted
            ]
            ui.label(
                f"Input result rows · read revision {source_input['revision']} · {source_input['description']}"
            ).classes("text-sm")
            data_table(linked)
        if locate and revision.stable_keys:
            for index in lineage["indexes"]:
                key = revision.keys[index]
                ui.button(
                    f"Locate {key} in source", on_click=lambda key=key: locate(key)
                ).props("flat size=sm")
        ui.label(
            f"Displayed revision {revision.generation} · {revision.describe()}"
        ).classes("text-xs")
        if on_settings:
            ui.button(
                "Series settings", on_click=lambda: on_settings(point_index)
            ).props("outline size=sm")
        ui.button("Close", on_click=dialog.close).props("flat")
    dialog.open()


def show_data(plot, revision, analysis, *, source="", locate=None):
    with ui.dialog() as dialog, ui.card().classes("w-[1100px] max-w-full gap-2"):
        ui.label("Chart data").classes("text-lg font-semibold")
        for line in plot.context:
            ui.label(line).classes("text-sm")
        data_table(plot.table)
        for index, row in enumerate(plot.table):
            ui.button(
                f"Details: {row.get('series')} · {row.get('x', row.get('bin'))}",
                on_click=lambda index=index: show_point(
                    plot, revision, analysis, index, source=source, locate=locate
                ),
            ).props("flat size=sm")
        ui.button("Close", on_click=dialog.close).props("flat")
    dialog.open()


def chart_click(
    event, plot, revision, analysis, *, source="", locate=None, on_settings=None
):
    series_index = getattr(event, "series_index", None)
    data_index = getattr(event, "data_index", None)
    options = plot.option.get("series", [])
    if not isinstance(series_index, int) or not 0 <= series_index < len(options):
        return
    series_id = options[series_index].get("id")
    index = next(
        (
            i
            for i, p in enumerate(plot.lineage)
            if p["series_id"] == series_id and p["data_index"] == data_index
        ),
        None,
    )
    if index is not None:
        show_point(
            plot,
            revision,
            analysis,
            index,
            source=source,
            locate=locate,
            on_settings=on_settings,
        )
