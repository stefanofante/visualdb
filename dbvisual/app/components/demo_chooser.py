"""**Sample database** in the side menu: set it up on first use, list the examples.

It is something a person does once or now and then, not daily work, so it has
no button on a page: it is the last entry of the side menu. The first use
copies the sample database into the user's data folder and registers its
connection and examples (see :mod:`dbvisual.demo.install`); every later use
only opens the chooser. The personal copy and whatever was changed in it are
kept.

Each example offers **Open**, which goes to its report, sheet or notebook with
the saved analysis shown, and **Show data**, which goes to the sheet where its
rows can be read and edited. Each line says whether the data is synthetic or
comes from the supplied workbook. Leaving the current page from the chooser
asks first when that page has unsaved edits, like the rest of the menu.
"""

from __future__ import annotations

from collections.abc import Callable

from nicegui import run, ui

from dbvisual.app.notebook_store import notebook_url
from dbvisual.app.state import get_state
from dbvisual.demo.examples import ENTRIES, NOTEBOOK, Entry
from dbvisual.demo.install import DemoError, Installed, install

_ORIGIN = {
    "synthetic": ("Synthetic data", "blue"),
    "workbook": ("From the supplied workbook", "teal"),
}
_ROUTES = {"sheet": "/sheets", "report": "/reports"}


def _url(installed: Installed, key: str, analysis: str = "") -> str:
    state = get_state()
    definition = state.store.get_definition(installed.definitions[key])
    if definition is None:  # deleted in another window since the setup
        return "/applications"
    url = f"{_ROUTES[definition['kind']]}/{definition['id']}"
    analysis_id = installed.analyses.get(key, {}).get(analysis)
    return f"{url}?analysis={analysis_id}" if analysis_id else url


def _open_url(installed: Installed, entry: Entry) -> str:
    if entry.notebook:
        from dbvisual.demo.sales import DISCOUNT_NOTEBOOK

        return notebook_url(
            DISCOUNT_NOTEBOOK if entry.open_key == "sales_input" else NOTEBOOK
        )
    return _url(installed, entry.open_key, entry.analysis)


def show_examples(
    installed: Installed,
    go: Callable[[str], object],
    on_close: Callable[[], object] | None = None,
) -> None:
    """The example chooser. ``go(url)`` leaves the page; it may ask first."""
    with ui.dialog() as dialog, ui.card().classes("w-[760px] max-w-full gap-2"):
        ui.label("Sample database").classes("text-lg font-semibold")
        ui.label(
            "Your own copy of DBVisual_Demo.sqlite. Edit it freely: it is kept, and "
            "the original stays with the application. Everything works offline."
        ).classes("text-sm text-gray-600")
        for entry in ENTRIES:
            label, colour = _ORIGIN[entry.origin]
            with ui.card().props("flat bordered").classes("w-full gap-1 p-3"):
                with ui.row().classes("w-full items-center justify-between gap-2"):
                    ui.label(entry.title).classes("font-semibold")
                    ui.badge(label, color=colour).props("outline")
                ui.label(entry.summary).classes("text-sm")
                with ui.row().classes("gap-2"):
                    ui.button(
                        "Open notebook" if entry.notebook else "Open analysis",
                        icon="terminal" if entry.notebook else "insights",
                        on_click=lambda e=entry: go(_open_url(installed, e)),
                    ).props(
                        f'color=primary size=sm aria-label="Open {"notebook" if entry.notebook else "analysis"}: {entry.title}"'
                    )
                    ui.button(
                        "Open data",
                        icon="grid_on",
                        on_click=lambda e=entry: go(_url(installed, e.data_key)),
                    ).props(f'outline size=sm aria-label="Open data: {entry.title}"')
        with ui.row().classes("w-full justify-end"):
            ui.button("Close", on_click=dialog.close).props("flat")
    if on_close is not None:
        dialog.on("hide", lambda: on_close())
    dialog.open()


async def open_sample_database(
    go: Callable[[str], object],
    on_created: Callable[[], object] | None = None,
) -> None:
    """Set up the sample database if needed, then show its examples.

    ``on_created`` runs when the chooser closes after a first-time setup, so a
    page that lists connections can show the new one.
    """
    notice = ui.notification(
        "Preparing the sample database…", spinner=True, timeout=None
    )
    try:
        installed = await run.io_bound(install, get_state())
    except DemoError as exc:
        ui.notify(str(exc), type="negative", multi_line=True)
        return
    finally:
        notice.dismiss()
    if installed is None:  # the application is closing
        return
    if installed.created:
        ui.notify(
            "The sample database was copied to your data folder.", type="positive"
        )
    show_examples(installed, go, on_created if installed.created else None)
