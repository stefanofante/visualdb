"""Shared application state.

Holds the singletons the UI pages depend on: the local metadata store and the
secret store. Kept tiny and importable so pages and tests can inject their own
temporary instances.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dbvisual.core.events import clear_dispatchers, register_dispatcher
from dbvisual.meta.secrets import SecretStore
from dbvisual.meta.store import MetadataStore


@dataclass(slots=True)
class AppState:
    """Container for the app-wide service singletons."""

    store: MetadataStore
    secrets: SecretStore
    # The WebhookService registered as CRUD dispatcher (None in bare test states).
    webhooks: Any = None
    tasks: Any = None


_state: AppState | None = None


def init_state(
    db_path: str | Path | None = None,
    *,
    use_keyring: bool = True,
    data_dir: str | Path | None = None,
) -> AppState:
    """Create and register the global :class:`AppState`.

    Also registers the webhook dispatcher so committed record changes trigger
    the webhooks configured for their definition. A previous state's sender is
    closed first so its queued notifications are not silently dropped.
    """
    global _state
    from dbvisual.app.webhooks import WebhookService

    if _state is not None and _state.webhooks is not None:
        _state.webhooks.close()
    store = MetadataStore(db_path)
    secrets = SecretStore(use_keyring=use_keyring, data_dir=data_dir)
    webhooks = WebhookService(store, secrets)
    _state = AppState(store=store, secrets=secrets, webhooks=webhooks)

    clear_dispatchers()
    register_dispatcher(webhooks.handle_event)
    # Live analyses reread after every commit made in this application.
    from dbvisual.app.analysis.session import _on_commit

    register_dispatcher(_on_commit)
    return _state


def get_state() -> AppState:
    """Return the initialised :class:`AppState` (initialising defaults if needed)."""
    global _state
    if _state is None:
        _state = init_state()
    return _state


def set_state(state: AppState) -> None:
    """Override the global state (used by tests)."""
    global _state
    _state = state
