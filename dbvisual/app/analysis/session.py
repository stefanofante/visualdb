"""The live link between an editor and its analysis views (LA-01, LA-03).

An :class:`AnalysisSession` belongs to one open Sheet or Report. The editor is
its *source*: it supplies the committed rows, its unsaved draft and the view the
user set (search, grid filters, sort, selection). Any number of *views* - the
panel beside the grid, the full-page layout, a detached window or tab, which is
a different browser client - subscribe to the session and all show the same
revision.

Generations
    Every computed result takes the next generation number and is published
    only if that number is still the latest when it is ready. Rereads are
    numbered separately: a slow query can never replace the rows of a later
    one, while an edit made during a reread does not discard the rows that
    reread brings. Requests do not pile up: while one result is being
    computed, any number of further requests lead to a single recomputation
    with the state of the last of them, and a result that was superseded while
    it was computed is not shown.

Freshness
    * a change in the editor (edit, filter, sort, selection, discard) recomputes
      from the rows already loaded: no query;
    * a commit made in this application notifies every session at once;
    * changes made elsewhere (another DBVisual, any SQL client) are found by
      rereading the committed result every ``refresh_seconds``. The interval is
      per analysis; the time of the last successful reread is shown;
    * a failed reread marks the session *stale* and is retried at the next tick.

Lifetime
    The reread timer runs only while a view is subscribed. Closing the editor
    ends the session: detached views are told that the live link ended, and
    nothing is left running. A session is bound to the identity it was opened
    under and ends when that identity changes.
"""

from __future__ import annotations

from dbvisual.i18n import t as tr

import asyncio
import logging
import secrets
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any, Protocol

from nicegui import background_tasks, core, run

from dbvisual.app.analysis.charts import Plot, build_plot
from dbvisual.app.analysis.dataset import Draft, Revision, ViewState, build_revision
from dbvisual.app.analysis.model import AnalysisSpec
from dbvisual.app.analysis.stats import GroupSummary, summarize_revision
from dbvisual.core.events import CrudEvent, register_dispatcher
from dbvisual.core.rowstream import Cancelled, CancelToken, Rows

logger = logging.getLogger("dbvisual.analysis")

# Results larger than this are built in a worker thread to keep the UI moving.
_BUILD_IN_THREAD_ABOVE = 5000


class Source(Protocol):
    """What an editor provides to its analysis session."""

    title: str
    kind: str  # "sheet" or "report"
    definition_id: int
    back_url: str
    key_fields: list[str]

    def load(self, cancel: CancelToken) -> Rows:
        """Committed rows of the whole filtered query (worker thread)."""

    def draft(self) -> Draft:
        """The editor's unsaved changes (UI thread)."""

    def view_state(self) -> ViewState:
        """Search, grid filters, sort, selection and page (UI thread)."""

    def units(self) -> dict[str, str]:
        """Units of the source fields, when the editor knows them."""

    def row_formulas(self, row: dict[str, Any]) -> None:
        """Fill fields the editor computes itself (no-op for most editors)."""


@dataclass
class Snapshot:
    """Everything a view needs to draw, computed from one revision."""

    revision: Revision
    plot: Plot
    statistics: list[GroupSummary]
    view: ViewState = field(default_factory=ViewState)  # search, filters, sort
    # The settings this result was computed with: a copy taken when the
    # computation started. The session's own ``analysis`` may already hold a
    # newer formula or scope that is still being computed, so whatever
    # describes this result (an export) reads the settings from here.
    analysis: AnalysisSpec = field(default_factory=AnalysisSpec)
    read_at: datetime | None = None  # when the rows were read from the database
    # Number of the data this result shows: it changes only when the rows or
    # fields differ from the previous result, not on every recomputation.
    version: int = 0
    taken_at: datetime = field(default_factory=datetime.now)


class AnalysisSession:
    """One live analysis shared by an editor and its views."""

    def __init__(
        self, source: Source, analysis: AnalysisSpec, identity: str = ""
    ) -> None:
        self.id = secrets.token_urlsafe(16)  # unguessable: it opens the detached view
        self.source = source
        self.analysis = analysis
        self.identity = identity
        self.generation = 0  # of the computed result (revision, plot, statistics)
        self.data_version = 0  # see Snapshot.version
        self._wanted = 0  # counts the requests for a new result
        self._computed = 0  # the request whose result was computed last
        self._abandoned = 0  # computations in a row that were cut short
        self._computing: asyncio.Future | None = None  # set while one computes
        self._reads = 0  # of the committed rows: only the latest reread is kept
        self.committed: Rows | None = None
        self.snapshot: Snapshot | None = None
        self.stale_reason = ""  # non-empty: the last reread failed
        self.last_refresh: datetime | None = None
        self.loading = False
        self.ended = False
        self._views: list[Callable[[AnalysisSession], Any]] = []
        self._timer: asyncio.Task | None = None
        self._interval_changed = asyncio.Event()
        self._cancel: CancelToken | None = None
        self.dirty = False  # the analysis settings differ from the saved ones
        _sessions[self.id] = self

    # -- views ----------------------------------------------------------------

    def subscribe(self, view: Callable[[AnalysisSession], Any]) -> Callable[[], None]:
        """Register a view; returns the function that unsubscribes it."""
        self._views.append(view)
        self._schedule_timer()

        def unsubscribe() -> None:
            if view in self._views:
                self._views.remove(view)
            if not self._views:
                self._stop_timer()

        return unsubscribe

    @property
    def subscribers(self) -> int:
        return len(self._views)

    def _publish(self) -> None:
        for view in list(self._views):
            try:
                view(self)
            except Exception:
                # A view whose page is gone must not block the others.
                logger.exception("An analysis view failed to update")

    # -- computing ------------------------------------------------------------

    def _view_state(self, analysis: AnalysisSpec | None = None) -> ViewState:
        state = self.source.view_state()
        return ViewState(
            search=state.search,
            column_filters=state.column_filters,
            sort=state.sort,
            selected_keys=state.selected_keys,
            page_keys=state.page_keys,
            scope=(analysis or self.analysis).scope,
        )

    def _revision(
        self,
        generation: int,
        draft: Draft,
        view: ViewState,
        analysis: AnalysisSpec | None = None,
    ) -> Revision:
        committed = self.committed or Rows([], [])
        return build_revision(
            committed.rows,
            committed.fields,
            key_fields=self.source.key_fields,
            generation=generation,
            draft=draft,
            formulas=(analysis or self.analysis).formulas,
            view=view,
            truncated=committed.truncated,
            units=self.source.units(),
            row_formulas=self.source.row_formulas,
        )

    def revision_for(self, scope: str | None = None) -> Revision:
        """The current result, or the same data under another scope.

        Used by readers that choose their own scope (a notebook). Raises
        ``LookupError`` while there is no result yet.
        """
        snapshot = self.snapshot
        if snapshot is None:
            raise LookupError(self.stale_reason or tr("session.566790c33230"))
        if scope is None or scope == snapshot.revision.scope:
            return snapshot.revision
        view = replace(self._view_state(), scope=scope)
        return self._revision(snapshot.revision.generation, self.source.draft(), view)

    def _build(
        self,
        generation: int,
        draft: Draft,
        view: ViewState,
        analysis: AnalysisSpec | None = None,
    ) -> Snapshot:
        """Compute one result from ``analysis``, a copy nobody else changes.

        May run in a worker thread: it reads the settings only from the copy,
        so a setting changed meanwhile belongs to the next computation.
        """
        analysis = analysis or self.analysis.model_copy(deep=True)
        revision = self._revision(generation, draft, view, analysis)
        stats = analysis.statistics
        names = {f.id: f.name for f in analysis.formulas}

        def resolve(refs) -> list[str]:
            resolved = [r.ref if r.kind == "source" else names.get(r.ref) for r in refs]
            return [name for name in resolved if name in revision.fields]

        return Snapshot(
            revision,
            build_plot(
                revision,
                analysis,
                source=f"{self.source.kind}: {self.source.title}",
                parameters=dict(getattr(self.source, "params", {})),
                view=view,
                expressions=getattr(self.source, "formulas", {}),
            ),
            summarize_revision(
                revision,
                resolve(stats.fields) or None,
                resolve(stats.group_by),
                stats.percentiles,
            ),
            view,
            analysis=analysis,
            read_at=self.last_refresh,
        )

    async def touch(self) -> None:
        """Recompute from the rows already loaded (an editor or settings change)."""
        if self.ended:
            return
        if self.committed is None:
            if not self.loading:
                await self.refresh()
            return  # the reread in progress recomputes when its rows arrive
        self._wanted += 1
        mine = self._wanted
        # Whoever finds nothing being computed computes, at once: a small
        # result is ready before this call returns to the event loop. Callers
        # that arrive meanwhile wait, then check that their request was served.
        while self._computed < mine and not self.ended and self.committed is not None:
            if self._computing is not None and not self._computing.done():
                await asyncio.shield(self._computing)
                continue
            self._computing = done = asyncio.get_running_loop().create_future()
            try:
                await self._compute_latest()
            finally:
                # Also when this caller is cancelled: the others must not wait
                # for ever, and one of them takes over.
                done.set_result(None)

    async def _compute_latest(self) -> None:
        """Compute results until the one for the latest request is shown.

        One computation runs at a time. Requests that arrive meanwhile are not
        queued one by one: the loop goes round once more with the editor's
        state as it is then, so ten quick filter changes cost two computations,
        not ten.
        """
        while not self.ended and self._computed != self._wanted:
            computed = self._wanted
            self.generation += 1
            generation = self.generation
            # Everything the computation uses is fixed here, on the event
            # loop: the editor's draft and view, and a copy of the settings.
            analysis = self.analysis.model_copy(deep=True)
            draft, view = self.source.draft(), self._view_state(analysis)
            if len(self.committed.rows) > _BUILD_IN_THREAD_ABOVE:
                snapshot = await run.io_bound(
                    self._build, generation, draft, view, analysis
                )
            else:
                snapshot = self._build(generation, draft, view, analysis)
            if snapshot is None and not self.ended and not core.app.is_stopping:
                # The worker call was abandoned because the caller that owned
                # it was cancelled. The request is still unanswered: whoever is
                # waiting computes it again. Give up after repeated failures
                # rather than try for ever.
                self._abandoned += 1
                if self._abandoned >= 3:
                    self._computed = self._wanted
                return
            if snapshot is None or self.ended:
                # The application is closing, or the session ended: nobody
                # waits for a result any more.
                self._computed = self._wanted
                return
            self._abandoned = 0
            if computed != self._wanted:
                continue  # superseded while it was computed: not shown
            self._computed = computed
            previous = self.snapshot
            if (
                previous is None
                or previous.revision.fields != snapshot.revision.fields
                or previous.revision.rows != snapshot.revision.rows
            ):
                self.data_version += 1
            snapshot.version = self.data_version
            self.snapshot = snapshot
            self._publish()

    async def refresh(self) -> None:
        """Reread the committed rows, then recompute; the newest reread wins."""
        if self.ended:
            return
        self._reads += 1
        read = self._reads
        if self._cancel is not None:
            self._cancel.cancel()  # an older reread is no longer wanted
        self._cancel = token = CancelToken()
        self.loading = True
        self._publish()
        try:
            rows = await run.io_bound(self.source.load, token)
        except Cancelled:
            return
        except Exception as exc:
            if read == self._reads and not self.ended:
                self.loading = False
                self.stale_reason = f"The data could not be reread: {exc}"
                self._publish()
            return
        finally:
            if self._cancel is token:
                self._cancel = None
        if rows is None or read != self._reads or self.ended:
            return  # superseded, shutting down, or closed meanwhile
        self.committed = rows
        self.stale_reason = ""
        self.last_refresh = datetime.now()
        self.loading = False
        await self.touch()

    async def install(self, rows: Rows) -> None:
        """Take rows the editor has just loaded itself as the committed result."""
        if self.ended:
            return
        self._reads += 1  # a reread still running is older than these rows
        if self._cancel is not None:
            self._cancel.cancel()
        self.committed, self.stale_reason = rows, ""
        self.last_refresh, self.loading = datetime.now(), False
        await self.touch()

    def request(self, reload: bool = False) -> None:
        """Schedule :meth:`touch` (or :meth:`refresh`) from synchronous code.

        Safe from any thread: a commit made by the REST API or by a worker
        thread is handed to the application's event loop. Without a running
        application (a script, a unit test) there is no view to update and the
        call does nothing.
        """
        loop = core.loop
        if self.ended or loop is None or not loop.is_running():
            return

        def start() -> None:
            if not self.ended:
                background_tasks.create(self.refresh() if reload else self.touch())

        try:
            here = asyncio.get_running_loop()
        except RuntimeError:
            here = None
        if here is loop:
            start()
        else:
            loop.call_soon_threadsafe(start)

    # -- timed rereads --------------------------------------------------------

    def set_refresh_interval(self, seconds: int) -> None:
        """Reschedule the next read without cancelling a query already in progress."""
        if seconds != self.analysis.refresh_seconds:
            self.analysis.refresh_seconds = seconds
            self.dirty = True
            self._interval_changed.set()

    def _schedule_timer(self) -> None:
        if self._timer is None and not self.ended and core.is_loop_running():
            self._timer = background_tasks.create(
                self._poll(), name=f"analysis-{self.id}"
            )

    def _stop_timer(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    async def _poll(self) -> None:
        """Reread on the analysis' interval while at least one view is open."""
        while not self.ended and self._views:
            seconds = self.analysis.refresh_seconds
            self._interval_changed.clear()
            try:
                async with asyncio.timeout(seconds or None):
                    await self._interval_changed.wait()
                continue
            except TimeoutError:
                pass
            if self.ended or not self._views or seconds != self.analysis.refresh_seconds:
                continue
            if self.loading:
                continue  # the previous reread is still running: do not pile up
            await self.refresh()

    # -- end ------------------------------------------------------------------

    def end(self, reason: str = tr("session.7d17a7d1fa8c")) -> None:
        """Close the session: stop the timer, cancel reads, tell every view."""
        if self.ended:
            return
        self.ended = True
        self.stale_reason = reason
        self._stop_timer()
        if self._cancel is not None:
            self._cancel.cancel()
        self._publish()
        self._views.clear()
        _sessions.pop(self.id, None)


_sessions: dict[str, AnalysisSession] = {}


def get_session(session_id: str) -> AnalysisSession | None:
    """The live session with this id, or ``None`` once it has ended."""
    return _sessions.get(session_id)


def live_sessions() -> list[AnalysisSession]:
    return list(_sessions.values())


def end_all(reason: str) -> None:
    """End every session (identity change, shutdown)."""
    for session in live_sessions():
        session.end(reason)


def _on_commit(_event: CrudEvent) -> None:
    """A record was committed in this application: every live analysis rereads.

    The event may concern a table another analysis joins, so all are refreshed;
    generations make the extra requests cheap. Preview (unsaved) changes never
    come through here: they are not CRUD events and reach no webhook.
    """
    for session in live_sessions():
        session.request(reload=True)


register_dispatcher(_on_commit)
