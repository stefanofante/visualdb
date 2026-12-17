"""Shared Home, selector, file drop and command-line actions."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from nicegui import app, run, ui

from dbvisual.app import workspace
from dbvisual.app.app_settings import set_setting
from dbvisual.app.components.common import confirm
from dbvisual.app.components.database_picker import choose_database_file
from dbvisual.app.open_database import (
    ChooseEngine,
    ChooseProfile,
    Replacement,
    open_local,
    open_saved,
)
from dbvisual.app.state import get_state
from dbvisual.core.connections import FILE_DIALECTS
from dbvisual.core.resources import captions, details
from dbvisual.i18n import t


def properties(title, text):
    with ui.dialog() as dialog, ui.card().classes("max-w-full w-[540px] gap-2"):
        ui.label(title).classes("font-semibold")
        ui.label(text).classes("whitespace-pre-wrap break-all select-text")
        ui.button(t("analysis_view.close_bbfa77"), on_click=dialog.close).props("flat")
    dialog.open()


def show_folder(path):
    try:
        if os.name == "nt":
            subprocess.Popen(["explorer.exe", "/select,", os.path.normpath(path)])
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", path])
        else:
            subprocess.Popen(["xdg-open", str(Path(path).parent)])
    except OSError:
        ui.notify(t("workspace.unavailable"), type="negative")


def actions(row):
    local = row["dialect"] in FILE_DIALECTS
    text = details(row)
    if local:
        ui.menu_item(t("workspace.show_folder"), on_click=lambda: show_folder(text))
    ui.menu_item(
        t("workspace.copy_path" if local else "workspace.copy_details"),
        on_click=lambda: ui.clipboard.write(text),
    )
    ui.menu_item(
        t("workspace.properties"),
        on_click=lambda: properties(
            row["alias"] or row["name"],
            f"{row['dialect']}\n{text}\n{row['name']}\n#{row['id']}",
        ),
    )


def opened(cid):
    set_setting("open_connection_id", cid)
    workspace.navigate(f"/schema?connection_id={cid}")


async def select_saved(row):
    try:
        cid = await run.io_bound(open_saved, get_state(), row["id"])
    except (ChooseEngine, Replacement) as exc:
        ui.notify(str(exc), type="negative")
    except (FileNotFoundError, PermissionError, OSError):
        ui.notify(t("workspace.unavailable"), type="negative")
    except ValueError as exc:
        ui.notify(
            exc.args[0]
            if exc.args and hasattr(exc.args[0], "key")
            else t("workspace.invalid"),
            type="negative",
        )
    except Exception:
        ui.notify(
            t(
                "workspace.invalid"
                if row["dialect"] in FILE_DIALECTS
                else "workspace.server_error"
            ),
            type="negative",
        )
    else:
        if cid:
            opened(cid)


async def browse(folder=""):
    client = ui.context.client
    path = await choose_database_file("auto", folder)
    # A native picker can outlive the window that requested it.
    if client.is_deleted or not client.has_socket_connection:
        return
    if path:
        await open_path(path)
    elif app.native.main_window:
        await open_dialog(native=False)


async def open_path(value, *, dialect=None, passphrase=None, separate=False):
    state = get_state()
    try:
        cid = await run.io_bound(
            open_local,
            state,
            value,
            dialect=dialect,
            passphrase=passphrase,
            separate=separate,
        )
    except IsADirectoryError:
        if await confirm(
            t("workspace.folder"), str(value), t("workspace.browse_here"), danger=False
        ):
            await browse(str(Path(value).absolute()))
    except ChooseProfile as choice:
        names = captions(choice.rows)
        with ui.dialog() as dialog, ui.card().classes("gap-2 max-w-full"):
            ui.label(t("workspace.choose")).classes("font-semibold")
            for row in choice.rows:

                async def pick(row=row):
                    dialog.close()
                    await select_saved(row)

                ui.button(names[row["id"]], on_click=pick).props("flat no-caps")
                ui.label(row["name"] + " · " + ", ".join(row["schemas"])).classes(
                    "text-xs"
                )
            ui.button(t("common.cancel"), on_click=dialog.close).props("flat")
        dialog.open()
    except Replacement as exc:
        if await confirm(str(exc), str(value), t("workspace.separate"), danger=False):
            await open_path(value, separate=True)
    except ChooseEngine:
        with ui.dialog() as dialog, ui.card().classes("w-[460px] max-w-full gap-3"):
            ui.label(t("workspace.invalid"))
            ui.label(str(value)).classes("break-all")
            engine = ui.select(
                {"sqlite": "SQLite", "duckdb": "DuckDB", "sqlcipher": "SQLCipher"},
                label=t("connections.database_type_dfbea0"),
                value=dialect
                or (
                    "duckdb"
                    if Path(value).suffix.lower() in (".duckdb", ".ddb")
                    else "sqlite"
                ),
            ).classes("w-full")
            key = ui.input(
                t("connections.file_passphrase_8b0b8e"), password=True
            ).classes("w-full")

            async def retry():
                dialog.close()
                await open_path(
                    value,
                    dialect=engine.value,
                    passphrase=key.value or None,
                    separate=separate,
                )

            with ui.row():
                ui.button(t("common.cancel"), on_click=dialog.close).props("flat")
                ui.button(t("analysis_host.open_cf9b77"), on_click=retry)
        dialog.open()
    except (OSError, PermissionError):
        ui.notify(t("workspace.unavailable"), type="negative")
    except Exception:
        ui.notify(t("workspace.invalid"), type="negative")
    else:
        if cid:
            opened(cid)


async def demo():
    from dbvisual.app.components.demo_chooser import open_sample_database

    def choose(cid):
        row = get_state().store.get_connection(cid)
        from dbvisual.demo.workbook_samples import SAMPLES, SHARED

        # The other eight workbooks get their own connection on first open.
        for key, book in SAMPLES.items():
            if key in SHARED:
                workspace.register_workbook(cid, book.source, f"/demo/workbooks/{key}")
        get_state().store.record_open(row)
        opened(cid)

    # Selecting a database rebuilds the menu that opened this dialog.
    # Keep the chooser mounted on the current client throughout the switch.
    with ui.context.client:
        await open_sample_database(workspace.navigate, choose)


async def open_dialog(*, native=True):
    if native and app.native.main_window:
        await browse()
        return
    with ui.dialog() as dialog, ui.card().classes("w-[540px] max-w-full gap-3"):
        ui.label(t("connections.open_database_7051b8")).classes("font-semibold")
        path = ui.input(t("workspace.path")).classes("w-full").props("autofocus")

        async def submit():
            dialog.close()
            if path.value:
                await open_path(path.value)
            else:
                await browse()

        async def pick():
            dialog.close()
            await browse(path.value)

        async def examples():
            dialog.close()
            await demo()

        path.on("keydown.enter", submit)
        with ui.row().classes("gap-1 w-full"):
            ui.button(
                t("connections.browse_c1b20f"), icon="folder_open", on_click=pick
            ).props("outline no-caps")
            ui.button(t("database.open_demo"), on_click=examples).props("flat no-caps")
            ui.space()
            ui.button(t("analysis_host.open_cf9b77"), on_click=submit).props("no-caps")
    dialog.open()
