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
from dbvisual.app.workspace import Workspace, attach_child, current, link_events, navigate

from nicegui import ui

from dbvisual.app import workspace
from dbvisual.app.pages.help import help_dialog

def guard_unsaved(has_changes: Callable[[], bool]) -> None:
    if tab := current():
        tab.check = has_changes


async def leave(target: str) -> None:
    """Navigation keeps the mounted editor. Closing is the discard boundary."""
    navigate(target)


def editor_title(name: str, list_route: str, list_name: str) -> ui.label:
    """The heading of an editor: the way back to its list, then its name.

    The way back comes first, at the top left, where a reader looks for it; it
    is not one more action at the end of a toolbar. The editor stays mounted until the tab is closed.
    """
    with ui.column().classes("gap-0 min-w-0"):
        ui.button(
            list_name, icon="arrow_back", on_click=lambda: leave(list_route)
        ).props(f'flat dense no-caps size=md aria-label="Back to {list_name}"').classes(
            "-ml-2 text-gray-700"
        ).tooltip(tr("shell.back_to_list_name_66501f", list_name=list_name))
        return ui.label(name).classes("text-lg font-semibold")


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
    ui.colors(primary="#165983")
    link_events()
    if attach_child():
        ui.add_css(".nicegui-content {padding:0!important} .dbv-page .text-2xl {font-size:1.2rem}")
        with ui.column().classes("dbv-page w-full min-w-0 p-3 gap-3"):
            yield
        return
    window = Workspace()

    ui.add_css("""
        .nicegui-content {padding:0!important;gap:0!important}
        .dbv-page .text-2xl { font-size:1.2rem;line-height:1.5 }
        .dbv-stack {height:calc(100dvh - 112px);overflow:hidden}
        .dbv-stack>.dbv-page {height:100%; overflow:auto;flex-wrap:nowrap}
        .dbv-frame {height:100%;display:block}
        .dbv-strip {height:38px;overflow-x:auto;border-bottom:1px solid #94a3b855;scrollbar-width:thin}
        .dbv-tab {flex-shrink:0;border-bottom:2px solid transparent;padding:0 3px}
        .dbv-tab .q-btn {font-size:.92em;color:inherit!important}
        .dbv-selected {border-color:#1681b8;background:#2685bc1a;color:#116da1}
        .body--dark .dbv-selected {color:#81d4fa}
        .dbv-selector {max-width:48vw}
        .dbv-selector .q-btn__content {flex-wrap:nowrap}
        .dbv-selector .block {white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
        .dbv-resize {position:absolute;right:0;top:0;width:6px;height:100%;cursor:ew-resize}
        .dbv-resize:hover {background:#4595c355}
        .dbv-nav-link { display: flex; align-items: center; gap: .75rem; min-height: 30px;
            padding: .25rem .55rem; border-radius: 4px; color: #23344c; text-decoration: none; }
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

    ui.add_body_html("""<script>
    window.addEventListener("beforeunload", e=>{
      if (window.dbvDirty) { e.preventDefault(); e.returnValue=true; }
    });
    document.addEventListener('dragenter',e=>{
      if(e.dataTransfer?.types.includes('Files'))
        document.querySelectorAll('iframe').forEach(f=>f.style.pointerEvents='none');
    });
    for (const ev of ['drop','dragend','dragleave'])
      document.addEventListener(ev,()=>document.querySelectorAll('iframe').forEach(f=>f.style.pointerEvents=''));
    </script>""")
    with ui.header().classes("items-center bg-primary text-white px-2 py-1 gap-2 flex-nowrap").style("height:44px"):
        menu = ui.button(icon="menu", on_click=toggle_menu).props(
            'flat dense color=white aria-controls="app-navigation"').tooltip(tr("shell.menu_57f5f5"))
        menu.props["aria-label"] = tr("shell.menu_57f5f5")
        ui.button("DBVisual", icon="home", on_click=lambda: window.open(workspace.catalogue)).props(
            "flat dense no-caps color=white data-testid=workspace-home").tooltip(tr("workspace.home"))
        window.selector = ui.row().classes("items-center min-w-0 gap-1 flex-nowrap")
        window.dirty_label = ui.icon("edit").tooltip(tr("workspace.unsaved"))
        ui.space()
        from dbvisual.app.ai.ui import Assistant
        window.assistant = Assistant(window)
        help_button = ui.button(icon="help_outline", on_click=guide.open).props("flat dense color=white")
        help_button.props["aria-label"] = tr("shell.help_c47ae1")
        help_button.tooltip(tr("shell.help_c47ae1"))

    window.assistant.mount()
    with ui.left_drawer(value=None, bordered=True).classes("bg-gray-50 p-2") as drawer:
        from dbvisual.app.app_settings import get_setting, set_setting
        width = get_setting("explorer_width", 232)
        drawer.props(f"width={width} breakpoint=900")

        def resize(e):
            size = max(174, min(500, int(e.args)))
            drawer.props["width"] = size
            drawer.update()
            set_setting("explorer_width", size)

        ui.on("dbv-width", resize)
        ui.element("div").classes("dbv-resize").props('tabindex=0 role="separator" aria-orientation="vertical"').on(
            "pointerdown", js_handler="""e=>{
            e.preventDefault();
            const end=ev=>emitEvent('dbv-width',ev.clientX);
            document.addEventListener('pointerup',end,{once:true});
            }""").on("keydown", js_handler="""e=>{
                if(e.key==='ArrowRight'||e.key==='ArrowLeft'){
                  e.preventDefault();emitEvent('dbv-width', e.target.getBoundingClientRect().right+(e.key==='ArrowRight'?16:-16))
                }
            }""")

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
            window.links = {}
            window.tree = ui.column().classes("w-full gap-0")
            for label, icon, route, description in _NAV:
                with ui.link(target=route).classes("dbv-nav-link") as link:
                    window.links[route] = link
                    _menu_help(link, description)
                    # Still a real link (keyboard, context menu), but a plain
                    # click goes through the unsaved-changes guard.
                    link.on("click.prevent", lambda r=route: leave(r))
                    if route == active:
                        link.props('aria-current="page"')
                    ui.icon(icon).props('aria-hidden="true"')
                    ui.label(tr("workspace.home") if route == "/connections" else source_text(label))

    window.strip = ui.row().classes("dbv-strip items-stretch w-full gap-0 flex-nowrap")
    with window.start(active):
        yield
