"""The bundled documentation agrees with the release review corrections."""

import re
from pathlib import Path

import pytest


ROOT = next(parent for parent in Path(__file__).resolve().parents if (parent / ".github/workflows").is_dir())
HELP = (ROOT / "dbvisual/app/pages/help.py").read_text(encoding="utf-8")
SPEC = (ROOT / "docs/spec.md").read_text(encoding="utf-8")
README = (ROOT / "README.md").read_text(encoding="utf-8")


def test_c1_webhook_docstring_counts_attempts():
    from dbvisual.app import webhooks

    assert "total number of attempts" in webhooks.__doc__
    assert "default is one attempt" in webhooks.__doc__


def test_e1_identity_belongs_to_settings_only():
    assert "Connections → PostgreSQL identity" not in HELP
    assert "Expand <strong>PostgreSQL identity</strong>" not in HELP


def test_e2_copy_documents_filters_and_sort():
    assert "including rows hidden by a grid filter" not in HELP
    assert "Copy (TSV)</span> copies the rows as shown" in HELP


def test_e3_master_navigation_is_paged():
    assert "All master records are loaded for navigation" not in HELP
    assert "200 master records per page" in HELP


def test_e4_definition_reference_covers_all_formula_functions_and_rule_actions():
    from dbvisual.app.formula import _FUNCS

    reference = HELP.split('<section id="definition">')[1].split('</section>')[0]
    for name in _FUNCS:
        assert re.search(r"\b" + name + r"\b", reference), name
    assert "show, hide, enable and disable" in reference


def test_e5_launch_and_rest_port_defaults_are_explicit():
    rest = (ROOT / "docs/rest-api.md").read_text(encoding="utf-8")
    assert "Both modes accept only loopback addresses" in rest
    assert "unless --port is provided" in rest


def test_e6_sample_chooser_count_and_labels():
    packaging = (ROOT / "docs/packaging.md").read_text(encoding="utf-8")
    assert "seven examples" in packaging
    assert "Show data" not in packaging
    assert "<td>Purchases by supplier area</td>" in HELP


def test_e7_chart_and_grid_capabilities_are_current():
    assert "treemap, scatter/bubble" not in SPEC
    assert "filtering, range\n    selection" not in SPEC
    assert "XY scatter" in SPEC


def test_e8_postgres_reflection_does_not_require_references():
    assert "must have the **`REFERENCES`** privilege" not in SPEC
    assert "SELECT is sufficient for PK and FK reflection" in SPEC


def test_e9_packaging_identifies_the_hidden_import_source():
    assert "required hidden imports are maintained in `scripts/build_desktop.py`" in SPEC


def test_e10_linux_fallback_and_python_ci_are_documented():
    assert "falls back to web mode" in README
    assert "Python 3.11 and 3.13" in SPEC


def test_e11_vault_key_location_and_protection_are_explicit():
    assert "Fernet key is stored beside the vault" in HELP
    assert "access to that folder" in HELP


def test_e12_rls_scope_is_explicit_in_help_and_readme():
    for document in (HELP, README):
        assert "Reports and master-detail" in document
        assert "do not pass the local RLS identity" in document


def test_e13_custom_sql_and_schema_selection_are_documented():
    for document in (HELP, README):
        assert "declared parameters" in document
        assert "Schemas" in document
        assert "read-only views" in document


def test_changed_behavior_is_described_in_the_spec():
    for phrase in ("schema-qualified", "PRAGMA user_version", "canonical decimal",
                   "ISO text with its offset", "run.io_bound", "generated columns",
                   "unsupported equality", "independent pooled connections"):
        assert phrase in SPEC


def test_package_version_matches_the_latest_dated_changelog_entry():
    import tomllib

    package = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    dated = re.search(r"^## \[([^\]]+)\] [–-] \d{4}-\d{2}-\d{2}$", changelog, re.MULTILINE)
    assert dated is not None
    assert package["project"]["version"] == dated[1].replace("-rc.", "rc")
    assert "Unreleased" not in changelog


def test_e14_adjacent_wiki_marks_the_release_as_published():
    home = ROOT.parent / "visualdb.wiki/Home.md"
    if not home.is_file():
        pytest.skip("The adjacent Wiki checkout is not present")
    text = home.read_text(encoding="utf-8")
    assert "Release in preparation" not in text
    assert "Released: DBVisual 1.2.2.0" in text
