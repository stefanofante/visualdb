"""Download the public installer assets matching this checkout into installers/vTAG/."""

import argparse
import hashlib
import json
import tempfile
import tomllib
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = "stefanofante/visualdb"
PLATFORM_FILES = {"windows": "Windows-x64-Setup.exe", "macos": "macOS-arm64.dmg"}
LEGACY_VERSIONS = {"1.2.0.0", "1.2.1.0", "1.2.2.0"}


def installer_name(platform: str, version: str) -> str:
    return f"DBVisual-{version}-{PLATFORM_FILES[platform]}"


def select_installers(version: str, available: set[str]) -> list[str]:
    names = [installer_name(platform, version) for platform in PLATFORM_FILES]
    if version in LEGACY_VERSIONS and available.isdisjoint(names):
        names = [f"DBVisual-{suffix}" for suffix in PLATFORM_FILES.values()]
    if missing := set(names) - available:
        raise SystemExit(
            f"Missing installers in release v{version}: {', '.join(sorted(missing))}"
        )
    return names


def download_asset(asset: dict, destination: Path) -> None:
    expected = asset["digest"].removeprefix("sha256:")
    if destination.is_file():
        with destination.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() == expected:
                return
    digest = hashlib.sha256()
    with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as output:
        temporary = Path(output.name)
    try:
        with (
            urlopen(asset["browser_download_url"], timeout=90) as response,
            temporary.open("wb") as target,
        ):
            while chunk := response.read(1024 * 1024):
                target.write(chunk)
                digest.update(chunk)
        if temporary.stat().st_size != asset["size"] or digest.hexdigest() != expected:
            raise ValueError(f"Size or checksum mismatch for {destination.name}")
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--print-name",
        choices=PLATFORM_FILES,
        help="Print the filename for a new build without downloading.",
    )
    args = parser.parse_args()
    with (ROOT / "pyproject.toml").open("rb") as stream:
        version = tomllib.load(stream)["project"]["version"].replace("rc", "-rc.")
    if args.print_name:
        print(installer_name(args.print_name, version))
        return
    tag = "v" + version
    api = f"https://api.github.com/repos/{REPOSITORY}/releases/tags/{tag}"
    try:
        with urlopen(api, timeout=30) as response:
            release = json.load(response)
    except HTTPError as error:
        if error.code == 404:
            raise SystemExit(
                f"No public release for {tag}. Check which revision is open."
            ) from error
        raise
    assets = {a["name"]: a for a in release["assets"]}
    names = select_installers(version, set(assets))
    folder = ROOT / "installers" / tag
    folder.mkdir(parents=True, exist_ok=True)
    for name in names:
        print(f"Downloading or verifying {name} ...", flush=True)
        download_asset(assets[name], folder / name)
        print(folder / name)


if __name__ == "__main__":
    main()
