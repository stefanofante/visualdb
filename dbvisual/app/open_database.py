"""Opening is a verified operation. It never uses the creation path."""

from __future__ import annotations

import os
from pathlib import Path
from threading import RLock

from dbvisual.app.connection_profiles import create_profile
from dbvisual.app.sheet_service import config_from_connection
from dbvisual.core.connections import (
    FILE_DIALECTS,
    ConnectionConfig,
    build_engine,
    connection_error,
)
from dbvisual.core.resources import inspect_file, matches, verified_file
from dbvisual.i18n import t

_registration = RLock()


class ChooseProfile(ValueError):
    def __init__(self, rows):
        super().__init__(t("workspace.choose"))
        self.rows = rows


class ChooseEngine(ValueError):
    pass


class Replacement(ValueError):
    pass


def detect(path):
    with open(path, "rb") as stream:
        header = stream.read(16)
    if header == b"SQLite format 3\x00":
        return "sqlite"
    if header[8:12] == b"DUCK":
        return "duckdb"
    return None


def profile_name(store, alias):
    taken = {row["name"] for row in store.list_connections()}
    name, n = alias, 1
    while name in taken:
        n += 1
        name = f"{alias} ({n})"
    return name


def saved_engine(row, secrets):
    cid = row["id"]
    return build_engine(
        config_from_connection(
            row,
            secrets.get_password(cid),
            encryption_key=secrets.get_secret(f"enckey:{cid}"),
        )
    )


def _probe(engine, local):
    try:
        if connection_error(engine):
            raise (
                ChooseEngine(t("workspace.invalid"))
                if local
                else ValueError(t("workspace.server_error"))
            )
    finally:
        engine.dispose()


def open_saved(state, cid):
    row = state.store.get_connection(cid)
    if not row:
        raise ValueError(t("workspace.changed"))
    local = row["dialect"] in FILE_DIALECTS
    file = verified_file(row) if local else None
    if local and not row["canonical"]:
        raise Replacement(t("workspace.unverified"))
    if file and not Path(file.path).stat().st_size:
        raise ChooseEngine(t("workspace.invalid"))
    _probe(saved_engine(row, state.secrets), local)
    state.store.record_open(row, file)
    return cid


def candidates(store, file):
    # Do not stat every disconnected network drive when opening a local file.
    return [
        r
        for r in store.list_connections()
        if r["dialect"] in FILE_DIALECTS and r["canonical"] and matches(r, file)
    ]


def open_local(state, value, *, dialect=None, passphrase=None, separate=False):
    """Reuse a unique verified profile or create one after a successful probe.

    A replacement never inherits a binding, including after explicit consent.
    A move can be reconnected explicitly through Edit connection.
    """
    if not value or value == ":memory:":
        raise ValueError(t("workspace.unavailable"))
    file = inspect_file(value)
    store = state.store
    rows = candidates(store, file)
    if len(rows) > 1:
        raise ChooseProfile(rows)
    if rows:
        return open_saved(state, rows[0]["id"])
    if not separate:
        for row in store.list_connections():
            if row["dialect"] not in FILE_DIALECTS:
                continue
            if (
                row["canonical"] == file.path
                or row["database"] == file.path
                or (file.stamp and row["stamp"] == file.stamp)
            ):
                raise Replacement(t("workspace.replaced"))
    kind = dialect or detect(file.path)
    if not kind or kind not in FILE_DIALECTS or not os.stat(file.path).st_size:
        raise ChooseEngine(t("workspace.invalid"))
    config = ConnectionConfig(
        dialect=kind,
        database=file.path,
        must_exist=True,
        file_stamp=file.stamp,
        read_only=file.read_only,
        encryption_key=passphrase,
    )
    _probe(build_engine(config), True)
    with _registration:
        if inspect_file(file.path).stamp != file.stamp:
            raise Replacement(t("workspace.replaced"))
        rows = candidates(store, file)
        if rows:
            if len(rows) > 1:
                raise ChooseProfile(rows)
            return open_saved(state, rows[0]["id"])
        alias = Path(file.path).name
        cid = create_profile(
            state,
            dialect=kind,
            passphrase=passphrase,
            values={
                "name": profile_name(store, alias),
                "alias": alias,
                "database": file.path,
                "file": file,
            },
        )
        store.record_open(store.get_connection(cid), file)
        return cid
