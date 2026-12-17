"""The notebook kernel, exercised as a real second process (LA-13).

Every case starts ``python -m dbvisual.notebook.kernel`` through
:class:`KernelClient`, as the application does, and talks to it over the real
channel. Nothing here is simulated except the application's answers to bridge
calls, which each test scripts.
"""

from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading
import time
from datetime import date, datetime
from datetime import time as clock
from decimal import Decimal
from multiprocessing.connection import Client, Listener
from typing import Any

import pytest

from dbvisual.notebook import wire
from dbvisual.notebook.client import (
    KERNEL_FLAG,
    KernelClient,
    KernelError,
    kernel_command,
)
from dbvisual.notebook.document import PUBLISHED_MIME, TABLE_MIME, append_output
from dbvisual.notebook.kernel import ENV_KEY, Table


class Harness:
    """A kernel plus everything it sent, with a blocking ``run``."""

    def __init__(self, tmp_path) -> None:
        self.messages: queue.Queue[dict[str, Any]] = queue.Queue()
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.answers: dict[str, Any] = {}
        self._runs = 0
        self.client = KernelClient(
            self.messages.put,
            self._answer,
            working_folder=tmp_path,
            log_path=tmp_path / "kernel.log",
        )
        self.client.start()

    def _answer(self, name: str, args: dict[str, Any]) -> Any:
        self.calls.append((name, args))
        answer = self.answers.get(name)
        if isinstance(answer, Exception):
            raise answer
        return answer(args) if callable(answer) else answer

    def start(self, code: str) -> str:
        self._runs += 1
        run = f"run-{self._runs}"
        assert self.client.execute(run, code)
        return run

    def collect(self, run: str, timeout: float = 20.0) -> list[dict[str, Any]]:
        """Messages of ``run`` up to and including its ``done``."""
        seen = []
        deadline = time.monotonic() + timeout
        while True:
            message = self.messages.get(timeout=max(0.01, deadline - time.monotonic()))
            if message.get("op") == "dead":
                seen.append(message)
                return seen
            if message.get("run") != run:
                continue
            seen.append(message)
            if message["op"] == "done":
                return seen

    def run(self, code: str, timeout: float = 20.0) -> list[dict[str, Any]]:
        return self.collect(self.start(code), timeout)


def text_of(messages: list[dict[str, Any]], name: str = "stdout") -> str:
    return "".join(
        m["text"] for m in messages if m["op"] == "stream" and m["name"] == name
    )


def result_of(messages: list[dict[str, Any]]) -> dict[str, Any]:
    return next(m["data"] for m in messages if m["op"] == "result")


@pytest.fixture
def kernel(tmp_path):
    harness = Harness(tmp_path)
    yield harness
    harness.client.kill()


# -- running cells ---------------------------------------------------------------


def test_cells_share_variables_and_count_their_runs(kernel) -> None:
    first = kernel.run("x = 20\nprint('set')")
    assert text_of(first) == "set\n"
    assert first[0] == {"op": "started", "run": "run-1", "count": 1}
    assert first[-1] == {"op": "done", "run": "run-1", "count": 1, "ok": True,
                        "variables": {"x": "int"}, "changed": ["x"]}

    second = kernel.run("x + 22")
    assert result_of(second) == {"text/plain": "42"} and second[-1]["count"] == 2

    third = kernel.run("_ * 2")  # the last result, as in Python's own prompt
    assert result_of(third) == {"text/plain": "84"}
    # A statement, None and an assignment show nothing.
    quiet = kernel.run("y = 1\nNone")
    assert [m["op"] for m in quiet] == ["started", "done"]


def test_an_error_shows_the_cell_line_and_the_kernel_goes_on(kernel) -> None:
    failed = kernel.run("def f(n):\n    return 1 / n\n\nprint('before')\nf(0)")
    error = next(m for m in failed if m["op"] == "error")
    trace = "\n".join(error["traceback"])

    assert error["ename"] == "ZeroDivisionError" and failed[-1]["ok"] is False
    assert text_of(failed) == "before\n"  # output up to the error is kept
    assert "<cell 1>" in trace and "return 1 / n" in trace
    assert "kernel.py" not in trace  # no frames of the kernel itself

    syntax = kernel.run("for x in range(3) print(x)")
    assert next(m for m in syntax if m["op"] == "error")["ename"] == "SyntaxError"
    assert result_of(kernel.run("f(4)")) == {"text/plain": "0.25"}  # f is still there


def test_printed_text_arrives_in_order_and_is_bounded(kernel) -> None:
    mixed = kernel.run(
        "import sys\nprint('a')\nprint('warn', file=sys.stderr)\nprint('b')"
    )
    # Text may arrive in several pieces; joined as a cell shows it, the order holds.
    outputs: list[dict[str, Any]] = []
    for message in mixed:
        if message["op"] == "stream":
            append_output(outputs, {"output_type": "stream", **message})
    assert [(o["name"], o["text"]) for o in outputs] == [
        ("stdout", "a\n"),
        ("stderr", "warn\n"),
        ("stdout", "b\n"),
    ]

    flood = kernel.run("for i in range(400_000):\n    print('0123456789')")
    text = text_of(flood)
    assert flood[-1]["ok"] is True
    assert 1_000_000 <= len(text) < 1_000_100 and text.endswith("truncated at 1 MB\n")

    # A cell cannot block waiting for typed input.
    asked = kernel.run("input('name? ')")
    assert next(m for m in asked if m["op"] == "error")["ename"] == "EOFError"


def test_text_printed_before_a_long_wait_arrives_while_the_cell_runs(kernel) -> None:
    kernel.run("import time")
    run = kernel.start("print('started')\ntime.sleep(60)")
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        message = kernel.messages.get(timeout=10)
        if message.get("op") == "stream":
            break
    assert message["text"].startswith("started") and message["run"] == run
    kernel.client.interrupt()
    assert kernel.collect(run)[-1]["ok"] is False


def test_exit_in_a_cell_does_not_end_the_kernel(kernel) -> None:
    left = kernel.run("x = 5\nraise SystemExit(3)")
    assert "The kernel keeps running" in text_of(left, "stderr")
    assert result_of(kernel.run("x")) == {"text/plain": "5"}


# -- interrupt, restart, death ----------------------------------------------------


@pytest.mark.parametrize(
    "code",
    [
        "while True:\n    pass",  # busy in Python code
        "import time\ntime.sleep(60)",  # asleep
        "dbv.read()",  # waiting for the application
    ],
    ids=["loop", "sleep", "bridge"],
)
def test_interrupt_stops_a_running_cell_and_keeps_the_variables(kernel, code) -> None:
    kernel.answers["read"] = lambda _args: time.sleep(3) or {}
    kernel.run("kept = 'still here'")
    run = kernel.start(code)
    started = time.monotonic()
    time.sleep(0.5)
    kernel.client.interrupt()
    messages = kernel.collect(run, timeout=15)

    assert time.monotonic() - started < 10
    assert (
        next(m for m in messages if m["op"] == "error")["ename"] == "KeyboardInterrupt"
    )
    assert messages[-1]["op"] == "done" and messages[-1]["ok"] is False
    # An interrupt with nothing running is ignored and harms nothing.
    kernel.client.interrupt()
    time.sleep(0.3)
    assert result_of(kernel.run("kept")) == {"text/plain": "'still here'"}


def test_a_kernel_that_dies_is_reported_and_a_new_one_starts_clean(tmp_path) -> None:
    first = Harness(tmp_path)
    pid = first.client.pid
    first.run("secret = 1")
    run = first.start("import os\nos._exit(7)")
    messages = first.collect(run)
    assert messages[-1] == {"op": "dead", "code": 7}
    assert not first.client.alive
    assert first.client.execute("late", "1") is False  # nothing to send it to

    second = Harness(tmp_path)  # Restart kernel
    try:
        assert second.client.pid != pid
        error = next(m for m in second.run("secret") if m["op"] == "error")
        assert error["ename"] == "NameError"
    finally:
        second.client.kill()


def test_shutdown_removes_the_process(tmp_path) -> None:
    harness = Harness(tmp_path)
    process = harness.client._process
    harness.start("import time\ntime.sleep(60)")  # even while a cell runs
    time.sleep(0.3)
    harness.client.shutdown()
    assert process.poll() is not None and not harness.client.alive
    # Closing on purpose is not reported as a crash.
    time.sleep(0.2)
    assert all(m["op"] != "dead" for m in list(harness.messages.queue))


def test_a_kernel_that_cannot_start_says_why(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(
        "dbvisual.notebook.client.kernel_command",
        lambda address: [sys.executable, "-c", "import sys; sys.exit(9)"],
    )
    client = KernelClient(lambda _m: None, lambda _n, _a: None, working_folder=tmp_path)
    with pytest.raises(KernelError, match="exit code 9"):
        client.start()


# -- the channel -------------------------------------------------------------------


def test_the_kernel_refuses_to_run_without_its_key(tmp_path) -> None:
    listener = Listener(
        family="AF_PIPE" if sys.platform == "win32" else "AF_UNIX", authkey=b"right"
    )
    refused: list[BaseException] = []

    def accept() -> None:
        try:
            listener.accept()
        except Exception as exc:  # noqa: BLE001 - the refusal is the result
            refused.append(exc)

    threading.Thread(target=accept, daemon=True).start()
    try:
        environment = {k: v for k, v in os.environ.items() if k != ENV_KEY}
        done = subprocess.run(
            [sys.executable, "-m", "dbvisual.notebook.kernel", listener.address],
            env=environment,
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert done.returncode == 2 and "started by DBVisual" in done.stderr
        # A wrong key fails the challenge: the kernel never gets a channel.
        environment[ENV_KEY] = b"wrong".hex()
        done = subprocess.run(
            [sys.executable, "-m", "dbvisual.notebook.kernel", listener.address],
            env=environment,
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert done.returncode != 0 and "AuthenticationError" in done.stderr
        assert refused and type(refused[0]).__name__ == "AuthenticationError"
    finally:
        listener.close()


def test_the_key_and_the_application_are_not_visible_to_cells(kernel) -> None:
    code = (
        "import os, sys\n"
        f"print({ENV_KEY!r} in os.environ)\n"
        "print(sorted(m for m in sys.modules if m.startswith(('nicegui', 'sqlalchemy'))))\n"
        "print(sorted(n for n in globals() if not n.startswith('_')))"
    )
    lines = text_of(kernel.run(code)).splitlines()
    assert lines[0] == "False"  # the key is gone before any cell runs
    assert lines[1] == "[]"  # none of the application is loaded in the kernel
    assert lines[2] == "['dbv', 'display', 'os', 'sys']"


def test_another_process_cannot_join_the_channel(tmp_path, monkeypatch) -> None:
    addresses: list[str] = []

    def recording(address: str) -> list[str]:
        addresses.append(address)
        return kernel_command(address)

    monkeypatch.setattr("dbvisual.notebook.client.kernel_command", recording)
    harness = Harness(tmp_path)
    try:
        # The address is not a TCP port, and it stopped accepting connections
        # the moment the kernel joined: there is nothing left to connect to.
        (address,) = addresses
        assert address.startswith("\\\\.\\pipe\\") or os.path.isabs(address)
        with pytest.raises((OSError, EOFError)):
            Client(address, authkey=b"guess")
        assert harness.run("1 + 1")[-1]["ok"] is True  # the kernel is unaffected
    finally:
        harness.client.kill()
    assert kernel_command("addr")[-2:] == ["dbvisual.notebook.kernel", "addr"]


def test_a_packaged_build_starts_itself_in_kernel_mode(monkeypatch) -> None:
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", r"C:\Program Files\DBVisual\DBVisual.exe")
    assert kernel_command("pipe-address") == [
        r"C:\Program Files\DBVisual\DBVisual.exe",
        KERNEL_FLAG,
        "pipe-address",
    ]

    # ...and the launcher routes that flag to the kernel, not to the application.
    from dbvisual.app import cli

    reached: list[list[str]] = []
    monkeypatch.setattr(
        "dbvisual.notebook.kernel.main", lambda args: reached.append(args) or 0
    )
    monkeypatch.setattr(sys, "argv", ["DBVisual.exe", KERNEL_FLAG, "pipe-address"])
    with pytest.raises(SystemExit) as exit_info:
        cli.main()
    assert exit_info.value.code == 0 and reached == [["pipe-address"]]
    assert cli._KERNEL_FLAG == KERNEL_FLAG


# -- the bridge ---------------------------------------------------------------------

_FIELDS = ["id", "day", "at", "level", "note", "raw"]
_ROWS = [
    {
        "id": 1,
        "day": date(2026, 11, 30),
        "at": datetime(2026, 11, 30, 8, 15, 2, 500000),
        "level": Decimal("1000000000000000000000000000.01"),
        "note": "café — ready",
        "raw": b"\x00\xff",
    },
    {"id": 2, "day": None, "at": None, "level": None, "note": None, "raw": None},
    {
        "id": 2**70,
        "day": date(2024, 2, 29),
        "at": clock(23, 59, 59),
        "level": float("inf"),
        "note": "",
        "raw": b"",
    },
]


def _read_reply(_args=None) -> dict[str, Any]:
    return {
        "fields": _FIELDS,
        "rows": wire.encode_rows(_FIELDS, _ROWS),
        "keys": ["[1]", "[2]", None],
        "units": {"level": "dB"},
        "key_fields": ["id"],
        "scope": "selected",
        "revision": 7,
        "preview": True,
        "truncated": False,
        "description": "Selected rows · 3 rows of 9 matching · Preview (unsaved edits)",
    }


def test_read_keeps_types_keys_units_and_the_state_of_the_input(kernel) -> None:
    kernel.answers["read"] = _read_reply
    code = (
        "t = dbv.read('selected')\n"
        "print(len(t), t.fields, t.keys, t.units, t.key_fields)\n"
        "print(t.scope, t.revision, t.preview, t.truncated)\n"
        "print([type(v).__name__ for v in t.rows[0].values()])\n"
        "print(t.rows[1])\n"
        "print(repr(t.rows[0]['level']), t.rows[0]['level'] + 1 - t.rows[0]['level'])\n"
        "import decimal; print(decimal.getcontext().prec)\n"
        "print(t.rows[2]['id'] == 2**70, t.rows[2]['level'], t.rows[0]['raw'])\n"
        "print(t.rows[0]['note'], t.rows[0]['at'].microsecond)\n"
        "kept = t.where(lambda r: r['day'] is not None)\n"
        "print(len(kept), kept.keys, kept['id'])\n"
        "t"
    )
    messages = kernel.run(code)
    lines = text_of(messages).splitlines()

    assert kernel.calls == [("read", {"scope": "selected", "_run": "run-1"})]
    # Text printed before a bridge call is sent before the call is made.
    kernel.answers["publish"] = lambda _args: time.sleep(0.3)
    ordered = kernel.run("print('before', 1)\ndbv.publish('n', [{'a': 1}])\nprint('after')")
    first_text = next(i for i, m in enumerate(ordered) if m["op"] == "stream")
    assert text_of(ordered[first_text : first_text + 3]).startswith("before 1\n")
    assert lines[0] == (
        "3 ['id', 'day', 'at', 'level', 'note', 'raw'] ['[1]', '[2]', None] "
        "{'level': 'dB'} ['id']"
    )
    assert lines[1] == "selected 7 True False"
    assert lines[2] == "['int', 'date', 'datetime', 'Decimal', 'str', 'bytes']"
    assert lines[3] == (
        "{'id': 2, 'day': None, 'at': None, 'level': None, 'note': None, 'raw': None}"
    )
    # Python's default of 28 digits would give 0.99 here: the cents are kept.
    assert lines[4] == "Decimal('1000000000000000000000000000.01') 1.00"
    assert lines[5] == "76"
    assert lines[6] == "True inf b'\\x00\\xff'"
    assert lines[7] == "café — ready 500000"
    assert lines[8] == f"2 ['[1]', None] [1, {2**70}]"

    shown = result_of(messages)
    assert shown["text/plain"].startswith("Table: 3 rows × 6 fields")
    table = shown[TABLE_MIME]
    assert table["total"] == 3 and table["units"] == {"level": "dB"}
    assert table["rows"][0][:4] == [
        "1",
        "2026-11-30",
        "2026-11-30 08:15:02.500000",
        "1000000000000000000000000000.01",
    ]
    assert table["rows"][1] == ["2", "", "", "", "", ""]  # empty, never "None"


def test_fields_and_bridge_errors_reach_the_cell(kernel) -> None:
    kernel.answers["fields"] = [
        {
            "name": "level",
            "type": "decimal",
            "unit": "dB",
            "key": False,
            "calculated": False,
        }
    ]
    kernel.answers["read"] = RuntimeError("The report needs a value for “From”.")
    described = kernel.run("f = dbv.fields()[0]\nprint(f.name, f.type, f.unit, f.key)")
    assert text_of(described) == "level decimal dB False\n"

    failed = kernel.run("dbv.read()")
    error = next(m for m in failed if m["op"] == "error")
    assert error["ename"] == "BridgeError"
    assert error["evalue"] == "The report needs a value for “From”."
    wrong = next(m for m in kernel.run("dbv.read('everything')") if m["op"] == "error")
    assert wrong["ename"] == "ValueError"


def test_publish_and_apply_send_typed_rows_and_check_their_arguments(kernel) -> None:
    kernel.answers["publish"] = None
    kernel.answers["apply"] = (
        "Waiting for your review in DBVisual: 2 rows for “result”."
    )
    code = (
        "from decimal import Decimal\n"
        "rows = [{'band': 1000, 'delta': Decimal('6.0'), 'flag': True},\n"
        "        {'band': 1250, 'delta': None, 'extra': 'x'}]\n"
        "dbv.publish('Tonal', rows, x='band', y='delta', kind='column')\n"
        "print(dbv.apply(rows, table='result', key='band'))"
    )
    messages = kernel.run(code)
    assert "Waiting for your review" in text_of(messages)

    (publish, published), (apply, applied) = kernel.calls
    assert publish == "publish" and published["name"] == "Tonal"
    assert published["fields"] == ["band", "delta", "flag", "extra"]
    assert (published["x"], published["y"], published["kind"]) == (
        "band",
        ["delta"],
        "column",
    )
    assert wire.decode_rows(published["fields"], published["rows"]) == [
        {"band": 1000, "delta": Decimal("6.0"), "flag": True, "extra": None},
        {"band": 1250, "delta": None, "flag": None, "extra": "x"},
    ]
    assert (
        apply == "apply" and applied["table"] == "result" and applied["key"] == ["band"]
    )
    assert published["_run"] == applied["_run"] == "run-1"

    for bad, message in (
        ("dbv.publish('', rows)", "needs a name"),
        ("dbv.publish('n', rows, x='nope', y='delta')", "No field named 'nope'"),
        ("dbv.publish('n', rows, kind='radar')", "kind must be one of"),
        ("dbv.publish('n', [1, 2])", "list of dicts"),
        ("dbv.apply(rows, table='t', key=[])", "Name the key fields"),
        ("dbv.apply(rows, table='t', key='missing')", "is not in the rows"),
    ):
        error = next(m for m in kernel.run(bad) if m["op"] == "error")
        assert message in error["evalue"], (bad, error)
    assert len(kernel.calls) == 2  # nothing wrong was sent to the application


def test_display_shows_values_as_they_come(kernel) -> None:
    kernel.answers["read"] = _read_reply
    messages = kernel.run("display('first', dbv.read())\nprint('then')\n'last'")
    kinds = [m["op"] for m in messages]
    assert kinds == ["started", "display", "display", "stream", "result", "done"]
    assert messages[1]["data"] == {"text/plain": "'first'"}
    assert TABLE_MIME in messages[2]["data"]
    assert PUBLISHED_MIME not in messages[2]["data"]

    # A table shows at most 200 rows and says how many there are.
    big = kernel.run(
        "from dbvisual.notebook.kernel import Table\n"
        "Table(['n'], [{'n': i} for i in range(1000)])"
    )
    table = result_of(big)[TABLE_MIME]
    assert len(table["rows"]) == 200 and table["total"] == 1000

    class Unprintable:
        def __repr__(self) -> str:
            raise RuntimeError("no text")

    broken = kernel.run(
        "class U:\n    def __repr__(self): raise RuntimeError('no')\nU()"
    )
    assert "could not be displayed" in result_of(broken)["text/plain"]


# -- typed values on the channel ------------------------------------------------------


def test_every_value_type_survives_the_channel() -> None:
    values = [
        None, True, False, 0, -7, 2**53, -(2**80), 1.5, float("nan"), float("-inf"),
        Decimal("0.10"), Decimal("-1E+30"), "", "text", "{\"$decimal\": \"1\"}",
        date(2026, 12, 1), datetime(2026, 12, 1, 23, 59, 59, 123456), clock(7, 5),
        b"", b"\x00\x01", [1, [Decimal("2.5"), None]], {"a": 1, 2: date(2026, 1, 1)},
        {"$decimal": "not a tag: a real dictionary"},
    ]  # fmt: skip
    back = wire.decode(wire.loads(wire.dumps({"v": wire.encode(values)}))["v"])
    for sent, received in zip(values, back, strict=True):
        if isinstance(sent, float) and sent != sent:
            assert received != received  # NaN
        else:
            assert received == sent and type(received) is type(sent), (sent, received)

    # A decimal keeps its digits and its exponent: 0.10 is not 0.1.
    assert str(wire.decode(wire.encode(Decimal("0.10")))) == "0.10"
    # Objects of other libraries travel as their text, marked as such.
    assert wire.decode(wire.encode(Table(["a"], []))).startswith("Table: 0 rows")


def test_a_column_reports_one_type() -> None:
    assert wire.type_name([None, None]) == "empty"
    assert wire.type_name([1, None, 2]) == "integer"
    assert wire.type_name([True, False]) == "boolean"
    assert wire.type_name([1, Decimal("2.5"), 3.0]) == "number"
    assert wire.type_name([datetime(2026, 1, 1), None]) == "datetime"
    assert wire.type_name([date(2026, 1, 1)]) == "date"
    assert wire.type_name(["a", 1]) == "mixed"
