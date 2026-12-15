"""Keyboard-operable object drawer scoped to one saved connection."""

from __future__ import annotations

import json
from urllib.parse import urlencode

from nicegui import run, ui

from dbvisual.app import catalog, workspace
from dbvisual.app.components import common, opening
from dbvisual.app.definitions import KIND_ROUTES
from dbvisual.app.notebook_store import list_notebooks, load_notebook, notebook_url
from dbvisual.app.state import get_state
from dbvisual.core.resources import details
from dbvisual.i18n import t


def _notebooks(ids):
    names = []
    for item in list_notebooks():
        try:
            source = load_notebook(item.name).source or {}
            if source.get("definition_id") in ids:
                names.append(item.name)
        except (ValueError, OSError, RuntimeError):
            continue
    return names


def explorer(window, row):
    state = get_state()
    cid = row["id"]
    generation = window.generation
    expanded = set(json.loads(row["expanded"]))
    search = (
        ui.input(placeholder=t("workspace.search"))
        .props("dense outlined clearable debounce=280")
        .classes("w-full my-1")
    )
    search.props["aria-label"] = t("workspace.search")
    tree = ui.column().classes("w-full gap-0")
    definitions = catalog.definitions(state.store, cid)
    apps = {a["id"]: a["name"] for a in state.store.list_applications()}
    schema = f"/schema?connection_id={cid}"

    def create(kind):
        from dbvisual.app.pages import forms, master_detail, reports, sheets

        if kind in KIND_ROUTES:
            module = {
                "sheet": sheets,
                "report": reports,
                "form": forms,
                "master_detail": master_detail,
            }[kind]
            module._create_dialog(window.render)
        elif kind == "tables":
            window.open(schema + "&action=create")
        else:
            window.open(f"/{kind}?db={cid}&new=1")

    def draw():
        tree.clear()
        q = (search.value or "").strip()
        match = q.casefold()
        prefix = f"{details(row)}\n"

        def item(name, url, definition=None, relation=None):
            def actions():
                ui.menu_item(
                    t("analysis_host.open_cf9b77"), on_click=lambda: window.open(url)
                )
                if relation:
                    ui.menu_item(
                        t("workspace.properties"),
                        on_click=lambda: window.open(
                            schema
                            + "&"
                            + urlencode({"action": "structure", "target": name})
                        ),
                    )
                    if not relation.view and not row["read_only"]:
                        ui.menu_item(
                            t("schema.delete_table_f62d29"),
                            on_click=lambda: window.open(
                                schema
                                + "&"
                                + urlencode({"action": "drop", "target": name})
                            ),
                        )
                else:
                    info = prefix + name
                    if definition:
                        info += f"\n{apps.get(definition['app_id'], '')} · #{definition['id']}"
                    ui.menu_item(
                        t("workspace.properties"),
                        on_click=lambda: opening.properties(name, info),
                    )
                if definition:
                    ui.menu_item(
                        t("common.rename_d3f4cb"),
                        on_click=lambda: common.rename_definition_dialog(
                            definition, window.render
                        ),
                    )
                    ui.menu_item(
                        t("analysis_host.delete_f6fdbe"),
                        on_click=lambda: common.confirm_delete_definition(
                            definition, window.render
                        ),
                    )

            with ui.row().classes("items-center w-full gap-0 flex-nowrap pl-2"):
                ui.button(name, on_click=lambda: window.open(url)).props(
                    "flat dense no-caps align=left"
                ).classes("grow min-w-0 text-left").tooltip(name)
                with (
                    ui.button(icon="more_vert")
                    .props("flat dense size=sm")
                    .tooltip(t("shell.menu_57f5f5"))
                ):
                    with ui.menu():
                        actions()
                with ui.context_menu():
                    actions()

        def category(kind, title, icon, add=False):
            visible = kind in expanded or bool(q)
            with tree, ui.row().classes("w-full gap-0 flex-nowrap items-center"):
                toggle = (
                    ui.button(title, icon=icon)
                    .props("flat dense no-caps align=left")
                    .classes("grow min-w-0 text-left")
                )
                if add:
                    ui.button(icon="add", on_click=lambda: create(kind)).props(
                        "flat dense size=sm"
                    ).tooltip(title)
            with tree:
                box = ui.column().classes("w-full gap-0")
            loaded = False

            async def fill(offset=0):
                if generation != window.generation or box.is_deleted:
                    return
                more = False
                with box:
                    spinner = ui.spinner(size="xs")
                try:
                    if kind in ("tables", "views"):
                        objects, more = await run.io_bound(
                            catalog.relations,
                            row,
                            state.secrets,
                            q,
                            offset,
                            kind == "views",
                            counts=False,
                        )
                    elif kind == "notebooks":
                        objects = await run.io_bound(
                            _notebooks, {d["id"] for d in definitions}
                        )
                    else:
                        objects = []
                except Exception:
                    if not box.is_deleted:
                        with box:
                            ui.label(t("workspace.unavailable")).classes("text-xs")
                    return
                finally:
                    if not spinner.is_deleted:
                        spinner.delete()
                if generation != window.generation or box.is_deleted:
                    return
                with box:
                    if kind in ("tables", "views"):
                        for obj in objects:
                            item(obj.name, obj.url(cid), relation=obj)
                        if more:

                            def load_more():
                                button.delete()
                                return fill(offset + catalog.PAGE)

                            button = ui.button(
                                t("workspace.more"), on_click=load_more
                            ).props("flat dense no-caps")
                    elif kind == "notebooks":
                        for name in objects:
                            if match in name.casefold():
                                item(name, notebook_url(name))
                    elif kind == "workbooks":
                        for link, name in workspace.workbooks[cid].items():
                            if match in name.casefold():
                                item(name, link)
                    elif kind == "applications":
                        for aid in sorted({d["app_id"] for d in definitions}):
                            if aid in apps and match in apps[aid].casefold():
                                item(apps[aid], f"/applications?db={cid}&app_id={aid}")
                    else:
                        for d in definitions:
                            if d["kind"] not in KIND_ROUTES:
                                continue
                            link = f"{KIND_ROUTES[d['kind']]}/{d['id']}"
                            if kind == "charts":
                                for a in catalog.binding(d).get("analyses", []):
                                    if match in a["name"].casefold():
                                        item(
                                            a["name"],
                                            link
                                            + "?"
                                            + urlencode({"analysis": a["id"]}),
                                        )
                            elif kind == d["kind"] and match in d["name"].casefold():
                                item(d["name"], link, definition=d)

            def display():
                nonlocal loaded
                toggle.props["aria-expanded"] = str(visible).lower()
                toggle.props["icon-right"] = "expand_less" if visible else "expand_more"
                toggle.update()
                box.set_visibility(visible)
                if visible and not loaded:
                    loaded = True
                    ui.timer(0, fill, once=True)

            def switch():
                nonlocal visible
                visible = not visible
                if visible:
                    expanded.add(kind)
                else:
                    expanded.discard(kind)
                state.store.update_binding(cid, expanded=json.dumps(sorted(expanded)))
                row["expanded"] = json.dumps(sorted(expanded))
                display()

            toggle.on_click(switch)
            display()

        category("tables", t("workspace.tables"), "table_chart", not row["read_only"])
        category("views", t("workspace.views"), "view_list")
        category("sheet", t("sheets.sheets_3a97f9"), "grid_on", True)
        if cid in workspace.workbooks:
            category("workbooks", t("workspace.workbooks"), "menu_book")
        category("form", t("workspace.forms"), "dynamic_form", True)
        category("report", t("workspace.reports"), "description", True)
        category("master_detail", t("workspace.master"), "account_tree", True)
        category("charts", t("workspace.charts"), "insights")
        category("notebooks", t("workspace.notebooks"), "terminal", True)
        category("applications", t("applications.applications_76c74b"), "apps")

    search.on_value_change(draw)
    draw()
