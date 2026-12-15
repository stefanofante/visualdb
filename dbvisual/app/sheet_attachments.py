"""Attachment helpers for sheets and forms: record keys and cell metadata.

A Sheet column can be marked as an *attachment* column: its cell value is the
JSON metadata array (``load_metadata``/``dump_metadata``), while the file bytes
live on disk via :class:`AttachmentStore`, keyed by application id + record key.
Deleting a row cascades to its files. Related (lookup) columns are never touched.
"""

from __future__ import annotations

from dbvisual.i18n import t as tr

import json
from typing import Any

from dbvisual.app.sheet_service import SheetView
from dbvisual.meta.attachments import AttachmentStore, dump_metadata, load_metadata


def record_key(view: SheetView, row: dict[str, Any]) -> str:
    """Build the attachment-folder key of a record: its table and primary key.

    The parts are JSON-encoded so that neither a separator inside a value nor a
    different split of a composite key can produce the same text, and the table
    name keeps two tables of one application apart.
    """
    if not view.pk_fields:
        return "row"
    parts = [view.main_table, *(str(row.get(f)) for f in view.pk_fields)]
    return json.dumps(parts, ensure_ascii=False, separators=(",", ":"))


def inserted_record_key(view: SheetView, primary_key) -> str:
    """Project the database key into the same field order used by the saved view."""
    if primary_key is None or not view.pk_fields:
        raise ValueError(
            tr("sheet_attachments.an_attachment_needs_a_complete_record_key_346f7f")
        )
    columns = view.field_to_column
    keys = primary_key._mapping
    projected = {field: keys.get(columns[field]) for field in view.pk_fields}
    if len(projected) != len(primary_key) or None in projected.values():
        raise ValueError(
            tr("sheet_attachments.an_attachment_needs_a_complete_record_key_346f7f")
        )
    return record_key(view, projected)


def add_attachment(
    store: AttachmentStore,
    app_id: int,
    key: str,
    current_json: str | None,
    filename: str,
    content: bytes,
    content_type: str = "application/octet-stream",
) -> str:
    """Save a file and return the updated JSON metadata for the cell."""
    meta = store.save(app_id, key, filename, content, content_type)
    items = load_metadata(current_json)
    items.append(meta)
    return dump_metadata(items)


def remove_attachment(
    store: AttachmentStore,
    app_id: int,
    key: str,
    current_json: str | None,
    att_id: str,
) -> str:
    """Delete a single file and return the updated JSON metadata for the cell."""
    store.delete(app_id, key, att_id)
    items = [m for m in load_metadata(current_json) if m.get("id") != att_id]
    return dump_metadata(items)


def cascade_delete_row(store: AttachmentStore, app_id: int, key: str) -> None:
    """Remove all attachment files of a deleted row."""
    store.delete_record(app_id, key)


def attachment_summary(current_json: str | None) -> str:
    """Return a short cell summary, e.g. ``"2 files"`` or ``""``."""
    n = len(load_metadata(current_json))
    if not n:
        return ""
    return "1 file" if n == 1 else f"{n} files"
