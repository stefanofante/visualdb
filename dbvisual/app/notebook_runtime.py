"""One open notebook: its cells, its kernel and its link to the data (LA-13).

A :class:`NotebookRuntime` belongs to one open notebook page. It

* queues cells and feeds them to the kernel one at a time;
* turns what the kernel sends into the outputs of the cell that is running, and
  drops whatever arrives from a run that was interrupted, restarted or replaced;
* answers the bridge calls of a cell (``dbv.fields``, ``read``, ``publish``,
  ``apply``) with the application's own connection, so the kernel never holds
  one;
* knows which rows each cell read and marks the cell stale when *those* rows
  change (see "What a cell read" below).

Nothing runs by itself: a kernel is started by the first **Run**, and opening a
notebook only builds this object. The exception the author can choose is a cell
marked *Rerun when data changes*, and even that only after the author ran it in
the current kernel.

What a cell read
    ``dbv.read`` can ask for the rows the analysis shows or, by name, for all
    filtered rows, the page or the selection. For every scope a cell has asked
    for, the runtime keeps the rows last seen and a number that goes up when
    they differ from the ones before. A read takes the rows and their number
    together, before it waits for anything, and the cell remembers that
    number. So the number a cell holds always describes the rows it holds:
    when the input changes while a read is still preparing its answer, the
    cell receives the earlier rows with the earlier number and is stale at
    once. A cell is stale when any scope it read has moved on, whatever the
    analysis itself is showing.

Threads
    The kernel client calls back on its reader thread. Messages are handed to
    the application's event loop, where all state lives; a bridge call waits
    there for its answer.
"""

from __future__ import annotations

import asyncio
import logging
import secrets
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from nicegui import core, run

from dbvisual.app.analysis.charts import Plot, build_plot
from dbvisual.app.analysis.dataset import Revision, build_revision
from dbvisual.app.analysis.model import AnalysisSpec, Chart, FieldRef, Series
from dbvisual.app.analysis.session import AnalysisSession
from dbvisual.app.analysis.sources import ReportSource, SavedSheetSource
from dbvisual.app.app_settings import data_dir
from dbvisual.app.identity import get_identity
from dbvisual.app.notebook_store import notebooks_dir, save_checked
from dbvisual.app.notebook_write import Proposal, WriteError, commit, prepare
from dbvisual.app.report_service import ReportSpec
from dbvisual.app.rls import open_identity
from dbvisual.app.sheet_service import SheetSpec, resolve_saved_engine
from dbvisual.app.state import AppState
from dbvisual.i18n import join_text, source_text
from dbvisual.i18n import t as tr
from dbvisual.notebook import wire
from dbvisual.notebook.client import KernelClient, KernelError
from dbvisual.notebook.document import (
    MAX_STORED_ROWS,
    PUBLISHED_MIME,
    Cell,
    Notebook,
    NotebookError,
    append_output,
)
from dbvisual.notebook.execution import declared_parents, digest, symbols, valid

logger = logging.getLogger("dbvisual.notebook")

#: Seconds a cell may wait for the application to answer a bridge call.
CALL_TIMEOUT = 300.0


@dataclass
class _Run:
    id: str
    cell_id: str
    source: str = ""
    pending: dict[str, dict] = field(default_factory=dict)
    proposals: list[Proposal] = field(default_factory=list)
    failed: bool = False
    interrupted: bool = False
    detached: bool = False


@dataclass
class _Seen:
    """The rows of one scope as last seen, and how many times they changed."""

    number: int
    revision: Revision


#: The scope key of a read that did not name a scope: "what the analysis shows".
_ANALYSIS_SCOPE = ""


def open_saved_source(state: AppState, binding: dict[str, Any] | None):
    """The saved sheet or report a notebook is bound to, as an analysis source.

    Read with the connection of that definition and the current identity.
    Raises ``LookupError`` with the reason when it cannot be opened.
    """
    if not binding:
        raise LookupError(tr("notebook_runtime.11ab7f108ddb"))
    definition = state.store.get_definition(binding["definition_id"])
    if definition is None or definition["kind"] != binding["kind"]:
        raise LookupError(
            tr(
                "notebook_runtime.0c272a74352a",
                binding_kind=source_text(binding["kind"].capitalize()),
            )
        )
    try:
        if definition["kind"] == "report":
            report = ReportSpec.from_json(definition["queryspec_json"])
            connection = state.store.get_connection(report.connection_id)
            if connection is None:
                raise LookupError(tr("notebook_runtime.9e333111a339"))
            engine, metadata = resolve_saved_engine(connection, state.secrets)
            return ReportSource(definition, engine, metadata, report)
        sheet = SheetSpec.from_json(definition["queryspec_json"])
        connection = state.store.get_connection(sheet.connection_id)
        if connection is None:
            raise LookupError(tr("notebook_runtime.408c1555f32c"))
        _identity, settings = open_identity(connection, sheet.rls)
        engine, metadata = resolve_saved_engine(
            connection, state.secrets, session_settings=settings
        )
        engine = engine.execution_options(dbvisual_definition_id=definition["id"])
        return SavedSheetSource(definition, engine, metadata, sheet)
    except LookupError:
        raise
    except Exception as exc:  # noqa: BLE001 - unreachable database, bad definition
        raise LookupError(tr("notebook_runtime.input_failed", reason=str(exc))) from exc


def published_plot(payload: dict[str, Any]) -> Plot | None:
    """The chart of a published result, drawn from its rows by DBVisual.

    ``payload`` is the stored, checked form (see ``document._clean_published``):
    data and field names only. ``None`` when no chart was asked for.
    """
    fields, x, series = payload["fields"], payload.get("x"), payload.get("y") or []
    kind = payload.get("kind", "line")
    if not series or (x is None and kind not in ("histogram", "pie")):
        return None
    rows = wire.decode_rows(fields, payload["rows"])
    analysis = AnalysisSpec(
        name=payload["name"],
        chart=Chart(
            type=kind,
            title=payload.get("title") or payload["name"],
            x=FieldRef.source(x) if x else None,
            series=[Series(y=FieldRef.source(name)) for name in series],
        ),
    )
    revision = build_revision(rows, fields, key_fields=[], units=payload.get("units"))
    plot = build_plot(
        revision, analysis, source=tr("notebook_runtime.published", name=payload["name"])
    )
    plot.revision, plot.analysis = revision, analysis
    plot.notebook_input = payload.get("input")
    plot.row_keys = payload.get("row_keys") or []
    return plot


class NotebookRuntime:
    """The running state of one open notebook."""

    def __init__(
        self,
        state: AppState,
        name: str,
        notebook: Notebook,
        session: AnalysisSession | None = None,
    ) -> None:
        self.app_state = state
        self.name = name
        self._saved_version = notebook._disk_version
        self.notebook = notebook
        self.identity = get_identity()
        self.state = "stopped"  # stopped, starting, idle, busy, dead
        self.dirty = False  # the notebook differs from the saved file
        self.problem = ""  # why the kernel is not available
        self.proposals: list[Proposal] = []
        self._writing: set[str] = set()
        self.listeners: list[Callable[[str, str | None], None]] = []
        self.closed = False
        self._client: KernelClient | None = None
        self._queue: deque[str] = deque()
        self._current: _Run | None = None
        self._queued_code: dict[str, str] = {}
        self._owners: dict[str, tuple[str, str]] = {}
        self.variables: dict[str, str] = {}
        self._generation = 0
        self._refreshing = False
        self._ran: set[str] = set()  # cells run in the current kernel
        self._seen: dict[str, _Seen] = {}  # scope asked for -> rows last seen
        # cell -> {scope it read: the number those rows had}
        self._reads: dict[str, dict[str, int]] = {}
        self._inputs: dict[str, dict[str, dict]] = {}
        self._session: AnalysisSession | None = None
        self._owns_session = False
        self._unsubscribe: Callable[[], None] | None = None
        self._loop = core.loop
        if session is not None and not session.ended:
            if notebook.source and notebook.source != {
                "kind": session.source.kind, "definition_id": session.source.definition_id,
            }:
                raise NotebookError(tr("notebook.different_source"))
            self._attach(session, owned=False)
            if notebook.source is None:
                # Remember the input, so the notebook reopens on the saved data.
                notebook.source = {
                    "kind": session.source.kind,
                    "definition_id": session.source.definition_id,
                }
                self.dirty = True

    # -- notifications ---------------------------------------------------------

    def _emit(self, what: str, cell_id: str | None = None) -> None:
        for listener in list(self.listeners):
            try:
                listener(what, cell_id)
            except Exception:  # a page that is gone must not stop the others
                logger.exception("A notebook view failed to update")

    def touch(self) -> None:
        """The author changed the notebook: it now differs from the saved file."""
        self.dirty = True

    def save(self) -> None:
        self._saved_version = save_checked(self.name, self.notebook, self._saved_version)
        self.dirty = False
        self._emit("saved")

    @property
    def available_fields(self):
        session = self._session
        if session and session.snapshot:
            return session.snapshot.revision.fields
        return ()

    def ran_here(self, cell_id):
        return cell_id in self._ran

    # -- input -------------------------------------------------------------------

    def _attach(self, session: AnalysisSession, owned: bool) -> None:
        self._detach()
        self._session, self._owns_session = session, owned
        self._unsubscribe = session.subscribe(self._on_input)

    def _detach(self) -> None:
        if self._unsubscribe is not None:
            self._unsubscribe()
            self._unsubscribe = None
        if self._session is not None and self._owns_session:
            self._session.end(tr("notebook_runtime.a8e263377930"))
        self._session = None

    async def _input(self) -> AnalysisSession:
        """The session the notebook reads, opened and loaded if necessary."""
        if self._session is None or self._session.ended:
            source = await run.io_bound(
                open_saved_source, self.app_state, self.notebook.source
            )
            if source is None:
                raise LookupError("DBVisual is closing.")
            session = AnalysisSession(
                source, AnalysisSpec(name=self.name), get_identity()
            )
            self._attach(session, owned=True)
        session = self._session
        if session.snapshot is None:
            await session.refresh()
        if session.snapshot is None or session.stale_reason:
            raise LookupError(
                session.stale_reason or tr("notebook_runtime.36f7254f37e0")
            )
        return session

    @property
    def input_text(self) -> str:
        """One line that says what ``dbv.read()`` returns now."""
        session = self._session
        if session is not None and not session.ended:
            source = session.source
            text = source_text(source.kind.capitalize()) + f" “{source.title}”"
            if not self._owns_session:
                text += " (" + tr("workspace.nb_live") + ")"
            if session.snapshot is not None:
                text += " · " + session.snapshot.revision.describe()
            return text
        binding = self.notebook.source
        if not binding:
            return tr("notebook_runtime.889c2be36892")
        definition = self.app_state.store.get_definition(binding["definition_id"])
        kind = source_text(binding["kind"].capitalize())
        if definition is None:
            return tr("notebook_runtime.0c272a74352a", binding_kind=kind)
        return join_text(
            "", [kind, f" “{definition['name']}” (", tr("workspace.nb_on_request"), ")"]
        )

    def _on_input(self, session: AnalysisSession) -> None:
        """The input session published a result, or ended."""
        if self.closed or session is not self._session:
            return
        if session.ended:
            # The editor closed: later reads use the saved sheet or report.
            self._unsubscribe = None
            self._session = None
            self._emit("input")
            return
        if session.snapshot is None:
            return
        # Look again at every scope that was ever read: this is where a change
        # of those rows is noticed, also when the analysis shows other rows,
        # and also for a read that is still preparing its answer and is not
        # yet recorded for its cell.
        before = {scope: seen.number for scope, seen in self._seen.items()}
        for scope in list(self._seen):
            self._look(session, scope)
        if before != {scope: seen.number for scope, seen in self._seen.items()}:
            self._emit("input")
            self._rerun_reactive()

    def _look(self, session: AnalysisSession, scope: str) -> _Seen:
        """The rows of ``scope`` as they are now, numbered by their changes.

        Nothing is awaited here, so the rows and their number are one result.
        """
        revision = session.revision_for(scope or None)
        seen = self._seen.get(scope)
        if seen is None:
            seen = self._seen[scope] = _Seen(1, revision)
        elif revision is not seen.revision and (
            revision.fields != seen.revision.fields
            or revision.keys != seen.revision.keys
            or revision.rows != seen.revision.rows
            or revision.scope != seen.revision.scope
            or revision.preview != seen.revision.preview
            or revision.truncated != seen.revision.truncated
            or revision.units != seen.revision.units
        ):
            seen = self._seen[scope] = _Seen(seen.number + 1, revision)
        return seen

    def _rerun_reactive(self) -> None:
        """Run again the cells set to follow the data, if their rows changed."""
        if self.state != "idle" or self._refreshing:
            return  # looked at again when the running cell is done
        stale = [
            cell.id
            for cell in self.notebook.cells
            if cell.reactive
            and cell.id in self._ran
            and self._changed_rows(cell.id)
            and cell.execution.get("code") == digest(cell.source)
            and cell.execution.get("state") in ("ok", "stale")
        ]
        if stale:
            self.request_run(stale)

    def is_stale(self, cell_id: str) -> bool:
        cell = self.notebook.cell(cell_id)
        if cell is None:
            return True
        record = cell.execution
        if record.get("state") in ("stale", "blocked", "interrupted"):
            return True
        if record.get("state") == "running":
            return cell_id != self.running_cell or digest(cell.source) != record["code"]
        from dbvisual.app.publications import measures_current

        requirements = list(self._inputs.get(cell_id,{}).values())
        for output in cell.outputs:
            payload = output.get("data",{}).get(PUBLISHED_MIME,{})
            requirements.extend(payload.get("publication",{}).get("inputs",[]))
        if not measures_current(self.app_state, self.notebook, requirements):
            return True
        return self._changed_rows(cell_id) or (
            record.get("state") == "ok" and not valid(self.notebook, cell)
        )

    def first_required_cell(self, cell: Cell) -> Cell | None:
        """Earliest affected input in document order. Only navigate, never execute."""
        if not self.is_stale(cell.id):
            return None
        by_id = {c.id: c for c in self.notebook.cells}
        pending, upstream = [cell], set()
        while pending:
            current = pending.pop()
            parents = set(current.execution.get("parents", {}))
            parents.update(declared_parents(self.notebook, current).values())
            for key in parents - upstream:
                if key in by_id:
                    upstream.add(key)
                    pending.append(by_id[key])
        for parent in self.notebook.cells:
            if parent is cell:
                break
            if parent.id in upstream and (
                parent.execution.get("state") != "ok"
                or self.is_stale(parent.id)
                or (self._client and not self.ran_here(parent.id))
            ):
                return parent
        return cell

    def _changed_rows(self, cell_id):

        reads = self._reads.get(cell_id)
        if not reads:
            return False
        return any(
            scope not in self._seen or self._seen[scope].number != number
            for scope, number in reads.items()
        )

    # -- kernel --------------------------------------------------------------------

    @property
    def running_cell(self) -> str | None:
        return self._current.cell_id if self._current else None

    def is_queued(self, cell_id: str) -> bool:
        return cell_id in self._queue

    def _set_state(self, state: str, problem: str = "") -> None:
        self.state, self.problem = state, problem
        self._emit("state")

    async def _start(self) -> bool:
        if self._client is not None and self._client.alive:
            return True
        generation = self._generation
        self._set_state("starting")
        client = KernelClient(
            self._from_kernel,
            self._call_from_kernel,
            working_folder=notebooks_dir(),
            log_path=data_dir() / "notebook-kernel.log",
        )
        try:
            await run.io_bound(client.start)
        except KernelError as exc:
            self._set_state("dead", str(exc))
            return False
        if self.closed or generation != self._generation:
            client.kill()
            return False
        self._client = client
        self._owners.clear()
        self.variables.clear()
        self._ran.clear()
        self._reads.clear()
        self._inputs.clear()
        self._set_state("idle")
        return True

    def request_run(self, cell_ids: list[str]) -> None:
        """Queue cells from synchronous code."""
        from nicegui import background_tasks

        self._enqueue(cell_ids)
        background_tasks.create(self._pump(), name="notebook-run")

    async def run_cells(self, cell_ids: list[str]) -> None:
        """Queue the given cells, in order, and start the first if idle."""
        self._enqueue(cell_ids)
        await self._pump()

    def _enqueue(self, cell_ids):
        for cell_id in cell_ids:
            cell = self.notebook.cell(cell_id)
            if cell is None or cell.kind != "code" or not cell.source.strip():
                continue
            if cell_id not in self._queue and cell_id != self.running_cell:
                self._queue.append(cell_id)
                self._queued_code[cell_id] = digest(cell.source)
                self._emit("cell", cell_id)

    def _cancel_queue(self):
        waiting = list(self._queue)
        self._queue.clear()
        self._queued_code.clear()
        for cell_id in waiting:
            self._emit("cell", cell_id)

    def _dependencies(self, cell):
        """Use the last writer in the kernel, never a later editor snapshot."""
        reads, _, dynamic = symbols(cell.source)
        expected = declared_parents(self.notebook, cell)
        parents = {}
        detached = False
        for name in self._owners if dynamic else reads:
            owner = self._owners.get(name)
            if owner is None:
                continue
            producer, revision = owner
            if name in expected and expected[name] != producer:
                return None
            if producer == cell.id:
                # A console probe can still inspect an old variable, but must
                # never publish or pass it on as a fresh value.
                detached = True
                continue
            upstream = self.notebook.cell(producer)
            if (
                not upstream
                or upstream.execution.get("id") != revision
                or not valid(self.notebook, upstream)
                or self.is_stale(producer)
                or self.notebook.cells.index(upstream)
                >= self.notebook.cells.index(cell)
            ):
                return None
            parents[producer] = revision
        return parents, detached

    async def _pump(self) -> None:
        if (
            self.closed
            or self._current
            or not self._queue
            or self._refreshing
            or self.state == "starting"
        ):
            return
        generation = self._generation
        if not await self._start():
            if generation == self._generation:
                self._cancel_queue()
            return
        if self.state == "idle" and self._owns_session and self._session and self._seen:
            self._refreshing = True
            try:
                await self._session.refresh()
                if self._session.stale_reason:
                    self._seen.clear()
            finally:
                self._refreshing = False
        while (
            self._queue and self._current is None and not self.closed and self._client
        ):
            key = self._queue.popleft()
            code = self._queued_code.pop(key, None)
            cell = self.notebook.cell(key)
            if not cell or cell.kind != "code" or digest(cell.source) != code:
                self._cancel_queue()
                self._emit("cell", key)
                break
            dependencies = self._dependencies(cell)
            parents, detached = dependencies or (None, False)
            current = _Run(
                secrets.token_hex(12), cell.id, cell.source, detached=detached
            )
            cell.outputs, cell.execution_count = [], None
            cell.execution = dict(
                id=current.id, code=code, parents=parents or {}, state="running"
            )
            self._ran.discard(cell.id)
            self._reads[cell.id] = {}
            self._inputs[cell.id] = {}
            self.touch()
            if parents is None:
                cell.execution["state"] = "blocked"
                self._cancel_queue()
                self._emit("cell", cell.id)
                break
            for parent in parents:
                self._reads[cell.id].update(self._reads.get(parent, {}))
                self._inputs[cell.id].update(self._inputs.get(parent, {}))
            self._current = current
            self._set_state("busy")
            self._emit("cell", cell.id)
            if not self._client.execute(current.id, current.source):
                self._kernel_died(None)
            return
        if not self._current and self.state == "busy":
            self._set_state("idle")

    def interrupt(self) -> None:
        """Cancel pending publications even if the kernel catches the interrupt."""
        self._cancel_queue()
        if self._client is not None and self._current is not None:
            self._current.interrupted = True
            self._client.interrupt()

    async def restart(self) -> None:
        """End the kernel process and start a clean one; variables are lost."""
        self._drop_kernel()
        self._set_state("stopped")
        if await self._start():
            # Run all may queue cells while the replacement kernel is starting.
            # That caller cannot pump yet; the restart owns resuming the queue.
            await self._pump()

    def _drop_kernel(self) -> None:
        self._generation += 1
        self.variables.clear()
        self._owners.clear()
        self._queued_code.clear()
        client, self._client = self._client, None
        running, self._current = self._current, None
        waiting = list(self._queue)
        self._queue.clear()
        self._ran.clear()
        self.proposals.clear()
        if client is not None:
            client.kill()
        if running is not None:
            waiting.insert(0, running.cell_id)
            cell = self.notebook.cell(running.cell_id)
            if cell and cell.execution:
                cell.execution["state"] = "interrupted"
                self.touch()
        for cell_id in waiting:
            self._emit("cell", cell_id)
        self._emit("proposals")

    def stop(self, reason: str) -> None:
        """End the kernel for a reason the page must show (identity change)."""
        if not self.closed:
            self._drop_kernel()
            self._set_state("dead", reason)

    def clear_outputs(self) -> None:
        for cell in self.notebook.cells:
            if cell.kind == "code" and (cell.outputs or cell.execution_count):
                cell.outputs, cell.execution_count = [], None
                # Clearing visible output leaves kernel variables and their origins intact.
                self._emit("cell", cell.id)
        self.touch()

    def close(self) -> None:
        """The notebook page is gone: end the kernel and the input link."""
        if self.closed:
            return
        self.closed = True
        self.listeners.clear()
        self._drop_kernel()
        self._detach()
        _runtimes.discard(self)

    # -- messages from the kernel (reader thread -> event loop) ----------------------

    def _from_kernel(self, message: dict[str, Any]) -> None:
        loop = self._loop
        if loop is not None and not loop.is_closed():
            loop.call_soon_threadsafe(self._handle, message)

    def _handle(self, message: dict[str, Any]) -> None:
        if self.closed:
            return
        op = message.get("op")
        if op == "dead":
            # Only the death of the kernel in use matters; an old one was dropped.
            if self._client is not None and not self._client.alive:
                self._kernel_died(message.get("code"))
            return
        current = self._current
        if current is None or message.get("run") != current.id:
            return  # late output of a run that is no longer current
        cell = self.notebook.cell(current.cell_id)
        if op == "done":
            self._finish_run(current, cell, message)
            return
        if op == "error":
            current.failed = True
            self._cancel_queue()
        if (
            cell is None
            or cell.kind != "code"
            or cell.execution.get("id") != current.id
        ):
            return
        self.touch()
        if op == "started":
            cell.execution_count = message.get("count")
        elif op == "stream":
            append_output(
                cell.outputs,
                {
                    "output_type": "stream",
                    "name": message.get("name"),
                    "text": message.get("text", ""),
                },
            )
        elif op in ("display", "result"):
            append_output(
                cell.outputs,
                {
                    "output_type": "execute_result"
                    if op == "result"
                    else "display_data",
                    "data": {
                        k: v
                        for k, v in (message.get("data") or {}).items()
                        if k != PUBLISHED_MIME
                    },
                    "execution_count": message.get("count"),
                },
            )
        elif op == "error":
            append_output(cell.outputs, {"output_type": "error", **message})
        self._emit("cell", cell.id)

    def _finish_run(self, current, cell, message):
        self._current = None
        self.touch()
        variables = message.get("variables", {})
        _, writes, _ = symbols(current.source)
        for name in self.variables.keys() - variables.keys():
            self._owners.pop(name, None)
        for name in (
            (writes & variables.keys())
            | (variables.keys() - self.variables.keys())
            | set(message.get("changed", []))
        ):
            self._owners[name] = (current.cell_id, current.id)
        self.variables = variables
        ok = False
        if cell and cell.kind == "code" and cell.execution.get("id") == current.id:
            if current.interrupted:
                cell.execution["state"] = "interrupted"
            elif current.failed or not message.get("ok"):
                cell.execution["state"] = "failed"
            else:
                cell.execution["state"] = "ok"
                self._ran.add(cell.id)
                if current.detached or self.is_stale(cell.id):
                    cell.execution["state"] = "stale"
                else:
                    try:
                        self._commit_run(current, cell)
                        ok = True
                    except Exception as exc:
                        cell.execution["state"] = "failed"
                        append_output(
                            cell.outputs,
                            dict(
                                output_type="error",
                                ename=type(exc).__name__,
                                evalue=str(exc),
                                traceback=[str(exc)],
                            ),
                        )
        if not ok:
            self._cancel_queue()
        self._emit("cell", current.cell_id)
        if self._queue:
            self.request_run([])
        else:
            self._set_state("idle")
            self._rerun_reactive()

    def _commit_run(self, current, cell):
        from dbvisual.app.publications import stamp

        outputs = []
        inputs = list(self._inputs[cell.id].values())
        for payload in current.pending.values():
            payload["publication"] = stamp(
                self.app_state, self.notebook, cell, payload, inputs
            )
            append_output(
                outputs,
                {
                    "output_type": "display_data",
                    "data": {
                        PUBLISHED_MIME: payload,
                        "text/plain": f"Published {payload['name']}: {len(payload['rows']):,} rows",
                    },
                },
            )
        cell.outputs.extend(outputs)
        if current.proposals:
            self.proposals.extend(current.proposals)
            self._emit("proposals")

    def _kernel_died(self, code: Any) -> None:
        self._queued_code.clear()
        self.variables.clear()
        self._owners.clear()
        running = self._current
        self._client, self._current = None, None
        waiting = list(self._queue)
        self._queue.clear()
        self._ran.clear()
        reason = "The kernel stopped" + (
            f" (exit code {code})" if code is not None else ""
        )
        if running is not None:
            cell = self.notebook.cell(running.cell_id)
            if cell is not None:
                self.touch()
                cell.execution["state"] = "failed"
                append_output(
                    cell.outputs,
                    {
                        "output_type": "error",
                        "ename": "KernelStopped",
                        "evalue": reason,
                        "traceback": [
                            f"{reason} while this cell was running. Its variables "
                            "are lost. Choose Restart kernel to continue."
                        ],
                    },
                )
            self._emit("cell", running.cell_id)
        for cell_id in waiting:
            self._emit("cell", cell_id)
        self._set_state("dead", f"{reason}. Choose Restart kernel to continue.")

    # -- bridge calls (reader thread waits; the answer is made on the event loop) ----

    def _call_from_kernel(self, name: str, args: dict[str, Any]) -> Any:
        loop = self._loop
        if loop is None or loop.is_closed():
            raise RuntimeError(tr("notebook_runtime.dbvisual_is_closing_417dd2"))
        future = asyncio.run_coroutine_threadsafe(self._bridge(name, args), loop)
        try:
            return future.result(timeout=CALL_TIMEOUT)
        except TimeoutError:
            future.cancel()
            raise RuntimeError(
                tr("notebook_runtime.dbvisual_did_not_answer_in_time_4ba448")
            ) from None

    async def _bridge(self, name: str, args: dict[str, Any]) -> Any:
        current = self._current
        if (
            self.closed
            or current is None
            or current.interrupted
            or args.get("_run") != current.id
        ):
            raise RuntimeError(
                tr("notebook_runtime.this_run_was_interrupted_or_replaced_so_d4b7ff")
            )
        if get_identity() != self.identity:
            raise RuntimeError(
                tr(
                    "notebook_runtime.the_local_identity_changed_after_this_notebook_046e73"
                )
            )
        try:
            if name == "fields":
                return await self._fields()
            if name == "read":
                return await self._read(current, args.get("scope"))
            if name == "measure":
                from dbvisual.app.components.measures import catalog
                from dbvisual.app.measures import evaluate
                data = await self._read(current, args.get("scope"))
                session = await self._input()
                d = self.app_state.store.get_definition(session.source.definition_id)
                if not d:
                    raise LookupError(tr("m.need"))
                measures = catalog(self.app_state.store, d)
                measure_id = args["id"]
                if measure_id not in measures:
                    raise LookupError(tr("m.msg"))
                def calculate():
                    return evaluate(measures, measure_id,
                                    wire.decode_rows(data["fields"], data["rows"]),
                                    keys=data["key_fields"], scope=data["scope"],
                                    source_revision=str(data["revision"]),
                                    partial=data["truncated"], preview=data["preview"])
                result = await run.io_bound(calculate)
                if get_identity() != self.identity or current is not self._current:
                    raise LookupError(tr("workspace.stale"))
                latest = catalog(self.app_state.store,d)
                if any(k not in latest or latest[k].revision != v for k,v in result.dependencies):
                    raise LookupError(tr("workspace.stale"))
                self._inputs[current.cell_id]["measure/"+measure_id+"/"+str(result.revision)] = {
                    "measures": dict(result.dependencies)
                }
                return {"value": wire.encode(result.value), "reason": result.reason,
                        "keys": [[wire.encode(x) for x in k] for k in result.included],
                        "measure_id": measure_id, "revision": result.revision,
                        "source_revision": result.source_revision, "scope": result.scope,
                        "partial": result.partial, "preview": result.preview}
            if name == "publish":
                return self._publish(current, args)
            if name == "apply":
                return await self._apply(current, args)
        except (LookupError, WriteError) as exc:
            raise RuntimeError(str(exc)) from exc
        raise RuntimeError(
            tr("notebook_runtime.unknown_request_name_6f7658", name=name)
        )

    async def _fields(self) -> list[dict[str, Any]]:
        session = await self._input()
        revision = session.revision_for()
        calculated = {f.name for f in session.analysis.formulas}
        keys = set(session.source.key_fields)
        return [
            {
                "name": name,
                "type": wire.type_name(row.get(name) for row in revision.rows),
                "unit": revision.units.get(name, ""),
                "key": name in keys,
                "calculated": name in calculated,
            }
            for name in revision.fields
        ]

    async def _read(self, current: _Run, scope: str | None) -> dict[str, Any]:
        session = await self._input()
        # The rows and their number are taken here, together. Everything after
        # the next ``await`` uses these two and never looks at the session
        # again: the session may have moved on by the time the rows are ready.
        asked = scope or _ANALYSIS_SCOPE
        seen = self._look(session, asked)
        revision, number = seen.revision, seen.number
        fields = list(revision.fields)
        key_fields = list(session.source.key_fields)
        rows = await run.io_bound(wire.encode_rows, fields, revision.rows)
        if rows is None:
            raise LookupError("DBVisual is closing.")
        # The cell holds the rows numbered ``number``. If the scope has moved
        # on meanwhile, ``is_stale`` says so from now on.
        reads = self._reads.setdefault(current.cell_id, {})
        if current is self._current and asked in reads and reads[asked] != number:
            current.detached = True
        reads[asked] = number
        from dbvisual.app.ai.conversation import fingerprint

        self._inputs.setdefault(current.cell_id, {})[asked] = dict(
            revision=number,
            fields=fields,
            hash=fingerprint([fields, rows]),
            scope=revision.scope,
            keys=list(revision.keys) if revision.scope != "all" else [],
            preview=bool(revision.preview or revision.truncated),
        )
        self._emit("input")
        return {
            "fields": fields,
            "rows": rows,
            "keys": list(revision.keys),
            "units": dict(revision.units),
            "key_fields": key_fields,
            "scope": revision.scope,
            "revision": number,
            "preview": revision.preview,
            "truncated": revision.truncated,
            "description": revision.describe(),
        }

    def _publish(self, current: _Run, args: dict[str, Any]) -> None:
        cell = self.notebook.cell(current.cell_id)
        if cell is None:
            return
        rows = args.get("rows") or []
        if len(rows) > MAX_STORED_ROWS:
            raise ValueError(f"Too many rows ({len(rows)} > {MAX_STORED_ROWS}).")
        payload = {
            "name": args.get("name"),
            "title": args.get("title"),
            "fields": args.get("fields"),
            "units": args.get("units"),
            "rows": rows,
            "total": len(rows),
            "x": args.get("x"),
            "y": args.get("y"),
            "kind": args.get("kind"),
            "input": args.get("input"),
            "row_keys": args.get("row_keys"),
        }
        payload["scalar"] = args.get("scalar") is True
        current.pending[payload["name"]] = payload

    async def _apply(self, current: _Run, args: dict[str, Any]) -> str:
        session = await self._input()
        source = session.source
        fields = [str(name) for name in args.get("fields") or []]
        rows = wire.decode_rows(fields, args.get("rows") or [])
        proposal = await run.io_bound(
            prepare,
            source.engine,
            source.metadata,
            str(args.get("table", "")),
            [str(name) for name in args.get("key") or []],
            fields,
            rows,
        )
        if proposal is None:
            raise LookupError("DBVisual is closing.")
        if not proposal.operations:
            return tr(
                "notebook_runtime.b86ad9522f1c",
                proposal_table=proposal.table,
                proposal_unchanged=proposal.unchanged,
            )
        current.proposals.append(proposal)
        return tr(
            "notebook_runtime.e3bad6ce8877",
            proposal_summary=proposal.summary,
            proposal_table=proposal.table,
        )

    # -- the reviewed write -------------------------------------------------------------

    def discard(self, proposal_id: str) -> None:
        self.proposals[:] = [p for p in self.proposals if p.id != proposal_id]
        self._emit("proposals")

    async def write(self, proposal_id: str) -> str | None:
        """Write a reviewed proposal; return an error text, or ``None`` when saved."""
        proposal = next((p for p in self.proposals if p.id == proposal_id), None)
        if proposal is None or proposal_id in self._writing or self.closed:
            return tr("notebook_runtime.951a86887740")
        if get_identity() != self.identity:
            return tr("identity.0f08a55af357")
        self._writing.add(proposal_id)
        try:
            session = await self._input()
            if self.closed or not any(p is proposal for p in self.proposals):
                return tr("notebook_runtime.951a86887740")
            if get_identity() != self.identity:
                return tr("identity.0f08a55af357")
            await run.io_bound(commit, session.source.engine, proposal)
        except (LookupError, WriteError) as exc:
            # Whatever the reason, the reviewed values are no longer the basis.
            self.discard(proposal_id)
            return str(exc)
        finally:
            self._writing.discard(proposal_id)
        self.discard(proposal_id)
        return None


_runtimes: set[NotebookRuntime] = set()


def open_runtime(
    state: AppState,
    name: str,
    notebook: Notebook,
    session: AnalysisSession | None = None,
) -> NotebookRuntime:
    """Create the runtime of a notebook page and remember it for shutdown."""
    runtime = NotebookRuntime(state, name, notebook, session)
    _runtimes.add(runtime)
    return runtime


def close_all() -> None:
    """End every kernel: the application is closing."""
    for runtime in list(_runtimes):
        runtime.close()


def stop_all(reason: str) -> None:
    """End every kernel but keep the pages, which show ``reason``."""
    for runtime in list(_runtimes):
        runtime.stop(reason)


def new_cell(kind: str = "code") -> Cell:
    return Cell(kind="markdown" if kind == "markdown" else "code")
