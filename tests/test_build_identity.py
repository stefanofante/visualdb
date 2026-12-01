from dbvisual import __version__, build_info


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
