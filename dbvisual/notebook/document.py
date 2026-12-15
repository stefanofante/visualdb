"""The notebook model and its Jupyter notebook v4 (``.ipynb``) form.

A :class:`Notebook` is an ordered list of :class:`Cell`. Reading a file never
runs anything: it only builds this model. Writing produces a file that Jupyter
opens, and Jupyter's files are read back.

Outputs
    The outputs that are kept and displayed are: text streams, errors with
    their traceback, ``text/plain``, ``image/png`` and DBVisual's own table and
    published-result outputs. Everything else an imported notebook may carry
    (``text/html``, JavaScript, widgets) is dropped on reading, keeping the
    ``text/plain`` form that Jupyter stores beside it.

    Nothing that is kept can run code when shown. A published result is stored
    as its rows and the names of its chart fields; the chart is drawn again
    from them by DBVisual. Chart options are never read from a file, because a
    chart option can carry a script.

DBVisual settings live under ``metadata.dbvisual`` of the notebook (the input
it is bound to) and of a cell (the rerun option), where other tools ignore them.
"""

from __future__ import annotations

import json
import secrets
from dataclasses import dataclass, field
from typing import Any, Literal

from dbvisual.notebook.execution import clean_record

TABLE_MIME = "application/vnd.dbvisual.table+json"
PUBLISHED_MIME = "application/vnd.dbvisual.published+json"
#: Output forms that are kept and shown; all of them are inert.
ALLOWED_MIMES = ("text/plain", "image/png", TABLE_MIME, PUBLISHED_MIME)
#: Chart kinds of a published result.
CHART_KINDS = ("line", "column", "bar", "scatter", "pie", "histogram")

MAX_TEXT = 1_000_000  # characters of stream text kept per cell
MAX_IMAGE = 5_000_000  # bytes of one image, base64-encoded
MAX_TABLE_ROWS = 200  # rows of a table output that are displayed and stored
MAX_STORED_ROWS = 50_000  # rows of a published result kept in the file

CellKind = Literal["code", "markdown"]


class NotebookError(ValueError):
    """The file is not a notebook this version can read; the text says why."""


def new_id() -> str:
    return secrets.token_hex(6)


def _text(source: Any) -> str:
    """nbformat stores text as a string or as a list of lines."""
    if isinstance(source, list):
        return "".join(str(part) for part in source)
    return "" if source is None else str(source)


def _lines(text: str) -> list[str]:
    return text.splitlines(keepends=True)


@dataclass
class Cell:
    """One cell: Python code with its outputs, or Markdown text."""

    kind: CellKind = "code"
    source: str = ""
    outputs: list[dict[str, Any]] = field(default_factory=list)
    execution_count: int | None = None
    reactive: bool = False  # rerun when the input data changes (author's choice)
    id: str = field(default_factory=new_id)
    execution: dict[str, Any] = field(default_factory=dict)


@dataclass
class Notebook:
    """An ordered list of cells and the notebook's DBVisual settings."""

    cells: list[Cell] = field(default_factory=list)
    # {"kind": "sheet" | "report", "definition_id": int}: the saved input.
    source: dict[str, Any] | None = None
    # Metadata of other tools (kernelspec, language_info), written back as read.
    foreign: dict[str, Any] = field(default_factory=dict)

    id: str = field(default_factory=new_id)

    # SHA-256 of the bytes actually loaded or committed, never part of .ipynb.
    _disk_version: bytes | None = field(default=None, init=False, repr=False, compare=False)

    def cell(self, cell_id: str) -> Cell | None:
        return next((c for c in self.cells if c.id == cell_id), None)


# -- outputs -------------------------------------------------------------------


def _clean_table(value: Any) -> dict[str, Any] | None:
    """A displayed table: field names and rows of text. Anything else: ``None``."""
    if not isinstance(value, dict):
        return None
    fields, rows = value.get("fields"), value.get("rows")
    if not isinstance(fields, list) or not isinstance(rows, list):
        return None
    width = len(fields)
    kept = [
        ["" if cell is None else str(cell) for cell in row]
        for row in rows[:MAX_TABLE_ROWS]
        if isinstance(row, list) and len(row) == width
    ]
    units = value.get("units")
    total = value.get("total")
    return {
        "fields": [str(name) for name in fields],
        "units": {str(k): str(v) for k, v in units.items()}
        if isinstance(units, dict)
        else {},
        "rows": kept,
        "total": total if isinstance(total, int) and total >= len(kept) else len(kept),
    }


def _clean_published(value: Any) -> dict[str, Any] | None:
    """A published result: rows as typed JSON and the names of its chart fields."""
    if not isinstance(value, dict):
        return None
    fields, rows = value.get("fields"), value.get("rows")
    if not isinstance(fields, list) or not isinstance(rows, list):
        return None
    names = [str(name) for name in fields]
    y = value.get("y")
    series = [str(f) for f in y if str(f) in names] if isinstance(y, list) else []
    x = value.get("x")
    kind = value.get("kind")
    raw_links = value.get("row_keys")
    if not isinstance(raw_links, list):
        raw_links = []
    units = value.get("units")
    total = value.get("total")
    valid_indexes = [
        i
        for i, row in enumerate(rows[:MAX_STORED_ROWS])
        if isinstance(row, list) and len(row) == len(names)
    ]
    kept = [rows[i] for i in valid_indexes]
    return {
        **(
            {"publication": value["publication"]}
            if isinstance(value.get("publication"), dict)
            else {}
        ),
        **({"scalar": True} if value.get("scalar") is True else {}),
        "name": str(value.get("name") or "Result")[:120],
        "title": str(value.get("title") or "")[:200],
        "fields": names,
        "units": {str(k): str(v) for k, v in units.items()}
        if isinstance(units, dict)
        else {},
        "rows": kept,
        "total": max(
            total if isinstance(total, int) else 0,
            len(rows)
            if len(rows) > MAX_STORED_ROWS or value.get("publication")
            else len(kept),
        ),
        "x": str(x) if isinstance(x, str) and x in names else None,
        "y": series,
        "kind": kind if kind in CHART_KINDS else "line",
        "input": _clean_input(value.get("input")),
        "row_keys": [
            [str(key) for key in raw_links[i][:MAX_STORED_ROWS]]
            if i < len(raw_links) and isinstance(raw_links[i], list)
            else []
            for i in valid_indexes
        ]
        if raw_links
        else [],
    }


def _clean_input(value):
    if (
        not isinstance(value, dict)
        or not isinstance(value.get("fields"), list)
        or not isinstance(value.get("rows"), list)
    ):
        return None
    fields = [str(f) for f in value["fields"]]
    indexed = [
        (i, r)
        for i, r in enumerate(value["rows"][:MAX_STORED_ROWS])
        if isinstance(r, list) and len(r) == len(fields)
    ]
    rows = [r for i, r in indexed]
    keys = value.get("keys")
    if not isinstance(keys, list):
        keys = []
    return {
        "fields": fields,
        "rows": rows,
        "keys": [
            str(keys[i]) if i < len(keys) and keys[i] is not None else None
            for i, r in indexed
        ],
        "revision": value.get("revision"),
        "scope": str(value.get("scope") or ""),
        "description": str(value.get("description") or "")[:1000],
    }


def clean_output(output: Any) -> dict[str, Any] | None:
    """Return the storable, inert form of one nbformat output, or ``None``."""
    if not isinstance(output, dict):
        return None
    kind = output.get("output_type")
    if kind == "stream":
        name = "stderr" if output.get("name") == "stderr" else "stdout"
        return {
            "output_type": "stream",
            "name": name,
            "text": _text(output.get("text"))[:MAX_TEXT],
        }
    if kind == "error":
        return {
            "output_type": "error",
            **({"line": output["line"]} if type(output.get("line")) is int else {}),
            "ename": str(output.get("ename", "")),
            "evalue": str(output.get("evalue", "")),
            "traceback": [str(line) for line in output.get("traceback") or []],
        }
    if kind in ("execute_result", "display_data"):
        data = output.get("data")
        if not isinstance(data, dict):
            return None
        kept: dict[str, Any] = {}
        for mime in ALLOWED_MIMES:
            if mime not in data:
                continue
            value = data[mime]
            if mime == "text/plain":
                value = _text(value)[:MAX_TEXT]
            elif mime == "image/png":
                value = _text(value).strip()
                if len(value) > MAX_IMAGE:
                    continue
            elif mime == TABLE_MIME:
                value = _clean_table(value)
            else:
                value = _clean_published(value)
            if value is None:
                continue
            kept[mime] = value
        if not kept:
            return None
        result: dict[str, Any] = {"output_type": kind, "data": kept, "metadata": {}}
        if kind == "execute_result":
            result["execution_count"] = output.get("execution_count")
        return result
    return None


def append_output(outputs: list[dict[str, Any]], output: dict[str, Any]) -> None:
    """Add ``output`` to a cell's outputs, joining consecutive stream text.

    The text of a cell is bounded: past :data:`MAX_TEXT` characters one notice
    is added and the rest is dropped.
    """
    cleaned = clean_output(output)
    if cleaned is None:
        return
    if cleaned["output_type"] != "stream":
        outputs.append(cleaned)
        return
    used = sum(len(o["text"]) for o in outputs if o["output_type"] == "stream")
    if used >= MAX_TEXT:
        return
    text = cleaned["text"]
    if used + len(text) > MAX_TEXT:
        text = text[: MAX_TEXT - used] + "\n… output truncated at 1 MB\n"
    last = outputs[-1] if outputs else None
    if last and last["output_type"] == "stream" and last["name"] == cleaned["name"]:
        last["text"] += text
    else:
        outputs.append({**cleaned, "text": text})


# -- reading -------------------------------------------------------------------


def _clean_source(value: Any) -> dict[str, Any] | None:
    """The saved input of a notebook, if it names a sheet or report by number."""
    if (
        isinstance(value, dict)
        and value.get("kind") in ("sheet", "report")
        and isinstance(value.get("definition_id"), int)
    ):
        return {"kind": value["kind"], "definition_id": value["definition_id"]}
    return None


def from_ipynb(text: str) -> Notebook:
    """Build a :class:`Notebook` from the text of an ``.ipynb`` file.

    Raises :class:`NotebookError` for anything that is not notebook format 4.
    """
    try:
        raw = json.loads(text)
    except (ValueError, RecursionError) as exc:
        raise NotebookError(f"This is not a notebook file: {exc}") from exc
    if not isinstance(raw, dict) or "nbformat" not in raw:
        raise NotebookError("This is not a notebook file: it has no format number.")
    major = raw.get("nbformat")
    if major != 4:
        raise NotebookError(
            f"This notebook uses format {major}. Only format 4 is supported: open "
            "it in Jupyter and save it again to convert it."
        )
    if not isinstance(raw.get("cells"), list):
        raise NotebookError("This notebook has no list of cells.")

    metadata = raw.get("metadata") if isinstance(raw.get("metadata"), dict) else {}
    own = metadata.get("dbvisual") if isinstance(metadata.get("dbvisual"), dict) else {}
    notebook = Notebook(
        id=own["id"]
        if isinstance(own.get("id"), str)
        and 1 <= len(own["id"]) <= 64
        and own["id"].isalnum()
        else new_id(),
        source=_clean_source(own.get("source")),
        foreign={k: v for k, v in metadata.items() if k != "dbvisual"},
    )
    seen: set[str] = set()
    for item in raw["cells"]:
        if not isinstance(item, dict):
            continue
        kind = item.get("cell_type")
        cell_id = str(item.get("id") or "")
        if not cell_id or cell_id in seen:
            cell_id = new_id()
        seen.add(cell_id)
        source = _text(item.get("source"))
        if kind == "code":
            cell_meta = item.get("metadata") or {}
            cell_own = cell_meta.get("dbvisual") if isinstance(cell_meta, dict) else {}
            record = (
                clean_record(cell_own.get("execution"))
                if isinstance(cell_own, dict)
                else {}
            )
            count = item.get("execution_count")
            cell = Cell(
                kind="code",
                source=source,
                execution=record,
                execution_count=count if isinstance(count, int) else None,
                reactive=bool(isinstance(cell_own, dict) and cell_own.get("reactive")),
                id=cell_id,
            )
            for output in item.get("outputs") or []:
                append_output(cell.outputs, output)
            notebook.cells.append(cell)
        elif kind == "markdown":
            notebook.cells.append(Cell(kind="markdown", source=source, id=cell_id))
        elif kind == "raw":
            # Kept as text so nothing the author wrote is lost.
            notebook.cells.append(Cell(kind="markdown", source=source, id=cell_id))
    return notebook


# -- writing -------------------------------------------------------------------


def _stored_output(output: dict[str, Any]) -> dict[str, Any]:
    if output["output_type"] == "stream":
        return {**output, "text": _lines(output["text"])}
    if output["output_type"] in ("execute_result", "display_data"):
        data = dict(output["data"])
        if "text/plain" in data:
            data["text/plain"] = _lines(data["text/plain"])
        return {**output, "data": data}
    return output


def to_ipynb(notebook: Notebook) -> str:
    """The notebook as the text of an ``.ipynb`` file (format 4.5)."""
    cells = []
    for cell in notebook.cells:
        if cell.kind == "markdown":
            cells.append(
                {
                    "cell_type": "markdown",
                    "id": cell.id,
                    "metadata": {},
                    "source": _lines(cell.source),
                }
            )
            continue
        cells.append(
            {
                "cell_type": "code",
                "id": cell.id,
                "metadata": {
                    "dbvisual": {
                        **({"reactive": True} if cell.reactive else {}),
                        **({"execution": cell.execution} if cell.execution else {}),
                    }
                }
                if cell.reactive or cell.execution
                else {},
                "execution_count": cell.execution_count,
                "outputs": [_stored_output(o) for o in cell.outputs],
                "source": _lines(cell.source),
            }
        )
    own: dict[str, Any] = {"id": notebook.id}
    if notebook.source:
        own["source"] = notebook.source
    metadata = {
        "kernelspec": {
            "display_name": "Python 3",
            "language": "python",
            "name": "python3",
        },
        "language_info": {"name": "python"},
        **notebook.foreign,
    }
    if own:
        metadata["dbvisual"] = own
    document = {
        "cells": cells,
        "metadata": metadata,
        "nbformat": 4,
        "nbformat_minor": 5,
    }
    return json.dumps(document, ensure_ascii=False, indent=1) + "\n"
