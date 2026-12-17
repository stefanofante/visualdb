"""Local workbook import wizard shared by Home and Database."""

from __future__ import annotations

import re
from pathlib import Path

from nicegui import run, ui

from dbvisual.app.excel_import import (
    DestinationConflict,
    Mapping,
    apply,
    changed_headers,
    prepare,
    relationships,
    review,
)
from dbvisual.app.sheet_service import resolve_saved_engine
from dbvisual.app.state import get_state
from dbvisual.core.excel import inspect_file, rectangle
from dbvisual.core.rowstream import CancelToken
from dbvisual.i18n import t
from dbvisual.meta import objects


def button(cid=None, refresh=lambda: None):
    ui.button(
        t("x.title") + " · CSV",
        icon="table_view",
        on_click=lambda: dialog(cid, refresh),
    ).props("outline no-caps data-testid=excel-import")


def dialog(cid, refresh):
    state = get_state()
    store = state.store

    def targets():
        return {
            c["id"]: c.get("alias") or c["name"]
            for c in store.list_connections()
            if not c.get("read_only")
        }

    def saved_imports():
        return {
            k: v
            for a in store.list_applications()
            for k, v in objects.items(store, a["id"], "import").items()
        }

    targets_now = targets()
    saved = saved_imports()
    mappings = []
    current = {}
    generation = 0
    cancel = CancelToken()

    def invalidate():
        nonlocal generation
        generation += 1
        cancel.cancel()
        check.clear()

    def stop():
        invalidate()
        progress.set_value(0)
        status.set_text("")

    def fail(e):
        text = (
            str(e).splitlines()[0][:130]
            if isinstance(e, (ValueError, KeyError)) and str(e)
            else type(e).__name__
        )
        message = (
            t("x.capacity") if isinstance(e, DestinationConflict) else t("x.failed")
        )
        status.set_text(f"{message} · {text}")

    with (
        ui.dialog().props("persistent") as dlg,
        ui.card()
        .classes("w-[1100px] max-w-[96vw] gap-2")
        .props("data-testid=excel-panel"),
    ):
        with ui.row().classes("w-full items-center"):
            ui.label(t("x.title")).classes("text-xl font-semibold")
            ui.space()
            ui.button(icon="close", on_click=lambda: (stop(), dlg.close())).props(
                "flat round"
            ).tooltip(t("common.cancel"))
        with ui.row().classes("w-full items-center"):
            path = ui.input(t("x.path")).props("dense outlined").classes("grow")

            async def browse():
                from dbvisual.app.components.database_picker import choose_database_file

                chosen = await choose_database_file("excel", path.value)
                if chosen:
                    path.value = chosen

            ui.button(icon="folder_open", on_click=browse).props("flat").tooltip(
                t("x.path")
            )
            target = (
                ui.select(
                    targets_now,
                    value=cid or next(iter(targets_now), None),
                    label=t("x.target"),
                    with_input=True,
                )
                .classes("w-56")
                .props("outlined dense")
            )

            def create():
                from dbvisual.app.pages.connections import _create_database_dialog

                def fresh():
                    now = targets()
                    new = next((k for k in now if k not in target.options), None)
                    target.set_options(now, value=new)
                    refresh()

                _create_database_dialog(fresh)

            ui.button(
                t("connections.create_database_f66ad9"), icon="add", on_click=create
            ).props("flat dense no-caps")
        with ui.row().classes("w-full items-center"):
            owner = (
                ui.input(t("applications.applications_76c74b"), value="Excel")
                .classes("w-44")
                .props("dense")
            )
            if saved:

                def recall(e):
                    record = saved[e.value]
                    path.value = record["path"]
                    if record["cid"] in target.options:
                        target.value = record["cid"]
                    owner.value = record["application"]
                    current["saved"] = record
                    if record["state"] != "complete":
                        status.set_text(t("x.recovery"))

                ui.select(
                    {
                        k: f"{v['application']} · {Path(v['path']).name} · {v['revision']}"
                        for k, v in saved.items()
                    },
                    label=t("x.mappings"),
                    on_change=recall,
                    with_input=True,
                ).classes("w-72").props("dense")
            ui.button(t("x.read"), icon="search", on_click=lambda: inspect()).props(
                "no-caps data-testid=excel-inspect"
            )
            ui.button(t("m.error"), on_click=stop).props("flat no-caps")
            progress = ui.linear_progress(value=0, show_value=False).classes("w-32")
        status = ui.label().props("role=status").classes("text-sm break-all")
        content = ui.column().classes("w-full gap-2")
        check = ui.column().classes("w-full gap-2")

        def clear():
            invalidate()
            content.clear()
            progress.set_value(0)
            status.set_text("")
            current.pop("book", None)
            if "saved" in current and (
                current["saved"]["path"] != path.value
                or current["saved"]["cid"] != target.value
            ):
                current.pop("saved")
            mappings.clear()

        path.on_value_change(clear)
        target.on_value_change(clear)
        owner.on_value_change(invalidate)

        def connection():
            c = store.get_connection(target.value)
            if not c or c.get("read_only"):
                raise ValueError("connection")
            return c

        async def inspect():
            nonlocal cancel
            clear()
            cancel = CancelToken()
            ticket = generation
            try:
                c = connection()
                selected = Path(path.value).expanduser().resolve()
                book = await run.io_bound(inspect_file, selected, cancel)
                if ticket != generation or not dlg.value:
                    return
                current.update(
                    book=book, path=selected, cid=c["id"], resource=c["resource_id"]
                )
                current["info"] = " · ".join(
                    [
                        selected.name,
                        str(book.calendar or "CSV UTF-8"),
                        f"SHA-256 {book.sha256[:14]}",
                        *book.warnings[:6],
                    ]
                )
                status.set_text(current["info"])
                with content:
                    if book.macros:
                        ui.label(t("x.macros")).props("role=alert").classes("font-semibold")
                    ui.label(
                        " · ".join(
                            f"{n} ({len(ws.cells)})" for n, ws in book.sheets.items()
                        )[:260]
                    )
                    if book.names:
                        ui.label(
                            " · ".join(
                                f"{key} → {location}"
                                for key, location in book.names.items()
                            )[:280]
                        )
                    names = {
                        n: n + (" · " + str(t("x.hidden")) if ws.hidden else "")
                        for n, ws in book.sheets.items()
                    }
                    initial = next((n for n, ws in book.sheets.items() if not ws.hidden), next(iter(names)))
                    with ui.row().classes("w-full items-center"):
                        tabs = (
                            ui.select(
                                names,
                                value=initial,
                                label=t("x.sheet"),
                                with_input=True,
                            )
                            .classes("w-52")
                            .props("outlined dense")
                        )
                        region = (
                            ui.input(t("x.region"))
                            .classes("w-60")
                            .props("outlined dense")
                        )
                        table = (
                            ui.input(t("schema.new_table_name_088ad7"))
                            .classes("w-48")
                            .props("outlined dense")
                        )
                        ui.button(t("x.add"), icon="add", on_click=lambda: add()).props(
                            "outline no-caps data-testid=excel-add"
                        )
                    details = ui.column().classes("gap-1 w-full")
                    cards = ui.column().classes("gap-1 w-full")

                    def show():
                        s = book.sheets[tabs.value]
                        details.clear()
                        ranges = list(s.regions())
                        if ranges:
                            c1, r1, c2, r2 = rectangle(ranges[0])
                            for merged in s.merged:
                                a, b, x, y = rectangle(merged)
                                if b == r1 and x > a and y + 1 < r2:
                                    from openpyxl.utils import get_column_letter

                                    ranges[0] = (
                                        f"{get_column_letter(c1)}{y + 1}:{get_column_letter(c2)}{r2}"
                                    )
                        region.value = next(iter(ranges), "")
                        table.value = re.sub(r"\W+", "_", tabs.value)
                        with details:
                            with ui.row().classes("items-center"):
                                for ref in ranges[:12]:
                                    ui.button(
                                        ref, on_click=lambda v=ref: region.set_value(v)
                                    ).props("flat dense")
                                ui.label(
                                    f"fx {sum(bool(v.formula) for v in s.cells.values())} · {len(s.charts)} 📊 · "
                                    + ", ".join([*s.tables, *s.merged][:8])
                                )
                            ui.label(
                                " · ".join(
                                    f"{a} {v.display}"
                                    for a, v in list(s.cells.items())[:12]
                                )
                            ).classes("text-sm")

                    links = {}

                    async def choose_links():
                        nonlocal cancel
                        invalidate()
                        ticket = generation
                        cancel = token = CancelToken()
                        try:
                            choices = [f() for f in mappings]
                            items = await run.io_bound(
                                lambda: list(
                                    relationships(book, choices, c["dialect"], token)
                                )
                            )
                            if ticket != generation or not dlg.value:
                                return
                            with (
                                ui.dialog() as pick,
                                ui.card()
                                .classes("w-[780px] max-w-[94vw]")
                                .props("data-testid=excel-links-panel"),
                            ):
                                ui.label(t("x.links")).classes("text-lg")
                                ui.label(t("x.link_guide"))
                                selected = {}
                                for choice in choices:
                                    for field in choice.columns.values():
                                        options = [
                                            v
                                            for v in items
                                            if v.child == choice.table
                                            and v.field == field
                                        ]
                                        old = choice.references.get(field)
                                        if not options and not old:
                                            continue
                                        addresses = [(v.table, v.key) for v in options]
                                        default = (
                                            addresses.index(old) + 1
                                            if old in addresses
                                            else 0
                                        )
                                        with ui.row().classes("w-full items-center"):
                                            ui.label(
                                                f"{choice.table}.{field} →"
                                            ).classes("w-52")
                                            menu = (
                                                ui.select(
                                                    {
                                                        0: t("x.no_link"),
                                                        **{
                                                            i: v.evidence()
                                                            for i, v in enumerate(
                                                                options, 1
                                                            )
                                                        },
                                                    },
                                                    value=default,
                                                )
                                                .classes("grow")
                                                .props("dense outlined")
                                            )
                                            selected[choice.table, field] = (
                                                menu,
                                                addresses,
                                            )

                                def accept():
                                    if ticket != generation:
                                        pick.close()
                                        return
                                    links.clear()
                                    for (name, field), (
                                        menu,
                                        addresses,
                                    ) in selected.items():
                                        if menu.value:
                                            links.setdefault(name, {})[field] = (
                                                addresses[menu.value - 1]
                                            )
                                    invalidate()
                                    pick.close()

                                with ui.row():
                                    ui.button(
                                        t("common.cancel"), on_click=pick.close
                                    ).props("flat no-caps")
                                    ui.button(
                                        t("x.saved_links"), on_click=accept
                                    ).props("no-caps data-testid=excel-links-apply")
                            pick.open()
                        except Exception as e:
                            if ticket == generation:
                                fail(e)

                    def add(chosen=None):
                        invalidate()
                        try:
                            m = chosen or Mapping(
                                sheet=tabs.value, region=region.value, table=table.value
                            )
                            plan = prepare(book, m, c["dialect"])
                            m = plan.mapping
                            links[m.table] = dict(m.references)
                        except Exception as e:
                            fail(e)
                            return
                        with cards, ui.card().classes("w-full gap-1") as card:
                            with ui.row().classes("w-full items-center"):
                                ui.label(
                                    f"{m.sheet}!{m.region} → {m.table} · {len(plan.rows)}"
                                ).classes("font-semibold")
                                key = (
                                    ui.select(
                                        list(m.columns.values()),
                                        value=m.key,
                                        multiple=True,
                                        label=t("m.key"),
                                    )
                                    .classes("w-44")
                                    .props("dense")
                                )
                                mode = (
                                    ui.select(
                                        {
                                            "create": t("x.new"),
                                            "append": t("x.append"),
                                            "update": t("x.update"),
                                        },
                                        value=m.mode,
                                    )
                                    .classes("w-40")
                                    .props("dense data-testid=excel-mode")
                                )
                                skip = (
                                    ui.input(
                                        t("x.omit"), value=",".join(map(str, m.omit))
                                    )
                                    .classes("w-28")
                                    .props("dense")
                                )
                                ignore = ui.checkbox(
                                    t("x.null"), value=m.errors == "null"
                                )
                            ui.label(
                                str(t("x.key"))
                                + " · "
                                + ", ".join(plan.candidates[:20])
                            ).classes("text-sm")
                            selected = {}
                            with ui.expansion(t("x.columns")).classes("w-full"):
                                for letter, title in m.columns.items():
                                    with ui.row().classes("items-center"):
                                        on = ui.checkbox(letter, value=True)
                                        label = ui.input(value=title).props("dense")
                                        dtype = (
                                            ui.select(
                                                [
                                                    "text",
                                                    "bigint",
                                                    "decimal",
                                                    "date",
                                                    "timestamp",
                                                    "time",
                                                    "boolean",
                                                ],
                                                value=m.types[title],
                                            )
                                            .props("dense")
                                            .classes("w-32")
                                        )
                                        unit = (
                                            ui.input(
                                                t("m.unit"),
                                                value=m.units.get(title, ""),
                                            )
                                            .props("dense")
                                            .classes("w-24")
                                        )
                                        selected[letter] = on, label, dtype, unit
                                        for control in selected[letter]:
                                            control.on_value_change(invalidate)

                            def options():
                                columns = {
                                    k: v[1].value
                                    for k, v in selected.items()
                                    if v[0].value
                                }
                                if not columns:
                                    raise ValueError("columns")
                                return Mapping(
                                    sheet=m.sheet,
                                    region=m.region,
                                    table=m.table,
                                    columns=columns,
                                    headers=m.headers,
                                    references=links.get(m.table, {}),
                                    types={
                                        columns[k]: selected[k][2].value
                                        for k in columns
                                    },
                                    units={
                                        columns[k]: selected[k][3].value
                                        for k in columns
                                    },
                                    omit=[
                                        int(x)
                                        for x in skip.value.split(",")
                                        if x.strip()
                                    ],
                                    key=[
                                        columns[k]
                                        for k, n in m.columns.items()
                                        if n in key.value and k in columns
                                    ],
                                    mode=mode.value,
                                    errors="null" if ignore.value else "stop",
                                )

                            def remove():
                                mappings.remove(options)
                                links.pop(m.table, None)
                                card.delete()
                                invalidate()

                            ui.button(icon="delete", on_click=remove).props(
                                "flat dense"
                            )
                            for control in (key, mode, skip, ignore):
                                control.on_value_change(invalidate)
                            mappings.append(options)

                    tabs.on_value_change(show)
                    show()
                    saved_plan = current.get("saved")
                    if saved_plan:
                        from dbvisual.app.components.workbook import (
                            button as workbook_button,
                        )

                        previous_maps = [
                            Mapping.model_validate(item) for item in saved_plan["maps"]
                        ]
                        changes = [
                            v for m in previous_maps for v in changed_headers(book, m)
                        ]
                        if changes:
                            status.set_text(
                                f"{t('x.changes')} · " + " · ".join(changes[:8])
                            )
                        else:
                            workbook_button(saved_plan, book)
                            for mapping in previous_maps:
                                add(mapping)
                    ui.button(t("x.links"), icon="link", on_click=choose_links).props(
                        "flat no-caps data-testid=excel-links"
                    )
                    ui.button(t("x.review"), icon="preview", on_click=preview).props(
                        "no-caps data-testid=excel-review"
                    )
            except Exception as e:
                if ticket == generation:
                    fail(e)

        async def preview():
            nonlocal cancel
            invalidate()
            progress.set_value(0)
            cancel = token = CancelToken()
            ticket = generation
            try:
                choices = [m() for m in mappings]
                if not choices:
                    raise ValueError(str(t("x.add")))
                c = connection()
                book = current["book"]

                def build():
                    engine, _ = resolve_saved_engine(c, state.secrets, refresh=True)
                    return engine, review(engine, book, choices, token)

                engine, plan = await run.io_bound(build)
                if ticket != generation:
                    return
                status.set_text(current["info"])
                with check:
                    for part in plan.loads:
                        ui.label(
                            f"{part.mapping.table} · +{part.inserted} · Δ{part.updates} · ={part.unchanged}"
                        ).classes("font-semibold")
                        for column, (parent, field) in part.mapping.references.items():
                            ui.label(
                                f"{part.mapping.table}.{column} → {parent}.{field}"
                            ).props("data-testid=excel-link")
                        if part.ddl:
                            ui.label(part.ddl).classes(
                                "font-mono whitespace-pre-wrap text-sm"
                            )
                        if part.issues:
                            ui.label(" · ".join(part.issues[:20])).classes(
                                "text-negative"
                            )
                        ui.table(rows=part.preview, pagination=6).props(
                            "dense flat"
                        ).classes("w-full")
                    if not any(
                        p.issues and p.mapping.errors == "stop" for p in plan.loads
                    ):
                        create_objects = ui.checkbox(t("wc.title")).props(
                            "data-testid=excel-convert"
                        )
                        if any(not load.mapping.key for load in plan.loads):
                            create_objects.disable()
                        ui.label(t("wc.hint")).classes("text-sm")
                        confirm = ui.button(
                            t("x.apply"),
                            icon="check",
                            on_click=lambda: commit(
                                ticket, engine, plan, confirm, create_objects.value
                            ),
                        ).props("no-caps data-testid=excel-confirm")
            except Exception as e:
                if ticket == generation:
                    fail(e)

        async def commit(ticket, engine, plan, confirm, convert):
            if not confirm.enabled or ticket != generation:
                return
            confirm.disable()
            try:
                c = connection()
                if (
                    ticket != generation
                    or c["resource_id"] != current["resource"]
                    or c["id"] != current["cid"]
                ):
                    raise ValueError("revision")
                app_name = owner.value.strip()
                if not app_name:
                    raise ValueError("application")
                app_id = store.get_or_create_application(app_name)
                total = sum(len(p.rows) for p in plan.loads)
                count = [0]
                timer = ui.timer(
                    0.2,
                    lambda: (
                        progress.set_value(count[0] / total)
                        if ticket == generation
                        else None
                    ),
                )
                file = current["path"]
                token = cancel

                def load():
                    book = inspect_file(file, token)
                    if book.sha256 != plan.sha256:
                        raise ValueError("revision")
                    record = {
                        "application": app_name,
                        "cid": c["id"],
                        "path": str(file),
                        "sha256": book.sha256,
                        "target": plan.target,
                        "maps": [p.mapping.model_dump(mode="json") for p in plan.loads],
                        "visible_tables": [
                            p.mapping.table
                            for p in plan.loads
                            if not book.sheets[p.mapping.sheet].hidden
                        ],
                        "rows": [p.numbers for p in plan.loads],
                        "state": "started",
                    }
                    with store.engine.begin() as conn:
                        record = objects.replace(conn, app_id, "import", record)
                    try:
                        done = apply(
                            engine,
                            book,
                            plan,
                            cancel=token,
                            progress=lambda n: count.__setitem__(0, n),
                        )
                    except Exception:
                        with store.engine.begin() as conn:
                            objects.replace(
                                conn, app_id, "import", dict(record, state="failed")
                            )
                        raise
                    with store.engine.begin() as conn:
                        record = objects.replace(
                            conn, app_id, "import", dict(record, state="complete")
                        )
                    return done, record

                try:
                    done, record = await run.io_bound(load)
                finally:
                    timer.cancel()
                if ticket != generation:
                    return
                current["saved"] = record
                progress.set_value(1)
                status.set_text(f"{t('x.count')} · {done}/{total}")
                check.clear()
                with check:
                    ui.label(f"{t('x.count')} · {done}/{total}").props(
                        "data-testid=excel-done"
                    )
                    from dbvisual.app.components import workbook

                    workbook.button(record, current["book"])
                refresh()
                if convert:
                    await workbook.dialog(record, current["book"])
            except Exception as e:
                if ticket == generation:
                    progress.set_value(0)
                    fail(e)

    dlg.open()
