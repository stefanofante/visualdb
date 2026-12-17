from fastapi import HTTPException
from nicegui import run, ui

from dbvisual.app.app_settings import data_dir
from dbvisual.app.notebook_store import notebook_url
from dbvisual.app.shell import frame
from dbvisual.app.state import get_state
from dbvisual.demo.workbook_samples import (
    SAMPLES, SHARED, open_workbook, source_group, tonal_notebook_name,
)
from dbvisual.i18n import t
from editions.acustica.acustica import GROUPS
from editions.acustica.workbooks import groups_for
from editions.acustica.localization import label
from editions.acustica.worksheet import worksheet


@ui.page("/demo/acustica")
def acoustic_catalog():
    from dbvisual.app import workspace

    with frame(active="/schema"):
        workspace.bind(None, "ACUSTICA")
        with ui.row().classes("items-center gap-3"):
            ui.link(t("shell.sample_database_cba744"), "/schema?demo=true")
            ui.label(t("examples.acustica")).classes("text-xl font-semibold")
        ui.label(t("examples.acustica_help")).classes("max-w-3xl")
        with ui.grid().classes("w-full grid-cols-1 lg:grid-cols-2 gap-3"):
            for book in SAMPLES.values():
                with ui.card().props("flat bordered").classes("gap-1 w-full"):
                    ui.link(book.source, f"/demo/workbooks/{book.key}").classes(
                        "font-semibold break-words max-w-full"
                    ).props(f'data-acustica="{book.key}"')
                    ui.label(label(GROUPS[book.group][0])).classes("text-sm")
        with ui.expansion(t("acustica.ui3"), icon="menu_book").classes("w-full"):
            for index in range(5):
                ui.label(t(f"acustica.guide{index}_0")).classes("text-lg font-semibold")
                ui.markdown(str(t(f"acustica.guide{index}_1"))).classes("max-w-3xl")
            ui.markdown(str(t("acustica.model_references")))


@ui.page("/demo/workbooks/{key}")
async def demo_workbook(key: str, section: str = ""):
    if key not in SAMPLES:
        raise HTTPException(404)
    with frame(active="/schema"):
        await show_workbook(SAMPLES[key], section)


async def show_workbook(book, section="", *, form=None):
    from dbvisual.app import workspace
    from dbvisual.app.catalog import binding

    state = get_state()
    profile = data_dir()
    with ui.row().classes("items-center gap-3") as heading:
        ui.link("ACUSTICA", "/demo/acustica")
        ui.label(book.source).classes("font-semibold")
    spinner = ui.spinner()
    # Send the page before preparing a personal copy or waiting for the setup lock.
    await ui.context.client.connected()
    try:
        entry = await run.io_bound(open_workbook, book.key, state, profile)
    except Exception as exc:
        if not heading.is_deleted:
            ui.label(str(exc)).classes("text-negative")
        return
    finally:
        if not spinner.is_deleted:
            spinner.delete()
    if entry is None or heading.is_deleted:
        return
    _, ids, engine, metadata = entry
    groups = groups_for(book, GROUPS)
    if form is not None:
        active, table = source_group(book, form)
    else:
        active = next((g for g in groups if g[1][0][0] == section), groups[0])
        table = None
    cid = binding(state.store.get_definition(next(iter(ids.values()))))["connection_id"]
    route = f"/demo/workbooks/{book.key}"
    workspace.register_workbook(cid, book.source, route)
    workspace.bind(cid, book.source)
    with heading:
        if book.key == "tonale":
            ui.link(t("help.4cf84b3175b7"), notebook_url(tonal_notebook_name(profile)))
        for group in groups:
            if group != active:
                ui.link(label(group[0]), f"{route}?section={group[1][0][0]}")
    worksheet(active, ids, engine, metadata, book, input_table=table,
              shared_demo=book.key in SHARED)
