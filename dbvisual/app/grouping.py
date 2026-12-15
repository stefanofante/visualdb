"""Stable grouping keys distinct from their display text."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import date, time
from decimal import Decimal
import json


@dataclass(frozen=True)
class Level:
    keys: tuple[str, ...]
    label: str = ""

    def __post_init__(self):
        if not self.keys or len(set(self.keys)) != len(self.keys):
            raise ValueError("Invalid group key")

    @classmethod
    def load(cls, value):
        if isinstance(value, Level):
            return value
        if isinstance(value, str):
            return cls((value,))
        if isinstance(value, dict):
            return cls(tuple(value["keys"]), value.get("label", ""))
        return cls(tuple(value))

    def extract(self, row):
        values = tuple(row.get(field) for field in self.keys)
        return values[0] if len(values) == 1 else values


def nested_levels(keys, additional, caption, nested):
    """Keep the original first-level controls and restore child levels by field."""
    result = []
    for i, key in enumerate(keys):
        extra, label = additional, caption
        if i:
            config = nested.get(key, {})
            extra, label = config.get("extra", []), config.get("caption")
        result.append(Level(tuple(dict.fromkeys([key, *(extra or [])])), label or ""))
    return result


def marker(value):
    if isinstance(value, tuple):
        return ("tuple", tuple(marker(v) for v in value))
    if isinstance(value, (bytes, bytearray)):
        value = bytes(value)
    return type(value).__name__, value


def token(value):
    def serialize(v):
        if isinstance(v, tuple):
            return [serialize(x) for x in v]
        if isinstance(v, bytes):
            return v.hex()
        if isinstance(v, (date, time)):
            return v.isoformat()
        if isinstance(v, Decimal):
            # normalize() rounds to the active context and can merge distinct keys.
            if not v.is_finite() or not v:
                return str(v) if not v.is_finite() else "0"
            sign, digits, exponent = v.as_tuple()
            end = len(digits)
            while end > 1 and digits[end - 1] == 0:
                end -= 1
            return str(Decimal((sign, digits[:end], exponent + len(digits) - end)))
        return v

    return json.dumps(
        serialize(marker(value)), ensure_ascii=False, separators=(",", ":"), default=str
    )


def display(value):
    if isinstance(value, tuple):
        return " / ".join(display(v) for v in value)
    return "∅" if value is None else str(value)


def captions(rows, level):
    """Distinguish duplicate labels even when their keys have equal string forms."""
    level = Level.load(level)
    values = {}
    labels = {}
    for row in rows:
        key = level.extract(row)
        ident = marker(key)
        values[ident] = key
        label = row.get(level.label) if level.label else key
        labels.setdefault(ident, {}).setdefault(marker(label), display(label))
    result = {
        k: " | ".join(sorted(v.values())) + (" ⚠" if len(v) > 1 else "")
        for k, v in labels.items()
    }
    duplicates = Counter(result.values())
    for k, label in result.items():
        if duplicates[label] > 1:
            result[k] = label + " · " + display(values[k])
    duplicates = Counter(result.values())
    for k, label in result.items():
        if duplicates[label] > 1:
            result[k] = label + " · " + token(values[k])
    return result


def outline(tree, collapsed, depth=0, parent=""):
    """Subset for a view. Keep full subtotals and contributor counts on every node."""
    from dataclasses import replace

    for node in tree:
        path = parent + "/" + token(node.key)
        closed = path in collapsed
        yield replace(
            node,
            path=path,
            closed=closed,
            groups=[]
            if closed
            else list(outline(node.groups, collapsed, depth + 1, path)),
            rows=[] if closed else node.rows,
        )
