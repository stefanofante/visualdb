"""Edit persistent calculated columns in a saved sheet."""
import json
import keyword

from nicegui import ui

from dbvisual.app.definitions import DefinitionError, validated_json
from dbvisual.app.formula import FormulaError, evaluate, names_used, validate_expression
from dbvisual.i18n import t


def edit_sheet_formula(definition, grid, store, before_reload):
    original = definition["queryspec_json"]
    data = json.loads(original)
    formulas = data.get("formulas", {})
    fields = [column.field for column in grid.view.columns]
    create = t("analysis_view.add_calculated_column_ce4990")
    with ui.dialog() as dialog, ui.card().classes("w-[600px] max-w-full"):
        ui.label(t("analysis_view.formulas_23837e")).classes("text-lg font-semibold")
        selector = ui.select({"": create, **{key: key for key in formulas}},
                             value="", label=t("analysis_view.formulas_23837e")).classes("w-full")
        selector.set_visibility(bool(formulas))
        name = ui.input(t("schema.column_name_becd6d")).classes("w-full")
        expression = ui.textarea(t("analysis_view.expression_97b695")).classes("w-full")
        picker = ui.select([], label=t("analysis_view.insert_a_field_dd32f3"),
                           with_input=True).classes("w-full")
        ui.label(t("designer.preview")).classes("font-semibold")
        preview = ui.column().classes("gap-1")
        problem = ui.label("").classes("text-negative").props('role="status"')

        def select_formula():
            key = selector.value or ""
            name.value = key
            name.set_enabled(not key)
            expression.value = formulas.get(key, "")
            # Grid formulas are evaluated in declaration order.
            prior = list(formulas)
            if key:
                prior = prior[:prior.index(key)]
            picker.set_options(list(dict.fromkeys(fields + prior)))

        def insert(event):
            if event.value:
                expression.value = (expression.value or "") + event.value
                picker.value = None

        def check():
            expr = (expression.value or "").strip().removeprefix("=").strip()
            validate_expression(expr)
            unknown = names_used(expr) - set(picker.options)
            if unknown:
                raise FormulaError(t("formula.unknown_column_node_id_r_43f2be", node_id=sorted(unknown)[0]))
            return expr

        def show_preview():
            preview.clear()
            problem.set_text("")
            if not (expression.value or "").strip():
                return
            try:
                expr = check()
            except FormulaError as exc:
                problem.set_text(str(exc))
                return
            with preview:
                for raw in grid.loaded_rows()[:3]:
                    row = dict(raw)
                    for key, previous in formulas.items():
                        if key == selector.value:
                            break
                        try:
                            row[key] = evaluate(previous, row)
                        except FormulaError:
                            row[key] = None
                    try:
                        result = evaluate(expr, row)
                    except FormulaError as exc:
                        result = str(exc)
                    inputs = ", ".join(f"{key} = {row.get(key)}" for key in sorted(names_used(expr)))
                    ui.label(f"{inputs} → {result}" if inputs else str(result))

        async def save():
            key = (name.value or "").strip()
            if not selector.value and (not key.isidentifier() or keyword.iskeyword(key)):
                problem.set_text(t("analysis_view.use_letters_digits_and_for_the_name_8b237b"))
                return
            if not selector.value and key in {*fields, *formulas}:
                problem.set_text(t("analysis_view.that_name_is_already_used_by_another_03d473"))
                return
            try:
                expr = check()
                updated = dict(data, formulas={**formulas, key: expr})
                spec = validated_json("sheet", updated, store)
            except (FormulaError, DefinitionError) as exc:
                problem.set_text(str(exc))
                return
            if not await before_reload():
                return
            if not store.replace_definition_spec(definition["id"], original, spec):
                problem.set_text(t("definition_json.the_definition_was_changed_elsewhere_close_this_4d1262"))
                return
            dialog.close()
            ui.navigate.reload()

        def change():
            select_formula()
            show_preview()

        selector.on_value_change(change)
        picker.on_value_change(insert)
        expression.on_value_change(show_preview)
        select_formula()
        with ui.row():
            ui.button(t("common.cancel"), on_click=dialog.close).props("flat")
            ui.button(t("analysis_view.save_column_27b3a0"), on_click=save)
    dialog.open()
