"""Localization preferences preserve the existing settings file and numeric formats."""

import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from dbvisual import i18n
from dbvisual.app.app_settings import get_language, set_language


@pytest.mark.parametrize(
    "preferences,expected",
    [
        (["de-CH", "en"], "de"),
        (["pt-BR"], "pt"),
        (["fr_CA"], "fr"),
        (["ja-JP", "it-IT"], "en"),
        (["unknown", "it"], "en"),
        ([], "en"),
    ],
)
def test_system_uses_only_the_primary_language(preferences, expected):
    assert i18n.language_from_primary(preferences) == expected


def test_old_settings_default_to_system_and_explicit_choices_persist(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text(
        json.dumps(
            {"startup_mode": "desktop", "theme": "dark", "csv_format": "unchanged"}
        )
    )
    assert get_language(tmp_path) == "system"
    set_language("pt", tmp_path)
    assert get_language(tmp_path) == "pt"
    assert json.loads(path.read_text())["csv_format"] == "unchanged"
    set_language("system", tmp_path)
    assert json.loads(path.read_text())["language"] == "system"
    with pytest.raises(ValueError):
        set_language("ja", tmp_path)


def test_windows_reads_display_languages_instead_of_regional_format(monkeypatch):
    import locale

    monkeypatch.setattr(
        locale,
        "getlocale",
        Mock(side_effect=AssertionError("Regional locale must not be used")),
    )
    value = "en-US\0it-IT\0\0"
    flags = []

    def api(flag, count, buffer, size):
        flags.append(flag)
        size._obj.value, count._obj.value = len(value), 2
        if buffer is not None:
            buffer.value = value
        return True

    assert i18n.windows_ui_languages(
        SimpleNamespace(GetUserPreferredUILanguages=api)
    ) == ["en-US", "it-IT"]
    assert flags == [8, 8]
    assert i18n.language_from_primary(["en-US", "it-IT"]) == "en"


def test_macos_reads_preferred_languages_and_releases_the_array():
    def copy(value, buffer, size, encoding):
        buffer.value = [b"ja-JP", b"it-IT"][value - 1]
        return True

    cf = SimpleNamespace(
        CFLocaleCopyPreferredLanguages=Mock(return_value=100),
        CFArrayGetCount=Mock(return_value=2),
        CFArrayGetValueAtIndex=Mock(side_effect=lambda array, index: index + 1),
        CFStringGetCString=Mock(side_effect=copy),
        CFRelease=Mock(),
    )
    assert i18n.macos_ui_languages(cf) == ["ja-JP", "it-IT"]
    cf.CFRelease.assert_called_once_with(100)
    assert i18n.language_from_primary(i18n.macos_ui_languages(cf)) == "en"


def test_catalog_fallback_and_plain_user_strings_are_separate(monkeypatch):
    catalogs = {"en": {"test.message": "Saved {count} rows for {name}"}, "it": {}}
    monkeypatch.setattr(i18n, "catalog", lambda language: catalogs.get(language, {}))
    value = i18n.Message("test.message", {"count": 2, "name": "Save"}, "it")
    assert value == "Saved 2 rows for Save"
    assert i18n.render_value(
        {"title": "Save", "value": "03/04/2026", "amount": "12.50"}, "it"
    ) == {"title": "Save", "value": "03/04/2026", "amount": "12.50"}
    assert isinstance(str(ValueError(value)), i18n.Message)


def test_catalog_checker_reports_missing_keys_and_parameters(monkeypatch):
    monkeypatch.setattr(
        i18n,
        "catalog",
        lambda language: (
            {"key": "{count}", "other": "Value"}
            if language == "en"
            else {"key": "{amount}"}
        ),
    )
    errors = i18n.check_catalogs()
    assert any("missing key other" in error for error in errors)
    assert any("placeholders" in error for error in errors)


def test_all_shipped_catalogs_have_the_same_keys_and_named_parameters():
    assert i18n.check_catalogs() == []
    assert len(i18n.catalog("en")) > 2000


def test_named_parameters_can_include_key_without_colliding_with_message_id(
    monkeypatch,
):
    monkeypatch.setattr(
        i18n,
        "catalog",
        lambda language: {
            "test.named": "Chiave {key}" if language == "it" else "Key {key}"
        },
    )
    assert i18n.t("test.named", key="Save").render("it") == "Chiave Save"


def test_help_translation_retains_code_and_identifiers():
    english = "<h2>Settings</h2><p>Save</p><pre><code>SELECT \"Save\", 12.50, '03/04/2026'</code></pre>"
    rendered = i18n.HelpHTML(english).localized_html("it")
    assert "<h2>Impostazioni</h2>" in rendered
    assert "<p>Salva</p>" in rendered
    assert "<pre><code>SELECT \"Save\", 12.50, '03/04/2026'</code></pre>" in rendered


def test_marked_concatenation_keeps_user_parameters_and_translates_again():
    text = (
        i18n.t("common.save") + " / " + i18n.t("common.cancel") + " Save 007 03/04/2026"
    )
    assert i18n.render_value(text, "it") == "Salva / Annulla Save 007 03/04/2026"


def test_web_primary_language_and_explicit_preference_precedence(tmp_path, monkeypatch):
    from dbvisual.app import localization
    from dbvisual.app import app_settings

    preferences = i18n.browser_languages("ja-JP, it-IT;q=0.9")
    assert i18n.language_from_primary(preferences) == "en"
    app_settings.set_language("it", tmp_path)
    monkeypatch.setattr(
        localization, "get_language", lambda: app_settings.get_language(tmp_path)
    )
    assert localization.language() == "it"
    app_settings.set_language("system", tmp_path)
    monkeypatch.setattr(
        localization, "detected", lambda _: i18n.language_from_primary(preferences)
    )
    assert localization.language(object()) == "en"


@pytest.mark.parametrize("language", ["en", "it"])
def test_csv_decimal_and_ambiguous_dates_follow_explicit_options(language):
    from datetime import date
    from decimal import Decimal
    from dbvisual.app.csv_format import CsvFormat, convert, format_value

    token = i18n._language.set(language)
    try:
        european = CsvFormat(delimiter=";", decimal=",", date="dmy")
        american = CsvFormat(date="mdy")
        assert convert("12,50", "decimal", european) == Decimal("12.50")
        assert convert("03/04/2026", "date", european) == date(2026, 4, 3)
        assert convert("03/04/2026", "date", american) == date(2026, 3, 4)
        assert format_value(Decimal("12.50"), european) == "12,50"
        assert format_value(date(2026, 4, 3), european) == "03/04/2026"
    finally:
        i18n._language.reset(token)


def test_packaged_help_translates_whole_blocks_and_preserves_inline_code():
    import re
    from dbvisual.app.pages.help import _CONTENT, _NAV

    english = _NAV + _CONTENT
    blocks = list(i18n._HELP_BLOCK.finditer(english))
    for block in blocks:
        template, _ = i18n.help_template(block["body"])
        assert template in i18n.source_keys(), template
    for language in i18n.LANGUAGES:
        html = i18n.HelpHTML(english).localized_html(language)
        assert re.findall(r"<code>.*?</code>", html, re.S) == re.findall(
            r"<code>.*?</code>", english, re.S
        )
        assert re.findall(r'href="[^"]+"', html) == re.findall(r'href="[^"]+"', english)
        assert i18n.catalog(language)["database.open_demo"] in html
        assert "Anthropic" in html
        assert not re.search(r"\{tag\d+\}", html)
    italian = i18n.HelpHTML(english).localized_html("it")
    assert "Le loro domande corrono" not in italian
    assert "con il ruolo della connessione salvata" in italian


@pytest.mark.parametrize("language", i18n.LANGUAGES)
def test_help_links_reach_localized_topics_and_keep_database_syntax(language):
    import re
    from dbvisual.app.pages.help import _CONTENT, _NAV

    nav = i18n.HelpHTML(_NAV).localized_html(language)
    content = i18n.HelpHTML(_CONTENT).localized_html(language)
    ids = re.findall(r'\bid="([^"]+)"', content)
    assert len(ids) == len(set(ids))
    for target in re.findall(r'href="#([^"]+)"', nav + content):
        assert target in ids, target

    links = dict(re.findall(r'<a href="#([^"]+)">([^<]+)</a>', nav))
    headings = dict(re.findall(r'<h3 id="([^"]+)">([^<]+)</h3>', content))
    for target in ("workspace", "dashboard", "notebook-results", "sharing", "mcp"):
        assert links[target].strip()
        assert links[target] == headings[target]

    for token in ("PK", "NOT NULL", "TRUE", "FALSE", "F8", "dbv.publish_scalar"):
        assert token in content, token


@pytest.mark.parametrize("language", i18n.LANGUAGES)
def test_help_labels_match_the_localized_controls(language):
    import re
    from dbvisual.app.pages.help import _CONTENT

    content = i18n.HelpHTML(_CONTENT).localized_html(language)
    labels = {
        " ".join(text.split())
        for text in re.findall(
            r'<(?:span class="hlp-btn"|strong)>([^<]+)</(?:span|strong)>', content
        )
    }
    catalog = i18n.catalog(language)
    for key in (
        "schema.dates_842b7b",
        "schema.times_4b0f91",
        "query_picker.main_table_464f77",
        "workspace.nb_until",
        "workspace.nb_from",
        "workspace.nb_clean",
        "workspace.output_scalar",
        "workspace.output_link",
        "notebooks.clear_outputs_54823e",
        "views_ui.save_current_287c47",
        "reports.snapshot_html_46e36d",
        "reports.snapshot_excel_bf7d67",
    ):
        assert catalog[key] in labels, key


def test_database_engines_file_formats_and_language_names_keep_their_spelling():
    names = {
        "Python",
        "Markdown",
        "DuckDB",
        "Excel",
        "DBVisual Demo",
        "SQLite",
        "PostgreSQL",
        "Oracle",
        "HTML",
    }
    for key, name in i18n.catalog("en").items():
        if name in names:
            for language in i18n.LANGUAGES:
                assert i18n.catalog(language)[key] == name, (language, key)


@pytest.mark.parametrize("language", i18n.LANGUAGES)
def test_help_uses_the_control_names_and_numeric_input_format(language):
    from dbvisual.app.pages.help import _CONTENT

    catalog = i18n.catalog(language)
    manual = i18n.HelpHTML(_CONTENT).localized_html(language)
    for topic, controls in {
        "m.help": ("m.group",),
        "x.help": ("x.title", "x.add", "x.update"),
        "wc.help": ("wc.sheet",),
        "wc.help_cases": ("wc.compare",),
        "dash.help": ("dash.by",),
        "auto.help": ("auto.test",),
        "guide.grants": ("workspace.mcp_add", "workspace.mcp_deliver"),
    }.items():
        for control in controls:
            assert catalog[control] in catalog[topic], (language, topic, control)
        text = catalog[topic].format()
        assert text in " ".join(manual.split()), (language, topic)
    assert "0.001" in catalog["rc.help"] and "0.01" in catalog["rc.help"]
    assert "2026-12-31" in catalog["schema.the_file_is_written_in_dbvisual_s_0c2f38"]


@pytest.mark.parametrize("language", i18n.LANGUAGES)
def test_technical_controls_and_operators_use_the_english_terms(language):
    english = i18n.catalog("en")
    translated = i18n.catalog(language)
    terms = {
        "AI assistant", "Primary key", "Foreign keys", "Query builder",
        "Sheet", "Form", "Report", "Chart", "Master-detail", "Notebook",
        "Dashboard", "Worksheet map", "Form designer", "Measures",
        "Snapshot Excel", "Snapshot HTML", "Data source", "Row-level security",
        "Workbook path", "Webhook", "Group or total", "Pie", "Bar", "Line", "Column", "Provider", "Password",
        "Runtime", "Schema", "Database", "Column mapping", "Filter",
        "Horizontal bars", "Line / time series", "XY scatter", "Histogram",
        "Row limit", "Primary keys", "Username", "Connection", "Error bars",
        "Exceedance level", "A- and C-weighted band levels",
    }
    for key, original in english.items():
        value = translated[key]
        if original in terms:
            assert value == original, (language, key)
        if original.strip() == ".":
            assert value == original, (language, key)
        elif original.strip():
            assert value.strip() not in ("", "."), (language, key)
        assert "\u200b" not in value, (language, key)
        if key.startswith(("editor_query.", "reports.")) and original in {
            "eq", "ne", "lt", "le", "gt", "ge", "like", "in", "sum", "avg",
            "count", "min", "max", "string", "integer", "float", "boolean", "datetime",
        }:
            assert value == original, (language, key)
    assert translated["database.open_demo"] in translated["workspace.help_demo"]
    for key in ("workspace.indicator", "workspace.kpi", "workspace.gauge", "workspace.progress"):
        assert translated[key].casefold() in translated["guide.indicators"].casefold()
    for key in ("m.new", "m.save", "m.drop", "m.insert", "m.preview", "wc.help_cases"):
        assert "measure" in translated[key].casefold(), (language, key)
    assert "--runtime" in translated["pkg.help_install"]
    assert translated["m.title"] in translated["m.help"]
    assert translated["schema.primary_key_f4bbf8"].lower() in translated[
        "schema.a_primary_key_lets_sheets_and_forms_100918"
    ].lower()
    assert translated["acustica.field.centre_hz"] == english["acustica.field.centre_hz"]
    assert translated["acustica.chart_choice"] == english["acustica.chart_choice"]
