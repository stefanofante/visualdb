"""Every record has an attachment folder of its own, and files stored by
earlier releases stay readable.
"""

from __future__ import annotations


import pytest

from dbvisual.app.sheet_attachments import record_key
from dbvisual.app.sheet_service import (
    SheetColumn,
    SheetView,
)
from dbvisual.meta.attachments import AttachmentStore, _folder_name

# -- M04: one attachment folder per record ------------------------------------


def _composite_view() -> SheetView:
    return SheetView(
        main_table="lines",
        columns=[
            SheetColumn("a", "a", "lines", "a", False),
            SheetColumn("b", "b", "lines", "b", False),
        ],
        pk_fields=["a", "b"],
    )


def test_attachment_folders_distinguish_composite_keys_and_tables(tmp_path) -> None:
    view = _composite_view()
    first = record_key(view, {"a": "A_B", "b": "C"})
    second = record_key(view, {"a": "A", "b": "B_C"})
    other_table = record_key(
        SheetView(main_table="other", columns=view.columns, pk_fields=view.pk_fields),
        {"a": "A_B", "b": "C"},
    )
    assert len({first, second, other_table}) == 3
    assert len({_folder_name(k) for k in (first, second, other_table)}) == 3
    # Names that only differ in characters a file system would fold or forbid.
    assert _folder_name("a/b") != _folder_name("a_b") != _folder_name("a.b")
    assert _folder_name("..") not in {".", ".."}

    store = AttachmentStore(base_dir=tmp_path)
    kept = store.save(1, first, "keep.txt", b"keep")
    gone = store.save(1, second, "gone.txt", b"gone")
    store.delete_record(1, second)
    assert store.read(1, first, kept["id"]) == b"keep"
    with pytest.raises(FileNotFoundError):
        store.read(1, second, gone["id"])


def test_attachments_saved_by_older_releases_stay_readable(tmp_path) -> None:
    store = AttachmentStore(base_dir=tmp_path)
    att_id = "0123456789abcdef0123456789abcdef"
    old_dir = tmp_path / "app_1" / "rec_A_B_C"  # the pre-1.2.2 folder name
    old_dir.mkdir(parents=True)
    (old_dir / att_id).write_bytes(b"legacy")
    key = record_key(_composite_view(), {"a": "A_B", "b": "C"})
    assert store.read(1, key, att_id) == b"legacy"
    store.delete(1, key, att_id)
    assert not (old_dir / att_id).exists()
