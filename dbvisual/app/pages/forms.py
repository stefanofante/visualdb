"""Forms page: list, create and open single-record data-entry forms.

A form is a ``kind='form'`` definition holding a :class:`FormSpec`. The editor
shows one record at a time (prev/next), applies per-field validation, cross-field
submit rules and conditional form rules, saves through the core with optimistic
locking, and supports attachment fields.
"""

from __future__ import annotations

from typing import Any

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
from dbvisual.app.components.form_layout import edit_layout, layout_rows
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
from dbvisual.app.sheet_service import build_operations, resolve_saved_engine
from dbvisual.app.shell import frame, guard_unsaved, leave
from dbvisual.app.state import get_state
from dbvisual.core.introspect import get_columns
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
        ui.label("New form").classes("text-lg font-semibold")
        name = ui.input("Form name").classes("w-full")
        app_select, new_app = application_inputs()
        rls_box = ui.checkbox("Row-level security (PostgreSQL only)").classes("w-full")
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
            ui.button("Cancel", on_click=dialog.close).props("flat")
            ui.button("Save", on_click=save).props("color=primary")
    dialog.open()


@ui.page("/forms")
def forms_page() -> None:
    """List saved forms with create / open / rename / delete actions."""
    with frame(active="/forms"):
        with ui.row().classes("w-full items-center justify-between"):
            ui.label("Forms").classes("text-2xl font-bold")
            ui.button(
                "New form", icon="add", on_click=lambda: _create_dialog(refresh)
            ).props("color=primary")
        refresh = definition_list("form", "No saved forms.")


@ui.page("/forms/{definition_id}")
def form_editor(definition_id: int) -> None:
    """Open a saved form: navigate records, edit, save and delete."""
    state = get_state()

    with frame(active="/forms"):
        definition = state.store.get_definition(definition_id)
        if definition is None or definition["kind"] != "form":
            ui.label("Form not found.").classes("text-red-600")
            return
        form_spec = FormSpec.from_json(definition["queryspec_json"])
        conn = state.store.get_connection(form_spec.connection_id)
        if conn is None:
            ui.label("Connection not available.").classes("text-red-600")
            return

        try:
            identity, session_settings = open_identity(conn, form_spec.rls)
            engine, metadata = resolve_saved_engine(
                conn, state.secrets, session_settings=session_settings
            )
            engine = engine.execution_options(dbvisual_definition_id=definition_id)
            view = build_view(form_spec.spec, metadata)
        except Exception as exc:
            ui.label(f"Unable to open the form: {exc}").classes("text-red-600")
            return

        table = get_table(metadata, form_spec.spec.main_table)
        attachments = AttachmentStore()
        draft = AttachmentDraft(attachments, definition["app_id"])
        attachment_fields = [
            fc.field
            for fc in form_spec.fields
            if fc.input == "attachment" and fc.field in view.editable_fields
        ]
        col_types = _column_types(metadata, view)

        records: list[dict[str, Any]] = []
        # ``displayed`` is what the widgets held right after a record was shown;
        # comparing against it tells whether the user changed anything since.
        st: dict[str, Any] = {"index": 0, "is_new": True, "original": None}
        fields: dict[str, FormField] = {}
        lookup_errors: set[str] = set()

        ui.label(definition["name"]).classes("text-2xl font-bold")

        def dirty():
            return bool(fields) and gather() != st.get("displayed")

        def stale_identity() -> bool:
            """Refuse to read or write under an identity that was since changed."""
            if not identity_changed(conn, form_spec.rls, identity):
                return False
            ui.notify(
                "The local identity changed. Reopen this form to continue.",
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
            ui.button(
                "Form layout",
                icon="dashboard",
                on_click=lambda: (
                    edit_layout(definition, form_spec)
                    if pager.allow_navigation()
                    else None
                ),
            ).props("flat")
            ui.button(
                "Definition",
                icon="data_object",
                on_click=lambda: (
                    edit_definition_json(definition, ui.navigate.reload)
                    if pager.allow_navigation()
                    else None
                ),
            ).props("flat").tooltip(
                "Input types, dropdown values, defaults, validation and rules"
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
            return {f: fw.value for f, fw in fields.items()}

        def apply_rules() -> None:
            state_map = evaluate_form_rules(form_spec.form_rules, gather())
            for f, fw in fields.items():
                s = state_map.get(f, {})
                fw.set_state(
                    hidden=s.get("hidden", False), disabled=s.get("disabled", False)
                )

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
                f"Record {shown} of {total}" + (" (new)" if st["is_new"] else "")
            )
            with fields_box:
                for group in layout_rows(form_spec.fields):
                    with ui.element("div").classes("dbv-form-row"):
                        for fc in group:
                            editable = fc.field in view.writable_fields(st["is_new"])
                            options = _options_for(
                                engine, metadata, form_spec, fc, view, lookup_errors
                            )
                            fw = FormField(
                                fc,
                                editable=editable,
                                col_type=col_types.get(fc.field, ""),
                                options=options,
                                on_change=apply_rules,
                                attachments=draft,
                                record_key=str(pk_val),
                                app_id=definition["app_id"],
                            )
                            fw.container.classes("dbv-form-field").style(
                                f"--width:{fc.width}"
                            )
                            fw.value = record.get(fc.field)
                            fields[fc.field] = fw
            st["displayed"] = gather()
            apply_rules()
            if lookup_errors:
                ui.notify(
                    "Choices could not be loaded for: "
                    + ", ".join(sorted(lookup_errors)),
                    type="warning",
                )
                lookup_errors.clear()

        def go(delta: int) -> None:
            if not records or not pager.allow_navigation():
                return
            st["is_new"] = False
            st["index"] = max(0, min(len(records) - 1, st["index"] + delta))
            render()

        def new_record() -> None:
            if not pager.allow_navigation():
                return
            st["is_new"] = True
            render()

        async def save() -> None:
            if stale_identity():
                return
            if not st["is_new"] and not dirty():
                ui.notify("No changes to save.", type="info")
                return
            record = gather()
            errs = [m for fw in fields.values() for m in fw.validate()]
            if errs:
                ui.notify("Fix the highlighted errors.", type="negative")
                return
            violations = check_submit_rules(form_spec.submit_rules, record)
            if violations:
                ui.notify("; ".join(violations), type="negative")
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
                ui.notify(f"A date or time field is not valid: {exc}", type="negative")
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
                ui.notify(f"Save failed: {exc}", type="negative")
                return
            if outcome == "cancelled":
                return
            pager.refresh()
            if outcome == "saved":
                ui.notify("Changes saved.", type="positive")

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
            icon_button("chevron_left", "Previous record", lambda: go(-1))
            icon_button("chevron_right", "Next record", lambda: go(1))
            ui.button("New", icon="add", on_click=new_record).props("outline")
            ui.button("Save", icon="save", on_click=save).props("color=primary")
            ui.button("Delete", icon="delete", on_click=delete).props(
                "flat color=negative"
            )
            ui.button(
                "Webhook",
                icon="webhook",
                on_click=lambda: open_webhooks_dialog(
                    definition["id"], form_spec.spec.main_table
                ),
            ).props("flat")
            ui.button(
                "Back", icon="arrow_back", on_click=lambda: leave("/forms")
            ).props("flat")

        controls.set_visibility(False)
        pager.load(force=True)


# -- helpers ----------------------------------------------------------------


def _column_types(metadata: Any, view: Any) -> dict[str, str]:
    """Map each view field to its SQL column type string."""
    types: dict[str, str] = {}
    by_table: dict[str, dict[str, str]] = {}
    for col in view.columns:
        if col.table not in by_table:
            by_table[col.table] = {
                c.name: c.type for c in get_columns(metadata, col.table)
            }
        types[col.field] = by_table[col.table].get(col.column, "")
    return types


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
