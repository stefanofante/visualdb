"""Check the exact native packages staged on an ephemeral Actions runner."""

import argparse
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

from desktop_metadata import project_version
from download_installers import installer_name

EDITIONS = {"standard": "DBVisual", "acustica": "DBVisual ACUSTICA"}


def packages(platform, folder):
    entries = {}
    version = project_version().replace("rc", "-rc.")
    for edition in EDITIONS:
        filename = installer_name(platform, version, edition)
        with (folder / filename).open("rb") as stream:
            size = os.fstat(stream.fileno()).st_size
            if size == 0:
                raise ValueError(f"{filename} is empty")
            entries[filename] = [size, hashlib.file_digest(stream, "sha256").hexdigest()]
    return entries


def receipt(platform, folder, path, check):
    entries = packages(platform, folder)
    if check:
        if entries != json.loads(path.read_text(encoding="utf-8")):
            raise ValueError(f"Unverified installer bytes for {platform}")
    else:
        path.write_text(json.dumps(entries), encoding="utf-8")
    print(json.dumps(entries, indent=2))


def persistence(create):
    from platformdirs import user_data_path

    if os.getenv("GITHUB_ACTIONS") != "true":
        raise RuntimeError("Requires a clean ephemeral runner")
    for profile in ("dbvisual", "DBVisual-ACUSTICA"):
        root = user_data_path(profile, appauthor=False)
        db = root / "upgrade-check.sqlite"
        if create:
            root.mkdir(parents=True, exist_ok=True)
            if db.exists():
                raise FileExistsError(db)
        elif not db.is_file():
            raise FileNotFoundError(db)
        conn = sqlite3.connect(db)
        try:
            if create:
                conn.execute("create table retained (k integer primary key, v text)")
                conn.execute("insert into retained values (7, ?)", (profile,))
                conn.commit()
            if conn.execute("select * from retained").fetchall() != [(7, profile)]:
                raise ValueError(f"User data changed in {profile}")
        finally:
            conn.close()


def previous():
    """Install the public baseline at the same path used by the upgrade test."""
    platform = "windows" if os.name == "nt" else "macos"
    version = "1.2.5.0"
    if os.getenv("GITHUB_ACTIONS") != "true":
        raise RuntimeError("Requires a clean ephemeral runner")
    subprocess.run([sys.executable, "scripts/download_installers.py", "--tag", "v" + version,
                    "--platform", platform], check=True)
    for edition, name in EDITIONS.items():
        package = Path("installers", "v" + version, installer_name(platform, version, edition)).resolve()
        if platform == "windows":
            subprocess.run([package, "/VERYSILENT", "/NORESTART", "/SUPPRESSMSGBOXES"], check=True)
            binary = Path(os.environ["LOCALAPPDATA"], "Programs", name, name + ".exe")
        else:
            mount = Path(os.environ["RUNNER_TEMP"]) / "baseline"
            dest = mount.parent / (name + ".app")
            subprocess.run(["hdiutil", "verify", package], check=True)
            subprocess.run(["hdiutil", "attach", package, "-readonly", "-nobrowse", "-mountpoint", mount], check=True)
            try:
                subprocess.run(["ditto", mount / dest.name, dest], check=True)
            finally:
                subprocess.run(["hdiutil", "detach", mount], check=True)
            binary = dest / "Contents" / "MacOS" / name
        if not binary.is_file():
            raise FileNotFoundError(binary)
        print("Installed baseline", binary)
    persistence(True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["record", "verify", "previous", "retained"])
    parser.add_argument("--platform", choices=["windows", "macos"])
    parser.add_argument("--directory", type=Path, default=Path("installers"))
    parser.add_argument("--receipt", type=Path)
    options = parser.parse_args()
    if options.action == "previous":
        previous()
    elif options.action == "retained":
        persistence(False)
    else:
        receipt(options.platform, options.directory, options.receipt, options.action == "verify")
