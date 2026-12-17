"""Workbook map, independent cases and native object preview."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

from nicegui import run, ui

from dbvisual.app import workbook_conversion as wc
from dbvisual.app.definitions import KIND_ROUTES
from dbvisual.app.sheet_service import resolve_saved_engine
from dbvisual.app.state import get_state
from dbvisual.app.workbook_formulas import Blocked
from dbvisual.core.excel import inspect_file
from dbvisual.core.rowstream import CancelToken
from dbvisual.i18n import t
from dbvisual.meta import objects


def button(record, book):
    if record.get("state") == "complete" and all(m["key"] for m in record["maps"]):
        ui.button(
            t("wc.title"), icon="account_tree", on_click=lambda: dialog(record, book)
        ).props("outline no-caps data-testid=workbook-open")


def fields(value):
    data = json.loads(value or "{}", parse_float=Decimal)
    if not isinstance(data, dict):
        raise ValueError("JSON")
    return data


async def dialog(record, book):
    state = get_state()
    store = state.store
    app_id = store.get_or_create_application(record["application"])
    previous = wc.find_conversion(store, app_id, record)
    cancel = CancelToken()
    serial = 0

    def stop():
        nonlocal serial
        serial += 1
        cancel.cancel()

    def fail(e):
        status.set_text(
            f"{t('x.failed')} · "
            + (
                str(e)[:150]
                if isinstance(e, (ValueError, KeyError))
                else type(e).__name__
            )
        )

    with (
        ui.dialog().props("persistent") as dlg,
        ui.card()
        .classes("w-[1150px] max-w-[96vw] gap-2")
        .props("data-testid=workbook-panel"),
    ):
        with ui.row().classes("w-full items-center"):
            ui.label(t("wc.title")).classes("text-xl font-semibold")
            ui.label(record["application"] + " · " + Path(record["path"]).name)
            ui.space()
            ui.button(icon="close", on_click=lambda: (stop(), dlg.close())).props(
                "flat round"
            )
        status = ui.label().props("role=status").classes("text-sm break-all")
        if book.macros:
            ui.label(t("x.macros")).props("role=alert").classes("font-semibold")
        with ui.expansion(t("wc.sheet"), icon="table_view").classes("w-full"):
            initial = next((s.name for s in book.sheets.values() if not s.hidden), next(iter(book.sheets)))
            with ui.tabs(value=initial).props(
                "dense no-caps align=left outside-arrows mobile-arrows data-testid=workbook-tabs"
            ).classes("w-full") as tabs:
                for s in book.sheets.values():
                    ui.tab(s.name, label=s.name + (" · " + t("x.hidden") if s.hidden else ""))
            navigator = ui.column().classes("w-full gap-1")
            with ui.row().classes("w-full"):
                sheet = ui.select(
                    list(book.sheets), value=initial, label=t("x.sheet"), with_input=True
                ).classes("w-56").bind_value(tabs)
                search = ui.input("A1").classes("w-40")
                protect = ui.select(
                    [
                        m["table"] + "." + f
                        for m in record["maps"]
                        for f in m["columns"].values()
                        if f not in m["key"]
                    ],
                    value=previous.get("protected", []),
                    label=t("wc.protect"),
                    multiple=True,
                ).classes("grow")
            available, defaults = wc.numeric_fields(record)
            axes = {}
            with ui.row().classes("w-full"):
                totals = (
                    ui.select(
                        list(available),
                        value=[
                            v
                            for v in previous.get("totals", defaults)
                            if v in available
                        ],
                        multiple=True,
                        with_input=True,
                        label=t("wc.totals"),
                    )
                    .props("dense use-chips data-testid=workbook-totals")
                    .classes("w-full")
                )
                for mapping in record["maps"]:
                    options = list(mapping["columns"].values())
                    table_name = mapping["table"]
                    initial = previous.get("axes", {}).get(table_name)
                    axes[table_name] = (
                        ui.select(
                            options,
                            value=initial
                            if initial in options
                            else next(iter(mapping["key"]), None),
                            label=f"{table_name} · X",
                        )
                        .props("dense")
                        .classes("w-56")
                    )
            with ui.row().classes("w-full"):
                formulas = (
                    ui.textarea(
                        t("wc.override"),
                        value=json.dumps(previous.get("overrides", {})),
                    )
                    .props("autogrow outlined dense")
                    .classes("grow")
                )
                units = (
                    ui.textarea(
                        t("wc.units"), value=json.dumps(previous.get("units", {}))
                    )
                    .props("autogrow outlined dense")
                    .classes("grow")
                )
            cells = ui.column().classes("w-full")
        with ui.row().classes("w-full items-center"):
            label = ui.input(t("wc.case"), value="1").classes("w-24")
            references = (
                ui.textarea(t("wc.reference"))
                .props("autogrow outlined dense")
                .classes("grow")
                .props("data-testid=workbook-ref")
            )
            absolute = ui.input(t("wc.abs"), value="0").classes("w-36")
            relative = ui.input(t("wc.rel"), value="0").classes("w-36")
            ui.button(t("wc.compare"), on_click=lambda: refresh()).props(
                "no-caps data-testid=workbook-compare"
            )
        output = ui.column().classes("w-full gap-2")
        view = {}

        def clear():
            stop()
            navigator.clear()
            output.clear()
            cells.clear()
            view.clear()

        for control in (
            protect,
            totals,
            *axes.values(),
            formulas,
            units,
            references,
            absolute,
            relative,
            label,
        ):
            control.on_value_change(clear)

        def grid():
            cells.clear()
            if "plan" not in view:
                return
            plan = view["plan"]
            ws = book.sheets[sheet.value]
            rows = []
            for a, c in ws.cells.items():
                key = ws.name + "!" + a
                link = plan.links.get(key, [])
                if (
                    search.value
                    and search.value.casefold() not in (" ".join([a, *link])).casefold()
                ):
                    continue
                rows.append(
                    {
                        "A1": a,
                        "Excel": c.display,
                        "fx": plan.calculation.formulas.get(key, ""),
                        "DBVisual": str(plan.calculation.get(key)),
                        "→": " · ".join(link),
                    }
                )
                if len(rows) >= 500:
                    break
            with cells:
                if rows:
                    ui.table(rows=rows, pagination=6).props("dense flat").classes(
                        "w-full"
                    )

        search.on_value_change(grid)
        sheet.on_value_change(grid)

        def compute(p, f, totals_now, axes_now, token):
            source = inspect_file(record["path"], token)
            if source.sha256 != book.sha256:
                raise ValueError(t("wc.stale"))
            c = store.get_connection(record["cid"])
            if not c or c.get("read_only"):
                raise ValueError("connection")
            engine, _ = resolve_saved_engine(c, state.secrets, refresh=True)
            return wc.review(
                store,
                app_id,
                engine,
                source,
                record,
                protected=p,
                overrides=f,
                totals=totals_now,
                axes=axes_now,
                cancel=token,
            )

        async def refresh():
            nonlocal cancel
            clear()
            ticket = serial
            cancel = CancelToken()
            status.set_text(t("wc.recalc"))
            try:
                p = list(protect.value)
                totals_now = list(totals.value)
                axes_now = {k: v.value for k, v in axes.items()}
                f = fields(formulas.value)
                case = label.value
                known = fields(references.value)
                units_now = fields(units.value)
                if any(
                    not isinstance(x, str) for x in [*units_now.values(), *f.values()]
                ):
                    raise ValueError("JSON")
                plan = await run.io_bound(compute, p, f, totals_now, axes_now, cancel)
                if ticket != serial:
                    return
                calc = plan.calculation
                view["plan"] = plan
                grid()
                navigator.clear()
                with navigator:
                    nodes = []
                    inputs = {name: set() for name in book.sheets}
                    users = {name: set() for name in book.sheets}
                    for key, dependencies in calc.dependencies.items():
                        dest = key.rsplit("!", 1)[0]
                        for address in dependencies:
                            source = address.rsplit("!", 1)[0]
                            if source != dest:
                                inputs[dest].add(source)
                                users[source].add(dest)
                    linked = {}
                    for item in book.sheets.values():
                        entries = [
                            dict(
                                id="m" + str(i),
                                label=m["region"]
                                + " → "
                                + m["table"]
                                + " · "
                                + ", ".join(m["key"]),
                            )
                            for i, m in enumerate(record["maps"])
                            if m["sheet"] == item.name
                        ]
                        for arrow, refs in (("← ", inputs[item.name]), ("→ ", users[item.name])):
                            for ref in sorted(refs):
                                key = "r" + str(len(linked))
                                linked[key] = ref
                                entries.append(dict(id=key, label=arrow + ref))
                        nodes.append(
                            dict(
                                id="s" + str(len(nodes)),
                                label=item.name
                                + (" · " + t("x.hidden") if item.hidden else "")
                                + f" · fx {sum(bool(v.formula) for v in item.cells.values())} · 📊 {len(item.charts)}",
                                children=entries,
                            )
                        )

                    def navigate(e):
                        if not e.value:
                            return
                        if e.value.startswith("s"):
                            sheet.value = list(book.sheets)[int(e.value[1:])]
                        elif e.value.startswith("m"):
                            sheet.value = record["maps"][int(e.value[1:])]["sheet"]
                        else:
                            sheet.value = linked[e.value]
                        search.value = ""

                    ui.tree(nodes, on_select=navigate).props(
                        "dense data-testid=workbook-tree"
                    ).expand()
                status.set_text(
                    f"SHA-256 {book.sha256[:12]} · {t('wc.case')} {case} · {calc.revision[:16]}"
                    + (" · " if book.warnings else "")
                    + ", ".join(book.warnings)
                )
                with output:
                    with ui.row().classes("items-center w-full"):
                        for name, (kind, _) in plan.definitions.items():
                            ui.badge(
                                name + " · " + plan.conflicts.get(name, "+"),
                                color="secondary",
                            )
                        ui.label(f"{t('m.title')} · {len(plan.measures)}")
                    omitted = [
                        k for k in calc.formulas if isinstance(calc.get(k), Blocked)
                    ]
                    if omitted:
                        ui.label(" · ".join(omitted[:60])).classes("text-negative")
                    if previous.get("sha256", record["sha256"]) != book.sha256:
                        ui.label(t("x.changes")).classes("text-warning")
                    table = ui.column().classes("w-full")
                    with ui.row().classes("w-full items-center"):
                        exclude = ui.select(
                            list(calc.formulas),
                            value=[
                                k
                                for k in previous.get("excluded", [])
                                if k in calc.formulas
                            ],
                            multiple=True,
                            label=t("wc.exclude"),
                            with_input=True,
                        ).classes("w-64")
                        approved = ui.select(
                            [
                                k
                                for k, v in plan.conflicts.items()
                                if v in ("source", "=")
                            ],
                            value=[],
                            multiple=True,
                            label=t("wc.replace"),
                        ).classes("w-64")
                        approved.set_visibility(bool(previous))
                        partial = ui.checkbox(t("wc.omit"))
                        ui.space()

                        def export():
                            ui.download(
                                json.dumps(
                                    matrix, ensure_ascii=False, indent=2
                                ).encode(),
                                "comparison.json",
                            )

                        ui.button(
                            t("m.export"), icon="download", on_click=export
                        ).props("outline no-caps")
                    matrix = []
                    write_panel = ui.column().classes("w-full gap-1")

                    def preview_outputs():
                        write_panel.clear()
                        skip = tuple(exclude.value)
                        try:
                            updates = wc.output_changes(plan, skip)
                        except ValueError as exc:
                            with write_panel:
                                ui.label(f"{t('wc.unresolved')} · {exc}").classes(
                                    "text-negative"
                                )
                            return
                        if not updates:
                            return

                        def apply_outputs(token):
                            source = inspect_file(record["path"], token)
                            if (
                                source.sha256 != book.sha256
                                or objects.items(store, app_id, "import").get(
                                    record["id"]
                                )
                                != record
                            ):
                                raise ValueError(t("wc.stale"))
                            c = store.get_connection(record["cid"])
                            if not c or c.get("read_only"):
                                raise ValueError("connection")
                            engine, _ = resolve_saved_engine(
                                c, state.secrets, refresh=True
                            )
                            return wc.write_outputs(engine, plan, skip, token)

                        async def update():
                            if (
                                ticket != serial
                                or tuple(exclude.value) != skip
                                or not confirm.value
                            ):
                                return
                            action.disable()
                            submit.disable()
                            try:
                                count = await run.io_bound(apply_outputs, cancel)
                                if ticket == serial:
                                    await refresh()
                                    ui.notify(f"{t('wc.sync')} · {count}")
                            except Exception as exc:
                                if ticket == serial:
                                    fail(exc)
                                    action.enable()
                                    submit.enable()

                        with write_panel:
                            ui.label(f"{t('wc.sync')} · {len(updates)}").classes(
                                "text-weight-bold"
                            )
                            ui.table(
                                rows=[
                                    {
                                        "A1": a,
                                        "→": table + " · " + str(pk) + " · " + field,
                                        str(t("wc.before")): str(old),
                                        str(t("wc.actual")): str(new),
                                    }
                                    for a, table, pk, field, old, new in updates
                                ],
                                pagination=4,
                            ).props("dense flat data-testid=workbook-diff").classes(
                                "w-full"
                            )
                            with ui.row().classes("items-center"):
                                confirm = ui.checkbox(t("wc.confirm")).props(
                                    "data-testid=workbook-authorize"
                                )
                                action = ui.button(t("wc.sync"), on_click=update).props(
                                    "no-caps data-testid=workbook-sync"
                                )
                                action.bind_enabled_from(confirm, "value")

                    def render():
                        preview_outputs()
                        partial.set_value(False)
                        partial.set_visibility(
                            bool(omitted or exclude.value or book.warnings)
                        )
                        matrix[:] = list(
                            calc.matrix(
                                known,
                                case=case,
                                units=units_now,
                                excluded=exclude.value,
                                absolute=absolute.value,
                                relative=relative.value,
                            )
                        )
                        table.clear()
                        with table:
                            rows = [
                                {
                                    str(t("wc." + k)): str(t("wc." + r[k]))
                                    if k == "status"
                                    else r[k]
                                    for k in (
                                        "address",
                                        "actual",
                                        "expected",
                                        "difference",
                                        "tolerance",
                                        "status",
                                        "unit",
                                        "formula",
                                        "cached",
                                    )
                                }
                                for r in matrix[:1000]
                            ]
                            if rows:
                                ui.table(rows=rows, pagination=6).classes(
                                    "w-full"
                                ).props("dense flat data-testid=workbook-matrix")

                    exclude.on_value_change(render)
                    render()

                    async def save():
                        submit.disable()
                        try:
                            latest = await run.io_bound(
                                compute, p, f, totals_now, axes_now, cancel
                            )
                            if ticket != serial:
                                return
                            if latest.calculation.revision != calc.revision:
                                raise ValueError(t("wc.stale"))
                            result = wc.save(
                                store,
                                app_id,
                                plan,
                                approved=approved.value,
                                partial=partial.value,
                                units=units_now,
                                excluded=exclude.value,
                            )
                            status.set_text(t("wc.saved"))
                            with output:
                                with (
                                    ui.row()
                                    .classes("items-center")
                                    .props("data-testid=workbook-saved")
                                ):
                                    for name, entry in result["definitions"].items():
                                        d = store.get_definition(entry["id"])
                                        if d and d["app_id"] == app_id:
                                            ui.link(
                                                d["name"],
                                                KIND_ROUTES[d["kind"]]
                                                + "/"
                                                + str(d["id"]),
                                            )

                                    choices = [
                                        k
                                        for k in plan.measures
                                        if k in result["measures"]
                                    ]
                                    metric = (
                                        ui.select(
                                            choices,
                                            value=next(iter(choices), None),
                                            label=t("m.title"),
                                            clearable=True,
                                        )
                                        .classes("w-60")
                                        .props("dense data-testid=workbook-metric")
                                    )
                                    metric.set_visibility(bool(choices))

                                    def draft():
                                        from dbvisual.app.notebook_store import (
                                            create_notebook,
                                            free_name,
                                        )

                                        name = next(
                                            k
                                            for k in result["definitions"]
                                            if k.endswith(" · Sheet")
                                        )
                                        if metric.value:
                                            name = (
                                                available[metric.value][0] + " · Sheet"
                                            )
                                        binding = {
                                            "kind": "sheet",
                                            "definition_id": result["definitions"][
                                                name
                                            ]["id"],
                                        }
                                        code = 'rows = dbv.read("all")\ndbv.publish("Rows", rows, source=rows)'
                                        if metric.value:
                                            mid = result["measures"][metric.value]
                                            code += f'\ntotal = dbv.measure("{mid}", "all")\ndbv.publish_scalar("Total", total["value"], source=rows)'
                                        created = create_notebook(
                                            free_name("Excel " + result["id"][:8]),
                                            binding,
                                            code=code,
                                        )
                                        ui.notify(created)

                                    ui.button(t("wc.draft"), on_click=draft).props(
                                        "outline no-caps data-testid=workbook-draft"
                                    )
                        except Exception as e:
                            fail(e)
                            submit.enable()

                    submit = ui.button(t("wc.save"), icon="save", on_click=save).props(
                        "no-caps data-testid=workbook-save"
                    )
            except Exception as e:
                fail(e)

    dlg.open()
    await refresh()
