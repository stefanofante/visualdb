"""The local user's identity: one self-declared email, no accounts and no login.

The email is stored in the local settings file. It is passed to PostgreSQL for
definitions with row-level security enabled (see :mod:`dbvisual.app.rls`) and it
decides which *private* saved views are listed. It is a label the user of this
computer chooses, not a verified credential.

An empty identity is allowed. Definitions without RLS work normally; a
definition with RLS enabled refuses to open until an identity is set.
"""

from __future__ import annotations

from dbvisual.i18n import t as tr

from pathlib import Path

from dbvisual.app.app_settings import get_setting, set_setting


def get_identity(data_dir: str | Path | None = None) -> str:
    """Return the current user email, or ``""`` when unset."""
    return str(get_setting("current_user_email", "", data_dir) or "").strip()


def set_identity(email: str, data_dir: str | Path | None = None) -> None:
    """Persist the current user email (empty string clears it).

    Engines already built for RLS definitions carry the previous identity in
    their connections; they are disposed so nothing new is opened with it. Open
    editors notice the change themselves and ask to be reopened.
    """
    set_setting("current_user_email", (email or "").strip(), data_dir)
    from dbvisual.app.analysis.session import end_all
    from dbvisual.app.sheet_service import clear_engine_cache

    clear_engine_cache()
    # A live analysis keeps reading with the identity it was opened under.
    end_all(tr("identity.8b2875d419db"))
    # A notebook kernel holds data read under the previous identity.
    from dbvisual.app.notebook_runtime import stop_all

    stop_all(tr("identity.0f08a55af357"))
