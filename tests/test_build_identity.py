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
