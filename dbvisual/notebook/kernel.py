"""The kernel process: runs notebook cells and offers them the data bridge.

Started by :mod:`dbvisual.notebook.client` as a child process. It connects back
to the application over the private channel whose address is its argument,
proves it holds the key found in its environment, and then serves requests:

``execute``    run the code of one cell in the notebook's namespace
``interrupt``  raise ``KeyboardInterrupt`` in the running cell
``reply``      the application's answer to a bridge call
``shutdown``   exit

and reports back ``stream`` (printed text), ``display`` and ``result`` (values),
``error`` (a traceback), ``call`` (a bridge request) and ``done``.

Two threads: the main thread runs cell code, so ``KeyboardInterrupt`` reaches
it; a reader thread receives messages, so an interrupt or a bridge reply
arrives while a cell is running. Variables live until the process ends.

Cell code is the user's own program and runs with the user's rights. This
module imports only the standard library and gives the cell no connection
settings: data comes through :class:`Bridge`, answered by the application.
"""

from __future__ import annotations

import ast
import base64
import builtins
import decimal
import io
import itertools
import linecache
import os
import queue
import signal
import sys
import threading
import time
import traceback
import types
from collections import namedtuple
from datetime import date, datetime
from datetime import time as clock
from decimal import Decimal
from multiprocessing.connection import Client, Connection
from typing import Any

from dbvisual.notebook import wire
from dbvisual.notebook.document import (
    CHART_KINDS,
    MAX_IMAGE,
    MAX_TABLE_ROWS,
    MAX_STORED_ROWS,
    MAX_TEXT,
    TABLE_MIME,
)

#: Environment variable that carries the channel key to a new kernel.
ENV_KEY = "DBVISUAL_KERNEL_KEY"
#: Most rows one ``publish`` or ``apply`` call may carry.
MAX_PUBLISHED_ROWS = MAX_STORED_ROWS

#: Significant digits of decimal arithmetic in a notebook. Python's default of
#: 28 would silently round a sum of NUMERIC(38, 2) amounts; 76 holds the sum
#: and the product of two such values exactly.
DECIMAL_DIGITS = 76

Field = namedtuple("Field", "name type unit key calculated")
Field.__doc__ = "One field of the input, as returned by ``dbv.fields()``."


class BridgeError(RuntimeError):
    """The application could not answer a ``dbv`` call; the text says why."""


def display_text(value: Any) -> str:
    """How one value is written in a displayed table."""
    if value is None:
        return ""
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, (datetime, date, clock)):
        return (
            value.isoformat(sep=" ")
            if isinstance(value, datetime)
            else value.isoformat()
        )
    if isinstance(value, (bytes, bytearray)):
        return f"<{len(value)} bytes>"
    return str(value)


class Table:
    """Rows with named fields: what ``dbv.read()`` returns.

    ``rows`` is a list of dicts with typed values (``Decimal`` for exact
    amounts, ``date``/``datetime``/``time``, ``None`` for an empty cell).
    ``keys`` holds the row key of each row (``None`` when the result has no
    unique key) and stays aligned with ``rows`` through :meth:`where`.

    ``scope``, ``revision`` and ``preview`` say which rows these are: the scope
    of the analysis, the number of the result they were read from, and whether
    they include edits that are not saved in the database.
    """

    def __init__(
        self,
        fields: list[str],
        rows: list[dict[str, Any]],
        *,
        keys: list[str | None] | None = None,
        units: dict[str, str] | None = None,
        key_fields: list[str] | None = None,
        scope: str = "",
        revision: int = 0,
        preview: bool = False,
        truncated: bool = False,
        description: str = "",
    ) -> None:
        self.fields = list(fields)
        self.rows = list(rows)
        self.keys = list(keys) if keys is not None else [None] * len(self.rows)
        self.units = dict(units or {})
        self.key_fields = list(key_fields or [])
        self.scope = scope
        self.revision = revision
        self.preview = preview
        self.truncated = truncated
        self.description = description

    def __len__(self) -> int:
        return len(self.rows)

    def __iter__(self):
        return iter(self.rows)

    def __getitem__(self, item: int | str) -> Any:
        """``table[3]`` is a row; ``table["level"]`` is a column."""
        return self.column(item) if isinstance(item, str) else self.rows[item]

    def column(self, name: str) -> list[Any]:
        """The values of one field, in row order."""
        if name not in self.fields:
            raise KeyError(f"No field named {name!r}. Fields: {', '.join(self.fields)}")
        return [row.get(name) for row in self.rows]

    def where(self, predicate) -> Table:
        """The rows for which ``predicate(row)`` is true, with their keys."""
        kept = [(row, key) for row, key in zip(self.rows, self.keys) if predicate(row)]
        return Table(
            self.fields,
            [row for row, _key in kept],
            keys=[key for _row, key in kept],
            units=self.units,
            key_fields=self.key_fields,
            scope=self.scope,
            revision=self.revision,
            preview=self.preview,
            truncated=self.truncated,
            description=self.description,
        )

    def to_pandas(self):
        """A pandas DataFrame of the rows (needs pandas in this environment)."""
        import pandas

        return pandas.DataFrame(self.rows, columns=self.fields)

    def __repr__(self) -> str:
        names = ", ".join(self.fields[:6]) + (", …" if len(self.fields) > 6 else "")
        text = f"Table: {len(self.rows):,} rows × {len(self.fields)} fields ({names})"
        return f"{text} — {self.description}" if self.description else text

    def _display(self) -> dict[str, Any]:
        shown = self.rows[:MAX_TABLE_ROWS]
        return {
            "fields": self.fields,
            "units": self.units,
            "rows": [[display_text(row.get(f)) for f in self.fields] for row in shown],
            "total": len(self.rows),
        }


def as_table(rows: Any) -> Table:
    """Accept a Table, a list of dicts or a pandas DataFrame as a table."""
    if isinstance(rows, Table):
        return rows
    if type(rows).__name__ == "DataFrame" and hasattr(rows, "to_dict"):
        return Table([str(c) for c in rows.columns], rows.to_dict("records"))
    records = list(rows)
    if not all(isinstance(row, dict) for row in records):
        raise TypeError("Expected a Table or a list of dicts, one per row.")
    fields: dict[str, None] = {}
    for row in records:
        fields.update(dict.fromkeys(map(str, row)))
    return Table(list(fields), [{str(k): v for k, v in row.items()} for row in records])


class _Slot:
    """Where the reader thread leaves the answer to one bridge call."""

    def __init__(self) -> None:
        self.event = threading.Event()
        self.reply: dict[str, Any] = {}


class Bridge:
    """The object named ``dbv`` in every notebook: the way to the data.

    ``fields()`` and ``read()`` return the input of the notebook - the analysis
    it was opened from, or the sheet or report it is bound to. ``publish()``
    shows a derived table or chart in the notebook. ``apply()`` proposes a
    write that happens only after it is reviewed and confirmed in DBVisual.
    """

    def __init__(self, kernel: Kernel) -> None:
        self._kernel = kernel
        self._ids = itertools.count(1)

    def _call(self, operation: str, /, **args: Any) -> Any:
        name = operation
        kernel = self._kernel
        call_id = next(self._ids)
        slot = kernel.calls[call_id] = _Slot()
        kernel.flush()  # text printed before the call is shown before its effect
        try:
            kernel.channel.send(
                {
                    "op": "call",
                    "id": call_id,
                    "run": kernel.run,
                    "name": name,
                    "args": args,
                }
            )
            # Short waits so an interrupt is noticed on every platform.
            while not slot.event.wait(0.1):
                pass
        finally:
            kernel.calls.pop(call_id, None)
        if "error" in slot.reply:
            raise BridgeError(slot.reply["error"])
        return slot.reply.get("result")

    def fields(self) -> list[Field]:
        """The fields of the input: name, type, unit, key and calculated flags."""
        return [Field(**item) for item in self._call("fields")]

    def measure(self, measure_id: str, scope: str | None = None) -> dict:
        """Evaluate a saved measure on the authorized input, without writing records."""
        if scope not in (None, "all", "page", "selected"):
            raise ValueError('scope must be "all", "page" or "selected"')
        result = self._call("measure", id=measure_id, scope=scope)
        result["value"] = wire.decode(result["value"])
        result["keys"] = [tuple(wire.decode(x) for x in k) for k in result["keys"]]
        return result

    def read(self, scope: str | None = None) -> Table:
        """The rows of the input as a :class:`Table`.

        ``scope`` is ``"all"`` (all filtered rows), ``"page"`` or ``"selected"``.
        Without it the scope chosen in the analysis is used.
        """
        if scope not in (None, "all", "page", "selected"):
            raise ValueError('scope must be "all", "page" or "selected"')
        reply = self._call("read", scope=scope)
        return Table(
            reply["fields"],
            wire.decode_rows(reply["fields"], reply["rows"]),
            keys=reply["keys"],
            units=reply["units"],
            key_fields=reply["key_fields"],
            scope=reply["scope"],
            revision=reply["revision"],
            preview=reply["preview"],
            truncated=reply["truncated"],
            description=reply["description"],
        )

    def publish_scalar(
        self, name: str, value: Any, unit: str = "", source: Table | None = None
    ) -> None:
        """Publish a named value with its type, unit and optional input scope."""
        if isinstance(value, (list, dict, tuple, set, bytes)):
            raise ValueError("A scalar result needs one value.")
        table = Table(["value"], [{"value": value}], units={"value": str(unit)})
        self.publish(name, table, source=source, _scalar=True)

    def publish(
        self,
        name: str,
        rows: Any,
        x: str | None = None,
        y: str | list[str] | None = None,
        kind: str = "line",
        title: str = "",
        source: Table | None = None,
        row_keys: list[list[str]] | None = None,
        _scalar: bool = False,
    ) -> None:
        """Show ``rows`` under Published results, with a chart when x and y are given.

        Publishing the same ``name`` again replaces the earlier result.
        """
        table = as_table(rows)
        if not str(name).strip():
            raise ValueError("A published result needs a name.")
        series = [y] if isinstance(y, str) else list(y or [])
        for field in [x, *series]:
            if field is not None and field not in table.fields:
                raise ValueError(
                    f"No field named {field!r}. Fields: {', '.join(table.fields)}"
                )
        if kind not in CHART_KINDS:
            raise ValueError(f"kind must be one of: {', '.join(CHART_KINDS)}")
        if len(str(name).strip()) > 120:
            raise ValueError("A published result name holds at most 120 characters.")
        if source is not None and len(source) > MAX_PUBLISHED_ROWS:
            raise ValueError(
                f"A linked source holds at most {MAX_PUBLISHED_ROWS:,} rows."
            )
        if row_keys is not None and (
            len(row_keys) != len(table)
            or any(len(keys) > MAX_PUBLISHED_ROWS for keys in row_keys)
        ):
            raise ValueError("Provide one list of source keys for each published row.")
        if len(table) > MAX_PUBLISHED_ROWS:
            raise ValueError(
                f"A published result holds at most {MAX_PUBLISHED_ROWS:,} rows; "
                f"this one has {len(table):,}."
            )
        self._call(
            "publish",
            scalar=_scalar,
            name=str(name).strip(),
            fields=table.fields,
            rows=wire.encode_rows(table.fields, table.rows),
            units=table.units,
            x=x,
            y=series,
            kind=kind,
            title=title,
            input=(
                {
                    "fields": source.fields,
                    "rows": wire.encode_rows(source.fields, source.rows),
                    "keys": source.keys,
                    "revision": source.revision,
                    "scope": source.scope,
                    "description": source.description,
                }
                if source is not None
                else None
            ),
            row_keys=row_keys,
        )

    def apply(self, rows: Any, *, table: str, key: list[str] | str) -> str:
        """Propose to write ``rows`` to ``table`` of the source connection.

        ``key`` names the fields that identify a row: the primary key of the
        table. Rows whose key exists are updated, the others are added.
        Nothing is written by this call: DBVisual shows the changes under
        Review write, and they are saved only when you confirm there.
        """
        data = as_table(rows)
        keys = [key] if isinstance(key, str) else list(key)
        if not keys:
            raise ValueError("Name the key fields that identify a row.")
        for field in keys:
            if field not in data.fields:
                raise ValueError(f"The key field {field!r} is not in the rows.")
        if len(data) > MAX_PUBLISHED_ROWS:
            raise ValueError(
                f"A write holds at most {MAX_PUBLISHED_ROWS:,} rows; "
                f"this one has {len(data):,}."
            )
        return self._call(
            "apply",
            table=str(table),
            key=keys,
            fields=data.fields,
            rows=wire.encode_rows(data.fields, data.rows),
        )

    def __repr__(self) -> str:
        return "dbv: fields(), read(scope=None), publish(name, rows, x, y, kind), apply(rows, table=, key=)"


class Channel:
    """The kernel's end of the connection; sending is safe from both threads."""

    def __init__(self, connection: Connection) -> None:
        self._connection = connection
        self._lock = threading.Lock()

    def send(self, message: dict[str, Any]) -> None:
        data = wire.dumps(message)
        with self._lock:
            self._connection.send_bytes(data)

    def receive(self) -> dict[str, Any]:
        return wire.loads(self._connection.recv_bytes())


class _Stream(io.TextIOBase):
    """Stands in for ``sys.stdout`` or ``sys.stderr`` while cells run."""

    encoding = "utf-8"

    def __init__(self, kernel: Kernel, name: str) -> None:
        self._kernel, self._name = kernel, name

    def writable(self) -> bool:
        return True

    def isatty(self) -> bool:
        return False

    def write(self, text: str) -> int:
        text = str(text)
        self._kernel.write(self._name, text)
        return len(text)

    def flush(self) -> None:
        self._kernel.flush()


def _interrupt_main_thread() -> None:
    """Deliver an interrupt to the main thread as Ctrl+C would.

    Going through the signal machinery, rather than only setting Python's
    flag, also wakes a main thread that is asleep or waiting.
    """
    if sys.platform == "win32":
        signal.raise_signal(signal.SIGINT)
    else:
        signal.pthread_kill(threading.main_thread().ident, signal.SIGINT)


class Kernel:
    """Runs cells one at a time in one namespace and reports what they produce."""

    def __init__(self, channel: Channel) -> None:
        self.channel = channel
        self.requests: queue.Queue[dict[str, Any]] = queue.Queue()
        self.calls: dict[int, _Slot] = {}
        self.count = 0  # execution count, as shown beside a cell
        self.run: str | None = None  # id of the run in progress
        self._running = False
        self._buffer: list[tuple[str, str]] = []
        self._buffered = 0
        self._flushed_at = 0.0
        self._text_sent = 0
        self._text_lock = threading.Lock()
        module = types.ModuleType("__main__")
        module.__dict__.update(
            {"__builtins__": builtins, "dbv": Bridge(self), "display": self.display}
        )
        sys.modules["__main__"] = module
        self.namespace = module.__dict__

    # -- output ---------------------------------------------------------------

    def write(self, name: str, text: str) -> None:
        """Buffer printed text; it is sent in pieces, not character by character."""
        if not text:
            return
        with self._text_lock:
            self._buffer.append((name, text))
            self._buffered += len(text)
            due = self._buffered >= 8192 or time.monotonic() - self._flushed_at > 0.05
        if due:
            self.flush()

    def flush(self) -> None:
        with self._text_lock:
            pieces, self._buffer, self._buffered = self._buffer, [], 0
            self._flushed_at = time.monotonic()
            run = self.run
            messages = []
            for name, group in itertools.groupby(pieces, key=lambda piece: piece[0]):
                text = "".join(part for _name, part in group)
                if run is None or self._text_sent >= MAX_TEXT:
                    continue  # nothing is running, or the cell's text is at its limit
                room = MAX_TEXT - self._text_sent
                self._text_sent += len(text)
                if len(text) > room:
                    text = text[:room] + "\n… output truncated at 1 MB\n"
                # Text that cannot be encoded must not break the channel.
                text = text.encode("utf-8", "replace").decode("utf-8")
                messages.append(
                    {"op": "stream", "run": run, "name": name, "text": text}
                )
        for message in messages:
            self.channel.send(message)

    def bundle(self, value: Any) -> dict[str, Any]:
        """The displayable forms of ``value``: a table, an image, or its text."""
        try:
            if type(value).__name__ == "DataFrame" and hasattr(value, "to_dict"):
                value = as_table(value)
            if isinstance(value, Table):
                return {TABLE_MIME: value._display(), "text/plain": repr(value)}
            png = None
            if hasattr(value, "savefig"):  # a matplotlib figure
                target = io.BytesIO()
                value.savefig(target, format="png", bbox_inches="tight")
                png = target.getvalue()
            elif hasattr(value, "_repr_png_"):
                png = value._repr_png_()
            if isinstance(png, (bytes, bytearray)) and png:
                encoded = base64.b64encode(bytes(png)).decode("ascii")
                if len(encoded) <= MAX_IMAGE:
                    return {
                        "image/png": encoded,
                        "text/plain": f"<image, {len(png):,} bytes>",
                    }
                return {
                    "text/plain": f"<image of {len(png):,} bytes: too large to show>"
                }
            text = repr(value)
        except Exception as exc:
            text = f"<{type(value).__name__}: could not be displayed ({exc})>"
        if len(text) > MAX_TEXT:
            text = text[:MAX_TEXT] + "…"
        return {"text/plain": text.encode("utf-8", "replace").decode("utf-8")}

    def display(self, *values: Any) -> None:
        """``display(value)``: show a value now, like the last line of a cell."""
        for value in values:
            self.flush()
            if self.run is not None:
                self.channel.send(
                    {"op": "display", "run": self.run, "data": self.bundle(value)}
                )

    def _show_figures(self) -> None:
        """Show and close the matplotlib figures a cell left open."""
        pyplot = sys.modules.get("matplotlib.pyplot")
        if pyplot is None:
            return
        for number in pyplot.get_fignums():
            figure = pyplot.figure(number)
            self.display(figure)
            pyplot.close(figure)

    # -- running a cell ---------------------------------------------------------

    def _run_code(self, code: str, name: str) -> None:
        lines = code.splitlines(keepends=True)
        linecache.cache[name] = (len(code), None, lines, name)  # for tracebacks
        tree = ast.parse(code, filename=name, mode="exec")
        last = None
        if tree.body and isinstance(tree.body[-1], ast.Expr):
            last = ast.Expression(tree.body.pop().value)
        exec(compile(tree, name, "exec"), self.namespace)
        if last is not None:
            value = eval(compile(last, name, "eval"), self.namespace)
            if value is not None:
                self.namespace["_"] = value
                self.flush()
                self.channel.send(
                    {
                        "op": "result",
                        "run": self.run,
                        "count": self.count,
                        "data": self.bundle(value),
                    }
                )
        self._show_figures()

    def _report_error(self, error: BaseException) -> None:
        trace = error.__traceback__
        # Leave out the kernel's own frames: the user sees the cell's.
        while trace is not None and trace.tb_frame.f_code.co_filename == __file__:
            trace = trace.tb_next
        if isinstance(error, SyntaxError):
            lines = traceback.format_exception_only(type(error), error)
        else:
            lines = traceback.format_exception(type(error), error, trace)
        self.flush()
        self.channel.send(
            {
                "op": "error",
                "run": self.run,
                "line": getattr(error, "lineno", None)
                or (trace.tb_lineno if trace else None),
                "ename": type(error).__name__,
                "evalue": str(error),
                "traceback": "".join(lines).rstrip("\n").split("\n"),
            }
        )

    def _finish(self, run: str, ok: bool) -> None:
        self.flush()
        self.run = None
        # Never inspect representations or properties of arbitrary objects.
        variables = {}
        for name, value in list(self.namespace.items()):
            if (
                type(name) is not str
                or name.startswith("__")
                or name in {"dbv", "display"}
            ):
                continue
            cls = type(value)
            kind = type.__getattribute__(cls, "__name__")
            if any(cls is c for c in (list, tuple, str, bytes, dict, set, Table)):
                kind += f" ({len(value)})"
            variables[name] = kind
        changed = [
            n for n in variables if self._before.get(n) != id(self.namespace.get(n))
        ]
        self.channel.send(
            {
                "op": "done",
                "run": run,
                "count": self.count,
                "ok": ok,
                "variables": variables,
                "changed": changed,
            }
        )

    def execute(self, request: dict[str, Any]) -> None:
        """Run one cell and always report that it is done."""
        run = str(request["id"])
        self.count += 1
        self._before = {
            k: id(v) for k, v in self.namespace.copy().items() if type(k) is str
        }
        self.run, self._text_sent, ok = run, 0, False
        self.channel.send({"op": "started", "run": run, "count": self.count})
        try:
            self._running = True
            try:
                self._run_code(str(request.get("code", "")), f"<cell {self.count}>")
                ok = True
            finally:
                self._running = False
        except SystemExit:
            self._safely(
                self.channel.send,
                {
                    "op": "stream",
                    "run": run,
                    "name": "stderr",
                    "text": "The cell asked to exit. The kernel keeps running; "
                    "use Restart kernel to start a clean one.\n",
                },
            )
        except BaseException as error:  # noqa: BLE001 - whatever the cell raised
            self._safely(self._report_error, error)
        self._safely(self._finish, run, ok)

    @staticmethod
    def _safely(action, *arguments) -> None:
        """Run ``action`` to its end even if a late interrupt lands inside it."""
        while True:
            try:
                action(*arguments)
                return
            except KeyboardInterrupt:
                continue

    # -- messages ---------------------------------------------------------------

    def _read(self) -> None:
        """Reader thread: requests are queued, interrupts and replies act at once."""
        while True:
            try:
                message = self.channel.receive()
            except (EOFError, OSError):
                os._exit(0)  # the application is gone: so is this kernel
            op = message.get("op")
            if op == "execute":
                self.requests.put(message)
            elif op == "interrupt":
                if self._running:
                    _interrupt_main_thread()
            elif op == "reply":
                slot = self.calls.get(message.get("id"))
                if slot is not None:
                    slot.reply = message
                    slot.event.set()
            elif op == "shutdown":
                os._exit(0)

    def _tick(self) -> None:
        """Send buffered text while a cell is busy or asleep, not only at its end."""
        while True:
            time.sleep(0.1)
            if self._buffered:
                try:
                    self.flush()
                except (OSError, ValueError):
                    return  # the channel is gone; the reader thread ends the process

    def serve(self) -> None:
        """Run cells as they are requested, until the process is told to stop."""
        sys.stdout, sys.stderr = _Stream(self, "stdout"), _Stream(self, "stderr")
        sys.stdin = io.StringIO("")  # a cell cannot wait for typed input
        threading.Thread(target=self._read, name="kernel-reader", daemon=True).start()
        threading.Thread(target=self._tick, name="kernel-flush", daemon=True).start()
        self.channel.send(
            {"op": "ready", "pid": os.getpid(), "python": sys.version.split()[0]}
        )
        while True:
            try:
                # A short wait: an interrupt is noticed on every platform.
                self.execute(self.requests.get(timeout=0.2))
            except queue.Empty:
                continue
            except KeyboardInterrupt:
                # An interrupt that landed outside the cell's own code. The run,
                # if one was left open, is still reported as done.
                run = self.run
                if run is not None:
                    self._safely(self._finish, run, False)


def main(arguments: list[str] | None = None) -> int:
    """Entry point of a kernel process: ``main([channel address])``."""
    arguments = sys.argv[1:] if arguments is None else arguments
    key = os.environ.pop(ENV_KEY, "")  # not left for the cells or their children
    if len(arguments) != 1 or not key:
        print("This program is started by DBVisual for its notebooks.", file=sys.stderr)
        return 2
    signal.signal(signal.SIGINT, signal.default_int_handler)
    decimal.DefaultContext.prec = DECIMAL_DIGITS  # for threads a cell starts
    decimal.getcontext().prec = DECIMAL_DIGITS
    os.environ.setdefault("MPLBACKEND", "Agg")  # figures are drawn to images
    connection = Client(arguments[0], authkey=bytes.fromhex(key))
    Kernel(Channel(connection)).serve()
    return 0


if __name__ == "__main__":
    # Run the importable copy of this module, so its classes have one identity.
    from dbvisual.notebook.kernel import main as _main

    raise SystemExit(_main())
