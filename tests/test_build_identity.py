import importlib.metadata
from pathlib import Path
import runpy
import sys

from dbvisual import __version__, build_info


def test_source_version_takes_precedence_over_an_older_install(tmp_path, monkeypatch):
    package = tmp_path / "dbvisual"
    package.mkdir()
    init = package / "__init__.py"
    init.write_bytes(Path(build_info.__file__).with_name("__init__.py").read_bytes())
    monkeypatch.setattr(importlib.metadata, "version", lambda name: "1.0.0.0")

    def version():
        return runpy.run_path(str(init))["__version__"]

    assert version() == "1.0.0.0"
    project = tmp_path / "pyproject.toml"
    project.write_text('[project]\nname = "other"\nversion = "3.0.0.0"\n')
    assert version() == "1.0.0.0"
    project.write_text('[project]\nname = "dbvisual"\nversion = "2.0.0.0"\n')
    assert version() == "2.0.0.0"
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert version() == "1.0.0.0"


def test_frozen_revision_does_not_require_git(tmp_path, monkeypatch):
    monkeypatch.setattr(build_info, "__file__", str(tmp_path / "build_info.py"))
    monkeypatch.setattr(build_info.sys, "frozen", True, raising=False)
    monkeypatch.setattr(
        build_info.subprocess,
        "check_output",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("Git must not be used")),
    )
    (tmp_path / "build-revision.txt").write_text("abc123def456\n")
    build_info.revision.cache_clear()
    try:
        assert build_info.revision() == "abc123def456"
        assert build_info.TITLE == f"DBVisual {__version__}"
    finally:
        build_info.revision.cache_clear()


def test_desktop_build_metadata_and_icon_are_checked(tmp_path):
    import plistlib
    import pytest
    from scripts.desktop_metadata import check_bundle, mac_metadata, windows_resource

    for name in ("DBVisual", "DBVisual ACUSTICA"):
        version = "1.2.6.0"
        bundle = tmp_path / (name + ".app")
        contents = bundle / "Contents"
        (contents / "Resources").mkdir(parents=True)
        (contents / "MacOS").mkdir()
        binary = contents / "MacOS" / name
        binary.write_bytes(b"executable")
        binary.chmod(0o755)
        metadata = mac_metadata(name, version)
        assert metadata["CFBundleShortVersionString"] == "1.2.6"
        assert metadata["CFBundleVersion"] == "102.6.0"
        assert metadata["DBVisualVersion"] == version
        assert metadata["CFBundleIdentifier"].endswith(".acustica") == ("ACUSTICA" in name)
        assert mac_metadata(name, "1.2.6.1")["CFBundleVersion"] == "102.6.1"
        metadata["CFBundleIconFile"] = "icon.icns"
        icon = contents / "Resources" / "icon.icns"
        icon.write_bytes(b"icns")
        path = contents / "Info.plist"
        path.write_bytes(plistlib.dumps(metadata))
        assert check_bundle(bundle, version, name) == binary
        icon.write_bytes(b"bad")
        with pytest.raises(ValueError, match="icon"):
            check_bundle(bundle, version, name)
        for key in ("CFBundleVersion", "CFBundleShortVersionString", "CFBundleIdentifier",
                    "CFBundleExecutable", "DBVisualVersion"):
            path.write_bytes(plistlib.dumps({**metadata, key: "0.0.0"}))
            with pytest.raises(ValueError, match=key):
                check_bundle(bundle, version, name)
        resource = windows_resource(name, version)
        assert "filevers=(1, 2, 6, 0)" in resource
        assert "prodvers=(1, 2, 6, 0)" in resource
        assert name + ".exe" in resource


def test_candidate_version_is_only_staged_on_manual_master_runners(tmp_path, monkeypatch):
    import pytest
    from scripts.desktop_metadata import stage, project_version

    (tmp_path / "pyproject.toml").write_text('[project]\nversion = "1.2.5.0"\n')
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("GITHUB_REF", "refs/heads/release")
    monkeypatch.setenv("GITHUB_EVENT_NAME", "push")
    with pytest.raises(ValueError):
        stage("1.2.6.0", tmp_path)
    monkeypatch.setenv("GITHUB_REF", "refs/heads/master")
    monkeypatch.setenv("GITHUB_EVENT_NAME", "workflow_dispatch")
    for value in ("1.2.5.0", "1.2.4.0", "1.2.6.0rc1", "1.2.6", "1.2.6.0\\n", "1.2.6.100"):
        with pytest.raises(ValueError):
            stage(value, tmp_path)
    assert project_version(tmp_path) == "1.2.5.0"
    stage("1.2.6.0", tmp_path)
    assert project_version(tmp_path) == "1.2.6.0"
