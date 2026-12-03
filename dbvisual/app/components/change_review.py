"""Preview a transaction, then resolve concurrent edits using current database values."""

from dbvisual.i18n import join_text

from dbvisual.i18n import t as tr


from typing import Literal

from nicegui import ui

from dbvisual.app.editor_changes import read_conflicts, reconcile
from dbvisual.app.components.editor_busy import editor_io
from dbvisual.core.crud import ConflictError

# What happened to the reviewed changes:
#   "saved"     - a transaction was committed (possibly without rows the user
#                 chose to drop while resolving conflicts);
#   "unchanged" - conflicts were resolved in favour of the database for every
#                 row, so nothing was written;
#   "cancelled" - the user went back to editing, or the save could not proceed.
Outcome = Literal["saved", "unchanged", "cancelled"]


def display(value):
    return "NULL" if value is None else str(value)


async def review_changes(engine, operations, commit) -> Outcome:
    """Show the pending operations, commit them, and mediate any conflict.

    ``commit(ops)`` must apply ``ops`` in one transaction and raise
    :class:`ConflictError` when a row changed since it was loaded. On a conflict
    the current database values are read and the user picks, field by field,
    what to keep; the reconciled operations are then committed with guards on
    the values just displayed, so a further concurrent change is caught again.
    """
    if not operations:
        ui.notify(tr("change_review.no_changes_to_save_cfe5b8"))
        return "cancelled"
    with (
        ui.dialog().props("persistent") as dialog,
        ui.card().classes("w-[760px] max-w-full"),
    ):
        ui.label(tr("change_review.review_pending_changes_4ec3ec")).classes(
            "text-xl font-bold"
        )
        with ui.column().classes("max-h-[65vh] w-full overflow-auto"):
            for op in operations:
                key = join_text(
                    ", ", (f"{k}={v}" for k, v in (op.pk_values or {}).items())
                )
                ui.label(f"{op.kind.title()} · {op.table.name} {key}").classes(
                    "font-semibold"
                )
                original, local = op.expected or {}, op.values or {}
                for name in dict.fromkeys([*original, *local]):
                    if op.kind == "update" and local.get(name) == original.get(name):
                        continue
                    if op.kind == "update":
                        ui.label(
                            f"{name}   {display(original.get(name))} → {display(local.get(name))}"
                        )
                    else:
                        ui.label(
                            f"{name}   {display((original if op.kind == 'delete' else local).get(name))}"
                        )
        with ui.row():
            ui.button(
                tr("change_review.save_changes_179359"),
                on_click=lambda: dialog.submit(True),
            )
            ui.button(
                tr("change_review.keep_editing_d4d9e3"),
                on_click=lambda: dialog.submit(False),
            ).props("flat")
    if not await dialog:
        return "cancelled"
    pending = list(operations)
    skipped = 0
    while pending:
        try:
            committed = await editor_io(commit, pending)
            if committed is None:
                return "cancelled"
            if not committed:
                ui.notify(
                    tr(
                        "change_review.rows_saved_some_unreferenced_attachment_files_could_a52fa4"
                    ),
                    type="warning",
                )
            if skipped:
                ui.notify(
                    tr(
                        "change_review.skipped_change_s_were_not_applied_the_a93002",
                        skipped=skipped,
                    ),
                    type="warning",
                )
            return "saved"
        except ConflictError:
            conflicts = await editor_io(read_conflicts, engine, pending)
            if conflicts is None:
                return "cancelled"
            if not conflicts:
                ui.notify(
                    tr(
                        "change_review.the_database_changed_review_and_save_again_3d4667"
                    ),
                    type="warning",
                )
                return "cancelled"
        with (
            ui.dialog().props("persistent") as dlg,
            ui.card().classes("w-[900px] max-w-full"),
        ):
            ui.label(
                tr("change_review.resolve_changes_made_by_another_user_3e88d6")
            ).classes("text-xl font-bold")
            choices, deletes = {}, {}
            with ui.column().classes("max-h-[65vh] w-full overflow-auto"):
                for conflict in conflicts:
                    op, current = conflict.op, conflict.current
                    ui.label(f"{op.table.name} · {op.pk_values}").classes(
                        "font-semibold"
                    )
                    if current is None:
                        ui.label(
                            tr(
                                "change_review.this_record_was_deleted_continuing_omits_this_1116af"
                            )
                        )
                        continue
                    if op.kind == "delete":
                        deletes[conflict.index] = ui.checkbox(
                            tr(
                                "change_review.delete_the_displayed_database_version_6daaba"
                            )
                        )
                    with ui.grid(columns=5).classes("w-full items-center"):
                        for label in [
                            "Field",
                            "Originally loaded",
                            "Your edit",
                            "Database now",
                            "Keep",
                        ]:
                            ui.label(label).classes("font-semibold")
                        for field, old in (op.expected or {}).items():
                            local = (op.values or {}).get(field, old)
                            db = current[field]
                            if old == db and old == local:
                                continue
                            for value in (field, old, local, db):
                                ui.label(display(value)).classes("break-all")
                            if op.kind == "update" and db != old and local != db:
                                choices[conflict.index, field] = ui.select(
                                    {
                                        "Database": tr("change_review.database_61074f"),
                                        "Local": tr("change_review.local_dc99d5"),
                                    },
                                    value="Database",
                                )
                            else:
                                ui.label(
                                    tr("change_review.local_dc99d5")
                                    if local != old
                                    else tr("change_review.database_61074f")
                                )
            with ui.row():
                ui.button(
                    tr("change_review.apply_choices_and_retry_7ec737"),
                    on_click=lambda: dlg.submit(True),
                )
                ui.button(
                    tr("change_review.keep_editing_d4d9e3"),
                    on_click=lambda: dlg.submit(False),
                ).props("flat")
        if not await dlg:
            return "cancelled"
        resolved = dict(enumerate(pending))
        for conflict in conflicts:
            index = conflict.index
            local = {
                field
                for (i, field), widget in choices.items()
                if i == index and widget.value == "Local"
            }
            resolved[index] = reconcile(
                conflict, local, delete=index in deletes and deletes[index].value
            )
        pending = [op for op in resolved.values() if op is not None]
        skipped += len(resolved) - len(pending)
    # Every conflicting change was dropped: the database already holds what the
    # user chose to keep, and no transaction ran.
    ui.notify(
        tr("change_review.nothing_was_written_the_database_versions_were_53b4b8"),
        type="warning",
    )
    return "unchanged"
