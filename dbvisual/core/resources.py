"""Database identity. Display text and operational identity are independent."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath

from dbvisual.core.connections import FILE_DIALECTS, _DRIVERS
from dbvisual.i18n import t

PORTS = {"postgresql": 5432, "mysql": 3306, "mssql": 1433, "oracle": 1521}
_SECRET = re.compile(
    r"pass|pwd|token|secret|credential|key|authenticator|odbc_connect|signature", re.I
)


def public_options(options):
    return {
        k: v
        for k, v in (options or {}).items()
        if not _SECRET.search(k) and not _SECRET.search(str(v)) and "://" not in str(v)
    }


def endpoint(row):
    """Effective server context, excluding credentials and aliases."""
    dialect = row["dialect"]
    return (
        dialect,
        _DRIVERS.get(dialect),
        (row.get("host") or "").strip().casefold(),
        row.get("port") or PORTS.get(dialect),
        row.get("database") or "",
        row.get("username") or "",
        tuple(row.get("schemas") or ()),
        tuple(sorted(public_options(row.get("options")).items())),
    )


def server_key(row):
    return hashlib.sha256(json.dumps(endpoint(row)).encode()).hexdigest()


@dataclass(frozen=True)
class LocalFile:
    path: str
    stamp: str
    read_only: bool


def inspect_file(value: str) -> LocalFile:
    """Follow links using the filesystem, including Windows reparse points."""
    path = Path(value).expanduser().resolve(strict=True)
    s = path.stat()
    if stat.S_ISDIR(s.st_mode):
        raise IsADirectoryError(str(path))
    if not stat.S_ISREG(s.st_mode):
        raise ValueError(t("workspace.unavailable"))
    birth = getattr(s, "st_birthtime_ns", 0)
    # mtime and size change on every commit. A file number alone is never a
    # lookup key. Network providers can return a zero or synthetic file number.
    stamp = f"{s.st_dev}:{s.st_ino}:{birth}" if s.st_ino else ""
    writable = bool(s.st_mode & 0o222) and os.access(path, os.W_OK)
    if os.name != "nt":
        writable = writable and os.access(path.parent, os.W_OK)
    return LocalFile(str(path), stamp, not writable)


def matches(row, file: LocalFile) -> bool:
    """An old path must still denote this file. Never follow a move by ID alone."""
    original = row.get("canonical") or row.get("database")
    if not original:
        return False
    if row.get("stamp") and row["stamp"] != file.stamp:
        return False
    if original == file.path:
        return True
    try:
        # Handles case-preserving insensitive volumes and live hard links.
        return os.path.samefile(original, file.path)
    except (OSError, ValueError):
        return False


def verified_file(row):
    file = inspect_file(row["database"])
    if not matches(row, file):
        raise ValueError(t("workspace.replaced"))
    return file


def details(row):
    if row["dialect"] in FILE_DIALECTS:
        return row.get("canonical") or row.get("database") or ""
    host = row.get("host") or ""
    port = row.get("port") or PORTS.get(row["dialect"])
    target = f"{host}:{port} / {row.get('database') or ''}"
    # Only these identifiers can appear in the clipboard. Arbitrary driver
    # strings can embed credentials even when their option name looks harmless.
    options = public_options(row.get("options"))
    return " · ".join(
        filter(
            None,
            (
                target,
                row.get("username"),
                ", ".join(row.get("schemas") or []),
                *(
                    str(options[k])
                    for k in ("instance", "service_name", "role", "driver")
                    if k in options
                ),
            ),
        )
    )


def _parts(row):
    path = details(row)
    if row["dialect"] not in FILE_DIALECTS:
        return [path]
    cls = PureWindowsPath if "\\" in path else Path
    return list(cls(path).parent.parts)


def captions(rows):
    """Shortest unambiguous suffix. Distinguish even identical saved profiles."""
    result = {}
    groups = {}
    for row in rows:
        groups.setdefault(row.get("alias") or row["name"], []).append(row)
    for alias, peers in groups.items():
        for row in peers:
            caption = alias
            if len(peers) > 1:
                parts = _parts(row)
                for n in range(1, len(parts) + 1):
                    if sum(_parts(p)[-n:] == parts[-n:] for p in peers) == 1:
                        caption += " — " + "/".join(parts[-n:])
                        break
                else:
                    caption += f" — {details(row)} · {row['name']}"
            result[row["id"]] = caption
    # A user can also choose an alias equal to an automatically qualified one.
    seen = set()
    for cid, text in result.items():
        while text in seen:
            text += f" · {cid}"
        seen.add(text)
        result[cid] = text
    return result
