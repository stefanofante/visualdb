"""Review and reconcile record edits while retaining the transaction's version guards."""

from dbvisual.i18n import t as tr


from dataclasses import dataclass, replace
from typing import Any

from sqlalchemy import Engine, select

from dbvisual.app.sheet_attachments import inserted_record_key, record_key
from dbvisual.app.sheet_service import SheetView, apply_batch
from dbvisual.core.crud import Operation, matching, typed_values
from dbvisual.meta.attachments import AttachmentDraft, load_metadata


@dataclass
class RowConflict:
    """An operation whose row no longer matches what the editor loaded.

    ``index`` is the operation's position in the batch; ``current`` holds the
    row's present database values, or ``None`` when the row was deleted.
    """

    index: int
    op: Operation
    current: dict[str, Any] | None


def read_conflicts(engine: Engine, operations: list[Operation]) -> list[RowConflict]:
    """Re-read every guarded row and return those that differ from ``expected``."""
    conflicts = []
    with engine.connect() as conn:
        for index, op in enumerate(operations):
            if op.kind == "insert" or op.expected is None:
                continue
            keys = op.pk_values or {}
            if set(keys) != {c.key for c in op.table.primary_key} or not keys:
                raise ValueError(
                    tr(
                        "editor_changes.resolving_a_conflict_requires_the_complete_key_ba1132"
                    )
                )
            columns = [op.table.c[name] for name in op.expected] or list(
                op.table.primary_key
            )
            row = (
                conn.execute(select(*columns).where(*matching(conn, op.table, keys)))
                .mappings()
                .one_or_none()
            )
            current = dict(row) if row is not None else None
            # Compare values of the same type: a date typed in the browser is
            # text until it is converted like the driver would.
            expected = typed_values(op.table, op.expected)
            if current is None or any(current[k] != v for k, v in expected.items()):
                conflicts.append(RowConflict(index, op, current))
    return conflicts


def reconcile(
    conflict: RowConflict, keep_local: set[str], *, delete: bool = False
) -> Operation | None:
    """Rebuild a conflicting operation from the user's choices.

    Fields in ``keep_local`` keep the user's edit; other conflicting fields take
    the database value. The returned operation is guarded by ``current`` (the
    values just shown), so it fails again if the row changes once more. Returns
    ``None`` when nothing is left to write: the row is gone, the delete was not
    confirmed, or every field ended up equal to the database.
    """
    op, current = conflict.op, conflict.current
    if current is None or (op.kind == "delete" and not delete):
        return None
    if op.kind == "delete":
        return replace(op, expected=current)
    values = typed_values(op.table, op.values or {})
    for field, original in typed_values(op.table, op.expected or {}).items():
        if field in values and current[field] != original and field not in keep_local:
            values[field] = current[field]
    if all(
        field in current and current[field] == value for field, value in values.items()
    ):
        return None
    return replace(op, values=values, expected=current)


def save_reviewed(
    engine: Engine,
    ops: list[Operation],
    view: SheetView,
    draft: AttachmentDraft | None,
    fields: list[str],
) -> bool:
    """Commit the reviewed operations together with their attachment files.

    Returns ``False`` only when the rows were committed but files that are no
    longer referenced could not be removed from disk afterwards.
    """
    if draft is None or not fields:
        apply_batch(engine, ops)
        return True
    mapping = view.field_to_column
    names = [mapping[field] for field in fields if field in view.editable_fields]

    def key_for(op):
        return record_key(
            view, {field: op.pk_values[mapping[field]] for field in view.pk_fields}
        )

    def install(results):
        for op, result in zip(ops, results, strict=True):
            values = [(op.values or {}).get(name) for name in names]
            if any(load_metadata(v) for v in values):
                key = (
                    inserted_record_key(view, result)
                    if op.kind == "insert"
                    else key_for(op)
                )
                draft.install(key, values)

    try:
        apply_batch(engine, ops, before_commit=install)
    except Exception:
        draft.finish(False)
        raise
    draft.finish(True)
    cleaned = True
    for op in ops:
        if op.kind != "insert":
            old = op.expected or {}
            new = {} if op.kind == "delete" else {**old, **(op.values or {})}
            try:
                draft.discard_removed(
                    key_for(op),
                    [old.get(n) for n in names],
                    [new.get(n) for n in names],
                )
            except OSError:
                cleaned = False
    return cleaned
