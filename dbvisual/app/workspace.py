"""A window owns its tabs. Each mounted editor retains its own NiceGUI client.

Only the shell switches visibility. A grid, its callbacks, busy state, worker
results, dialogs, notebook kernel and analysis subscriptions stay together.
"""

from __future__ import annotations

from weakref import WeakSet

import json
from dataclasses import dataclass, field
from secrets import token_urlsafe
from urllib.parse import parse_qs, unquote, urlencode, urlsplit
from weakref import WeakValueDictionary

from nicegui import app, ui

from dbvisual.app.app_settings import get_setting, set_setting
from dbvisual.app.catalog import binding
from dbvisual.app.components.common import confirm_discard
from dbvisual.app.definitions import KIND_ROUTES
from dbvisual.app.sheet_service import release_engines
from dbvisual.app.state import get_state
from dbvisual.core.resources import captions, details
from dbvisual.i18n import source_text, t

_pending = WeakValueDictionary()
_windows = WeakValueDictionary()
_start = None
catalogue = "/connections"
workbooks = {}


def register_workbook(cid, title, route):
    # Reopening a removed connection can assign a new ID to the same workbook.
    for previous, links in list(workbooks.items()):
        if previous != cid and route in links:
            del links[route]
            if not links:
                del workbooks[previous]
    workbooks.setdefault(cid, {})[route] = title


def launch(path, native):
    global _start
    _start = path
    if native:
        app.native.on("drop", _drop)


async def _drop(event):
    from dbvisual.app.components.opening import open_path

    window = next(
        (w for w in _windows.values() if w.client.has_socket_connection), None
    )
    if window:
        with window.client:
            for path in event.args.get("files", []):
                if path:
                    await open_path(path)


def current():
    return getattr(ui.context.client, "workspace_tab", None)


def navigate(url):
    tab = current()
    if tab:
        if tab in tab.owner.tabs or ui.context.client is tab.owner.client:
            with tab.owner.client:
                tab.owner.open(url)
    else:
        ui.navigate.to(url)


def active_id():
    tab = current()
    if tab and tab.owner.client is ui.context.client:
        tab = tab.owner.active
    return tab.cid if tab else None


def refresh():
    tab = current()
    if tab and tab in tab.owner.tabs:
        with tab.owner.client:
            tab.owner.render()


def on_activate(callback):
    if tab := current():
        tab.activate = callback


def describe(url):
    """Derive the target from persistent IDs, never from a displayed name."""
    store = get_state().store
    parsed = urlsplit(url)
    query = parse_qs(parsed.query)
    route, _, key = parsed.path.rpartition("/")
    if route in KIND_ROUTES.values() and key.isdigit() and int(key):
        d = store.get_definition(int(key))
        if d and KIND_ROUTES.get(d["kind"]) == route:
            data = binding(d)
            name = d["name"]
            if "analysis" in query:
                name = next(
                    (
                        a["name"]
                        for a in data.get("analyses", [])
                        if a.get("id") == query["analysis"][0]
                    ),
                    name,
                )
            return data.get("connection_id"), name
        return None, key
    if route == "/notebooks":
        return None, unquote(key)
    for cid, links in workbooks.items():
        if parsed.path in links:
            return cid, links[parsed.path]
    value = query.get("connection_id", query.get("db", [""]))[0]
    cid = int(value) if value.isdigit() else None
    if "table" in query:
        return cid, query["table"][0]
    from dbvisual.app.shell import _NAV

    for label, _, path, _ in _NAV:
        if path == parsed.path:
            return cid, t("workspace.home") if path == "/connections" else source_text(
                label
            )
    return cid, t("workspace.home") if parsed.path == catalogue else unquote(key)


@dataclass(eq=False)
class Tab:
    owner: Workspace
    url: str
    panel: object
    cid: int | None
    title: str
    resource: str | None = None
    token: str = field(default_factory=lambda: token_urlsafe(24))
    client: object = None
    activate: object = None
    dirty: bool = False
    check: object = None
    closing: WeakSet = field(default_factory=WeakSet)

    def attach(self, client):
        self.client = client
        self.check = None
        self.activate = None
        client.workspace_tab = self

    def changed(self):
        return bool(self.check and self.check())


def bind(cid, title=None):
    """Bind the actual object loaded by a page, including live notebook sources."""
    tab = current()
    if tab:
        row = get_state().store.get_connection(cid) if cid else None
        tab.cid = cid
        tab.resource = row["resource_id"] if row else None
        if title:
            tab.title = title
        refresh()


def attach_child():
    request = ui.context.client.request
    token = request.query_params.get("workspace") if request else None
    tab = _pending.get(token)
    if not tab:
        return False
    tab.attach(ui.context.client)
    return True


def link_events():
    # Keep ordinary internal links, including edition-specific workbook links,
    # within this window. External URLs and modified clicks stay native.
    ui.add_body_html("""<script>
    document.addEventListener('click', e => {
        const a = e.target.closest('a[href]');
        if (!a || e.button || e.ctrlKey || e.metaKey || e.shiftKey || (a.target && a.target !== '_self') ||
            a.origin !== location.origin || a.hash || a.closest('#app-navigation')) return;
        e.preventDefault(); e.stopPropagation();
        emitEvent('dbv-link', a.pathname+a.search);
    },true);
    </script>""")
    ui.on("dbv-link", lambda e: navigate(e.args))


class Workspace:
    def __init__(self):
        self.client = ui.context.client
        self.tabs = []
        self.active = None
        self.rows = {}
        self.names = {}
        self.generation = 0
        self.store = get_state().store
        _windows[self.client.id] = self
        self.client.on_delete(self.dispose)

    def dispose(self):
        _windows.pop(self.client.id, None)
        for tab in self.tabs:
            _pending.pop(tab.token, None)
        self.tabs.clear()

    def start(self, route):
        global _start
        request = self.client.request
        url = request.url.path if request else route
        if request and request.url.query:
            url += "?" + request.url.query
        self.stack = ui.column().classes("w-full gap-0 min-w-0 dbv-stack")
        with self.stack:
            panel = ui.column().classes("dbv-page w-full min-w-0 p-3 gap-3")
        tab = self.new_tab(url, panel)
        tab.attach(self.client)
        self.active = tab
        self.render()
        ui.timer(0.45, self.poll)
        if _start:
            from dbvisual.app.components.opening import open_path

            path, _start = _start, None
            ui.timer(0.1, lambda: open_path(path), once=True)
        elif (
            request
            and request.url.path == catalogue
            and get_setting("restore_tabs", False)
        ):
            saved = get_setting("workspace_tabs", [])
            ui.timer(0.1, lambda: self.restore(saved), once=True)
        return panel

    def restore(self, saved):
        if not isinstance(saved, list):
            return
        for item in saved:
            if not isinstance(item, dict) or not isinstance(item.get("url"), str):
                continue
            url = item["url"]
            if urlsplit(url).path.split("/")[1:2] not in [
                [x]
                for x in (
                    "sheets",
                    "forms",
                    "master-detail",
                    "reports",
                    "schema",
                    "notebooks",
                )
            ]:
                continue
            cid, _ = describe(url)
            if (
                cid
                and cid == item.get("cid")
                and self.rows.get(cid, {}).get("resource_id") == item.get("rid")
            ):
                self.open(url, lazy=True)

    def remember(self):
        if get_setting("restore_tabs", False):
            set_setting(
                "workspace_tabs",
                [
                    dict(url=tab.url, cid=tab.cid, rid=tab.resource)
                    for tab in self.tabs
                    if tab.cid
                    and tab.resource
                    and "session=" not in tab.url
                    and "new=" not in tab.url
                    and "action=" not in tab.url
                ],
            )

    def new_tab(self, url, panel):
        cid, title = describe(url)
        row = self.store.get_connection(cid) if cid else None
        tab = Tab(self, url, panel, cid, title, row["resource_id"] if row else None)
        self.tabs.append(tab)
        return tab

    def open(self, url, *, lazy=False):
        if (
            not isinstance(url, str)
            or not url.startswith("/")
            or url.startswith("//")
            or "\\" in url
        ):
            return
        if url == "/schema" and self.active.cid:
            url += "?" + urlencode({"connection_id": self.active.cid})
        tab = next((tab for tab in self.tabs if tab.url == url), None)
        if tab is None:
            with self.stack:
                panel = ui.element("iframe").classes("w-full border-0 dbv-frame")
                panel.mark("workspace-document")
                panel.set_visibility(False)
            tab = self.new_tab(url, panel)
            _pending[tab.token] = tab
        if not lazy:
            self.select(tab)
        else:
            self.render()

    def select(self, tab):
        if tab not in self.tabs:
            return
        self.active = tab
        for item in self.tabs:
            item.panel.set_visibility(item is tab)
        if tab.client is None:
            tab.panel.props["title"] = tab.title
            tab.panel.props["src"] = (
                tab.url + ("&" if "?" in tab.url else "?") + "workspace=" + tab.token
            )
            tab.panel.update()
        elif tab.activate:
            with tab.client:
                tab.activate()
        self.render()
        self.remember()

    def label(self, tab):
        context = self.names.get(tab.cid)
        if context and " — " in context and not tab.url.startswith("/schema"):
            context = context.split(" — ", 1)[1]
        name = tab.title + " — " + context if context else tab.title
        return "● " + name if tab.dirty else name

    def poll(self):
        changed = False
        for tab in self.tabs:
            dirty = tab.changed()
            if tab.dirty != dirty:
                tab.dirty = dirty
                tab.button.set_text(self.label(tab))
                changed = True
        if changed:
            self.dirty_label.set_visibility(bool(self.active.dirty))
            self.client.run_javascript(
                "window.dbvDirty=" + json.dumps(any(tab.dirty for tab in self.tabs))
            )

    async def close(self, items):
        items = [tab for tab in items if tab in self.tabs]
        if any(tab.changed() for tab in items) and not await confirm_discard():
            return False
        for tab in items:
            if tab not in self.tabs:
                continue
            _pending.pop(tab.token, None)
            for watcher in list(tab.closing):
                watcher.close()
            self.tabs.remove(tab)
            tab.panel.delete()
            if tab.client and tab.client is not self.client:
                tab.client.delete()
        if not self.tabs:
            self.open(catalogue)
        elif self.active not in self.tabs:
            self.select(self.tabs[-1])
        else:
            self.render()
        self.remember()
        self.client.run_javascript(
            "window.dbvDirty=" + json.dumps(any(tab.changed() for tab in self.tabs))
        )
        return True

    async def close_database(self, cid):
        if await self.close([tab for tab in self.tabs if tab.cid == cid]):
            release_engines(cid)
            if get_setting("open_connection_id") == cid:
                set_setting("open_connection_id", None)
            return True
        return False

    def render_tabs(self):
        self.strip.clear()
        with self.strip:
            for tab in self.tabs:
                name = self.label(tab)
                with ui.row().classes(
                    "dbv-tab items-center gap-0 flex-nowrap"
                    + (" dbv-selected" if tab is self.active else "")
                ):
                    tab.button = (
                        ui.button(name, on_click=lambda item=tab: self.select(item))
                        .props("flat no-caps dense")
                        .tooltip(name)
                    )
                    ui.button(
                        icon="close", on_click=lambda item=tab: self.close([item])
                    ).props("flat dense size=sm").tooltip(
                        t("analysis_view.close_bbfa77")
                    )
                    with ui.context_menu():
                        ui.menu_item(
                            t("workspace.close_others"),
                            on_click=lambda item=tab: self.close(
                                [x for x in self.tabs if x is not item]
                            ),
                        )
            with (
                ui.button(icon="more_horiz")
                .props("flat dense")
                .tooltip(t("workspace.tabs"))
            ):
                with ui.menu():
                    ui.menu_item(
                        t("workspace.close_others"),
                        on_click=lambda: self.close(
                            [x for x in self.tabs if x is not self.active]
                        ),
                    )
        self.dirty_label.set_visibility(bool(self.active.dirty))

    def render(self):
        from dbvisual.app.components.explorer import explorer
        from dbvisual.app.components.opening import actions, open_dialog, select_saved

        self.generation += 1
        rows = self.store.list_connections()
        self.rows = {r["id"]: r for r in rows}
        self.names = captions(rows)
        if hasattr(self,"assistant"):
            self.assistant.sync()
        path = urlsplit(self.active.url).path
        for route, link in self.links.items():
            selected = path == route or path.startswith(route + "/")
            link.props["aria-current"] = "page" if selected else "false"
            link.set_visibility(
                not self.active.cid
                or route
                in ("/connections", "/schema", "/settings", "/about", "/applications")
            )
            link.update()
        row = self.rows.get(self.active.cid)
        self.selector.clear()
        with self.selector:
            title = (
                self.names[row["id"]] + " · " + row["dialect"]
                if row
                else t("connections.open_database_7051b8")
            )
            with (
                ui.button(title, icon="storage")
                .props("flat dense no-caps color=white")
                .classes("dbv-selector") as button
            ):
                with ui.menu():
                    for r in rows:
                        ui.menu_item(
                            self.names[r["id"]], on_click=lambda r=r: select_saved(r)
                        ).tooltip(details(r))
                    ui.separator()
                    ui.menu_item(
                        t("schema.open_another_database_2fc078"), on_click=open_dialog
                    )
                    if row:
                        actions(row)
                        ui.menu_item(
                            t("workspace.close_db"),
                            on_click=lambda: self.close_database(row["id"]),
                        )
            if row:
                button.tooltip(details(row))
                if row["read_only"]:
                    ui.label(t("workspace.readonly")).classes("text-xs")
        self.render_tabs()
        if self.client.has_socket_connection:
            self.client.run_javascript(
                "document.querySelector('.dbv-selected')?.scrollIntoView({block:'nearest',inline:'nearest'})"
            )
        self.tree.clear()
        if row:
            with self.tree:
                explorer(self, row)
