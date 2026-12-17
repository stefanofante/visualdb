"""Address a saved, inert Python publication without starting a kernel."""

from __future__ import annotations

import json
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict

from dbvisual.app.fingerprints import fingerprint
from dbvisual.app.identity import get_identity
from dbvisual.app.notebook_store import list_notebooks, load_notebook
from dbvisual.core.rowstream import CancelToken, Rows
from dbvisual.i18n import t
from dbvisual.notebook.document import PUBLISHED_MIME
from dbvisual.notebook.execution import valid
from dbvisual.notebook.wire import decode_rows, encode_rows, type_name

_active = ContextVar("publications", default=())


class OutputRef(BaseModel):
    model_config = ConfigDict(extra="forbid")
    notebook_id: str
    cell_id: str
    output_id: str
    resource: str
    fields: dict[str, str]
    units: dict[str, str]
    kind: Literal["scalar", "table"]


def check(ok, key="stale"):
    if not ok:
        raise ValueError(t("workspace.output_" + key))


def identity(state, book):
    binding = book.source or {}
    definition = (
        state.store.get_definition(binding.get("definition_id")) if binding else None
    )
    if not definition or definition["kind"] != binding.get("kind"):
        return None
    spec = json.loads(definition["queryspec_json"])
    row = state.store.get_connection(spec["connection_id"])
    if not row:
        return None
    from dbvisual.app.mcp_access import scope_id

    return (
        row,
        definition,
        spec,
        fingerprint(
            [
                scope_id(row),
                get_identity(),
                book.source,
                {k: v for k, v in spec.items() if k != "analyses"},
            ]
        ),
    )


def revision(fields, rows):
    return fingerprint([list(fields), encode_rows(fields, rows)])


def code_revision(book, cell):
    # Upstream Python state can be shared. Later cells do not affect earlier publications.
    values = []
    for c in book.cells:
        if c.kind == "code":
            values.append((c.id, c.source))
        if c.id == cell.id:
            break
    return fingerprint(values)


def stamp(state, book, cell, payload, inputs):
    result = identity(state, book)
    if not result:
        return {}
    row, _, _, binding = result
    return dict(
        id=fingerprint([book.id, cell.id, payload["name"]]),
        resource=row["resource_id"],
        code=code_revision(book, cell),
        run=cell.execution.get("id"),
        binding=binding,
        inputs=inputs,
        time=datetime.now(timezone.utc).isoformat(timespec="seconds"),
    )


def types(payload):
    rows = decode_rows(payload["fields"], payload["rows"])
    return {f: type_name(row.get(f) for row in rows) for f in payload["fields"]}


def reference(book, cell, payload):
    meta = payload.get("publication", {})
    check(meta.get("id") == fingerprint([book.id, cell.id, payload["name"]]), "missing")
    return OutputRef(
        notebook_id=book.id,
        cell_id=cell.id,
        output_id=meta["id"],
        resource=meta["resource"],
        fields=types(payload),
        units=payload["units"],
        kind="scalar" if payload.get("scalar") else "table",
    )


def locate(ref, base=None):
    found = []
    for info in list_notebooks(base):
        try:
            book = load_notebook(info.name, base)
        except (ValueError, OSError):
            continue
        if book.id == ref.notebook_id:
            found.append((info.name, book))
    check(len(found) == 1, "missing")
    name, book = found[0]
    cell = book.cell(ref.cell_id)
    check(cell, "missing")
    check(not any(o.get("output_type") == "error" for o in cell.outputs), "failed")
    for item in cell.outputs:
        payload = item.get("data", {}).get(PUBLISHED_MIME)
        if payload and payload.get("publication", {}).get("id") == ref.output_id:
            return name, book, cell, payload
    check(False, "missing")


def measures_current(state, book, inputs):
    revisions=[item["measures"] for item in inputs if "measures" in item]
    if not revisions:
        return True
    from dbvisual.app.components.measures import catalog

    try:
        binding=identity(state,book)
        if not binding:
            return False
        measures=catalog(state.store,binding[1])
        return all(isinstance(item,dict) and all(k in measures and measures[k].revision==v for k,v in item.items()) for item in revisions)
    except (ValueError, KeyError, TypeError):
        return False


def table_outputs(state):
    """Return inert references. Resolve each selected table only after review."""
    for info in list_notebooks():
        try:
            book = load_notebook(info.name)
            binding = identity(state,book)
            if not binding:
                continue
            for cell in book.cells:
                for output in cell.outputs:
                    payload = output.get("data",{}).get(PUBLISHED_MIME)
                    if payload and not payload.get("scalar"):
                        ref=reference(book,cell,payload)
                        yield info.name+" · "+payload["name"], binding[0]["id"], ref
        except (ValueError,KeyError,OSError,TypeError):
            continue


def resolve(ref, cid, limit=None, cancel=None, state=None, base=None):
    from dbvisual.app.analysis.dataset import build_revision
    from dbvisual.app.notebook_runtime import open_saved_source
    from dbvisual.app.state import get_state

    state = state or get_state()
    check(ref.output_id not in _active.get() and len(_active.get()) < 12, "cycle")
    token = _active.set((*_active.get(), ref.output_id))
    try:
        if cancel:
            cancel.check()
        _, book, cell, payload = locate(ref, base)
        result = identity(state, book)
        check(result, "missing")
        row, _, _, binding = result
        check(row["id"] == cid and row["resource_id"] == ref.resource)
        meta = payload["publication"]
        check(valid(book, cell) and meta.get("run") == cell.execution["id"])
        check(
            meta.get("binding") == binding
            and meta.get("code") == code_revision(book, cell)
        )
        check(reference(book, cell, payload) == ref, "type")
        check(payload["total"] == len(payload["rows"]), "partial")
        inputs = meta.get("inputs", [])
        check(measures_current(state,book,inputs))
        inputs=[item for item in inputs if "measures" not in item]
        if inputs:
            source = open_saved_source(state, book.source)
            snapshot = source.load(cancel or CancelToken())
            current = build_revision(
                snapshot.rows,
                snapshot.fields,
                key_fields=source.key_fields,
                row_formulas=source.row_formulas,
            )
            for item in inputs:
                if cancel:
                    cancel.check()
                check(not item.get("preview") and not snapshot.truncated)
                fields = item["fields"]
                check(set(fields) <= set(current.fields), "type")
                rows = current.rows
                if item["scope"] != "all":
                    check(current.stable_keys)
                    by_key = dict(zip(current.keys, rows))
                    keys = item["keys"]
                    check(keys and len(set(keys)) == len(keys) and all(k and k in by_key for k in keys))
                    rows = [by_key[k] for k in keys]
                check(revision(fields, rows) == item["hash"])
        rows = payload["rows"]
        return Rows(
            payload["fields"],
            decode_rows(payload["fields"], rows[:limit]),
            limit is not None and len(rows) > limit,
        )
    finally:
        _active.reset(token)


def scalar_inputs(bindings, cid):
    values = {}
    for name, ref in bindings.items():
        check(ref.kind == "scalar" and list(ref.fields) == ["value"], "type")
        rows = resolve(ref, cid).rows
        check(len(rows) == 1, "type")
        values[name] = rows[0]["value"]
    return values


def scalars(state, cid, exclude):
    for info in list_notebooks():
        try:
            book = load_notebook(info.name)
            result = identity(state, book)
            if not result or result[0]["id"] != cid or result[1]["id"] == exclude:
                continue
            for cell in book.cells:
                for output in cell.outputs:
                    payload = output.get("data", {}).get(PUBLISHED_MIME)
                    if payload and payload.get("scalar"):
                        ref = reference(book, cell, payload)
                        yield info.name, payload["name"], ref
        except (ValueError, OSError, KeyError):
            continue
