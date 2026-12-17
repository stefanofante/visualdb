"""Visual local rule editor. Enabling always requires a fresh dry run."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from nicegui import run, ui

from dbvisual.app import automation as service
from dbvisual.app.components.measures import catalog
from dbvisual.core.rowstream import CancelToken
from dbvisual.i18n import t
from dbvisual.meta import objects


def actions(state, aid):
    ui.button(
        t("auto.title"), icon="schedule", on_click=lambda: editor(state, aid)
    ).props("outline no-caps data-testid=auto-open")


def editor(state, aid):
    store = state.store
    defs = {
        r["id"]: r
        for r in store.list_definitions(aid)
        if r["kind"] in ("report", "sheet")
    }
    if not defs:
        ui.notify(t("m.need"))
        return
    watchable = {
        r["id"]: r["name"]
        for r in store.list_definitions(aid)
        if r["kind"] in ("form", "sheet", "master_detail")
    }
    imports = {
        k: Path(r["path"]).name
        for k, r in objects.items(store, aid, "import").items()
        if r["state"] == "complete"
        and all(m["mode"] != "create" and m["key"] for m in r["maps"])
    }
    comparisons = {
        k: v["app"] + " · " + k[:8]
        for k, v in objects.items(store, aid, "comparison").items()
    }
    token = CancelToken()
    serial = 0
    with (
        ui.dialog().props("persistent") as dlg,
        ui.card()
        .classes("w-[1000px] max-w-[96vw] gap-2")
        .props("data-testid=auto-panel"),
    ):

        def stop():
            nonlocal serial
            serial += 1
            token.cancel()
            runner = getattr(state, "tasks", None)
            if runner and runner.running == task.id and runner.token:
                runner.token.cancel()

        with ui.row().classes("w-full items-center"):
            ui.label(t("auto.title")).classes("text-xl")
            ui.space()
            ui.button(t("m.error"), on_click=stop).props("flat")
            ui.button(icon="close", on_click=lambda: (stop(), dlg.close())).props(
                "flat round"
            )
        ui.label(t("auto.help")).classes("text-xs")
        saved = ui.column().classes("w-full")
        panel = ui.column().classes("w-full gap-2")

        def display(current=None):
            nonlocal task, serial
            serial += 1
            task = current or service.Task(name="1", source=next(iter(defs)))
            saved.clear()
            panel.clear()
            with saved, ui.row().classes("items-center"):
                old = service.tasks(store, aid)
                ui.button(icon="add", on_click=lambda: display()).props("flat")
                if old:
                    ui.select(
                        {k: r.name for k, r in old.items()},
                        value=task.id if task.id in old else None,
                        on_change=lambda e: display(old[e.value]),
                    ).classes("w-64")
                if task.enabled:
                    ui.label(t("auto.active")).classes("text-positive")
                    ui.button(
                        t("auto.pause"),
                        on_click=lambda: display(service.save(state, aid, task)),
                    ).props("outline no-caps")
                if task.trigger == "daily":
                    ui.label(str(service.schedule(task, datetime.now(timezone.utc))[1]))
            with panel:
                with ui.row().classes("items-center w-full"):
                    name = ui.input(t("designer.label"), value=task.name).classes(
                        "w-32"
                    )
                    trigger = ui.select(
                        {
                            key: t("auto." + key)
                            for key in ("manual", "daily", "file", "commit")
                        },
                        label=t("auto.when"),
                        value=task.trigger,
                    ).classes("w-44")
                    source = ui.select(
                        {k: r["name"] for k, r in defs.items()},
                        value=task.source if task.source in defs else None,
                        label=t("m.source"),
                    ).classes("w-60")
                    watch = (
                        ui.select(
                            watchable,
                            value=task.watch
                            if task.watch in watchable
                            else task.source
                            if task.source in watchable
                            else None,
                            label=t("auto.watch"),
                        )
                        .classes("w-64")
                        .bind_visibility_from(
                            trigger, "value", backward=lambda v: v == "commit"
                        )
                    )
                    mapping = ui.select(
                        imports,
                        value=task.mapping if task.mapping in imports else None,
                        clearable=True,
                        label=t("x.mappings"),
                    ).classes("w-52")
                with (
                    ui.row()
                    .classes("items-center")
                    .bind_visibility_from(
                        trigger, "value", backward=lambda v: v == "daily"
                    )
                ):
                    hour = ui.number("HH", value=task.hour, min=0, max=23).classes(
                        "w-20"
                    )
                    minute = ui.number("MM", value=task.minute, min=0, max=59).classes(
                        "w-20"
                    )
                    zone = ui.input("UTC / IANA", value=task.zone)
                    missed = ui.checkbox(t("auto.missed"), value=task.catch_up)

                def metrics():
                    return (
                        {
                            k: m.name
                            for k, m in catalog(store, defs[source.value]).items()
                        }
                        if source.value
                        else {}
                    )

                with ui.row().classes("items-center w-full"):
                    ui.label(t("auto.if")).classes("text-lg")
                    required = ui.input(t("auto.required"), value=task.required)
                    options = metrics()
                    metric = ui.select(
                        options,
                        value=task.metric if task.metric in options else None,
                        clearable=True,
                        label=t("m.title"),
                    ).classes("w-52")
                    source.on_value_change(
                        lambda: metric.set_options(metrics(), value=None)
                    )
                    op = ui.select(["<", "=", ">"], value=task.operator).classes("w-20")
                    threshold = ui.input(
                        t("auto.alert"), value=str(task.threshold)
                    ).classes("w-40")
                with ui.row().classes("items-center w-full"):
                    ui.label(t("auto.then")).classes("text-lg")
                    comparison = ui.select(
                        comparisons,
                        clearable=True,
                        value=task.comparison
                        if task.comparison in comparisons
                        else None,
                        label=t("rc.title"),
                    ).classes("w-52")
                    export = ui.input(t("auto.output"), value=task.export).classes(
                        "grow"
                    )
                result = ui.column().classes("w-full")

                def reset():
                    nonlocal serial
                    serial += 1
                    result.clear()

                for w in (
                    name,
                    trigger,
                    source,
                    watch,
                    mapping,
                    hour,
                    minute,
                    zone,
                    missed,
                    required,
                    metric,
                    op,
                    threshold,
                    comparison,
                    export,
                ):
                    w.on_value_change(reset)

                def draft():
                    return service.Task(
                        id=task.id,
                        revision=task.revision,
                        name=name.value.strip(),
                        trigger=trigger.value,
                        source=source.value,
                        watch=watch.value if trigger.value == "commit" else None,
                        mapping=mapping.value or "",
                        hour=hour.value,
                        minute=minute.value,
                        zone=zone.value,
                        catch_up=missed.value,
                        required=required.value,
                        metric=metric.value or "",
                        operator=op.value,
                        threshold=threshold.value,
                        comparison=comparison.value or "",
                        export=export.value.strip(),
                    )

                async def test():
                    nonlocal token
                    reset()
                    ticket = serial
                    token = CancelToken()
                    try:
                        d = draft()
                        review = await run.io_bound(
                            service.run_task, state, aid, d, token=token
                        )
                        if ticket != serial:
                            return
                        with result:
                            ui.label(
                                f"{t('wc.case')} · {review['rows']} → {review['count']} · {review.get('value', '')} · {review['export']}"
                            ).props("data-testid=auto-preview")

                            async def enable():
                                try:
                                    approved = await run.io_bound(
                                        service.save,
                                        state,
                                        aid,
                                        d,
                                        enable=True,
                                        approval=review["approval"],
                                    )
                                    display(approved)
                                except Exception:
                                    ui.notify(t("auto.review"), type="negative")

                            ui.button(t("auto.enable"), on_click=enable).props(
                                "outline no-caps data-testid=auto-enable"
                            )
                    except Exception:
                        ui.notify(t("auto.review"), type="negative")

                async def now():
                    nonlocal token
                    if draft().model_dump(
                        exclude={"approval", "enabled"}
                    ) != task.model_dump(exclude={"approval", "enabled"}):
                        return
                    token = CancelToken()
                    start.disable()
                    ticket = serial
                    try:
                        record = await run.io_bound(
                            service.run_task, state, aid, task, dry=False, token=token
                        )
                        if ticket != serial:
                            return
                        with result:
                            ui.label(
                                f"{record['count']} · {record.get('value', '')} · {record['export']}"
                            ).props("data-testid=auto-done")
                            if record.get("alert"):
                                ui.label(t("auto.alert")).classes("text-negative")
                    except Exception:
                        ui.notify(t("auto.review"), type="negative")
                    finally:
                        start.enable()

                with ui.row():
                    ui.button(t("auto.test"), on_click=test).props(
                        "no-caps data-testid=auto-test"
                    )
                    start = ui.button(t("auto.run"), on_click=now).props(
                        "outline no-caps data-testid=auto-run"
                    )
                    start.set_enabled(task.enabled)
                    ui.button(
                        t("common.save"),
                        on_click=lambda: display(service.save(state, aid, draft())),
                    ).props("flat no-caps")
                records = [
                    v
                    for v in service.history(store, aid).values()
                    if v["task"] == task.id
                ]
                for entry in records:
                    if entry["phase"] not in service.UNCERTAIN:
                        continue
                    with (
                        ui.column()
                        .classes("w-full border rounded p-3")
                        .props("data-testid=auto-interrupted")
                    ):
                        ui.label(t("auto.interrupted")).classes("text-warning")
                        ui.label(
                            f"{entry['time']} · {entry['phase']} · {entry['delivery'][:12]}"
                        )
                        if not task.enabled:
                            inspected = ui.checkbox(t("auto.checked"))

                            def retire(record, rule):
                                try:
                                    service.acknowledge(store, aid, rule, record)
                                except Exception:
                                    ui.notify(t("auto.review"), type="negative")
                                    return
                                display(rule)

                            ui.button(
                                t("auto.retire"),
                                on_click=lambda record=entry, rule=task: retire(
                                    record, rule
                                ),
                            ).props(
                                "outline no-caps data-testid=auto-retire"
                            ).bind_enabled_from(inspected, "value")
                if records:
                    ui.table(
                        rows=[
                            {
                                k: v.get(k, "")
                                for k in ("time", "phase", "count", "alert", "error")
                            }
                            for v in sorted(
                                records, key=lambda r: r["time"], reverse=True
                            )
                        ],
                        pagination=4,
                    ).props("dense flat").classes("w-full")

        task = None
        display()
    dlg.open()
