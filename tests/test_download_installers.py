"""CLI and integrity checks for the public desktop downloads."""

import hashlib
import io
import json
from urllib.error import HTTPError

import pytest

from scripts import download_installers as dl

VERSION = "1.2.5.0"
WINDOWS = "Windows-x64-Setup.exe"
MAC = "macOS-arm64.dmg"
NAMES = [
    f"{product}-{VERSION}-{suffix}"
    for product in ("DBVisual", "DBVisual-ACUSTICA")
    for suffix in (WINDOWS, MAC)
]


def metadata(name):
    data = name.encode()
    return {
        "name": name,
        "size": len(data),
        "digest": "sha256:" + hashlib.sha256(data).hexdigest(),
        "browser_download_url": "https://example.test/" + name,
    }


@pytest.fixture
def checkout(monkeypatch, tmp_path):
    (tmp_path / "pyproject.toml").write_text('[project]\nversion = "1.2.5.0"\n')
    monkeypatch.delenv("DBVISUAL_GITHUB_TOKEN", raising=False)
    monkeypatch.setattr(dl, "ROOT", tmp_path)
    return tmp_path


@pytest.mark.parametrize(
    "args,expected",
    [
        ([], NAMES),
        (["--edition", "standard"], NAMES[:2]),
        (["--edition", "acustica"], NAMES[2:]),
        (["--platform", "windows"], NAMES[::2]),
        (["--edition", "acustica", "--platform", "macos"], [NAMES[3]]),
    ],
)
def test_download_selection_and_cached_files(checkout, monkeypatch, args, expected):
    calls = []

    def fetch(url, timeout):
        if (
            url
            == "https://api.github.com/repos/stefanofante/visualdb/releases/tags/v1.2.5.0"
        ):
            assets = [metadata(n) for n in [*reversed(NAMES), "notes.txt"]]
            return io.BytesIO(json.dumps({"assets": assets}).encode())
        calls.append(url.rsplit("/", 1)[1])
        return io.BytesIO(calls[-1].encode())

    monkeypatch.setattr(dl, "urlopen", fetch)
    dl.main(args)
    dl.main(args)
    assert calls == expected
    folder = checkout / "installers" / "v1.2.5.0"
    assert {p.name: p.read_bytes() for p in folder.iterdir()} == {
        name: name.encode() for name in expected
    }


@pytest.mark.parametrize(
    "edition,names", [(None, NAMES[:1]), ("acustica", NAMES[2:3]), ("all", NAMES[::2])]
)
def test_print_name_stays_offline(checkout, monkeypatch, capsys, edition, names):
    monkeypatch.setattr(
        dl, "urlopen", lambda *a, **k: pytest.fail("unexpected download")
    )
    dl.main(["--print-name", "windows"] + (["--edition", edition] if edition else []))
    assert capsys.readouterr().out.splitlines() == names
    assert not (checkout / "installers").exists()


@pytest.mark.parametrize(
    "version", ["1.2.0.0", "1.2.1.0", "1.2.2.0", "1.2.3.0", "1.2.3.4-rc.2"]
)
def test_standard_only_releases(version):
    part = "" if version in dl.LEGACY_VERSIONS else version + "-"
    names = [f"DBVisual-{part}{suffix}" for suffix in (WINDOWS, MAC)]
    assert dl.select_installers(version, set(names)) == names
    with pytest.raises(SystemExit, match="ACUSTICA"):
        dl.select_installers(version, set(names), "acustica")


@pytest.mark.parametrize("version", ["1.2.4.0", "1.2.4.1", VERSION, "1.2.5.1-rc.1"])
def test_incomplete_releases_never_silently_drop_an_edition(version):
    names = [n.replace(VERSION, version) for n in NAMES]
    for partial in (names[:2], names[:3], names[1:]):
        with pytest.raises(SystemExit, match="Missing installers"):
            dl.select_installers(version, set(partial))
    assert dl.select_installers(version, set(names[:2]), "standard") == names[:2]


def test_tag_uses_release_filenames_without_changing_checkout(checkout, monkeypatch):
    legacy = f"DBVisual-{MAC}"

    def fetch(url, timeout):
        if url.endswith("/tags/v1.2.2.0"):
            return io.BytesIO(json.dumps({"assets": [metadata(legacy)]}).encode())
        assert url.endswith("/" + legacy)
        return io.BytesIO(legacy.encode())

    monkeypatch.setattr(dl, "urlopen", fetch)
    dl.main(["--tag", "v1.2.2.0", "--platform", "macos"])
    assert (checkout / "installers" / "v1.2.2.0" / legacy).is_file()
    with pytest.raises(SystemExit):
        dl.main(["--tag", "../bad"])


@pytest.mark.parametrize(
    "field,value", [("digest", None), ("digest", "md5:abc"), ("size", 0)]
)
def test_invalid_metadata_fails_before_download(tmp_path, field, value):
    with pytest.raises(ValueError):
        dl.download_asset({**metadata("file"), field: value}, tmp_path / "file")
    assert not list(tmp_path.iterdir())


def test_failed_download_preserves_existing_file_and_cleans_up(tmp_path, monkeypatch):
    destination = tmp_path / "file"
    destination.write_bytes(b"file")
    monkeypatch.setattr(dl, "urlopen", lambda *a, **k: io.BytesIO(b"file"))
    with pytest.raises(ValueError, match="Size or checksum"):
        dl.download_asset({**metadata("file"), "size": 6}, destination)
    destination.write_bytes(b"oops")
    monkeypatch.setattr(dl, "urlopen", lambda *a, **k: io.BytesIO(b"evil"))
    with pytest.raises(ValueError, match="Size or checksum"):
        dl.download_asset(metadata("file"), destination)
    assert destination.read_bytes() == b"oops"
    assert list(tmp_path.iterdir()) == [destination]
    monkeypatch.setattr(dl, "urlopen", lambda *a, **k: io.BytesIO(b"file"))
    dl.download_asset(metadata("file"), destination)
    assert destination.read_bytes() == b"file"


def test_ci_token_only_goes_to_github_metadata(checkout, monkeypatch):
    monkeypatch.setenv("DBVISUAL_GITHUB_TOKEN", "test-token")
    name = NAMES[0]

    def fetch(request, timeout):
        if isinstance(request, dl.Request):
            assert request.host == "api.github.com"
            assert request.unredirected_hdrs == {"Authorization": "Bearer test-token"}
            assert "Authorization" not in request.headers
            return io.BytesIO(json.dumps({"assets": [metadata(name)]}).encode())
        assert request == metadata(name)["browser_download_url"]
        return io.BytesIO(name.encode())

    monkeypatch.setattr(dl, "urlopen", fetch)
    dl.main(["--platform", "windows", "--edition", "standard"])


def test_unpublished_tag(checkout, monkeypatch):
    def missing(url, timeout):
        raise HTTPError(url, 404, "missing", {}, None)

    monkeypatch.setattr(dl, "urlopen", missing)
    with pytest.raises(SystemExit, match="No public release for v1.2.5.0"):
        dl.main([])


@pytest.mark.parametrize("version", ["1.2.6.0-rc.1", "1.2.6.0", "1.2.6.1", "2.0.0.0"])
def test_integrated_release_requires_exactly_the_two_platforms(version, capsys):
    names = [name.replace(VERSION, version) for name in NAMES]
    assert dl.select_installers(version, set(names[:2])) == names[:2]
    assert dl.select_installers(version, set(names)) == names[:2]
    for platform, expected in zip(("windows", "macos"), names[:2]):
        assert dl.select_installers(version, {expected}, platform=platform) == [expected]
        with pytest.raises(SystemExit, match="Missing installers"):
            dl.select_installers(version, {expected})
        dl.main(["--print-name", platform, "--edition", "all", "--tag", "v" + version])
        assert capsys.readouterr().out.splitlines() == [expected]
    with pytest.raises(SystemExit, match="ACUSTICA is included"):
        dl.main(["--print-name", "macos", "--edition", "acustica", "--tag", "v" + version])
    with pytest.raises(SystemExit, match="ACUSTICA is included"):
        dl.select_installers(version, set(names), "acustica")


def test_integrated_download_gets_only_the_dbvisual_binaries(checkout, monkeypatch):
    names = [name.replace(VERSION, "1.2.6.0") for name in NAMES[:2]]
    calls = []

    def fetch(url, timeout):
        if url.endswith("/tags/v1.2.6.0"):
            return io.BytesIO(json.dumps({"assets": [metadata(n) for n in names]}).encode())
        calls.append(url.rsplit("/", 1)[1])
        return io.BytesIO(calls[-1].encode())

    monkeypatch.setattr(dl, "urlopen", fetch)
    dl.main(["--tag", "v1.2.6.0"])
    assert calls == names
    assert {p.name for p in (checkout / "installers/v1.2.6.0").iterdir()} == set(names)
