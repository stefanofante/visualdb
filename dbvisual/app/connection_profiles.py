"""Save and remove connection profiles together with their credentials.

A connection profile lives in two stores that cannot share a transaction: its
row in the metadata database and, in the secret store (OS keychain or encrypted
vault), its password and the passphrase of an encrypted file. Either store can
fail on its own: a locked or denied keychain, a full disk, a duplicate name.

The functions here order the writes and undo the first one when the second
fails, so that after any single failure the user is in one of two states:

* **nothing changed** - the previous profile, with its previous credentials,
  still opens (create, edit and the first step of remove); or
* **an explicit, recoverable leftover** - named in the error or warning text:
  a profile whose credentials must be entered again, or a stored secret that no
  profile uses any more.

Both are reported through :class:`ProfileError` (the operation did not happen)
or the list of warnings returned by :func:`remove_profile` (it happened, with a
leftover).
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from dbvisual.app.sheet_service import clear_engine_cache
from dbvisual.app.state import AppState

logger = logging.getLogger("dbvisual.connections")

_ROW_FIELDS = ("name", "host", "port", "database", "username", "options", "schemas")


class ProfileError(RuntimeError):
    """A profile could not be saved or removed; the message is for the user."""


def enc_secret_key(connection_id: int) -> str:
    """SecretStore key holding a connection's file encryption passphrase."""
    return f"enckey:{connection_id}"


def _secret_keys(connection_id: int) -> tuple[str, str]:
    """``(password key, passphrase key)`` of a connection."""
    return str(connection_id), enc_secret_key(connection_id)


def _restore_secrets(state: AppState, previous: dict[str, str | None]) -> bool:
    """Put secrets back to ``previous`` (``None`` = absent); ``False`` if any failed."""
    restored = True
    for key, value in previous.items():
        try:
            if value is None:
                state.secrets.delete_secret(key)
            else:
                state.secrets.set_secret(key, value)
        except Exception:
            restored = False
            logger.exception("Could not restore a connection secret")
    return restored


def _write_secrets(state: AppState, wanted: dict[str, str], written: list[str]) -> None:
    """Store ``wanted``; ``written`` collects the keys that were stored.

    When a write raises, only the keys already in ``written`` hold a new value
    and need to be put back.
    """
    for key, value in wanted.items():
        state.secrets.set_secret(key, value)
        written.append(key)


def _keychain_reason(exc: Exception) -> str:
    """Name the failure without echoing text that may contain a secret."""
    return type(exc).__name__


def create_profile(
    state: AppState,
    *,
    dialect: str,
    values: dict[str, Any],
    password: str | None = None,
    passphrase: str | None = None,
) -> int:
    """Create a profile and store its credentials; return the new id.

    ``values`` holds ``name``, ``host``, ``port``, ``database``, ``username``
    and ``options``. On failure nothing is left behind, unless the message says
    otherwise.
    """
    try:
        connection_id = state.store.create_connection(dialect=dialect, **values)
    except IntegrityError:
        raise ProfileError(
            "That connection name is already in use. Choose another name."
        ) from None
    except SQLAlchemyError as exc:
        raise ProfileError(f"The connection could not be saved: {exc}") from exc

    password_key, passphrase_key = _secret_keys(connection_id)
    wanted = {
        key: value
        for key, value in ((password_key, password), (passphrase_key, passphrase))
        if value
    }
    written: list[str] = []
    try:
        _write_secrets(state, wanted, written)
    except Exception as exc:
        logger.exception("Could not store the credentials of a new connection")
        # Take the profile back: without its password it would only fail later
        # with a confusing login error.
        _restore_secrets(state, dict.fromkeys(written))
        try:
            state.store.delete_connection(connection_id)
        except SQLAlchemyError:
            logger.exception("Could not remove a connection saved without secrets")
            raise ProfileError(
                "The credentials could not be stored in the system keychain "
                f"({_keychain_reason(exc)}). The connection was saved without "
                "them: edit it and enter the password again."
            ) from exc
        raise ProfileError(
            "The credentials could not be stored in the system keychain "
            f"({_keychain_reason(exc)}). The connection was not saved."
        ) from exc
    clear_engine_cache()
    return connection_id


def update_profile(
    state: AppState,
    connection_id: int,
    *,
    values: dict[str, Any],
    password: str | None = None,
    passphrase: str | None = None,
) -> None:
    """Change a profile and, when given, its credentials.

    ``password``/``passphrase`` left as ``None`` keep the stored secret. If
    either store fails, the row and the secrets are as they were before the
    call, so the previous profile keeps working and the edit can be retried.
    """
    row = state.store.get_connection(connection_id)
    if row is None:
        raise ProfileError("This connection no longer exists.")
    password_key, passphrase_key = _secret_keys(connection_id)
    wanted = {
        key: value
        for key, value in ((password_key, password), (passphrase_key, passphrase))
        if value
    }
    try:
        # Read what is about to be replaced before touching anything.
        previous = {key: state.secrets.get_secret(key) for key in wanted}
    except Exception as exc:
        raise ProfileError(
            "The system keychain could not be read "
            f"({_keychain_reason(exc)}). Nothing was changed."
        ) from exc

    written: list[str] = []

    def unchanged(reason: str) -> ProfileError:
        if _restore_secrets(state, {key: previous[key] for key in written}):
            return ProfileError(f"{reason} Nothing was changed.")
        return ProfileError(
            f"{reason} The previous password could not be put back either: "
            "edit the connection and enter the password again."
        )

    try:
        _write_secrets(state, wanted, written)
    except Exception as exc:
        logger.exception("Could not store the credentials of an edited connection")
        raise unchanged(
            "The credentials could not be stored in the system keychain "
            f"({_keychain_reason(exc)})."
        ) from exc
    try:
        updated = state.store.update_connection(connection_id, **values)
    except IntegrityError:
        raise unchanged(
            "That connection name is already in use. Choose another name."
        ) from None
    except SQLAlchemyError as exc:
        raise unchanged(f"The connection could not be saved: {exc}.") from exc
    if not updated:
        # Removed in another window between the read above and this write.
        _restore_secrets(state, dict.fromkeys(written))
        raise ProfileError("This connection no longer exists.")
    clear_engine_cache()


def remove_profile(state: AppState, connection_id: int) -> list[str]:
    """Remove a profile and its credentials; return warnings for the user.

    The row goes first. If the secrets then cannot be deleted, the connection
    is gone and what remains is a secret nothing refers to, which is reported.
    If the row cannot be deleted, nothing changed.
    """
    try:
        state.store.delete_connection(connection_id)
    except SQLAlchemyError as exc:
        raise ProfileError(
            f"The connection could not be removed: {exc}. Nothing was changed."
        ) from exc
    clear_engine_cache()
    warnings: list[str] = []
    for key in _secret_keys(connection_id):
        try:
            state.secrets.delete_secret(key)
        except Exception as exc:
            logger.exception("Could not delete a secret of a removed connection")
            warnings.append(
                "The connection was removed, but a stored credential could not be "
                f"deleted from the system keychain ({_keychain_reason(exc)}). "
                f"It is kept there under the name “{key}” of the service "
                "“dbvisual” and can be deleted with the system's keychain tool."
            )
            break
    return warnings


def row_values(data: dict[str, Any]) -> dict[str, Any]:
    """Pick and normalise the metadata columns from collected form data."""
    port = data.get("port")
    return {
        "name": data["name"],
        "host": data.get("host") or None,
        "port": int(port) if port else None,
        "database": data.get("database") or None,
        "username": data.get("username") or None,
        "options": data.get("options") or {},
        "schemas": data.get("schemas") or [],
    }


__all__ = [
    "ProfileError",
    "create_profile",
    "enc_secret_key",
    "remove_profile",
    "row_values",
    "update_profile",
]
