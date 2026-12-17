"""Install or reopen the personal demo database and show its examples."""

from __future__ import annotations

from dbvisual.i18n import t as tr
from dbvisual.i18n import source_text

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
_ROUTES = {"sheet": "/sheets", "report": "/reports", "form": "/forms"}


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
) -> None:
    """Open existing examples in independent tabs and dismiss the chooser."""
    destination = go

    def go(url):
        dialog.close()
        return destination(url)

    with ui.dialog() as dialog, ui.card().classes("w-[760px] max-w-full gap-2"):
        ui.label(tr("shell.sample_database_cba744")).classes("text-lg font-semibold")
        ui.label(
            tr("demo_chooser.your_own_copy_of_dbvisual_demo_sqlite_cd9b6b")
        ).classes("text-sm text-gray-600")
        ui.button(
            tr("examples.acustica"), icon="graphic_eq",
            on_click=lambda: go("/demo/acustica"),
        ).props("outline no-caps data-testid=demo-acustica").classes("w-full")
        for entry in ENTRIES:
            book = {"rt_report": "riverbero", "tn_report": "tonale"}.get(entry.open_key)
            label, colour = _ORIGIN["workbook" if book else entry.origin]
            with ui.card().props("flat bordered").classes("w-full gap-1 p-3"):
                with ui.row().classes("w-full items-center justify-between gap-2"):
                    ui.label(
                        tr("acustica.group4")
                        if book == "tonale"
                        else source_text(entry.title)
                    ).classes("font-semibold")
                    ui.badge(source_text(label), color=colour).props("outline")
                ui.label(
                    tr("acustica.toni")
                    if book == "tonale"
                    else source_text(entry.summary)
                ).classes("text-sm")
                with ui.row().classes("gap-2"):
                    if book:
                        url = f"/demo/workbooks/{book}"
                        ui.button(
                            tr("acustica.calculation"),
                            icon="table_chart",
                            on_click=lambda dest=url: go(dest),
                        ).props(f'color=primary size=sm data-workbook="{book}"')
                        if book == "tonale":
                            continue
                    if entry.open_key == "op_sheet":
                        ui.button(
                            tr("workspace.output_dashboard"),
                            icon="dashboard",
                            on_click=lambda: go(_url(installed, "op_form")),
                        ).props("outline size=sm data-testid=demo-measures")
                    if entry.open_key == "sales_sheet":
                        ui.button(
                            tr("demo_chooser.open_form_sales_and_margins_447a3b"),
                            icon="dashboard",
                            on_click=lambda: go(_url(installed, "sales_form")),
                        ).props("outline size=sm")
                    ui.button(
                        tr("help.4cf84b3175b7")
                        if entry.notebook
                        else tr("help.f44ea37cefa4"),
                        icon="terminal" if entry.notebook else "insights",
                        on_click=lambda e=entry: go(_open_url(installed, e)),
                    ).props(
                        f'color=primary size=sm aria-label="Open {"notebook" if entry.notebook else "analysis"}: {entry.title}"'
                    )
                    ui.button(
                        tr("demo_chooser.open_data_bea66e"),
                        icon="grid_on",
                        on_click=lambda e=entry: go(_url(installed, e.data_key)),
                    ).props(f'outline size=sm aria-label="Open data: {entry.title}"')
        with ui.row().classes("w-full justify-end"):
            ui.button(tr("analysis_view.close_bbfa77"), on_click=dialog.close).props(
                "flat"
            )
    dialog.open()


async def open_sample_database(
    go: Callable[[str], object],
    on_open: Callable[[int], None],
) -> None:
    """Select the personal copy before presenting its examples."""
    notice = ui.notification(
        tr("demo_chooser.f862cd4aa519"), spinner=True, timeout=None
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
            tr("demo_chooser.the_sample_database_was_copied_to_your_03b1de"),
            type="positive",
        )
    on_open(installed.connection_id)
    show_examples(installed, go)
