"""Opt-in local rules. Only approved application objects can supply steps."""

from __future__ import annotations

import csv
import io
import queue
import threading
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Literal
from uuid import uuid4
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field

from dbvisual.app import excel_import, measures
from dbvisual.core.excel import inspect_file
from dbvisual.core.rowstream import CancelToken
from dbvisual.meta import objects


class Task(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(default_factory=lambda: uuid4().hex)
    revision: int = 0
    name: str = Field(min_length=1, max_length=128)
    trigger: Literal["manual", "file", "daily", "commit"] = "manual"
    hour: int = Field(default=9, ge=0, le=23)
    minute: int = Field(default=0, ge=0, le=59)
    zone: str = "UTC"
    catch_up: bool = False
    source: int
    watch: int | None = None
    mapping: str = ""
    comparison: str = ""
    metric: str = ""
    operator: Literal["<", ">", "="] = "<"
    threshold: Decimal = Field(default=Decimal(0), allow_inf_nan=False)
    required: str = ""
    export: str = ""
    enabled: bool = False
    approval: str = ""


def tasks(store, aid):
    return {
        k: Task.model_validate(v) for k, v in objects.items(store, aid, "task").items()
    }


def schedule(task, now):
    zone = timezone.utc if task.zone == "UTC" else ZoneInfo(task.zone)
    here = now.astimezone(zone)
    today = here.replace(
        hour=task.hour, minute=task.minute, second=0, microsecond=0, fold=0
    )

    # First occurrence on a repeated wall clock. Skip a non-existent time.
    def valid(instant):
        return instant.astimezone(timezone.utc).astimezone(zone) == instant

    past = here.astimezone(timezone.utc) >= today.astimezone(timezone.utc)
    due = (
        valid(today)
        and past
        and (
            task.catch_up
            or (not here.fold and (here.hour, here.minute) == (task.hour, task.minute))
        )
    )
    following = today + timedelta(days=int(past))
    while not valid(following):
        following += timedelta(days=1)
    return (today.date().isoformat() if due else ""), following


def path_stamp(file):
    s = file.stat()
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns


def stable_book(path, token):
    path = Path(path)
    if (
        path.name.startswith("~$")
        or path.is_symlink()
        or path.suffix.lower() not in (".xlsx", ".xls", ".xlsm", ".csv")
    ):
        raise ValueError("file")
    first = path_stamp(path)
    if first[2] == 0 or time.time_ns() - first[3] < 1500000000:
        raise ValueError("incomplete")
    book = inspect_file(path, token)
    if path_stamp(path) != first:
        raise ValueError("incomplete")
    return book, first


def evidence(state, aid, task):
    from dbvisual.app.identity import get_identity
    from dbvisual.app.sheet_service import resolve_saved_engine

    store = state.store
    source = store.get_definition(task.source)
    if (
        not source
        or source["app_id"] != aid
        or source["kind"] not in ("report", "sheet")
    ):
        raise ValueError("source")
    from dbvisual.app.definitions import parse_specification

    model = parse_specification(source["kind"], source["queryspec_json"])
    if not model.spec or getattr(model, "custom_sql", None):
        raise ValueError("source")
    c = store.get_connection(model.connection_id)
    if not c:
        raise ValueError("source")
    engine, meta = resolve_saved_engine(c, state.secrets, refresh=True)
    from dbvisual.app.components.measures import catalog

    book = catalog(store, source)
    if task.metric and task.metric not in book:
        raise ValueError("measure")
    record = objects.items(store, aid, "import")[task.mapping] if task.mapping else None
    watched = None
    if task.trigger == "commit":
        watched = store.get_definition(task.watch or task.source)
        if (
            not watched
            or watched["app_id"] != aid
            or watched["kind"] not in ("form", "sheet", "master_detail")
        ):
            raise ValueError("trigger")
        watch_model = parse_specification(watched["kind"], watched["queryspec_json"])
        if (
            watch_model.connection_id != model.connection_id
            or getattr(watch_model, "mode", "record") != "record"
        ):
            raise ValueError("trigger")
    if task.trigger == "file" and not record:
        raise ValueError("file")
    if record:
        if (
            c.get("read_only")
            or c["id"] != record["cid"]
            or record["state"] != "complete"
            or task.trigger == "commit"
        ):
            raise ValueError("approval")
        if record["target"] != excel_import.destination(engine):
            raise ValueError("resource")
        if any(
            not m["key"] or m["mode"] == "create" or m["errors"] != "stop"
            for m in record["maps"]
        ):
            raise ValueError("mapping")
    compare = (
        objects.items(store, aid, "comparison")[task.comparison]
        if task.comparison
        else None
    )
    dest = ""
    if task.export:
        out = Path(task.export)
        if (
            not out.is_absolute()
            or out.suffix.lower() != ".csv"
            or str(out).startswith(("//", chr(92) * 2))
            or not out.parent.is_dir()
            or out.is_symlink()
        ):
            raise ValueError("destination")
        dest = str(out.resolve())
    if task.trigger == "daily":
        schedule(task, datetime.now(timezone.utc))
    schema = [
        (
            name,
            [
                (col.name, str(col.type), col.primary_key, col.nullable)
                for col in table.c
            ],
        )
        for name, table in sorted(meta.tables.items())
    ]
    values = task.model_dump(mode="json", exclude={"revision", "enabled", "approval"})
    stamp = objects.digest(
        [
            values,
            source,
            watched,
            schema,
            c["resource_id"],
            c.get("read_only"),
            get_identity(),
            record,
            compare,
            dest,
            {k: m.model_dump(mode="json") for k, m in book.items()},
        ]
    )
    return stamp, source, engine, book, record, compare


def save(state, aid, task, *, enable=False, approval=""):
    if enable:
        if evidence(state, aid, task)[0] != approval:
            raise ValueError("approval")
    data = task.model_dump(mode="json")
    data.update(enabled=enable, approval=approval if enable else "")
    with state.store.engine.begin() as conn:
        return Task.model_validate(objects.replace(conn, aid, "task", data))


def checked(state, aid, task, token):
    token.check()
    current = tasks(state.store, aid).get(task.id)
    if not current or current != task or not task.enabled:
        raise ValueError("paused")
    if task.approval != evidence(state, aid, task)[0]:
        raise ValueError("approval")


def history(store, aid):
    return objects.items(store, aid, "task_runs")


def checkpoint(store, aid, entry, phase, **summary):
    with store.engine.begin() as conn:
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        records = objects.items(store, aid, "task_runs", conn=conn)
        if not entry.get("revision"):
            for r in records.values():
                if r["task"] == entry["task"] and (
                    r["phase"] in ("started", "writing", "committed")
                    or r["delivery"] == entry["delivery"]
                    and r["phase"] == "done"
                ):
                    raise ValueError("duplicate")
            for r in sorted(
                (x for x in records.values() if x["phase"] in ("failed", "done")),
                key=lambda x: x["time"],
            )[:-99]:
                objects.replace(conn, aid, "task_runs", r, remove=True)
        return objects.replace(
            conn,
            aid,
            "task_runs",
            {
                **entry,
                **summary,
                "phase": phase,
                "time": datetime.now(timezone.utc).isoformat(),
            },
        )


def emit_csv(rows, fields, path):
    content = io.StringIO()
    writer = csv.writer(content)

    def clean(x):
        return (
            "'" + x
            if isinstance(x, str) and x.lstrip().startswith(("=", "+", "-", "@"))
            else x
        )

    writer.writerow([clean(k) for k in fields])
    for row in rows:
        writer.writerow([clean(row.get(k)) for k in fields])
    with Path(path).open("x", encoding="utf-8-sig", newline="") as out:
        out.write(content.getvalue())


def run_task(state, aid, task, *, dry=True, token=None, event="", after_commit=None):
    from dbvisual.app.notebook_runtime import open_saved_source

    store = state.store
    token = token or CancelToken()
    token.check()
    stamp, source, engine, book, record, comparison = evidence(state, aid, task)
    delivery = event or uuid4().hex
    preview = {"approval": stamp, "rows": 0, "export": task.export}
    if record:
        workbook, signature = stable_book(record["path"], token)
        if task.trigger == "file":
            delivery = workbook.sha256
        mapping = [excel_import.Mapping.model_validate(m) for m in record["maps"]]
        for m in mapping:
            from dbvisual.core.excel import rectangle

            top = rectangle(m.region)[1]
            if workbook.calendar == 0 and not any(
                workbook.cell(f"{m.sheet}!{k}{rectangle(m.region)[3]}").status
                != "blank"
                for k in m.columns
            ):
                raise ValueError("incomplete")
            for letter, name in m.columns.items():
                if m.headers:
                    # review() verifies original headings independently of target aliases.
                    continue
                if workbook.cell(f"{m.sheet}!{letter}{top}").display.strip() != name:
                    raise ValueError("schema")
        plan = excel_import.review(engine, workbook, mapping, token)
        if any(
            p.issues
            or p.ddl
            or (
                task.required
                and any(r.get(task.required) in (None, "") for r in p.rows)
            )
            for p in plan.loads
        ):
            raise ValueError("validation")
        preview["rows"] = sum(p.inserted + p.updates for p in plan.loads)
    if task.export and Path(task.export).exists():
        raise FileExistsError("destination")
    entry = None
    if not dry:
        checked(state, aid, task, token)
        entry = checkpoint(
            store, aid, {"task": task.id, "delivery": delivery}, "started"
        )
    try:
        if record and not dry:
            checked(state, aid, task, token)
            if path_stamp(Path(record["path"])) != signature:
                raise ValueError("incomplete")
            entry = checkpoint(store, aid, entry, "writing")
            try:
                count = excel_import.apply(engine, workbook, plan, cancel=token)
            except Exception:
                entry = checkpoint(store, aid, entry, "failed")
                raise
            entry = checkpoint(store, aid, entry, "committed", rows=count)
            if after_commit:
                after_commit()
        token.check()
        report = open_saved_source(
            state, {"kind": source["kind"], "definition_id": task.source}
        )
        data = report.load(token)
        if dry and record and not data.rows:
            preview["count"] = 0
            return preview
        if (
            data.truncated
            or task.required
            and (
                task.required not in data.fields
                or any(r.get(task.required) in (None, "") for r in data.rows)
            )
        ):
            raise ValueError("validation")
        preview["count"] = len(data.rows)
        if task.metric:
            value = measures.evaluate(
                book, task.metric, data.rows, keys=report.key_fields
            ).value
            if value is None:
                raise ValueError("measure")
            preview.update(
                value=str(value),
                alert={
                    "<": value < task.threshold,
                    ">": value > task.threshold,
                    "=": value == task.threshold,
                }[task.operator],
            )
        if comparison:
            from dbvisual.app.components.reconciliation import read_source
            from dbvisual.app.reconcile import Rule, reconcile

            diff = reconcile(
                *(read_source(state, x, token) for x in comparison["sources"]),
                [Rule.model_validate(r) for r in comparison["rules"]],
                token,
            )
            preview["differences"] = len(diff.differences) - diff.counts["same"]
        if not dry:
            checked(state, aid, task, token)
            if task.export:
                emit_csv(data.rows, data.fields, task.export)
            checkpoint(
                store,
                aid,
                entry,
                "done",
                count=len(data.rows),
                alert=preview.get("alert", False),
            )
        return preview
    except Exception as e:
        if entry:
            checkpoint(
                store,
                aid,
                entry,
                entry["phase"]
                if entry["phase"] in ("writing", "committed")
                else "failed",
                error=type(e).__name__,
            )
        raise


class Runner:
    """One bounded worker while this DBVisual process is running."""

    def __init__(self, state):
        self.state = state
        self.stop = threading.Event()
        self.pending = queue.Queue(maxsize=256)
        self.token = None
        self.thread = None
        self.stamps = {}
        self.last = {}
        self.running = None

    def committed(self, event):
        if event.definition_id is not None and (
            not self.running or threading.current_thread() is not self.thread
        ):
            try:
                self.pending.put_nowait((event.definition_id, uuid4().hex))
            except queue.Full:
                return

    def due(self, task, aid, events, now):
        if task.trigger == "daily":
            return schedule(task, now)[0]
        if task.trigger == "commit":
            return events.get(task.watch or task.source)
        if task.trigger == "file":
            record = objects.items(self.state.store, aid, "import")[task.mapping]
            path = Path(record["path"])
            stamp = path_stamp(path)
            previous = self.stamps.get(task.id)
            self.stamps[task.id] = stamp
            if previous == stamp and self.last.get(task.id) != stamp:
                return stamp
        return None

    def poll(self):
        store = self.state.store
        now = datetime.now(timezone.utc)
        events = {}
        while not self.pending.empty():
            source, event = self.pending.get_nowait()
            events[source] = event
        for app in store.list_applications():
            aid = app["id"]
            for task in tasks(store, aid).values():
                if self.stop.is_set():
                    return
                if not task.enabled or task.trigger == "manual":
                    continue
                event = None
                try:
                    event = self.due(task, aid, events, now)
                    if not event or self.last.get(task.id) == event:
                        continue
                    self.token = CancelToken()
                    self.running = task.id
                    run_task(
                        self.state, aid, task, dry=False, event=event, token=self.token
                    )
                    self.last[task.id] = event
                except FileNotFoundError:
                    continue
                except ValueError as exc:
                    if str(exc) == "incomplete":
                        continue
                    if str(exc) == "duplicate":
                        self.last[task.id] = event
                    else:
                        save(self.state, aid, task)
                except Exception:
                    save(self.state, aid, task)
                finally:
                    self.running = None

    def start(self):
        from dbvisual.core.events import register_dispatcher

        register_dispatcher(self.committed)

        def loop():
            while not self.stop.wait(5):
                try:
                    self.poll()
                except Exception:
                    continue

        self.thread = threading.Thread(
            target=loop, name="DBVisual local tasks", daemon=True
        )
        self.thread.start()

    def close(self):
        from dbvisual.core.events import unregister_dispatcher

        unregister_dispatcher(self.committed)
        self.stop.set()
        if self.token:
            self.token.cancel()
        if self.thread:
            self.thread.join(timeout=3)
