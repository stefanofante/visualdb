"""Typed values as JSON, for the channel between the application and a kernel.

JSON has no decimal, date or bytes type and no NaN. A value of one of those
types travels as a one-key object ``{"$decimal": "12.50"}`` and comes back as
the same Python type, so an exact amount stays exact and an empty cell stays
``None`` on both sides. Plain JSON values travel as themselves.

Only data crosses the channel: there is no pickle, so neither process can make
the other run code by sending a message.
"""

from __future__ import annotations

import base64
import json
import math
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any

# Integers beyond this are not exact in JavaScript-style JSON readers.
_SAFE_INTEGER = 2**53


def encode(value: Any) -> Any:
    """Return a JSON-serialisable form of ``value`` that :func:`decode` reverses."""
    if value is None or isinstance(value, (bool, str)):
        return value
    if isinstance(value, int):
        return value if abs(value) < _SAFE_INTEGER else {"$int": str(value)}
    if isinstance(value, float):
        return value if math.isfinite(value) else {"$float": repr(value)}
    if isinstance(value, Decimal):
        return {"$decimal": str(value)}
    if isinstance(value, datetime):  # before date: a datetime is also a date
        return {"$datetime": value.isoformat()}
    if isinstance(value, date):
        return {"$date": value.isoformat()}
    if isinstance(value, time):
        return {"$time": value.isoformat()}
    if isinstance(value, (bytes, bytearray, memoryview)):
        return {"$bytes": base64.b64encode(bytes(value)).decode("ascii")}
    if isinstance(value, dict):
        return {"$dict": [[encode(k), encode(v)] for k, v in value.items()]}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [encode(item) for item in value]
    # numpy and similar scalars convert themselves to a Python number.
    item = getattr(value, "item", None)
    if callable(item):
        try:
            plain = item()
        except (TypeError, ValueError):
            plain = None
        if isinstance(plain, (bool, int, float, str)):
            return encode(plain)
    return {"$text": str(value)}  # anything else: its text, marked as such


_DECODERS = {
    "$int": int,
    "$float": float,
    "$decimal": Decimal,
    "$datetime": datetime.fromisoformat,
    "$date": date.fromisoformat,
    "$time": time.fromisoformat,
    "$bytes": base64.b64decode,
    "$text": str,
}


def decode(value: Any) -> Any:
    """Reverse :func:`encode`."""
    if isinstance(value, list):
        return [decode(item) for item in value]
    if isinstance(value, dict):
        if len(value) == 1:
            ((tag, inner),) = value.items()
            if tag == "$dict":
                return {decode(k): decode(v) for k, v in inner}
            decoder = _DECODERS.get(tag)
            if decoder is not None:
                return decoder(inner)
        return {key: decode(item) for key, item in value.items()}
    return value


def encode_rows(fields: list[str], rows: Any) -> list[list[Any]]:
    """Rows (dicts) as lists aligned with ``fields``: compact on the channel."""
    return [[encode(row.get(name)) for name in fields] for row in rows]


def decode_rows(fields: list[str], rows: list[list[Any]]) -> list[dict[str, Any]]:
    """Reverse :func:`encode_rows`."""
    return [dict(zip(fields, (decode(v) for v in row), strict=True)) for row in rows]


def dumps(message: dict[str, Any]) -> bytes:
    """One channel message as bytes."""
    return json.dumps(message, ensure_ascii=False, allow_nan=False).encode("utf-8")


def loads(data: bytes) -> dict[str, Any]:
    """Reverse :func:`dumps`."""
    return json.loads(data.decode("utf-8"))


def type_name(values: Any) -> str:
    """The type of a column, from its values: what ``dbv.fields()`` reports."""
    seen: set[str] = set()
    for value in values:
        if value is None:
            continue
        if isinstance(value, bool):
            seen.add("boolean")
        elif isinstance(value, int):
            seen.add("integer")
        elif isinstance(value, Decimal):
            seen.add("decimal")
        elif isinstance(value, float):
            seen.add("float")
        elif isinstance(value, datetime):
            seen.add("datetime")
        elif isinstance(value, date):
            seen.add("date")
        elif isinstance(value, time):
            seen.add("time")
        elif isinstance(value, (bytes, bytearray)):
            seen.add("bytes")
        else:
            seen.add("text")
    if not seen:
        return "empty"
    if len(seen) == 1:
        return seen.pop()
    if seen <= {"integer", "decimal", "float"}:
        return "number"
    return "mixed"
