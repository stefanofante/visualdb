"""Open the sample database: a personal copy, registered once (LA-11).

The database shipped with DBVisual is read-only material of the installation.
The first use copies it into the user's data folder, where it can be edited,
registers a connection to that copy, saves the example sheets and reports under
the application *DBVisual Demo*, and stores the example notebook. Every later
use finds all of that and changes nothing, so edits are kept.

Each step is safe to repeat and leaves either its complete result or nothing:

* the copy is written under a temporary name and renamed when complete; an
  existing copy is never replaced;
* the connection is the one whose database is that file, if there is one;
* a definition or the notebook that already exists is left as it is.

So a setup interrupted at any point is completed by the next attempt. A file
lock makes two attempts at the same time, from two windows or two processes,
run one after the other.

Nothing here needs a network connection.
"""

from __future__ import annotations

import os
import shutil
import sqlite3
from contextlib import closing
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path

from filelock import FileLock

from dbvisual.app.analysis.persist import saved_analyses
from dbvisual.app.app_settings import data_dir
from dbvisual.app.definitions import validated_json
from dbvisual.app.notebook_store import exists as notebook_exists
from dbvisual.app.notebook_store import save_notebook
from dbvisual.app.sheet_service import resolve_saved_engine
from dbvisual.app.state import AppState
from dbvisual.demo.build import DATABASE_NAME
from dbvisual.demo.examples import APPLICATION, NOTEBOOK, definitions, tonal_notebook
from dbvisual.demo.sales import (
    DISCOUNT_NOTEBOOK,
    discount_notebook,
    ensure_data,
    sales_form,
)

FOLDER = "demo"
CONNECTION = "DBVisual Demo"


class DemoError(RuntimeError):
    """The sample database could not be set up; the text says why."""


@dataclass
class Installed:
    """Where the sample database and its examples are."""

    path: Path
    connection_id: int
    definitions: dict[str, int] = field(default_factory=dict)  # example key -> id
    analyses: dict[str, dict[str, str]] = field(
        default_factory=dict
    )  # key -> name -> id
    created: bool = False  # this call made the personal copy


def shipped_database():
    """The database of the installation, as a readable resource."""
    return resources.files("dbvisual.demo").joinpath("assets", DATABASE_NAME)


def personal_copy(dir_override: str | Path | None = None) -> Path:
    """Where the user's editable copy lives."""
    return data_dir(dir_override) / FOLDER / DATABASE_NAME


def _same_file(first: str | None, second: Path) -> bool:
    if not first:
        return False
    try:
        return Path(first).resolve() == second.resolve()
    except OSError:
        return False


def _copy_once(target: Path) -> bool:
    """Make the personal copy unless it exists; ``True`` when it was made."""
    if target.exists():
        return False
    source = shipped_database()
    if not source.is_file():
        raise DemoError(
            f"The sample database is missing from this installation ({DATABASE_NAME})."
        )
    partial = target.with_name(target.name + ".part")
    try:
        with resources.as_file(source) as shipped:
            shutil.copyfile(shipped, partial)
        os.replace(partial, target)
    except OSError as exc:
        partial.unlink(missing_ok=True)
        raise DemoError(f"The sample database could not be copied: {exc}") from exc
    return True


def _connection(state: AppState, path: Path) -> int:
    saved = state.store.list_connections()
    for connection in saved:
        if connection["dialect"] == "sqlite" and _same_file(
            connection.get("database"), path
        ):
            return connection["id"]
    taken = {connection["name"] for connection in saved}
    name, number = CONNECTION, 1
    while name in taken:
        number += 1
        name = f"{CONNECTION} {number}"
    return state.store.create_connection(name, "sqlite", database=str(path))


def install(state: AppState, dir_override: str | Path | None = None) -> Installed:
    """Make sure the sample database, its connection and its examples exist."""
    path = personal_copy(dir_override)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with FileLock(str(path.parent / "setup.lock"), timeout=120):
            created = _copy_once(path)
            connection_id = _connection(state, path)
            from dbvisual.app.sheet_service import config_from_connection

            profile = state.store.get_connection(connection_id)
            config_from_connection(profile, None)
            with closing(sqlite3.connect(path)) as database, database:
                database.execute("BEGIN IMMEDIATE")
                database.execute("SELECT dataset FROM demo_dataset LIMIT 1")
                ensure_data(database)
            _engine, metadata = resolve_saved_engine(
                state.store.get_connection(connection_id), state.secrets, refresh=True
            )
            app_id = state.store.get_or_create_application(APPLICATION)
            # Old examples may contain personal changes; retain them under a
            # clearly separate application instead of deleting the user's work.
            retired = {"Holdings", "Allocation at a date", "Price history"}
            for old in state.store.list_definitions(app_id):
                if old["name"] in retired:
                    archive_id = state.store.get_or_create_application(
                        "Archived examples"
                    )
                    from sqlalchemy import text

                    with state.store.engine.begin() as transaction:
                        transaction.execute(
                            text("UPDATE definitions SET app_id=:app WHERE id=:id"),
                            {"app": archive_id, "id": old["id"]},
                        )
            existing = {
                (row["kind"], row["name"]): row["id"]
                for row in state.store.list_definitions(app_id)
            }
            installed = Installed(path, connection_id, created=created)
            for definition in definitions(connection_id, metadata):
                key = (definition.kind, definition.name)
                if key not in existing:
                    text = validated_json(
                        definition.kind,
                        definition.model.model_dump(mode="json"),
                        state.store,
                    )
                    existing[key] = state.store.create_definition_in(
                        app_id, definition.kind, definition.name, text
                    )
                installed.definitions[definition.key] = existing[key]
            key = ("form", "Sales and margins")
            if key not in existing:
                form = sales_form(
                    connection_id, metadata, installed.definitions["sales_form_source"]
                )
                existing[key] = state.store.create_definition_in(
                    app_id,
                    "form",
                    key[1],
                    validated_json("form", form.model_dump(mode="json"), state.store),
                )
            installed.definitions["sales_form"] = existing[key]
            key = ("form", "Optical measurements")
            if key not in existing:
                from dbvisual.demo.examples import measurement_form

                did = installed.definitions["op_sheet"]
                form = measurement_form(
                    connection_id, metadata, did, saved_analyses(state, did)
                )
                existing[key] = state.store.create_definition_in(
                    app_id,
                    "form",
                    key[1],
                    validated_json("form", form.model_dump(mode="json"), state.store),
                )
            installed.definitions["op_form"] = existing[key]
            for key, definition_id in installed.definitions.items():
                installed.analyses[key] = {
                    analysis.name: analysis.id
                    for analysis in saved_analyses(state, definition_id)
                }
            if not notebook_exists(NOTEBOOK, dir_override):
                save_notebook(
                    NOTEBOOK,
                    tonal_notebook(installed.definitions["tn_report"]),
                    dir_override,
                )
            if not notebook_exists(DISCOUNT_NOTEBOOK, dir_override):
                save_notebook(
                    DISCOUNT_NOTEBOOK,
                    discount_notebook(installed.definitions["sales_input"]),
                    dir_override,
                )
            return installed
    except DemoError:
        raise
    except TimeoutError as exc:
        raise DemoError(
            "Another window is setting up the sample database. Try again."
        ) from exc
    except Exception as exc:  # noqa: BLE001 - reported to the user as a whole
        raise DemoError(f"The sample database could not be set up: {exc}") from exc
