"""Read query results in bounded batches, with a row limit and cancellation.

Loading a whole result with ``result.all()`` makes memory use proportional to
the table and cannot be stopped. The helpers here fetch ``batch`` rows at a
time, stop at ``limit`` rows (reporting whether more existed) and check a
:class:`CancelToken` between batches.

Cancellation has two parts:

* between batches the reading loop notices the token and raises
  :class:`Cancelled`; and
* a statement that is still *executing* (no row has arrived yet) is interrupted
  through the driver where it offers a thread-safe call: ``interrupt()`` on
  SQLite and DuckDB, ``cancel()`` on psycopg and python-oracledb. PyMySQL and
  pyodbc have no such call; there the loop stops as soon as the server answers.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import Connection, Executable

DEFAULT_BATCH = 2000


class Cancelled(Exception):
    """The user cancelled a long read or write before it completed."""


@dataclass
class CancelToken:
    """Shared between the UI thread (``cancel``) and a worker (``check``)."""

    _event: threading.Event = field(default_factory=threading.Event)
    _driver_connection: Any = None
    _lock: threading.Lock = field(default_factory=threading.Lock)

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    def attach(self, conn: Connection) -> None:
        """Remember the DBAPI connection so a running statement can be interrupted."""
        with self._lock:
            self._driver_connection = conn.connection.driver_connection

    def detach(self) -> None:
        with self._lock:
            self._driver_connection = None

    def cancel(self) -> None:
        """Request cancellation and interrupt the statement in flight, if possible."""
        self._event.set()
        with self._lock:
            driver_connection = self._driver_connection
        for name in ("interrupt", "cancel"):
            method = getattr(driver_connection, name, None)
            if callable(method):
                try:
                    method()
                except Exception:  # noqa: S110 - best effort; the loop still stops
                    pass
                return

    def check(self) -> None:
        if self._event.is_set():
            raise Cancelled("Cancelled.")


@dataclass
class Rows:
    """A bounded result: ``truncated`` is true when the query had more rows."""

    fields: list[str]
    rows: list[dict[str, Any]]
    truncated: bool = False


def iter_batches(
    conn: Connection,
    statement: Executable,
    params: dict[str, Any] | None = None,
    *,
    batch: int = DEFAULT_BATCH,
    cancel: CancelToken | None = None,
) -> Iterator[tuple[list[str], list[Any]]]:
    """Yield ``(field names, rows)`` batches of at most ``batch`` rows.

    ``yield_per`` asks drivers that buffer whole results (psycopg, PyMySQL) for
    a server-side cursor, so the client holds one batch at a time.
    """
    if cancel:
        cancel.attach(conn)
    try:
        try:
            result = conn.execution_options(yield_per=batch).execute(
                statement, params or {}
            )
        except Exception:
            if cancel and cancel.cancelled:  # the interrupt surfaced as a DB error
                raise Cancelled("Cancelled.") from None
            raise
        with result:
            fields = list(result.keys())
            try:
                for rows in result.partitions(batch):
                    if cancel:
                        cancel.check()
                    yield fields, rows
            except Cancelled:
                raise
            except Exception:
                if cancel and cancel.cancelled:
                    raise Cancelled("Cancelled.") from None
                raise
    finally:
        if cancel:
            cancel.detach()


def fetch_limited(
    conn: Connection,
    statement: Executable,
    params: dict[str, Any] | None = None,
    *,
    limit: int | None = None,
    batch: int = DEFAULT_BATCH,
    cancel: CancelToken | None = None,
) -> Rows:
    """Return at most ``limit`` rows as dicts and whether the result went on.

    Reading stops one row past the limit, so memory is bounded by ``limit``
    whatever the size of the table. ``limit=None`` reads everything, still in
    batches and still cancellable.
    """
    fields: list[str] = []
    rows: list[dict[str, Any]] = []
    for fields, chunk in iter_batches(
        conn, statement, params, batch=batch, cancel=cancel
    ):
        for row in chunk:
            if limit is not None and len(rows) >= limit:
                return Rows(fields, rows, truncated=True)
            rows.append(dict(row._mapping))
    return Rows(fields, rows)
