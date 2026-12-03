"""Application shell: header + side navigation, shared by every page.

The shell also owns the *unsaved changes* guard. An editor registers a function
that tells whether it holds edits (:func:`guard_unsaved`); every in-app way out
of the page (menu entries and Back buttons, via :func:`leave`) asks before
discarding them. Closing the window or reloading the page is outside the
application's control and is not intercepted.
"""

from __future__ import annotations

from dbvisual.i18n import t as tr
from dbvisual.i18n import source_text

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from weakref import WeakKeyDictionary

from nicegui import Client, ui

from dbvisual.app.components.common import confirm_discard
from dbvisual.app.pages.help import help_dialog

# One guard per browser page (NiceGUI client); entries vanish with the client.
_unsaved: WeakKeyDictionary[Client, Callable[[], bool]] = WeakKeyDictionary()


def guard_unsaved(has_changes: Callable[[], bool]) -> None:
    """Register the current page's "are there unsaved edits?" check."""
    _unsaved[ui.context.client] = has_changes


async def leave(target: str) -> None:
    """Go to ``target``; ask first when the current page has unsaved edits."""
    has_changes = _unsaved.get(ui.context.client)
    if has_changes is not None and has_changes() and not await confirm_discard():
        return
    ui.navigate.to(target)


def editor_title(name: str, list_route: str, list_name: str) -> ui.label:
    """The heading of an editor: the way back to its list, then its name.

    The way back comes first, at the top left, where a reader looks for it; it
    is not one more action at the end of a toolbar. It asks before dropping
    unsaved edits, like the menu.
    """
    with ui.column().classes("gap-0 min-w-0"):
        ui.button(
            list_name, icon="arrow_back", on_click=lambda: leave(list_route)
        ).props(f'flat dense no-caps size=md aria-label="Back to {list_name}"').classes(
            "-ml-2 text-gray-700"
        ).tooltip(tr("shell.back_to_list_name_66501f", list_name=list_name))
        return ui.label(name).classes("text-2xl font-bold")


# (label, icon, route, help) for each primary navigation entry.
_NAV: list[tuple[str, str, str, str]] = [
    (
        "Connections",
        "storage",
        "/connections",
        "Open a database or manage saved connections.",
    ),
    (
        "Database",
        "schema",
        "/schema",
        "Explore tables, open records, and import or export data.",
    ),
    ("Sheet", "grid_on", "/sheets", "View and edit records in a grid."),
    ("Form", "dynamic_form", "/forms", "View and edit one record at a time."),
    ("Report", "insights", "/reports", "Explore query results and analyze your data."),
    (
        "Master-Detail",
        "account_tree",
        "/master-detail",
        "Edit a record and its related detail rows together.",
    ),
    (
        "Notebook",
        "terminal",
        "/notebooks",
        "Run Python calculations and publish tables and charts.",
    ),
    (
        "Applications",
        "apps",
        "/applications",
        "Organize and open your saved sheets, forms, and reports.",
    ),
    (
        "Settings",
        "settings",
        "/settings",
        "Choose appearance, startup preferences, and application settings.",
    ),
    (
        "About",
        "info",
        "/about",
        "View the application version, license, and diagnostics.",
    ),
]
_SAMPLE_HELP = "Open editable examples and explore their data."


def _menu_help(element, description):
    element._props["data-menu-help"] = source_text(description)
    element.on(
        "pointerenter",
        js_handler="e => window.dbvMenuHelp?.(e.currentTarget.dataset.menuHelp,'pointer')",
    )
    element.on(
        "focusin",
        js_handler="e => window.dbvMenuHelp?.(e.currentTarget.dataset.menuHelp,'focus')",
    )


@contextmanager
def frame(active: str = "") -> Iterator[None]:
    """Wrap page content in the standard header + left navigation drawer.

    ``active`` is the route of the current page, used to highlight the entry.
    """
    from dbvisual.app.appearance import install

    install()
    ui.colors(primary="#2563eb")

    ui.add_css("""
        .dbv-nav-link { display: flex; align-items: center; gap: .75rem; min-height: 42px;
            padding: .5rem .75rem; border-radius: 4px; color: #23344c; text-decoration: none; }
        .dbv-nav-link:hover { background: #e7eef9; }
        .dbv-nav-link[aria-current="page"] { color: #173c89; background: #dceaff; font-weight: 650; }
        .dbv-nav-link:focus-visible { outline: 2px solid #1d4ed8; outline-offset: -2px; }
        .dbv-nav-action { min-height: 42px; padding: .5rem .75rem; color: #23344c;
            font-size: 1rem; font-weight: 400; }
        .dbv-nav-action .q-icon { margin-right: .75rem; font-size: 24px; }
        .dbv-page { overflow-wrap: anywhere; }
        .dbv-page .q-field, .q-dialog .q-field { min-width: 0; max-width: 100%; }
        @media (max-width: 480px) {
            .dbv-page .text-2xl { font-size: 20px; line-height: 1.35; }
        }
    """)
    guide = help_dialog()
    with (
        ui.footer()
        .classes("bg-gray-50 text-gray-700 border-t px-3 py-1")
        .style("height:30px; min-height:30px")
    ):
        ui.label(tr("common.ready")).props(
            'id="dbv-menu-status" role="status" aria-live="polite"'
        ).classes("text-xs truncate")
        # A separate stable slot remains visible while contextual help changes.
        ui.label("").props('id="dbv-operation-status" role="status"').classes("text-xs")
    ui.add_body_html("""<script>
    window.dbvStatus = {normal:'Ready', pointer:'', focus:'', active:'pointer'};
    window.dbvRenderStatus=()=>{const s=window.dbvStatus; const el=document.getElementById('dbv-menu-status');if(el)el.textContent=s[s.active]||s.focus||s.pointer||s.normal;};
    window.dbvMenuHelp=(text,kind)=>{window.dbvStatus[kind]=text;window.dbvStatus.active=kind;window.dbvRenderStatus();};
    window.dbvRestoreMenu=()=>{window.dbvStatus.pointer='';window.dbvStatus.focus='';window.dbvRenderStatus();};
    </script>""")
    focus_on_open = False

    def toggle_menu() -> None:
        nonlocal focus_on_open
        focus_on_open = not drawer.value
        drawer.toggle()

    def focus_open_menu() -> None:
        nonlocal focus_on_open
        if focus_on_open:
            ui.run_javascript(f"getHtmlElement({close_button.id}).focus()")
            focus_on_open = False

    with ui.header().classes("items-center justify-between bg-primary text-white"):
        with ui.row().classes("items-center gap-2"):
            menu = ui.button(
                tr("shell.menu_57f5f5"), icon="menu", on_click=toggle_menu
            ).props('outline no-caps color=white aria-controls="app-navigation"')
            ui.label(tr("shell.dbvisual_6f887b")).classes("text-xl font-bold")
        with ui.row().classes("items-center gap-3"):
            ui.label(tr("shell.local_visual_db_builder_15e86f")).classes(
                "hidden sm:block text-sm opacity-80"
            )
            ui.button(tr("shell.help_c47ae1"), icon="help", on_click=guide.open).props(
                "flat color=white"
            ).classes("text-white")

    with ui.left_drawer(value=None, bordered=True).classes("bg-gray-50 p-2") as drawer:
        drawer.props("width=220 breakpoint=900")

        def close_menu() -> None:
            drawer.hide()
            ui.run_javascript("window.dbvRestoreMenu?.()")
            ui.run_javascript(f"getHtmlElement({menu.id}).focus()")

        def update_menu_state() -> None:
            menu.props(f'aria-expanded="{str(bool(drawer.value)).lower()}"')

        drawer.on("show", focus_open_menu)
        drawer.on("hide", js_handler="() => window.dbvRestoreMenu?.()")
        drawer.on_value_change(lambda _: update_menu_state())
        update_menu_state()
        with (
            ui.element("nav")
            .props('id="app-navigation" aria-label="Main navigation"')
            .classes("w-full") as nav
        ):
            nav.on("keydown.escape", close_menu)
            nav.on(
                "pointerleave", js_handler="() => window.dbvMenuHelp?.('','pointer')"
            )
            nav.on(
                "focusout",
                js_handler="e => { if(!e.currentTarget.contains(e.relatedTarget))window.dbvMenuHelp?.('','focus'); }",
            )
            close_button = (
                ui.button(
                    tr("shell.close_menu_6c9fc9"), icon="close", on_click=close_menu
                )
                .props("flat no-caps align=left")
                .classes("w-full")
            )
            for label, icon, route, description in _NAV:
                with ui.link(target=route).classes("dbv-nav-link") as link:
                    _menu_help(link, description)
                    # Still a real link (keyboard, context menu), but a plain
                    # click goes through the unsaved-changes guard.
                    link.on("click.prevent", lambda r=route: leave(r))
                    if route == active:
                        link.props('aria-current="page"')
                    ui.icon(icon).props('aria-hidden="true"')
                    ui.label(source_text(label))
            # Occasional, not daily: the examples live at the end of the menu.
            ui.separator().classes("my-1")

            async def sample_database() -> None:
                # Imported here: the chooser itself uses this module's ``leave``.
                from dbvisual.app.components.demo_chooser import open_sample_database

                await open_sample_database(
                    leave,
                    ui.navigate.reload if active == "/connections" else None,
                )

            sample = (
                ui.button(
                    tr("shell.sample_database_cba744"),
                    icon="science",
                    on_click=sample_database,
                )
                .props("flat no-caps align=left")
                .classes("w-full dbv-nav-action")
                .tooltip(tr("shell.ready_to_use_examples_on_a_database_ee78eb"))
            )
            _menu_help(sample, _SAMPLE_HELP)

    with ui.column().classes("dbv-page w-full min-w-0 p-2 gap-3 sm:p-6 sm:gap-4"):
        yield
