"""Fetch and verify DBVisual desktop packages from a published GitHub release."""

import argparse
import hashlib
import json
import os
import re
import tempfile
import tomllib
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = "stefanofante/visualdb"
PLATFORM_FILES = {"windows": "Windows-x64-Setup.exe", "macos": "macOS-arm64.dmg"}
EDITIONS = {"standard": "DBVisual", "acustica": "DBVisual-ACUSTICA"}
LEGACY_VERSIONS = {"1.2.0.0", "1.2.1.0", "1.2.2.0"}
FIRST_ACUSTICA = (1, 2, 4, 0)
INTEGRATED_ACUSTICA = (1, 2, 6, 0)


def editions_for(version: str, edition: str) -> list[str]:
    """The release version determines which packages must be present."""
    number = tuple(map(int, version.partition("-rc.")[0].split(".")))
    separate = FIRST_ACUSTICA <= number < INTEGRATED_ACUSTICA
    if edition == "acustica" and number >= INTEGRATED_ACUSTICA:
        raise SystemExit(
            "ACUSTICA is included in DBVisual. Choose Open demo database on Home."
        )
    if edition == "all":
        return list(EDITIONS) if separate else ["standard"]
    return [edition]


def installer_name(platform: str, version: str, edition: str = "standard") -> str:
    return f"{EDITIONS[edition]}-{version}-{PLATFORM_FILES[platform]}"


def select_installers(
    version: str, available: set[str], edition: str = "all", platform: str | None = None
) -> list[str]:
    platforms = [platform] if platform else list(PLATFORM_FILES)
    editions = editions_for(version, edition)
    names = [installer_name(p, version, e) for e in editions for p in platforms]
    if (
        version in LEGACY_VERSIONS
        and editions == ["standard"]
        and not any(installer_name(p, version) in available for p in PLATFORM_FILES)
    ):
        names = [f"DBVisual-{PLATFORM_FILES[p]}" for p in platforms]
    if missing := set(names) - available:
        raise SystemExit(
            f"Missing installers in release v{version}: {', '.join(sorted(missing))}"
        )
    return names


def download_asset(asset: dict, destination: Path) -> None:
    digest_info = asset.get("digest")
    size = asset.get("size")
    if not isinstance(digest_info, str) or not re.fullmatch(
        "sha256:[0-9a-fA-F]{64}", digest_info
    ):
        raise ValueError(f"Missing or invalid SHA-256 for {destination.name}")
    if not isinstance(size, int) or size <= 0:
        raise ValueError(f"Invalid size for {destination.name}")
    expected = digest_info.removeprefix("sha256:").lower()
    if destination.is_file() and destination.stat().st_size == size:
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
        if temporary.stat().st_size != size or digest.hexdigest() != expected:
            raise ValueError(f"Size or checksum mismatch for {destination.name}")
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--edition",
        choices=["all", *EDITIONS],
        help="ACUSTICA is a separate package only for 1.2.4.x and 1.2.5.x.",
    )
    parser.add_argument(
        "--tag", help="Release tag, e.g. v1.2.5.0. Defaults to the checkout version."
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--platform", choices=PLATFORM_FILES, help="Download one platform only."
    )
    mode.add_argument(
        "--print-name",
        choices=PLATFORM_FILES,
        help="Print build filename(s) without downloading. Defaults to DBVisual.",
    )
    args = parser.parse_args(argv)
    if args.tag is None:
        with (ROOT / "pyproject.toml").open("rb") as stream:
            version = tomllib.load(stream)["project"]["version"].replace("rc", "-rc.")
    else:
        if not re.fullmatch(r"v\d+\.\d+\.\d+\.\d+(?:-rc\.\d+)?", args.tag):
            parser.error("Expected a release tag such as v1.2.5.0 or v1.2.5.0-rc.1")
        version = args.tag[1:]
    selection = args.edition or ("standard" if args.print_name else "all")
    editions = editions_for(version, selection)
    if args.print_name:
        for edition in editions:
            print(installer_name(args.print_name, version, edition))
        return
    tag = "v" + version
    api = f"https://api.github.com/repos/{REPOSITORY}/releases/tags/{tag}"
    request: str | Request = api
    if token := os.getenv("DBVISUAL_GITHUB_TOKEN"):
        request = Request(api)
        request.add_unredirected_header("Authorization", f"Bearer {token}")
    try:
        with urlopen(request, timeout=30) as response:
            release = json.load(response)
    except HTTPError as error:
        if error.code == 404:
            raise SystemExit(
                f"No public release for {tag}. Check the tag or checkout."
            ) from error
        raise
    assets = {a["name"]: a for a in release["assets"]}
    names = select_installers(
        version, set(assets), selection, args.platform
    )
    folder = ROOT / "installers" / tag
    folder.mkdir(parents=True, exist_ok=True)
    for name in names:
        asset = assets[name]
        print(f"Downloading or verifying {name} ...", flush=True)
        download_asset(asset, folder / name)
        print(f"{folder / name}  {asset['size']} bytes  {asset['digest']}")


if __name__ == "__main__":
    main()
