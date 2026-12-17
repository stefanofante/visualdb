"""Forms page: list, create and open single-record data-entry forms.

A form is a ``kind='form'`` definition holding a :class:`FormSpec`. The editor
shows one record at a time (prev/next), applies per-field validation, cross-field
submit rules and conditional form rules, saves through the core with optimistic
locking, and supports attachment fields.
"""

from __future__ import annotations

from dbvisual.i18n import join_text

from dbvisual.i18n import t as tr

from typing import Any
from dataclasses import replace

from nicegui import ui

from dbvisual.app.components.change_review import review_changes
from dbvisual.app.components.common import (
    application_inputs,
    definition_list,
    icon_button,
    save_new_definition,
)
from dbvisual.app.components.definition_json import edit_definition_json
from dbvisual.app.components.editor_query import EditorPager
from dbvisual.app.components.form_field import FormField
from dbvisual.app.components.form_layout import edit_layout
from dbvisual.app.components.form_canvas import ResultForm, render_fields
from dbvisual.app.components.query_picker import QueryPicker
from dbvisual.app.components.webhooks_ui import open_webhooks_dialog
from dbvisual.app.editor_changes import save_reviewed
from dbvisual.app.form_service import (
    FieldConfig,
    FormSpec,
    apply_defaults,
    build_view,
    check_submit_rules,
    evaluate_form_rules,
    get_table,
    resolve_available_values,
)
from dbvisual.app.rls import (
    RLS_ROLE_NOTE,
    identity_changed,
    open_identity,
    rls_available,
)
from dbvisual.app.sheet_attachments import record_key
from dbvisual.app.sheet_service import (
    build_operations,
    column_types,
    resolve_saved_engine,
)
from dbvisual.app.shell import editor_title, frame, guard_unsaved
from dbvisual.app.state import get_state
from dbvisual.meta.attachments import AttachmentDraft, AttachmentStore


def _auto_fields(spec_columns: list[Any]) -> list[FieldConfig]:
    """Create default field configs (one per query column, labelled by name)."""
    return [
        FieldConfig(field=c.alias or c.name, label=c.alias or c.name)
        for c in spec_columns
    ]


def _create_dialog(on_saved) -> None:
    """Open the query-builder dialog to create a new form."""
    with ui.dialog() as dialog, ui.card().classes("w-[620px] max-w-full gap-3"):
        ui.label(tr("forms.new_form_e4111b")).classes("text-lg font-semibold")
        name = ui.input(tr("forms.form_name_b93262")).classes("w-full")
        mode = ui.select(
            {
                "record": tr("forms.record_editor_d7024d"),
                "results": tr("forms.results_and_dashboard_753712"),
            },
            value="record",
            label=tr("forms.form_purpose_35459a"),
        ).classes("w-full")
        app_select, new_app = application_inputs()
        rls_box = ui.checkbox(
            tr("forms.row_level_security_postgresql_only_770bc4")
        ).classes("w-full")
        rls_note = ui.label(RLS_ROLE_NOTE).classes("text-xs text-amber-700")

        def on_connection(conn: dict[str, Any] | None) -> None:
            available = bool(conn and rls_available(conn))
            rls_box.set_visibility(available)
            rls_note.set_visibility(available)
            if not available:
                rls_box.value = False

        result = ui.label("").props('role="status"').classes("text-sm text-red-700")
        picker = QueryPicker(result.set_text, on_connection=on_connection)
        result.move()  # keep the message below the picker's inputs
        on_connection(None)

        def save() -> None:
            try:
                spec = picker.spec()
            except ValueError as exc:
                result.set_text(str(exc))
                return
            form_spec = FormSpec(
                connection_id=picker.connection_id,
                spec=spec,
                fields=_auto_fields(spec.columns),
                rls=bool(rls_box.value),
                mode=mode.value,
                layout=[] if mode.value == "results" else None,
            )
            problem = save_new_definition(
                app_select, new_app, "form", name.value, form_spec
            )
            if problem:
                result.set_text(problem)
                return
            dialog.close()
            on_saved()

        with ui.row().classes("w-full justify-end gap-2"):
            ui.button(tr("common.cancel"), on_click=dialog.close).props("flat")
            ui.button(tr("common.save"), on_click=save).props("color=primary")
    dialog.open()


@ui.page("/forms")
def forms_page() -> None:
    """List saved forms with create / open / rename / delete actions."""
    with frame(active="/forms"):
        with ui.row().classes("w-full items-center justify-between"):
            ui.label(tr("forms.forms_4bec95")).classes("text-2xl font-bold")
            ui.button(
                tr("forms.new_form_e4111b"),
                icon="add",
                on_click=lambda: _create_dialog(refresh),
            ).props("color=primary")
        refresh = definition_list("form", tr("forms.no_saved_forms_c2f399"))


@ui.page("/forms/{definition_id}")
async def form_editor(definition_id: int, record: bool = False) -> None:
    """Open a saved form: navigate records, edit, save and delete."""
    state = get_state()

    with frame(active="/forms"):
        definition = state.store.get_definition(definition_id)
        if definition is None or definition["kind"] != "form":
            ui.label(tr("forms.form_not_found_642902")).classes("text-red-600")
            return
        from dbvisual.app.app_settings import data_dir
        from dbvisual.demo.workbook_samples import definition_book, source_group
        from editions.acustica.localization import field, label

        form_spec = FormSpec.from_json(definition["queryspec_json"])
        book = definition_book(state.store, definition, data_dir())
        title = definition["name"]
        if book and form_spec.mode != "results":
            if not record and source_group(book, title):
                from dbvisual.app.pages.demo_workbooks import show_workbook

                await show_workbook(book, form=title)
                return
            title = label(title)
            for config in form_spec.fields:
                if config.label == config.field.replace("_", " ").capitalize():
                    config.label = field(config.field)
        if form_spec.mode == "results":
            editor_title(title, "/forms", tr("forms.forms_4bec95"))
            ui.button(
                tr("designer.edit_layout"),
                icon="dashboard",
                on_click=lambda: edit_layout(definition, form_spec),
            ).props("outline")
            result_form = ResultForm(form_spec, state)
            await result_form.refresh()
            return
        conn = state.store.get_connection(form_spec.connection_id)
        if conn is None:
            ui.label(tr("forms.connection_not_available_4af052")).classes(
                "text-red-600"
            )
            return

        try:
            identity, session_settings = open_identity(conn, form_spec.rls)
            engine, metadata = resolve_saved_engine(
                conn, state.secrets, session_settings=session_settings
            )
            engine = engine.execution_options(dbvisual_definition_id=definition_id)
            view = build_view(form_spec.spec, metadata)
            locked = {fc.field for fc in form_spec.fields if fc.read_only}
            view.columns = [
                replace(column, editable=False) if column.field in locked else column
                for column in view.columns
            ]
            view.assigned_keys -= locked
        except Exception as exc:
            ui.label(tr("forms.unable_to_open_the_form_exc_fc7f3c", exc=exc)).classes(
                "text-red-600"
            )
            ui.link(
                tr("forms.identity_row_level_security_7c31ff"), "/settings#identity"
            )
            return

        table = get_table(metadata, form_spec.spec.main_table)
        attachments = AttachmentStore()
        draft = AttachmentDraft(attachments, definition["app_id"])
        attachment_fields = [
            fc.field
            for fc in form_spec.fields
            if fc.input == "attachment" and fc.field in view.editable_fields
        ]
        col_types = column_types(metadata, view)

        records: list[dict[str, Any]] = []
        # ``displayed`` is what the widgets held right after a record was shown;
        # comparing against it tells whether the user changed anything since.
        st: dict[str, Any] = {"index": 0, "is_new": True, "original": None}
        fields: dict[str, FormField] = {}
        lookup_errors: set[str] = set()

        editor_title(title, "/forms", tr("forms.forms_4bec95"))

        def dirty():
            return bool(fields) and gather() != st.get("displayed")

        def stale_identity() -> bool:
            """Refuse to read or write under an identity that was since changed."""
            if not identity_changed(conn, form_spec.rls, identity):
                return False
            ui.notify(
                tr("forms.the_local_identity_changed_reopen_this_form_17e500"),
                type="warning",
            )
            return True

        guard_unsaved(dirty)

        def show_page(rows):
            nonlocal records
            records = rows
            st["index"] = min(st["index"], max(0, len(rows) - 1))
            st["is_new"] = not records
            controls.set_visibility(True)
            render()

        pager = EditorPager(
            engine,
            metadata,
            definition,
            form_spec,
            dirty,
            show_page,
            blocked=stale_identity,
        )
        with ui.row().classes("gap-2"):

            from dbvisual.app.components.measures import editor_button
            editor_button(definition, lambda: [gather()], lambda: view.pk_fields, blocked=stale_identity, preview=dirty)
            async def open_layout() -> None:
                if await pager.allow_navigation():
                    edit_layout(definition, form_spec)

            async def open_definition() -> None:
                if await pager.allow_navigation():
                    edit_definition_json(definition, ui.navigate.reload)

            ui.button(
                tr("designer.edit_layout"), icon="dashboard", on_click=open_layout
            ).props("flat")
            ui.button(
                tr("forms.definition_bf1be2"),
                icon="data_object",
                on_click=open_definition,
            ).props("flat").tooltip(
                tr("forms.input_types_dropdown_values_defaults_validation_and_a1d25b")
            )
        ui.add_css(
            ".dbv-form-row{display:grid;grid-template-columns:repeat(12,minmax(0,1fr));width:100%;gap:0.5rem}.dbv-form-field{grid-column:span var(--width);min-width:0}@media(max-width:640px){.dbv-form-field{grid-column:1/-1}}"
        )
        pos = ui.label("").classes("text-sm text-gray-500")
        fields_box = ui.column().classes("w-full max-w-5xl gap-2")

        def current_record() -> dict[str, Any]:
            if st["is_new"] or not records:
                return apply_defaults(form_spec.fields, {})
            return records[st["index"]]

        def gather() -> dict[str, Any]:
            return {**current_record(), **{f: fw.value for f, fw in fields.items()}}

        def apply_rules() -> None:
            state_map = evaluate_form_rules(form_spec.form_rules, gather())
            for f, fw in fields.items():
                s = state_map.get(f, {})
                fw.set_state(
                    hidden=s.get("hidden", False), disabled=s.get("disabled", False)
                )

        def tuple_picker(names, columns):
            widgets = [fields[name] for name in names]
            if not widgets[0].config.composite_lookup or not all(w.editable for w in widgets):
                return

            async def choose():
                from dbvisual.app.layout_generation import tuple_options
                from nicegui import run

                if stale_identity():
                    return
                try:
                    options = await run.io_bound(tuple_options, engine, columns)
                except Exception:
                    options = []
                if not all(fields.get(name) is widget for name, widget in zip(names, widgets)):
                    return
                if not options:
                    ui.notify(tr("forms.tuple_manual"), type="info")
                    return
                with ui.dialog() as dialog, ui.card().classes("w-[460px] max-w-full"):
                    picker = ui.select(dict(enumerate(text for _, text in options)),
                                       label=" / ".join(names), with_input=True).classes("w-full")

                    def apply():
                        if picker.value is None or stale_identity():
                            return
                        if all(fields.get(name) is w for name, w in zip(names, widgets)):
                            for widget, value in zip(widgets, options[picker.value][0]):
                                widget.value = value
                            apply_rules()
                        dialog.close()

                    with ui.row():
                        ui.button(tr("common.cancel"), on_click=dialog.close).props("flat")
                        ui.button(tr("forms.tuple_choose"), on_click=apply)
                dialog.open()

            with widgets[0].container:
                ui.button(columns[0].table.name, icon="link", on_click=choose).props(
                    "flat dense no-caps").tooltip(" / ".join(names))

        def render() -> None:
            fields_box.clear()
            fields.clear()
            record = current_record()
            # A new record has no key yet: its uploads stay in the editor's
            # draft until the insert returns one.
            pk_val = "" if st["is_new"] else record_key(view, record)
            st["original"] = None if st["is_new"] else dict(record)
            total = len(records)
            shown = 0 if st["is_new"] else st["index"] + 1
            pos.set_text(
                tr("forms.74a34bee5590", shown=shown, total=total)
                + (tr("forms.ebe1ab13f315") if st["is_new"] else "")
            )
            with fields_box:
                rendered, slots = render_fields(
                    form_spec,
                    record,
                    view,
                    col_types,
                    is_new=st["is_new"],
                    options=lambda fc: _options_for(
                        engine, metadata, form_spec, fc, view, lookup_errors
                    ),
                    on_change=apply_rules,
                    attachments=draft,
                    record_key=str(pk_val),
                    app_id=definition["app_id"],
                )
                fields.update(rendered)
                if any(c.composite_lookup for c in form_spec.fields):
                    from dbvisual.app.layout_generation import tuple_lookups
                    for names, columns in tuple_lookups(form_spec, table, fields):
                        tuple_picker(names, columns)
                if any(
                    e.kind in {"summary", "table", "chart", "filter"}
                    for e in form_spec.layout or []
                ):
                    result_form = ResultForm(form_spec, state, slots=slots)
                    ui.timer(0, result_form.refresh, once=True)
            st["displayed"] = gather()
            apply_rules()
            if lookup_errors:
                ui.notify(
                    tr("forms.cf1738aa33fc") + join_text(", ", sorted(lookup_errors)),
                    type="warning",
                )
                lookup_errors.clear()

        async def go(delta: int) -> None:
            if not records:
                return
            target = max(0, min(len(records) - 1, st["index"] + delta))
            if target == st["index"] and not st["is_new"]:
                return  # already at the first or last record of the page
            if not await pager.allow_navigation():
                return
            st["is_new"] = False
            st["index"] = target
            render()

        async def new_record() -> None:
            if not await pager.allow_navigation():
                return
            st["is_new"] = True
            render()

        async def save() -> None:
            if stale_identity():
                return
            if not st["is_new"] and not dirty():
                ui.notify(tr("change_review.no_changes_to_save_cfe5b8"), type="info")
                return
            record = gather()
            errs = [m for fw in fields.values() for m in fw.validate()]
            if errs:
                ui.notify(
                    tr("forms.fix_the_highlighted_errors_4c0ecf"), type="negative"
                )
                return
            violations = check_submit_rules(form_spec.submit_rules, record)
            if violations:
                ui.notify(join_text("; ", violations), type="negative")
                return
            original = st["original"]
            try:
                ops = build_operations(
                    view,
                    table,
                    inserts=[record] if st["is_new"] else [],
                    updates=[] if st["is_new"] else [record],
                    deletes=[],
                    update_originals=[] if st["is_new"] else [original],
                )
            except ValueError as exc:
                ui.notify(
                    tr("forms.a_date_or_time_field_is_not_f49b84", exc=exc),
                    type="negative",
                )
                return
            await review(ops)

        async def review(ops):
            try:
                outcome = await review_changes(
                    engine,
                    ops,
                    lambda reviewed: save_reviewed(
                        engine, reviewed, view, draft, attachment_fields
                    ),
                )
            except Exception as exc:
                ui.notify(tr("forms.save_failed_exc_17ffd9", exc=exc), type="negative")
                return
            if outcome == "cancelled":
                return
            await pager.refresh()
            if outcome == "saved":
                ui.notify(tr("forms.changes_saved_5ffbaf"), type="positive")

        async def delete() -> None:
            if stale_identity():
                return
            if not st["is_new"] and records:
                await review(
                    build_operations(
                        view,
                        table,
                        inserts=[],
                        updates=[],
                        deletes=[records[st["index"]]],
                    )
                )

        with ui.row().classes("items-center gap-2") as controls:
            icon_button(
                "chevron_left", tr("forms.previous_record_c6d212"), lambda: go(-1)
            )
            icon_button(
                "chevron_right", tr("forms.next_record_daadf0"), lambda: go(1)
            ).mark("next-record")
            ui.button(tr("forms.new_6403f2"), icon="add", on_click=new_record).props(
                "outline"
            )
            ui.button(tr("common.save"), icon="save", on_click=save).props(
                "color=primary"
            )
            ui.button(
                tr("analysis_host.delete_f6fdbe"), icon="delete", on_click=delete
            ).props("flat color=negative")
            ui.button(
                tr("webhooks_ui.webhook_3ac282"),
                icon="webhook",
                on_click=lambda: open_webhooks_dialog(
                    definition["id"], form_spec.spec.main_table
                ),
            ).props("flat")

        controls.set_visibility(False)
        await pager.refresh()


# -- helpers ----------------------------------------------------------------


def _options_for(
    engine, metadata, form_spec, fc, view, failed: set[str]
) -> list[dict[str, Any]]:
    """Resolve the dropdown choices of a field.

    A lookup that fails (missing table, invalid query) yields no choices and
    adds the field's label to ``failed`` so the page can tell the user.
    """
    if fc.available.source == "none":
        return []
    column = view.field_to_column.get(fc.field, fc.field)
    try:
        return resolve_available_values(
            engine,
            metadata,
            fc.available,
            main_table=form_spec.spec.main_table,
            column=column,
        )
    except Exception:
        failed.add(fc.label or fc.field)
        return []
