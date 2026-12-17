"""One searchable editor and result inspector for the current authorized rows."""

from __future__ import annotations

import json
import re
from collections import defaultdict

from nicegui import run, ui

from dbvisual.app import measures as ms
from dbvisual.app.identity import get_identity
from dbvisual.app.state import get_state
from dbvisual.i18n import t
from dbvisual.meta import objects


def source_id(store, definition):
    spec = json.loads(definition["queryspec_json"])
    connection = store.get_connection(spec["connection_id"])
    if not connection:
        raise ValueError("connection")
    query = spec.get("spec") or {}
    table = query.get("main_table")
    return objects.digest(
        [
            connection["resource_id"],
            spec["connection_id"],
            table or [definition["id"], objects.digest(spec)],
            bool(spec.get("rls")),
        ]
    )


def catalog(store, d):
    return ms.all_measures(store, d["app_id"], source_id(store, d))


def applications_button(state, app_id):
    async def choose():
        sources = {
            d["id"]: d
            for d in state.store.list_definitions(app_id)
            if d["kind"] in {"sheet", "report"}
        }
        if not sources:
            ui.notify(t("m.need"))
            return
        from dbvisual.app.notebook_runtime import open_saved_source
        from dbvisual.core.rowstream import CancelToken

        with ui.dialog() as dialog, ui.card().classes("w-96"):
            ui.label(t("m.title")).classes("text-h6")
            picker = ui.select(
                {k: v["name"] for k, v in sources.items()},
                with_input=True,
                label=t("m.source"),
                value=next(iter(sources)),
            ).classes("w-full")
            cancel = CancelToken()

            async def load():
                button.disable()
                d = sources[picker.value]

                def read():
                    source = open_saved_source(
                        state, dict(definition_id=d["id"], kind=d["kind"])
                    )
                    return source.load(cancel), source.key_fields

                try:
                    loaded, keys = await run.io_bound(read)
                    if dialog.value and picker.value == d["id"]:
                        dialog.close()
                        inspector(state, d, loaded.rows, keys, partial=loaded.truncated)
                except Exception:
                    ui.notify(t("m.msg"), type="negative")
                finally:
                    button.enable()

            button = ui.button(t("m.title"), icon="functions", on_click=load)
            dialog.on("hide", cancel.cancel)
        dialog.open()

    ui.button(t("m.title"), icon="functions", on_click=choose).props(
        "flat dense no-caps data-testid=app-measures"
    )


def editor_button(
    d,
    read,
    keys,
    *,
    host=None,
    blocked=lambda: False,
    preview=lambda: False,
    partial=lambda: False,
    context=lambda: "",
):
    async def show():
        import inspect

        if blocked():
            return
        session = host.session if host else None
        try:
            if session and session.snapshot:
                rev = session.revision_for()
                inspector(
                    get_state(),
                    d,
                    rev.rows,
                    keys(),
                    partial=rev.truncated,
                    preview=rev.preview,
                    scope=rev.describe(),
                )
                return
            rows = read()
            if inspect.isawaitable(rows):
                rows = await rows
            if rows is not None and not blocked():
                scope = str(t("m.scope"))
                parts = [scope, context()]
                if host:
                    state = host.source.view_state()
                    if getattr(state, "search", None):
                        parts.append(state.search)
                    if getattr(state, "column_filters", None):
                        parts.append(
                            json.dumps(
                                state.column_filters, ensure_ascii=False, default=str
                            )
                        )
                    params = getattr(host.source, "params", None)
                    if isinstance(params, dict) and params:
                        parts.append(
                            json.dumps(params, ensure_ascii=False, default=str)
                        )
                scope = " · ".join(filter(None, parts))
                inspector(
                    get_state(),
                    d,
                    rows,
                    keys(),
                    partial=partial(),
                    preview=preview(),
                    scope=scope,
                )
        except (ValueError, LookupError):
            ui.notify(t("m.msg"), type="negative")

    ui.button(t("m.title"), icon="functions", on_click=show).props(
        "outline dense no-caps data-testid=editor-measures"
    )


def inspector(state, d, rows, keys, *, partial=False, preview=False, scope=""):
    app_id = d["app_id"]
    store = state.store
    source = source_id(store, d)
    identity = get_identity()
    book = catalog(store, d)
    rows = [dict(r) for r in rows]
    fields = [f for f in (rows[0] if rows else []) if not f.startswith("__")]
    if not fields:
        ui.notify(t("m.need"))
        return
    original = None
    sequence = 0
    data = json.loads(d["queryspec_json"])
    formulas = dict(data.get("formulas", {}))
    for analysis in data.get("analyses", []):
        for f in analysis.get("formulas", []):
            if "expression" in f:
                formulas[f["name"]] = f["expression"]

    def current():
        obj = store.get_definition(d["id"])
        return (
            identity == get_identity()
            and obj
            and obj["queryspec_json"] == d["queryspec_json"]
            and source_id(store, obj) == source
        )

    with (
        ui.dialog() as dialog,
        ui.card()
        .classes("w-[960px] max-w-[96vw] gap-2")
        .props("data-testid=measure-panel"),
    ):
        with ui.row().classes("w-full items-center"):
            ui.label(t("m.title")).classes("text-xl font-semibold")
            ui.label(d["name"]).classes("font-medium")
            ui.space()
            ui.button(icon="close", on_click=dialog.close).props("flat round").tooltip(
                t("common.cancel")
            )
        with ui.row().classes("w-full items-center"):
            existing = (
                ui.select(
                    {k: m.name for k, m in book.items()},
                    label=t("m.use"),
                    with_input=True,
                )
                .classes("min-w-48 grow")
                .props("outlined dense")
            )
            ui.button(t("m.new"), on_click=lambda: fill(None)).props("flat no-caps")
            group = (
                ui.select(fields, label=t("m.groupby"), clearable=True, with_input=True)
                .classes("w-48")
                .props("dense outlined")
            )
        with ui.row().classes("w-full"):
            name = (
                ui.input(t("m.name"))
                .classes("grow")
                .props("dense outlined data-testid=measure-name")
            )
            level = (
                ui.select(
                    {"row": t("m.row"), "group": t("m.group")},
                    value="row",
                    label=t("m.level"),
                )
                .classes("w-44")
                .props("dense outlined")
            )
            unit = ui.input(t("m.unit")).classes("w-28").props("dense outlined")
            digits = (
                ui.number(t("m.digits"), value=2, min=0, max=28, step=1)
                .classes("w-36")
                .props("dense outlined")
            )
        with ui.row().classes("w-full items-center"):
            expr = (
                ui.input(t("m.expr"), placeholder="100 * sum(a) / sum(b)")
                .classes("grow font-mono")
                .props("outlined dense data-testid=measure-expression")
            )
            options = [*fields, *(m.name for m in book.values())]
            field = (
                ui.select(
                    list(dict.fromkeys(options)), with_input=True, label=t("m.insert")
                )
                .classes("w-60")
                .props("dense")
            )

            def insert(e):
                if e.value:
                    expr.value = (expr.value or "") + re.sub(r"\W", "_", e.value)
                    field.value = None

            field.on_value_change(insert)
        with ui.row().classes("w-full items-center"):
            agg = (
                ui.select(
                    ["sum", "avg", "min", "max", "count"],
                    value="sum",
                    label=t("form_layout.aggregation_b9ba03"),
                )
                .props("dense")
                .classes("w-32")
            )
            missing = (
                ui.select(
                    {"exclude": t("m.exclude"), "error": t("m.error"), "zero": "0"},
                    value="exclude",
                    label=t("m.missing"),
                )
                .classes("w-44")
                .props("dense")
            )
            desc = ui.input(t("m.desc")).props("dense").classes("grow")
            if formulas:

                def promote(e):
                    if e.value:
                        name.value = e.value
                        expr.value = formulas[e.value]

                ui.select(list(formulas), label=t("m.source"), on_change=promote).props(
                    "dense"
                ).classes("w-44")
        impact = ui.label().classes("text-sm")

        def fill(m):
            nonlocal original
            original = m
            existing.value = m.id if m else None
            for control, attr, default in [
                (name, "name", ""),
                (level, "level", "row"),
                (expr, "expression", ""),
                (unit, "unit", ""),
                (digits, "digits", 2),
                (agg, "aggregation", "sum"),
                (missing, "missing", "exclude"),
                (desc, "description", ""),
            ]:
                control.value = getattr(m, attr, default)
            used = [book[k].name for k in ms.dependents(book, m.id)] if m else []
            if m:
                for key in ms.dependents(book, m.id) | {m.id}:
                    used.extend(ms.consumers(store, app_id, key))
                used.extend(
                    x["name"]
                    for x in store.list_definitions(app_id)
                    if m.id in x["queryspec_json"]
                )
            impact.set_text(
                (
                    f"{m.id} · r{m.revision} · "
                    + str(t("m.affected"))
                    + " "
                    + (", ".join(used) or "—")
                )
                if m
                else ""
            )
            delete.set_visibility(bool(m))
            output.clear()

        def candidate():
            tree = expr.value.strip()
            attributes = dict(
                name=name.value.strip(),
                description=desc.value,
                expression=tree,
                unit=unit.value,
                level=level.value,
                aggregation=agg.value,
                digits=int(digits.value),
                missing=missing.value,
                source=source,
                operands=ms.bind(tree, fields, book, original),
            )
            if original:
                attributes = {**original.model_dump(), **attributes}
            return ms.Measure(**attributes)

        def readings(m, group_by):
            test = {**book, m.id: m}

            def calculate(part):
                return ms.evaluate(
                    test,
                    m.id,
                    part,
                    keys=keys,
                    scope=scope,
                    partial=partial,
                    preview=preview,
                )

            total = calculate(rows)
            groups = defaultdict(list)
            if group_by:
                for r in rows:
                    groups[(type(r[group_by]), r[group_by])].append(r)
            return total, [(str(k[1]), calculate(v)) for k, v in groups.items()]

        async def submit(action):
            nonlocal sequence
            sequence += 1
            ticket = sequence
            output.clear()
            try:
                if not current():
                    raise ValueError("revision")
                m = original if action == "delete" else candidate()
                grouping = group.value
                if action == "delete":
                    if not m or any(
                        m.id in x["queryspec_json"]
                        for x in store.list_definitions(app_id)
                    ):
                        raise ValueError("dependency")
                    from dbvisual.app.components.common import confirm

                    if not await confirm(str(t("m.drop")), m.name, str(t("m.drop"))):
                        return
                    ms.save(store, app_id, m, fields, remove=True)
                    dialog.close()
                    return
                result, groups = await run.io_bound(readings, m, grouping)
                if sequence != ticket or not dialog.value:
                    return
                if (
                    not current()
                    or grouping != group.value
                    or candidate().model_dump(exclude={"id"})
                    != m.model_dump(exclude={"id"})
                ):
                    raise ValueError("revision")
                if not ms.current_revisions(result, catalog(store, d)):
                    raise ValueError("revision")
                if action == "save":
                    m = ms.save(store, app_id, m, fields)
                    book[m.id] = m
                    existing.set_options(
                        {k: v.name for k, v in book.items()}, value=m.id
                    )
                    field.set_options(
                        list(dict.fromkeys([*fields, *(v.name for v in book.values())]))
                    )
                    fill(m)
                    result, groups = await run.io_bound(readings, m, grouping)
                    if (
                        sequence != ticket
                        or not dialog.value
                        or not current()
                        or not ms.current_revisions(result, catalog(store, d))
                    ):
                        return
                with output:
                    with ui.row().classes("items-center w-full"):
                        ui.label(
                            f"{m.name}   {m.display(result.value)} {m.unit}"
                        ).classes("text-xl font-semibold").props(
                            "data-testid=measure-value"
                        )
                        ui.label(
                            f"{t('m.valid')} {len(result.included)}/{len(rows)} · r{m.revision} · {result.source_revision[:10]}"
                        )
                        if result.reason:
                            ui.label(
                                t("m.denominator")
                                if result.reason == "denominator"
                                else result.reason
                            )
                        if partial:
                            ui.label(t("m.partial")).classes("text-warning")
                        if preview:
                            ui.label(t("m.draft")).classes("text-warning")
                    if scope:
                        ui.label(scope).classes("text-sm")
                    for label, r in groups[:50]:
                        reason = (
                            t("m.denominator")
                            if r.reason == "denominator"
                            else r.reason
                        )
                        ui.label(
                            f"{grouping} · {label}  {m.display(r.value)} {m.unit} {reason}"
                        )

                    def export():
                        try:
                            valid = (
                                sequence == ticket
                                and current()
                                and group.value == grouping
                                and candidate().model_dump(exclude={"id"})
                                == m.model_dump(exclude={"id"})
                                and ms.current_revisions(result, catalog(store, d))
                            )
                        except (ValueError, TypeError, LookupError):
                            valid = False
                        if not valid:
                            ui.notify(t("workspace.stale"), type="negative")
                            return
                        payload = [
                            json.loads(result.export()),
                            *[[k, json.loads(r.export())] for k, r in groups],
                        ]
                        ui.download(
                            json.dumps(payload, ensure_ascii=False).encode(),
                            "measure.json",
                        )

                    ui.button(t("m.export"), icon="download", on_click=export).props(
                        "flat dense no-caps"
                    )
                    labels = {
                        "key": t("m.key"),
                        "inputs": t("m.inputs"),
                        "value": t("m.value"),
                        "state": t("m.state"),
                    }
                    inputs = ms.input_fields(book, m)
                    samples = [
                        {
                            "key": " · ".join(map(str, k)) if keys else str(k[0] + 1),
                            "value": m.display(v),
                            "state": reason or "✓",
                            "inputs": " · ".join(
                                f"{f} = {r.get(f)}" for f in fields if f in inputs
                            ),
                        }
                        for r, (k, v, reason) in zip(rows[:20], result.details)
                    ]
                    ui.table(
                        columns=[
                            dict(name=k, field=k, label=label, align="left")
                            for k, label in labels.items()
                        ],
                        rows=samples,
                        row_key="key",
                        pagination=5,
                    ).props("dense flat").classes("w-full")
            except (ValueError, TypeError, ArithmeticError, LookupError) as e:
                with output:
                    ui.label(
                        str(t("m.msg")) + " · " + str(e).splitlines()[0][:130]
                    ).classes("text-negative")

        with ui.row().classes("w-full"):
            ui.button(t("m.preview"), on_click=lambda: submit("preview")).props(
                "outline no-caps data-testid=measure-preview"
            )
            ui.button(t("m.save"), icon="save", on_click=lambda: submit("save")).props(
                "no-caps data-testid=measure-save"
            )
            delete = ui.button(t("m.drop"), on_click=lambda: submit("delete")).props(
                "flat color=negative no-caps"
            )
            delete.set_visibility(False)
        output = ui.column().classes("w-full gap-1")
        existing.on_value_change(lambda e: fill(book.get(e.value)))
    dialog.open()
