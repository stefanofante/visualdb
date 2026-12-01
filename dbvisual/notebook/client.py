"""The application's end of a notebook kernel.

:class:`KernelClient` starts the kernel process, owns the private channel to it
and turns what arrives into two callbacks:

``on_message(message)``  output, results, errors, ``done`` and ``dead``
``on_call(name, args)``  a bridge request from a cell; its return value is the
                         answer, an exception is reported to the cell

Both are called on the client's reader thread. The owner passes messages on to
its own thread or event loop and may block in ``on_call`` while it answers.

The channel
    A named pipe on Windows, a Unix socket in a private folder elsewhere:
    never a TCP port. The kernel must answer a challenge with a random key made
    for it. The key reaches the kernel in its environment and nowhere else.

Starting a kernel
    A packaged application starts *itself* with ``--notebook-kernel``, which
    :func:`dbvisual.app.cli.main` routes to the kernel before anything else is
    loaded; from source the kernel module is run with the same interpreter.
"""

from __future__ import annotations

import logging
import os
import secrets
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from multiprocessing.connection import Client, Connection, Listener
from pathlib import Path
from typing import Any

from dbvisual.notebook import wire
from dbvisual.notebook.kernel import ENV_KEY

logger = logging.getLogger("dbvisual.notebook")

KERNEL_FLAG = "--notebook-kernel"
START_TIMEOUT = 30.0  # seconds a new kernel has to connect


class KernelError(RuntimeError):
    """The kernel could not be started or reached; the text says why."""


def kernel_command(address: str) -> list[str]:
    """The command that starts a kernel connecting to ``address``."""
    if getattr(sys, "frozen", False):
        return [sys.executable, KERNEL_FLAG, address]
    return [sys.executable, "-m", "dbvisual.notebook.kernel", address]


def _kernel_environment(key: bytes) -> dict[str, str]:
    environment = dict(os.environ)
    environment[ENV_KEY] = key.hex()
    environment["PYTHONIOENCODING"] = "utf-8"
    if not getattr(sys, "frozen", False):
        # The kernel works in the notebooks folder: make the package importable
        # from a source checkout that is not installed.
        package_root = str(Path(__file__).resolve().parents[2])
        existing = environment.get("PYTHONPATH")
        environment["PYTHONPATH"] = (
            package_root + os.pathsep + existing if existing else package_root
        )
    return environment


class KernelClient:
    """One kernel process and the channel to it."""

    def __init__(
        self,
        on_message: Callable[[dict[str, Any]], None],
        on_call: Callable[[str, dict[str, Any]], Any],
        *,
        working_folder: str | Path | None = None,
        log_path: str | Path | None = None,
    ) -> None:
        self._on_message = on_message
        self._on_call = on_call
        self._working_folder = str(working_folder) if working_folder else None
        self._log_path = Path(log_path) if log_path else None
        self._process: subprocess.Popen | None = None
        self._connection: Connection | None = None
        self._send_lock = threading.Lock()
        self._closing = False
        self.pid: int | None = None
        self.python = ""

    # -- start ----------------------------------------------------------------

    def start(self) -> None:
        """Start the kernel and wait until it is ready (blocking; use a thread)."""
        key = secrets.token_bytes(32)
        family = "AF_PIPE" if sys.platform == "win32" else "AF_UNIX"
        listener = Listener(family=family, authkey=key)
        log = (
            open(self._log_path, "w", encoding="utf-8")  # noqa: SIM115 - handed over
            if self._log_path
            else subprocess.DEVNULL
        )
        try:
            self._process = subprocess.Popen(
                kernel_command(listener.address),
                env=_kernel_environment(key),
                cwd=self._working_folder,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=log,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError as exc:
            listener.close()
            raise KernelError(
                f"The notebook kernel could not be started: {exc}"
            ) from exc
        finally:
            if log is not subprocess.DEVNULL:
                log.close()  # the child has its own handle

        accepted: list[Connection] = []
        waiter = threading.Thread(
            target=lambda: accepted.append(listener.accept()), daemon=True
        )
        waiter.start()
        deadline = time.monotonic() + START_TIMEOUT
        while waiter.is_alive() and time.monotonic() < deadline:
            if self._process.poll() is not None:
                break
            waiter.join(0.05)
        if not accepted:
            code = self._process.poll()
            self._process.kill()
            try:
                # Release the thread blocked in accept(), then drop the listener.
                Client(listener.address, authkey=key).close()
            except Exception:  # noqa: BLE001 - best effort
                pass
            listener.close()
            reason = (
                f"it ended with exit code {code}"
                if code is not None
                else f"it did not answer within {START_TIMEOUT:.0f} seconds"
            )
            hint = f" See {self._log_path}." if self._log_path else ""
            raise KernelError(f"The notebook kernel did not start: {reason}.{hint}")
        listener.close()  # one kernel per channel: nobody else can connect
        self._connection = accepted[0]
        try:
            ready = wire.loads(self._connection.recv_bytes())
        except (EOFError, OSError) as exc:
            self.kill()
            raise KernelError("The notebook kernel stopped while starting.") from exc
        self.pid, self.python = ready.get("pid"), str(ready.get("python", ""))
        threading.Thread(target=self._read, name="kernel-client", daemon=True).start()

    # -- messages ---------------------------------------------------------------

    def _send(self, message: dict[str, Any]) -> bool:
        connection = self._connection
        if connection is None:
            return False
        data = wire.dumps(message)
        try:
            with self._send_lock:
                connection.send_bytes(data)
            return True
        except (OSError, ValueError):
            return False  # the kernel is gone; the reader thread reports it

    def _read(self) -> None:
        connection = self._connection
        try:
            while connection is not None:
                message = wire.loads(connection.recv_bytes())
                if message.get("op") == "call":
                    self._answer(message)
                else:
                    self._on_message(message)
        except (EOFError, OSError, ValueError):
            pass
        finally:
            process = self._process
            code = None
            if process is not None:
                try:
                    code = process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    code = None
            if not self._closing:
                self._on_message({"op": "dead", "code": code})

    def _answer(self, message: dict[str, Any]) -> None:
        reply: dict[str, Any] = {"op": "reply", "id": message.get("id")}
        try:
            reply["result"] = self._on_call(
                str(message.get("name")),
                {**(message.get("args") or {}), "_run": message.get("run")},
            )
        except Exception as exc:  # noqa: BLE001 - reported to the cell
            reply["error"] = str(exc) or type(exc).__name__
        self._send(reply)

    # -- requests ---------------------------------------------------------------

    @property
    def alive(self) -> bool:
        return self._process is not None and self._process.poll() is None

    def execute(self, run: str, code: str) -> bool:
        """Ask the kernel to run ``code``; ``False`` if it could not be asked."""
        return self._send({"op": "execute", "id": run, "code": code})

    def interrupt(self) -> None:
        """Raise ``KeyboardInterrupt`` in the cell that is running."""
        self._send({"op": "interrupt"})

    def shutdown(self, wait: float = 1.0) -> None:
        """End the kernel: ask first, then stop the process."""
        self._closing = True
        process = self._process
        if process is None:
            return
        self._send({"op": "shutdown"})
        try:
            process.wait(timeout=wait)
        except subprocess.TimeoutExpired:
            pass
        self.kill()

    def kill(self) -> None:
        """Stop the process now and close the channel."""
        self._closing = True
        process, connection = self._process, self._connection
        self._connection = None
        if process is not None and process.poll() is None:
            process.kill()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:  # pragma: no cover - OS dependent
                logger.warning("Kernel process %s did not end", process.pid)
        if connection is not None:
            try:
                connection.close()
            except OSError:
                pass
