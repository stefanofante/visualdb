"""Execution provenance. No source or saved output is evaluated here."""

from __future__ import annotations

import ast
import hashlib
import dis
import types
from functools import lru_cache


def digest(code: str) -> str:
    return hashlib.sha256(code.encode("utf-8")).hexdigest()


@lru_cache(maxsize=256)
def symbols(source: str):
    """Names read from and written to the shared kernel namespace."""
    try:
        tree = ast.parse(source)
        code = compile(tree, "<cell>", "exec", dont_inherit=True)
    except (SyntaxError, ValueError, RecursionError, OverflowError):
        return frozenset(), frozenset(), False
    reads, writes = set(), set()
    # Read-before-store matters. Python comprehensions can introduce temporary
    # local names which never escape into the shared kernel dictionary.
    for instruction in dis.get_instructions(code):
        op, name = instruction.opname, instruction.argval
        if op in ("STORE_NAME", "STORE_GLOBAL", "DELETE_NAME", "DELETE_GLOBAL"):
            writes.add(name)
        elif op in ("LOAD_NAME", "LOAD_GLOBAL") and name not in writes:
            reads.add(name)
    pending = list(code.co_consts)
    while pending:
        child = pending.pop()
        if isinstance(child, types.CodeType):
            pending.extend(child.co_consts)
            for instruction in dis.get_instructions(child):
                if (
                    instruction.opname == "LOAD_GLOBAL"
                    and instruction.argval not in writes
                ):
                    reads.add(instruction.argval)
    dynamic = bool(reads & {"exec", "eval", "globals", "locals", "vars", "getattr"})
    mutations = {
        "append",
        "extend",
        "insert",
        "remove",
        "pop",
        "clear",
        "reverse",
        "sort",
        "update",
        "setdefault",
        "popitem",
        "add",
        "discard",
        "difference_update",
        "intersection_update",
        "symmetric_difference_update",
    }
    for node in ast.walk(tree):
        target = None
        if isinstance(node, (ast.Attribute, ast.Subscript)) and isinstance(
            node.ctx, (ast.Store, ast.Del)
        ):
            target = node
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in mutations
        ):
            target = node.func
        if target is not None:
            root = target.value
            while isinstance(root, (ast.Attribute, ast.Subscript)):
                root = root.value
            if isinstance(root, ast.Name):
                writes.add(root.id)
    return frozenset(reads), frozenset(writes), dynamic


def declared_parents(book, cell):
    """Catch newly inserted or moved assignments that the kernel has not seen."""
    reads, _, _ = symbols(cell.source)
    result = {}
    if reads:
        for earlier in book.cells:
            if earlier.id == cell.id:
                break
            if earlier.kind == "code":
                for name in reads & symbols(earlier.source)[1]:
                    result[name] = earlier.id
    return result


def valid(book, cell) -> bool:
    """Check transitive execution IDs in document order, including after reload."""
    if not cell.execution:
        return False
    by_id = {c.id: (i, c) for i, c in enumerate(book.cells)}
    todo = [cell]
    seen = set()
    while todo:
        current = todo.pop()
        if current.id in seen:
            continue
        seen.add(current.id)
        record = current.execution
        if (
            current.kind != "code"
            or not record
            or record.get("state") != "ok"
            or not record.get("id")
            or record.get("code") != digest(current.source)
            or not set(declared_parents(book, current).values())
            <= record["parents"].keys()
            or any(output.get("output_type") == "error" for output in current.outputs)
        ):
            return False
        for parent, revision in record["parents"].items():
            if parent not in by_id:
                return False
            index, upstream = by_id[parent]
            if (
                index >= by_id[current.id][0]
                or not upstream.execution
                or upstream.execution.get("id") != revision
            ):
                return False
            todo.append(upstream)
    return True


def clean_record(value):
    """Read only inert metadata. Invalid records cannot validate publications."""
    if not isinstance(value, dict):
        return {}
    if value.get("state") not in (
        "running",
        "ok",
        "failed",
        "stale",
        "blocked",
        "interrupted",
    ):
        return {}
    parents = value.get("parents")
    if not isinstance(parents, dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in parents.items()
    ):
        return {}
    if not all(isinstance(value.get(k), str) for k in ("id", "code")):
        return {}
    return {k: value[k] for k in ("id", "state", "code", "parents")}
