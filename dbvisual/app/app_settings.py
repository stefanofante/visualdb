"""Local application settings stored in ``settings.json``.

Small key/value helpers over the one settings file shared by the startup mode,
the AI configuration and the identity email. Secrets never live here (they stay
in :class:`~dbvisual.meta.secrets.SecretStore`).

A settings file that cannot be parsed must not stop the application: it is set
aside as ``settings.json.corrupt-<timestamp>`` for inspection and defaults are
used, because the launcher reads the file before any window exists to report an
error in.
"""

from __future__ import annotations

from dbvisual.i18n import t as tr

import json
import logging
import os
from datetime import datetime
from pathlib import Path
from typing import Any

from filelock import FileLock
from platformdirs import user_data_dir

from dbvisual.meta.local_files import atomic_write

_APP_NAME = "dbvisual"
logger = logging.getLogger("dbvisual.settings")


def data_dir(data_dir: str | Path | None = None) -> Path:
    """Return the user data directory (where metadata, attachments, vault live)."""
    base = (
        Path(data_dir)
        if data_dir is not None
        else Path(user_data_dir(_APP_NAME, appauthor=False))
    )
    base.mkdir(parents=True, exist_ok=True)
    return base


def _settings_path(dir_override: str | Path | None = None) -> Path:
    return data_dir(dir_override) / "settings.json"


def load_settings(dir_override: str | Path | None = None) -> dict[str, Any]:
    """Return all settings; an unreadable file is set aside and yields ``{}``."""
    path = _settings_path(dir_override)
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    try:
        data = json.loads(text)
        if not isinstance(data, dict):
            raise ValueError(
                tr("app_settings.the_settings_file_does_not_hold_a_4e5bd1")
            )
    except ValueError as exc:  # JSONDecodeError is a ValueError
        _set_aside(path, exc)
        return {}
    return data


def _set_aside(path: Path, reason: Exception) -> None:
    """Rename a damaged settings file so it can be recovered by hand."""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = path.with_name(f"{path.name}.corrupt-{stamp}")
    try:
        os.replace(path, backup)
    except OSError:
        logger.exception("Could not set aside the damaged settings file %s", path)
        return
    logger.error(
        "Settings file was unreadable (%s); kept as %s and defaults are in use.",
        reason,
        backup.name,
    )


def get_setting(
    key: str, default: Any = None, dir_override: str | Path | None = None
) -> Any:
    """Return a persisted setting value (or ``default``)."""
    return load_settings(dir_override).get(key, default)


def set_setting(key: str, value: Any, dir_override: str | Path | None = None) -> None:
    """Persist a single setting value."""
    update_settings({key: value}, dir_override)


def update_settings(
    values: dict[str, Any], dir_override: str | Path | None = None
) -> None:
    """Merge ``values`` into the settings file under a cross-process lock."""
    path = _settings_path(dir_override)
    with FileLock(str(path) + ".lock", timeout=10):
        data = load_settings(dir_override)
        data.update(values)
        atomic_write(path, json.dumps(data).encode("utf-8"))


def get_startup_mode(dir_override: str | Path | None = None) -> str:
    """Preferred startup mode: ``"desktop"`` (default) or ``"web"``."""
    mode = get_setting("startup_mode", "desktop", dir_override)
    return mode if mode in ("desktop", "web") else "desktop"


def set_startup_mode(mode: str, dir_override: str | Path | None = None) -> None:
    """Persist the preferred startup mode."""
    set_setting(
        "startup_mode", mode if mode in ("desktop", "web") else "desktop", dir_override
    )


def get_appearance(dir_override: str | Path | None = None) -> dict[str, str]:
    settings = load_settings(dir_override)
    return {
        key: settings.get(key) if settings.get(key) in choices else default
        for key, choices, default in (
            ("display_density", ("compact", "standard", "large"), "compact"),
            ("theme", ("system", "light", "dark"), "system"),
        )
    }


def get_language(dir_override: str | Path | None = None) -> str:
    value = get_setting("language", "system", dir_override)
    return (
        value if value in ("system", "en", "it", "fr", "de", "es", "pt") else "system"
    )


def set_language(value: str, dir_override: str | Path | None = None) -> None:
    if value not in ("system", "en", "it", "fr", "de", "es", "pt"):
        raise ValueError(tr("app_settings.unknown_language_preference_decca0"))
    set_setting("language", value, dir_override)


def set_appearance(
    key: str, value: str, dir_override: str | Path | None = None
) -> None:
    choices = {
        "display_density": ("compact", "standard", "large"),
        "theme": ("system", "light", "dark"),
    }
    if key not in choices or value not in choices[key]:
        raise ValueError(tr("app_settings.unknown_appearance_preference_d56058"))
    set_setting(key, value, dir_override)
