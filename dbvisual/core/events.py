"""Optional CRUD event dispatch.

A small registry that keeps the core independent of what reacts to changes:
after a *committed* insert/update/delete the core emits a :class:`CrudEvent` to
every registered dispatcher (the application registers its webhook service).
With no dispatcher registered nothing happens.

Dispatchers are fire-and-forget. An exception in one is logged and never
propagates back into the CRUD call, whose transaction has already committed.
Events exist only in memory: there is no outbox, so an event is lost if the
process stops between the commit and the dispatch.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Callable, Literal

logger = logging.getLogger("dbvisual.events")

EventKind = Literal["created", "updated", "deleted"]


@dataclass(slots=True)
class CrudEvent:
    """A successful CRUD mutation: its kind, target table and record values."""

    kind: EventKind
    table: str
    values: dict[str, Any] = field(default_factory=dict)
    definition_id: int | None = None


_dispatchers: list[Callable[[CrudEvent], None]] = []


def register_dispatcher(fn: Callable[[CrudEvent], None]) -> Callable[[CrudEvent], None]:
    """Register a dispatcher callback (idempotent)."""
    if fn not in _dispatchers:
        _dispatchers.append(fn)
    return fn


def unregister_dispatcher(fn: Callable[[CrudEvent], None]) -> None:
    """Remove a previously registered dispatcher (no-op if absent)."""
    if fn in _dispatchers:
        _dispatchers.remove(fn)


def clear_dispatchers() -> None:
    """Remove all dispatchers (used by tests)."""
    _dispatchers.clear()


def has_dispatchers() -> bool:
    """Return ``True`` if at least one dispatcher is registered."""
    return bool(_dispatchers)


def emit(event: CrudEvent) -> None:
    """Deliver ``event`` to all dispatchers, swallowing their exceptions."""
    for dispatcher in list(_dispatchers):
        try:
            dispatcher(event)
        except Exception:  # fire-and-forget: never break the caller
            logger.exception("CRUD event dispatcher failed for %s", event.kind)
