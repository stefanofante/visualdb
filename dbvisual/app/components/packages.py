"""Application package review and local launch controls."""

from __future__ import annotations

import json

from nicegui import run, ui

from dbvisual.app import packages as p
from dbvisual.i18n import t
from dbvisual.meta import objects


def actions(state, app):
    aid = app["id"]
    ui.button(
        t("pkg.title"), icon="inventory_2", on_click=lambda: export(state, app)
    ).props("outline no-caps data-testid=package-export")
    if objects.items(state.store, aid, "runtime"):

        async def open_runtime():
            from dbvisual.app.runtime import render

            with ui.dialog() as d, ui.card().classes("w-[1100px] max-w-full"):
                ui.label(f"--runtime {aid}")
                d.open()
                await render(state, aid)

        ui.button(t("pkg.run"), icon="play_arrow", on_click=open_runtime).props(
            "outline no-caps data-testid=package-run"
        )


def preview(data):
    ui.label(
        f"{data['name']} · {len(data['definitions'])} · {data['language']} · {', '.join(data['actions'])}"
    )
    if "sample" in data:
        for table, rows in data["sample"].items():
            with (
                ui.expansion(f"SQLite · {table} · {len(rows)}", icon="table_view")
                .classes("w-full")
                .props("data-testid=package-rows")
            ):
                if rows:
                    ui.table(rows=rows, pagination=6).classes("w-full").props(
                        "dense flat"
                    )
    if data["notebooks"]:
        ui.label(t("pkg.idle"))
    ui.code(json.dumps(data, ensure_ascii=False, indent=2), language="json").classes(
        "w-full max-h-60 overflow-auto"
    )


def export(state, app):
    from dbvisual.app.notebook_store import list_notebooks

    defs = {r["id"]: r["name"] for r in state.store.list_definitions(app["id"])}
    if not defs:
        ui.notify(t("pkg.error"))
        return
    with ui.dialog() as dialog, ui.card().classes("w-[900px] max-w-[96vw] gap-3"):
        ui.label(t("pkg.title")).classes("text-xl")
        with ui.row().classes("items-center w-full"):
            name = ui.input(t("applications.applications_76c74b"), value=app["name"])
            icon = ui.select(
                ["apps", "inventory_2", "science", "analytics"],
                value="apps",
                label="Icon",
            )
            language = ui.select(
                ["en", "it", "fr", "de", "es", "pt"], value="en", label="🌐"
            )
            edit = ui.checkbox(t("pkg.actions"))
        start = ui.select(defs, value=next(iter(defs)), label=t("pkg.start")).classes(
            "w-full"
        )
        menu = ui.select(defs, multiple=True, value=list(defs), label="Menu").classes(
            "w-full"
        )
        books = ui.select(
            [n.name for n in list_notebooks()],
            label="Notebook",
            multiple=True,
            value=[],
        ).classes("w-full")
        sample = ui.checkbox(t("pkg.include")).props("data-testid=package-sample")
        panel = ui.column().classes("w-full")

        generation = 0

        def invalidate():
            nonlocal generation
            generation += 1
            panel.clear()

        async def review():
            invalidate()
            ticket = generation
            try:
                payload = await run.io_bound(
                    p.package,
                    state,
                    app["id"],
                    name=name.value,
                    menu=menu.value,
                    start=start.value,
                    language=language.value,
                    icon=icon.value,
                    allow_edits=edit.value,
                    notebooks=books.value,
                    include_sample=sample.value,
                )
                if ticket != generation or not dialog.value:
                    return
                with panel:
                    preview(payload)
                    safe = ui.checkbox(t("pkg.safe"))
                    ui.button(
                        t("pkg.title"),
                        icon="download",
                        on_click=lambda: ui.download(
                            p.archive(payload), "application.dbvapp"
                        ),
                    ).props("no-caps data-testid=package-download").bind_enabled_from(
                        safe, "value"
                    )
            except Exception:
                ui.notify(
                    t("pkg.unsupported" if sample.value else "pkg.error"),
                    type="negative",
                )

        for control in (name, menu, books, icon, language, edit, start, sample):
            control.on_value_change(invalidate)
        ui.button(t("pkg.review"), on_click=review).props(
            "no-caps data-testid=package-review"
        )
    dialog.open()


def install_button(state, refresh):
    def open_install():
        with ui.dialog() as dialog, ui.card().classes("w-[900px] max-w-[96vw]"):
            ui.label(t("pkg.install")).classes("text-xl")
            path = ui.input(t("pkg.path")).classes("w-full")
            panel = ui.column().classes("w-full")
            path.on_value_change(panel.clear)

            async def review():
                panel.clear()
                try:
                    file = path.value
                    data = await run.io_bound(p.read_package, file)
                    if file != path.value:
                        return
                    store = state.store
                    choices = {c["id"]: c["name"] for c in store.list_connections()}
                    installed = {
                        a["id"]: a["name"]
                        for a in store.list_applications()
                        if any(
                            r["package"] == data["id"]
                            for r in objects.items(store, a["id"], "runtime").values()
                        )
                    }
                    with panel:
                        preview(data)
                        name = ui.input(
                            t("applications.applications_76c74b"), value=data["name"]
                        )
                        upgrade = ui.select(
                            installed, clearable=True, label=t("pkg.upgrade")
                        ).classes("w-full")
                        slots = {
                            cid: ui.select(
                                choices,
                                label=f"{t('m.source')} · {cid}",
                                with_input=True,
                            ).classes("w-full")
                            for cid in data["connections"]
                        }
                        sample = ui.checkbox(t("pkg.create")).props(
                            "data-testid=package-offline"
                        )
                        sample.set_visibility("sample" in data)

                        delta = ui.column().classes("w-full gap-1")

                        def choose():
                            delta.clear()
                            if upgrade.value:
                                sample.value = False
                            sample.set_enabled(not bool(upgrade.value))
                            locked = None
                            if upgrade.value:
                                config = next(
                                    iter(
                                        objects.items(
                                            store, upgrade.value, "runtime"
                                        ).values()
                                    ),
                                    {},
                                )
                                locked = config.get("sample")
                                with delta:
                                    before = config.get("objects", {})
                                    present = {
                                        str(d["id"]) for d in data["definitions"]
                                    }
                                    for d in data["definitions"]:
                                        current = (
                                            store.get_definition(before[str(d["id"])])
                                            if str(d["id"]) in before
                                            else None
                                        )
                                        ui.label(
                                            (
                                                "↻ " + current["name"] + " → "
                                                if current
                                                else "+ "
                                            )
                                            + d["name"]
                                        )
                                    for removed in set(before) - present:
                                        old = store.get_definition(before[removed])
                                        ui.label(
                                            "− "
                                            + (old["name"] if old else removed)
                                            + " · "
                                            + t("pkg.keep")
                                        ).classes("text-negative")
                            for slot in slots.values():
                                if locked or sample.value:
                                    slot.value = locked
                                slot.set_enabled(not bool(locked or sample.value))

                        sample.on_value_change(choose)
                        upgrade.on_value_change(choose)
                        edit = ui.checkbox(t("pkg.actions"))
                        edit.set_visibility("edit" in data["actions"])

                        async def install():
                            button.disable()
                            try:
                                aid = await run.io_bound(
                                    p.install,
                                    state,
                                    data,
                                    {cid: slot.value for cid, slot in slots.items()},
                                    name=name.value,
                                    allow_edits=edit.value,
                                    upgrade=upgrade.value,
                                    use_sample=sample.value,
                                )
                                dialog.close()
                                ui.notify(f"--runtime {aid}")
                                refresh()
                            except Exception:
                                ui.notify(t("pkg.error"), type="negative")
                                button.enable()

                        button = ui.button(t("pkg.install"), on_click=install).props(
                            "no-caps data-testid=package-confirm"
                        )
                except Exception:
                    ui.notify(t("pkg.error"), type="negative")

            ui.button(t("pkg.review"), on_click=review).props(
                "no-caps data-testid=package-load"
            )
        dialog.open()

    ui.button(t("pkg.install"), icon="install_desktop", on_click=open_install).props(
        "outline no-caps data-testid=package-install"
    )
