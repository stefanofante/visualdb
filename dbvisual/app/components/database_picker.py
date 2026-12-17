"""Select an existing database on the machine running DBVisual."""

from pathlib import Path

from nicegui import app, run, ui
from platformdirs import user_documents_path

from dbvisual.i18n import t as tr

# pywebview accepts only words and spaces before the extension list.
_FILTERS = {
    "excel": "Excel CSV (*.xlsx;*.xlsm;*.xls;*.csv)",
    "auto": "SQLite DuckDB (*.db;*.sqlite;*.sqlite3;*.db3;*.duckdb;*.ddb;*.s3db;*.db2)",
    "sqlite": "SQLite databases (*.db;*.sqlite;*.sqlite3;*.db3)",
    "sqlcipher": "SQLite databases (*.db;*.sqlite;*.sqlite3;*.db3)",
    "duckdb": "DuckDB databases (*.duckdb;*.ddb;*.db)",
}


def _entries(folder: Path) -> dict[str, str]:
    folders, files = [], []
    for path in folder.iterdir():
        if path.is_dir():
            folders.append(path.name)
        elif path.is_file():
            files.append(path.name)
    return {
        **{name: f"{name}/" for name in sorted(folders, key=str.casefold)},
        **{name: name for name in sorted(files, key=str.casefold)},
    }


async def _browse_local_folder(start: Path) -> str | None:
    """The loopback web UI selects the original file, without uploading a copy."""
    current = start
    with ui.dialog() as dialog, ui.card().classes("w-[520px] max-w-full"):
        ui.label(tr("database_picker.open_database_file_7553ac")).classes(
            "text-lg font-semibold"
        )
        with ui.row().classes("items-center w-full"):
            location = ui.input(
                tr("database_picker.folder_30baa2"), value=str(start)
            ).classes("min-w-0 flex-1")
            go = ui.button(
                tr("database_picker.go_2e0b45"),
                on_click=lambda: load(Path(location.value)),
            )
            up = ui.button(
                tr("database_picker.up_2038bd"),
                icon="arrow_upward",
                on_click=lambda: load(current.parent),
            )
        choice = ui.select(
            {}, label=tr("database_picker.folders_and_files_d107ac"), with_input=True
        ).classes("w-full")
        message = ui.label().props('role="status"').classes("text-sm")

        async def load(folder: Path) -> None:
            nonlocal current
            go.disable()
            up.disable()
            choice.disable()
            open_button.disable()
            try:
                folder = current / folder.expanduser()
                if await run.io_bound(folder.is_file):
                    dialog.submit(str(folder))
                    return
                options = await run.io_bound(_entries, folder)
            except (OSError, RuntimeError, ValueError) as exc:
                message.set_text(
                    tr("database_picker.cannot_open_this_folder_exc_94bbf6", exc=exc)
                )
                location.set_value(str(current))
            else:
                current = folder
                location.set_value(str(current))
                choice.set_options(options, value=None)
                message.set_text("" if options else tr("database_picker.60db81ce6b8c"))
            finally:
                go.enable()
                up.set_enabled(current != current.parent)
                choice.enable()
                open_button.set_enabled(choice.value is not None)

        async def select() -> None:
            if choice.value is None:
                return
            path = current / choice.value
            if path.is_dir():
                await load(path)
            elif path.is_file():
                dialog.submit(str(path))
            else:
                await load(current)
                message.set_text(
                    tr("database_picker.that_item_is_no_longer_available_7ef0ab")
                )

        with ui.row().classes("w-full justify-end"):
            ui.button(tr("common.cancel"), on_click=dialog.close).props("flat")
            open_button = ui.button(tr("analysis_host.open_cf9b77"), on_click=select)
        choice.on_value_change(lambda e: open_button.set_enabled(e.value is not None))
        location.on(
            "keydown.enter",
            lambda: go.enabled and load(Path(location.value)),
        )
        dialog.on("hide", dialog.delete)
    await load(start)
    return await dialog


async def choose_database_file(dialect: str, previous: str) -> str | None:
    start = user_documents_path()
    if previous:
        path = Path(previous).expanduser()
        if path.is_absolute():
            start = path if path.is_dir() else path.parent
    if not start.is_dir():
        start = Path.home()
    window = app.native.main_window
    if window is None:
        return await _browse_local_folder(start)
    # OPEN and single selection are the native window's defaults.
    selected = await window.create_file_dialog(
        directory=str(start),
        file_types=(_FILTERS[dialect], str(tr("workspace.all_files"))),
    )
    if not selected:
        return None
    return selected if isinstance(selected, str) else selected[0]
