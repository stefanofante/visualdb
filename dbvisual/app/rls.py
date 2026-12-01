"""Row-level security wiring for PostgreSQL.

dbvisual does not implement RLS: the policies live in PostgreSQL. For a
definition that has RLS switched on, every connection opened for it sets the
session variable ``app.current_user_email`` to the local identity, which the
policies read with ``current_setting('app.current_user_email')``. On other
databases the flag is ignored.

Trust model
    The identity is an email typed into Settings on this machine. Nobody
    verifies it, and whoever can change that setting can present any email. RLS
    driven by it separates the *views* of cooperating users of a shared
    database; it does not protect rows from a user who wants to see them. To
    enforce access between people, give each person their own database login
    and write the policies against ``current_user``.

    PostgreSQL also skips RLS for superusers, roles with ``BYPASSRLS`` and (by
    default) the table owner, so the connection must use an ordinary role.
"""

from __future__ import annotations

from typing import Any

from dbvisual.app.identity import get_identity

RLS_SETTING = "app.current_user_email"

RLS_ROLE_NOTE = (
    "PostgreSQL applies your policies only to an ordinary role: superusers, "
    "BYPASSRLS roles and the table owner are not filtered. The identity email is "
    "self-declared on this computer, so it separates views; it does not "
    "authenticate a person."
)


def is_postgres(connection: dict[str, Any]) -> bool:
    """Return ``True`` if the connection targets PostgreSQL."""
    return connection.get("dialect") == "postgresql"


def rls_available(connection: dict[str, Any]) -> bool:
    """RLS may only be enabled on PostgreSQL connections."""
    return is_postgres(connection)


def rls_session_settings(
    connection: dict[str, Any], rls_enabled: bool, identity: str
) -> dict[str, str]:
    """Return the session settings for RLS, or ``{}`` when not applicable.

    Settings are produced only when RLS is enabled, the connection is PostgreSQL
    and an identity is set. The editors refuse to open an RLS definition without
    an identity (see :func:`open_identity`), so ``{}`` is never used to run an
    RLS definition unfiltered.
    """
    if rls_enabled and is_postgres(connection) and identity:
        return {RLS_SETTING: identity}
    return {}


def open_identity(
    connection: dict[str, Any], rls_enabled: bool
) -> tuple[str, dict[str, str]]:
    """Return ``(identity, session settings)`` for opening a definition.

    Raises ``ValueError`` when the definition needs an identity and none is set.
    """
    identity = get_identity()
    if rls_enabled and rls_available(connection) and not identity:
        raise ValueError(
            "Set your local identity in Settings before opening this "
            "RLS-enabled definition."
        )
    return identity, rls_session_settings(connection, rls_enabled, identity)


def identity_changed(
    connection: dict[str, Any], rls_enabled: bool, opened_as: str
) -> bool:
    """True when an open RLS editor no longer matches the saved identity.

    An editor keeps the database connections it opened, and those carry the
    identity that was current at that time. After the identity is changed the
    editor must be reopened rather than go on reading and writing as before.
    """
    return bool(
        rls_enabled and rls_available(connection) and get_identity() != opened_as
    )
