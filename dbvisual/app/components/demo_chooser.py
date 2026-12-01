"""**Open sample database**: set it up on first use, then list the examples.

The button copies the sample database into the user's data folder the first
time, registers its connection and examples (see :mod:`dbvisual.demo.install`),
and opens a chooser. Every later click only opens the chooser: the personal
copy and whatever the user changed in it are kept.

Each example offers **Open**, which goes to its report, sheet or notebook with
the saved analysis shown, and **Show data**, which goes to the sheet where its
rows can be read and edited. Each line says whether the data is synthetic or
comes from the supplied workbook.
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
    url = f"{_ROUTES[definition['kind']]}/{definition['id']}"
    analysis_id = installed.analyses.get(key, {}).get(analysis)
    return f"{url}?analysis={analysis_id}" if analysis_id else url


def _open_url(installed: Installed, entry: Entry) -> str:
    if entry.notebook:
        return notebook_url(NOTEBOOK)
    return _url(installed, entry.open_key, entry.analysis)


def show_examples(installed: Installed) -> None:
    """The example chooser of the sample database."""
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
                        "Open",
                        icon="terminal" if entry.notebook else "insights",
                        on_click=lambda e=entry: ui.navigate.to(
                            _open_url(installed, e)
                        ),
                    ).props(f'color=primary size=sm aria-label="Open {entry.title}"')
                    ui.button(
                        "Show data",
                        icon="grid_on",
                        on_click=lambda e=entry: ui.navigate.to(
                            _url(installed, e.data_key)
                        ),
                    ).props(f'outline size=sm aria-label="Show data of {entry.title}"')
        with ui.row().classes("w-full justify-end"):
            ui.button("Close", on_click=dialog.close).props("flat")
    dialog.open()


def sample_database_button(on_installed: Callable[[], None] | None = None) -> ui.button:
    """The **Open sample database** button for the Connections page."""

    async def open_sample() -> None:
        button.disable()
        try:
            installed = await run.io_bound(install, get_state())
        except DemoError as exc:
            ui.notify(str(exc), type="negative", multi_line=True)
            return
        finally:
            button.enable()
        if installed is None:  # the application is closing
            return
        if installed.created:
            ui.notify(
                "The sample database was copied to your data folder.", type="positive"
            )
        if on_installed is not None:
            on_installed()
        show_examples(installed)

    button = ui.button(
        "Open sample database", icon="science", on_click=open_sample
    ).props("outline")
    button.tooltip("Ready-to-use examples on a database you can edit")
    return button
