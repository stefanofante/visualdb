"""Notify open consumers of saved changes, without running notebook code."""

from __future__ import annotations

from collections import defaultdict
from functools import lru_cache
import json
from threading import Lock

_versions: dict[str, int] = defaultdict(int)
_lock = Lock()


def changed(notebook_id: str) -> None:
    with _lock:
        _versions[notebook_id] += 1


def _references(model):
    refs = [model.get("output"), *(model.get("bindings") or {}).values()]
    return {
        r["notebook_id"] for r in refs
        if isinstance(r, dict) and isinstance(r.get("notebook_id"), str)
    }


def sources(elements, state):
    watched = set()
    for did in {e.source_definition_id for e in elements if e.source_definition_id}:
        definition = state.store.get_definition(did)
        if definition:
            watched.update(_references(json.loads(definition["queryspec_json"])))
    return watched


@lru_cache(maxsize=1024)
def _binding(path, stamp):
    """Cache only IDs. Never cache the contents of a publication or its validity."""
    from dbvisual.app.notebook_store import load_notebook

    book = load_notebook(path.stem, path.parent.parent)
    return book.id, (book.source or {}).get("definition_id")


def _snapshot(ids, state, base):
    """Scan file attributes on a worker. Follow only the relevant saved links."""
    from dbvisual.app.notebook_store import notebooks_dir

    index = defaultdict(list)
    for path in notebooks_dir(base).glob("*.ipynb"):
        try:
            stat = path.stat()
            stamp = (stat.st_ino, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size)
            key, did = _binding(path, stamp)
        except (ValueError, OSError):
            continue
        index[key].append((path.name, stamp, did))
    pending = list(ids)
    result = {}
    while pending:
        key = pending.pop()
        if key in result:
            continue
        files = sorted(index.get(key, ()))
        with _lock:
            revision = _versions.get(key, 0)
        definition = None
        if len(files) == 1 and files[0][2] and state is not None:
            definition = state.store.get_definition(files[0][2])
        spec = definition["queryspec_json"] if definition else None
        result[key] = (revision, files, spec)
        if spec:
            pending.extend(_references(json.loads(spec)) - result.keys())
    return result


class Watch:
    def __init__(self, ids, state=None, base=None):
        self.ids = tuple(sorted(set(ids)))
        self.state, self.base = state, base
        self.last = None

    def poll(self):
        if not self.ids:
            return False
        current = _snapshot(self.ids, self.state, self.base)
        previous, self.last = self.last, current
        return previous is not None and current != previous

    async def prime(self):
        """Take a baseline before the first read, never blocking the UI loop."""
        if self.ids and self.last is None:
            from nicegui import run

            await run.io_bound(self.poll)
