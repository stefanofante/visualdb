"""A connection profile and its credentials stay consistent when a store fails.

The keychain and the metadata database are separate stores. Each test makes one
of them fail at a chosen step of create, edit or remove and checks the state the
user is left in: either the previous profile still opens with its previous
credentials, or the leftover is named. A retry after the fault clears succeeds.
"""

from __future__ import annotations

import sqlite3

import pytest
from sqlalchemy.exc import OperationalError

from dbvisual.app import state as app_state
from dbvisual.app.connection_profiles import (
    ProfileError,
    create_profile,
    enc_secret_key,
    remove_profile,
    update_profile,
)
from dbvisual.app.sheet_service import clear_engine_cache, resolve_saved_engine
from dbvisual.core.introspect import list_tables


class FlakyKeychain:
    """A secret store that raises on chosen calls, like a locked keychain."""

    def __init__(self, real) -> None:
        self._real = real
        self.fail_set_on: set[str] = set()  # keys whose write fails
        self.fail_delete = False
        self.fail_get = False

    def set_secret(self, key: str, value: str) -> None:
        if key in self.fail_set_on:
            raise PermissionError(f"keychain locked while storing {value}")
        self._real.set_secret(key, value)

    def get_secret(self, key: str):
        if self.fail_get:
            raise PermissionError("keychain locked")
        return self._real.get_secret(key)

    def delete_secret(self, key: str) -> None:
        if self.fail_delete:
            raise PermissionError("keychain locked")
        self._real.delete_secret(key)

    def get_password(self, connection_id: int):
        return self.get_secret(str(connection_id))


@pytest.fixture
def service(tmp_path, monkeypatch):
    monkeypatch.setattr(app_state, "_state", None)
    state = app_state.init_state(
        tmp_path / "metadata.db", use_keyring=False, data_dir=tmp_path
    )
    state.secrets = FlakyKeychain(state.secrets)
    yield state
    clear_engine_cache()


def _values(name="Sales", host="db.example.test", **extra):
    return {
        "name": name,
        "host": host,
        "port": 5432,
        "database": "sales",
        "username": "ann",
        "options": {"sslmode": "require"},
        **extra,
    }


def _profile(state, connection_id):
    row = state.store.get_connection(connection_id)
    return (
        row and {k: row[k] for k in ("name", "host", "options")},
        state.secrets.get_secret(str(connection_id)),
        state.secrets.get_secret(enc_secret_key(connection_id)),
    )


# -- create ------------------------------------------------------------------


def test_create_stores_row_and_credentials(service) -> None:
    cid = create_profile(
        service, dialect="postgresql", values=_values(), password="pw", passphrase=None
    )
    assert _profile(service, cid) == (
        {"name": "Sales", "host": "db.example.test", "options": {"sslmode": "require"}},
        "pw",
        None,
    )


def test_create_leaves_nothing_when_the_keychain_fails(service, monkeypatch) -> None:
    created: list[int] = []
    real_create = service.store.create_connection

    def spy(**kwargs):
        created.append(real_create(**kwargs))
        return created[-1]

    monkeypatch.setattr(service.store, "create_connection", spy)
    # The password is stored, then the passphrase write fails.
    monkeypatch.setattr(
        service.secrets,
        "set_secret",
        lambda key, value, real=service.secrets.set_secret: (
            (_ for _ in ()).throw(PermissionError("locked"))
            if key.startswith("enckey:")
            else real(key, value)
        ),
    )
    with pytest.raises(ProfileError, match="was not saved") as failed:
        create_profile(
            service,
            dialect="duckdb",
            values=_values(),
            password="pw",
            passphrase="secret-phrase",
        )
    assert "secret-phrase" not in str(failed.value) and "pw" not in str(failed.value)
    assert service.store.list_connections() == []
    # The password written before the failure was taken back as well.
    assert service.secrets.get_secret(str(created[0])) is None

    # Retry once the keychain works again.
    monkeypatch.undo()
    cid = create_profile(
        service, dialect="duckdb", values=_values(), password="pw", passphrase="p2"
    )
    assert _profile(service, cid)[1:] == ("pw", "p2")


def test_create_reports_a_duplicate_name_without_touching_secrets(service) -> None:
    first = create_profile(
        service, dialect="postgresql", values=_values(), password="one"
    )
    with pytest.raises(ProfileError, match="already in use"):
        create_profile(service, dialect="postgresql", values=_values(), password="two")
    assert len(service.store.list_connections()) == 1
    assert service.secrets.get_secret(str(first)) == "one"


# -- edit --------------------------------------------------------------------


def test_edit_keeps_the_previous_profile_when_the_keychain_fails(service) -> None:
    cid = create_profile(
        service, dialect="postgresql", values=_values(), password="old"
    )
    before = _profile(service, cid)
    service.secrets.fail_set_on = {str(cid)}
    with pytest.raises(ProfileError, match="Nothing was changed"):
        update_profile(service, cid, values=_values(host="new-host"), password="new")
    # Row and password are both the old ones: host and password still agree.
    assert _profile(service, cid) == before

    service.secrets.fail_set_on = set()
    update_profile(service, cid, values=_values(host="new-host"), password="new")
    assert _profile(service, cid)[0]["host"] == "new-host"
    assert service.secrets.get_secret(str(cid)) == "new"


def test_edit_restores_credentials_when_the_metadata_store_fails(
    service, monkeypatch
) -> None:
    cid = create_profile(
        service, dialect="duckdb", values=_values(), password="old", passphrase="oldp"
    )
    other = create_profile(service, dialect="postgresql", values=_values(name="Other"))
    before = _profile(service, cid)

    # A duplicate name is refused after the new secrets were written.
    with pytest.raises(ProfileError, match="already in use. Choose another name"):
        update_profile(
            service,
            cid,
            values=_values(name="Other"),
            password="new",
            passphrase="newp",
        )
    assert _profile(service, cid) == before
    assert service.store.get_connection(other)["name"] == "Other"

    # So is a failing database write.
    def broken(*_args, **_kwargs):
        raise OperationalError("UPDATE", {}, Exception("disk I/O error"))

    monkeypatch.setattr(service.store, "update_connection", broken)
    with pytest.raises(ProfileError, match="Nothing was changed"):
        update_profile(service, cid, values=_values(host="h2"), password="new")
    assert _profile(service, cid) == before

    monkeypatch.undo()
    update_profile(service, cid, values=_values(host="h2"), password="new")
    assert _profile(service, cid) == (
        {"name": "Sales", "host": "h2", "options": {"sslmode": "require"}},
        "new",
        "oldp",  # not given: kept
    )


def test_edit_changes_nothing_when_the_keychain_cannot_be_read(service) -> None:
    cid = create_profile(
        service, dialect="postgresql", values=_values(), password="old"
    )
    service.secrets.fail_get = True
    with pytest.raises(ProfileError, match="could not be read"):
        update_profile(service, cid, values=_values(host="h2"), password="new")
    service.secrets.fail_get = False
    assert _profile(service, cid)[0]["host"] == "db.example.test"
    assert service.secrets.get_secret(str(cid)) == "old"


def test_edit_says_so_when_the_old_password_cannot_be_put_back(
    service, monkeypatch
) -> None:
    cid = create_profile(
        service, dialect="postgresql", values=_values(), password="old"
    )
    create_profile(service, dialect="postgresql", values=_values(name="Other"))
    real_set = service.secrets.set_secret
    calls = []

    def set_once(key, value):
        calls.append(value)
        if len(calls) > 1:  # the restore of the old password fails
            raise PermissionError("locked")
        real_set(key, value)

    monkeypatch.setattr(service.secrets, "set_secret", set_once)
    with pytest.raises(ProfileError, match="enter the password again"):
        update_profile(service, cid, values=_values(name="Other"), password="new")
    # Explicit and recoverable: the profile exists and can be edited again.
    monkeypatch.undo()
    update_profile(service, cid, values=_values(), password="again")
    assert service.secrets.get_secret(str(cid)) == "again"


def test_edit_of_a_removed_connection_is_reported(service) -> None:
    with pytest.raises(ProfileError, match="no longer exists"):
        update_profile(service, 12345, values=_values(), password="x")
    assert service.secrets.get_secret("12345") is None


# -- remove ------------------------------------------------------------------


def test_remove_deletes_row_and_credentials(service) -> None:
    cid = create_profile(
        service, dialect="duckdb", values=_values(), password="pw", passphrase="pp"
    )
    assert remove_profile(service, cid) == []
    assert _profile(service, cid) == (None, None, None)


def test_remove_reports_a_credential_it_could_not_delete(service) -> None:
    cid = create_profile(service, dialect="postgresql", values=_values(), password="pw")
    service.secrets.fail_delete = True
    warnings = remove_profile(service, cid)
    assert len(warnings) == 1 and str(cid) in warnings[0] and "pw" not in warnings[0]
    assert service.store.get_connection(cid) is None  # the connection is gone
    # A new connection never inherits the leftover: ids are random.
    service.secrets.fail_delete = False
    new = create_profile(service, dialect="postgresql", values=_values())
    assert new != cid and service.secrets.get_secret(str(new)) is None


def test_remove_changes_nothing_when_the_metadata_store_fails(
    service, monkeypatch
) -> None:
    cid = create_profile(service, dialect="postgresql", values=_values(), password="pw")

    def broken(_id):
        raise OperationalError("DELETE", {}, Exception("database is locked"))

    monkeypatch.setattr(service.store, "delete_connection", broken)
    with pytest.raises(ProfileError, match="Nothing was changed"):
        remove_profile(service, cid)
    monkeypatch.undo()
    assert _profile(service, cid)[1] == "pw"
    assert remove_profile(service, cid) == []


# -- the previous profile really still opens ----------------------------------


def test_failed_edit_leaves_a_connection_that_still_opens(service, tmp_path) -> None:
    old_file, new_file = tmp_path / "old.db", tmp_path / "new.db"
    for path, table in ((old_file, "old_table"), (new_file, "new_table")):
        con = sqlite3.connect(path)
        con.execute(f"create table {table} (id integer primary key)")
        con.commit()
        con.close()
    values = {"name": "Files", "host": None, "port": None, "username": None}
    cid = create_profile(
        service,
        dialect="sqlite",
        values={**values, "database": str(old_file), "options": {}},
    )
    engine, metadata = resolve_saved_engine(
        service.store.get_connection(cid), service.secrets
    )
    assert list_tables(metadata) == ["old_table"]

    service.secrets.fail_set_on = {str(cid)}
    with pytest.raises(ProfileError):
        update_profile(
            service,
            cid,
            values={**values, "database": str(new_file), "options": {}},
            password="unused",
        )
    # Reopen: still the old file, through a freshly resolved engine.
    clear_engine_cache()
    _engine, metadata = resolve_saved_engine(
        service.store.get_connection(cid), service.secrets
    )
    assert list_tables(metadata) == ["old_table"]

    service.secrets.fail_set_on = set()
    update_profile(
        service, cid, values={**values, "database": str(new_file), "options": {}}
    )
    _engine, metadata = resolve_saved_engine(
        service.store.get_connection(cid), service.secrets
    )
    assert list_tables(metadata) == ["new_table"]
