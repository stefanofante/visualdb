"""Application shell: header + side navigation, shared by every page."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from nicegui import ui

from dbvisual.app.pages.help import help_dialog

# (label, icon, route) for each primary navigation entry.
_NAV: list[tuple[str, str, str]] = [
    ("Connections", "storage", "/connections"),
    ("Database", "schema", "/schema"),
    ("Sheet", "grid_on", "/sheets"),
    ("Form", "dynamic_form", "/forms"),
    ("Report", "insights", "/reports"),
    ("Master-Detail", "account_tree", "/master-detail"),
    ("Applications", "apps", "/applications"),
    ("Settings", "settings", "/settings"),
    ("About", "info", "/about"),
]


@contextmanager
def frame(active: str = "") -> Iterator[None]:
    """Wrap page content in the standard header + left navigation drawer.

    ``active`` is the route of the current page, used to highlight the entry.
    """
    ui.colors(primary="#2563eb")

    ui.add_css("""
        .dbv-nav-link { display: flex; align-items: center; gap: .75rem; min-height: 42px;
            padding: .5rem .75rem; border-radius: 4px; color: #23344c; text-decoration: none; }
        .dbv-nav-link:hover { background: #e7eef9; }
        .dbv-nav-link[aria-current="page"] { color: #173c89; background: #dceaff; font-weight: 650; }
        .dbv-nav-link:focus-visible { outline: 2px solid #1d4ed8; outline-offset: -2px; }
        .dbv-page { overflow-wrap: anywhere; }
        .dbv-page .q-field, .q-dialog .q-field { min-width: 0; max-width: 100%; }
        @media (max-width: 480px) {
            .dbv-page .text-2xl { font-size: 20px; line-height: 1.35; }
        }
    """)
    guide = help_dialog()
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
            menu = ui.button("Menu", icon="menu", on_click=toggle_menu).props(
                'outline no-caps color=white aria-controls="app-navigation"'
            )
            ui.label("DBVisual").classes("text-xl font-bold")
        with ui.row().classes("items-center gap-3"):
            ui.label("Local visual DB builder").classes(
                "hidden sm:block text-sm opacity-80"
            )
            ui.button("Help", icon="help", on_click=guide.open).props(
                "flat color=white"
            ).classes("text-white")

    with ui.left_drawer(value=None, bordered=True).classes("bg-gray-50 p-2") as drawer:
        drawer.props("width=220 breakpoint=900")

        def close_menu() -> None:
            drawer.hide()
            ui.run_javascript(f"getHtmlElement({menu.id}).focus()")

        def update_menu_state() -> None:
            menu.props(f'aria-expanded="{str(bool(drawer.value)).lower()}"')

        drawer.on("show", focus_open_menu)
        drawer.on_value_change(lambda _: update_menu_state())
        update_menu_state()
        with (
            ui.element("nav")
            .props('id="app-navigation" aria-label="Main navigation"')
            .classes("w-full") as nav
        ):
            nav.on("keydown.escape", close_menu)
            close_button = (
                ui.button("Close menu", icon="close", on_click=close_menu)
                .props("flat no-caps align=left")
                .classes("w-full")
            )
            for label, icon, route in _NAV:
                with ui.link(target=route).classes("dbv-nav-link") as link:
                    if route == active:
                        link.props('aria-current="page"')
                    ui.icon(icon).props('aria-hidden="true"')
                    ui.label(label)

    with ui.column().classes("dbv-page w-full min-w-0 p-2 gap-3 sm:p-6 sm:gap-4"):
        yield
