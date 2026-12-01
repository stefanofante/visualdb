"""Notebook files in the user data folder.

A notebook is one ``<name>.ipynb`` file in the ``notebooks`` folder beside the
metadata database. The file is the standard Jupyter format, so a notebook can
be copied out and opened elsewhere, and a file made elsewhere can be imported.

Nothing here starts a kernel or runs a cell: these functions only read, check
and write files. A name is a file name, so it is restricted to characters that
are safe on Windows, macOS and Linux and can never point outside the folder.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

from dbvisual.app.app_settings import data_dir
from dbvisual.notebook.document import (
    Cell,
    Notebook,
    NotebookError,
    from_ipynb,
    to_ipynb,
)

FOLDER = "notebooks"
EXTENSION = ".ipynb"
MAX_FILE_BYTES = 50_000_000  # an import larger than this is refused

_NAME = re.compile(r"^[^\W_][\w .\-]{0,79}$", re.UNICODE)
# Device names Windows refuses as file names, whatever the extension.
_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)),
             *(f"lpt{i}" for i in range(1, 10))}  # fmt: skip


@dataclass(frozen=True)
class NotebookInfo:
    """One saved notebook, for the list page."""

    name: str
    modified: datetime
    size: int


def notebooks_dir(dir_override: str | Path | None = None) -> Path:
    """Return (creating if needed) the notebooks folder under the data folder."""
    folder = data_dir(dir_override) / FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def notebook_url(name: str, session_id: str = "") -> str:
    """The address of a notebook page, optionally bound to a live analysis."""
    url = f"/notebooks/{quote(name)}"
    return f"{url}?session={quote(session_id)}" if session_id else url


def check_name(name: str) -> str:
    """Return ``name`` trimmed, or raise :class:`NotebookError` saying what is wrong."""
    cleaned = (name or "").strip().rstrip(".")
    if cleaned.lower().endswith(EXTENSION):
        cleaned = cleaned[: -len(EXTENSION)].strip()
    if not cleaned:
        raise NotebookError("Give the notebook a name.")
    if not _NAME.match(cleaned) or cleaned.split(".")[0].lower() in _RESERVED:
        raise NotebookError(
            "A notebook name starts with a letter or digit and uses letters, "
            "digits, spaces, dots, hyphens and underscores (at most 80)."
        )
    return cleaned


def _path(name: str, dir_override: str | Path | None = None) -> Path:
    return notebooks_dir(dir_override) / f"{check_name(name)}{EXTENSION}"


def list_notebooks(dir_override: str | Path | None = None) -> list[NotebookInfo]:
    """The saved notebooks, by name."""
    found = []
    for path in notebooks_dir(dir_override).glob(f"*{EXTENSION}"):
        if not path.is_file():
            continue
        status = path.stat()
        found.append(
            NotebookInfo(
                path.name[: -len(EXTENSION)],
                datetime.fromtimestamp(status.st_mtime),
                status.st_size,
            )
        )
    return sorted(found, key=lambda info: info.name.casefold())


def exists(name: str, dir_override: str | Path | None = None) -> bool:
    return _path(name, dir_override).is_file()


def load_notebook(name: str, dir_override: str | Path | None = None) -> Notebook:
    """Read a saved notebook. Raises :class:`NotebookError` if it cannot be read."""
    path = _path(name, dir_override)
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise NotebookError(f"There is no notebook named “{name}”.") from None
    except (OSError, UnicodeDecodeError) as exc:
        raise NotebookError(f"The notebook “{name}” could not be read: {exc}") from exc
    return from_ipynb(text)


def save_notebook(
    name: str, notebook: Notebook, dir_override: str | Path | None = None
) -> Path:
    """Write the notebook; the previous file stays intact if writing fails."""
    path = _path(name, dir_override)
    partial = path.with_name(path.name + ".part")
    partial.write_text(to_ipynb(notebook), encoding="utf-8", newline="\n")
    os.replace(partial, path)
    return path


def free_name(wanted: str, dir_override: str | Path | None = None) -> str:
    """``wanted``, or ``wanted 2``, ``wanted 3``… when that name is taken."""
    base = check_name(wanted)
    name, number = base, 1
    while exists(name, dir_override):
        number += 1
        name = f"{base[:74]} {number}"
    return name


def create_notebook(
    name: str,
    source: dict | None = None,
    dir_override: str | Path | None = None,
) -> str:
    """Create an empty notebook with one code cell; refuse an existing name."""
    name = check_name(name)
    if exists(name, dir_override):
        raise NotebookError(f"A notebook named “{name}” already exists.")
    save_notebook(name, Notebook(cells=[Cell()], source=source), dir_override)
    return name


def import_notebook(
    file_name: str, content: bytes, dir_override: str | Path | None = None
) -> str:
    """Store an uploaded ``.ipynb`` under a free name and return that name.

    The content is parsed first, so a file that is not a format 4 notebook is
    refused with the reason, and what is stored is the cleaned form: outputs
    that DBVisual does not display are not kept. No cell is run.
    """
    if len(content) > MAX_FILE_BYTES:
        raise NotebookError("This file is larger than 50 MB and was not imported.")
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise NotebookError(
            "This is not a notebook file: it is not UTF-8 text."
        ) from exc
    notebook = from_ipynb(text)
    # Keep the last part of a path written with either kind of separator,
    # whatever the system this runs on.
    stem = re.split(r"[\\/]", file_name or "Notebook")[-1]
    if stem.lower().endswith(EXTENSION):
        stem = stem[: -len(EXTENSION)]
    stem = re.sub(r"[^\w .\-]", " ", stem, flags=re.UNICODE).strip(" ._-") or "Notebook"
    try:
        name = free_name(stem[:74], dir_override)
    except NotebookError:
        name = free_name("Notebook", dir_override)
    save_notebook(name, notebook, dir_override)
    return name


def delete_notebook(name: str, dir_override: str | Path | None = None) -> None:
    _path(name, dir_override).unlink(missing_ok=True)


def rename_notebook(old: str, new: str, dir_override: str | Path | None = None) -> str:
    """Rename a notebook; refuse a name that is already used."""
    new = check_name(new)
    source, target = _path(old, dir_override), _path(new, dir_override)
    if not source.is_file():
        raise NotebookError(f"There is no notebook named “{old}”.")
    if target.exists() and source.resolve() != target.resolve():
        raise NotebookError(f"A notebook named “{new}” already exists.")
    source.rename(target)
    return new
