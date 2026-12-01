"""Local attachment storage shared by sheets and forms.

Files never touch the database. The DB text column holds only a JSON array of
attachment *metadata* (``id``, ``filename``, ``content_type``, ``size``); the
file bytes live on local disk under the app data directory, in one folder per
application and record. Each file is named by its random 32-hex-digit id.

Folder names
    A record key is turned into a folder name by :func:`_folder_name`, which is
    one-to-one: different keys can never share a folder. Releases up to 1.2.1
    derived the folder from the primary-key values alone, so the keys
    ``("A_B", "C")`` and ``("A", "B_C")``, or two tables of one application,
    could share a folder, and uploads to a not-yet-saved record went to a
    ``new`` placeholder. Files written by those releases are found by their id
    anywhere under the application's folder (see ``_stored_file``).
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any
from uuid import uuid4

from platformdirs import user_data_dir

_APP_NAME = "dbvisual"
# Characters kept as they are in a folder name. ``~`` is the escape character and
# ``.`` is escaped so a key can never be ``.``/``..`` or end in a dot (Windows).
_PLAIN = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-")


def _folder_name(text: str) -> str:
    """Encode ``text`` as a folder name without collisions.

    Every character outside :data:`_PLAIN` becomes ``~`` followed by its code
    point in hex and a closing ``~``, so the encoding can be reversed and two
    different keys always differ. Long keys are replaced by their SHA-256.
    """
    encoded = "".join(c if c in _PLAIN else f"~{ord(c):x}~" for c in str(text))
    if len(encoded) > 120:  # keep clear of path-length limits
        from hashlib import sha256

        encoded = "h~" + sha256(str(text).encode("utf-8")).hexdigest()
    return encoded or "~"


def _attachment_id(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{32}", value):
        raise ValueError("Invalid attachment identifier.")
    return value


def load_metadata(text: str | None) -> list[dict[str, Any]]:
    """Parse the JSON metadata array stored in the DB text column."""
    if not text:
        return []
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    return [
        item
        for item in data
        if isinstance(item, dict)
        and isinstance(item.get("id"), str)
        and re.fullmatch(r"[0-9a-f]{32}", item["id"])
        and isinstance(item.get("filename"), str)
        and isinstance(item.get("size"), int)
    ]


def dump_metadata(items: list[dict[str, Any]]) -> str:
    """Serialize an attachment metadata array for the DB text column."""
    return json.dumps(items)


class AttachmentStore:
    """Store attachment bytes on disk, keyed by application id and record key."""

    def __init__(self, base_dir: str | Path | None = None) -> None:
        if base_dir is not None:
            self.base = Path(base_dir)
        else:
            self.base = Path(user_data_dir(_APP_NAME, appauthor=False)) / "attachments"
        self.base.mkdir(parents=True, exist_ok=True)

    def _dir(self, app_id: int, record_key: str, create: bool = True) -> Path:
        path = self.base / f"app_{int(app_id)}" / f"rec_{_folder_name(record_key)}"
        if create:
            path.mkdir(parents=True, exist_ok=True)
        return path

    def save(
        self,
        app_id: int,
        record_key: str,
        filename: str,
        content: bytes,
        content_type: str = "application/octet-stream",
    ) -> dict[str, Any]:
        """Persist ``content`` and return its metadata dict."""
        att_id = uuid4().hex
        (self._dir(app_id, record_key) / att_id).write_bytes(content)
        return {
            "id": att_id,
            "filename": filename,
            "content_type": content_type,
            "size": len(content),
        }

    def _stored_file(self, app_id: int, record_key: str, att_id: str) -> Path:
        att_id = _attachment_id(att_id)
        path = self._dir(app_id, record_key, create=False) / att_id
        if path.is_file():
            return path
        # Not in the record's own folder: it was stored by an older release under
        # a differently named folder. Ids are random 128-bit values, so a file
        # with this name anywhere in the application's folder is the one meant.
        app_dir = self.base / f"app_{int(app_id)}"
        for candidate in app_dir.glob(f"rec_*/{att_id}"):
            if candidate.is_file():
                return candidate
        return path

    def read(self, app_id: int, record_key: str, att_id: str) -> bytes:
        """Return the bytes of a stored attachment."""
        return self._stored_file(app_id, record_key, att_id).read_bytes()

    def delete(self, app_id: int, record_key: str, att_id: str) -> None:
        """Delete a single attachment file (no-op if missing)."""
        path = self._stored_file(app_id, record_key, att_id)
        if path.exists():
            path.unlink()

    def delete_record(self, app_id: int, record_key: str) -> None:
        """Delete all attachment files for a record (cascade on record delete).

        Only the record's own folder is removed. A legacy folder may be shared
        with other records, so it is left alone; delete those files by id.
        """
        path = self._dir(app_id, record_key, create=False)
        if path.exists():
            shutil.rmtree(path)


class AttachmentDraft:
    """Uploads made in one editor that are not saved yet.

    Uploaded bytes wait in a private temporary folder. On save the editor calls
    :meth:`install` inside the database transaction (files are copied to their
    record folder before the row's metadata is committed) and then
    :meth:`finish`, which removes the copies again if the transaction failed.
    Files dropped from a saved record are deleted afterwards by
    :meth:`discard_removed`, so a rollback never loses an existing attachment.
    """

    def __init__(self, store: AttachmentStore, app_id: int):
        from tempfile import TemporaryDirectory

        self.store = store
        self.app_id = app_id
        self._installed = []
        self._temp = TemporaryDirectory(prefix="dbvisual-attachments-")

    def upload(self, filename, content, content_type):
        att_id = uuid4().hex
        (Path(self._temp.name) / att_id).write_bytes(content)
        return {
            "id": att_id,
            "filename": filename,
            "size": len(content),
            "content_type": content_type,
        }

    def read(self, key, att_id):
        path = Path(self._temp.name) / _attachment_id(att_id)
        return (
            path.read_bytes()
            if path.exists()
            else self.store.read(self.app_id, key, att_id)
        )

    def install(self, key, fields):
        for value in fields:
            for item in load_metadata(value):
                att_id = item["id"]
                src = Path(self._temp.name) / att_id
                if src.exists():
                    dest = self.store._dir(self.app_id, key) / att_id
                    # UUIDs are unique; retries can reinstall the same draft.
                    if not dest.exists():
                        self._installed.append(dest)
                        shutil.copyfile(src, dest)

    def finish(self, committed: bool):
        if not committed:
            for path in self._installed:
                path.unlink(missing_ok=True)
        self._installed.clear()

    def discard_removed(self, key, old_fields, new_fields):
        retained = {item["id"] for value in new_fields for item in load_metadata(value)}
        for value in old_fields:
            for item in load_metadata(value):
                if item["id"] not in retained:
                    self.store.delete(self.app_id, key, item["id"])

    def close(self):
        self._temp.cleanup()
