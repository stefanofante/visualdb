"""Session settings fail clearly where unsupported and preserve MySQL text."""

import pytest

from dbvisual.core.connections import _session_statement


@pytest.mark.parametrize("dialect", ["oracle", "mssql"])
def test_unsupported_session_setting_dialects_are_explicit(dialect):
    with pytest.raises(ValueError, match="session settings"):
        _session_statement(dialect, "timezone", "UTC")


def test_mysql_session_values_preserve_backslashes_and_quotes():
    value = "C:\\data\\O'Brien"
    assert _session_statement("mysql", "sql_mode", value) == (
        "SET sql_mode = CONVERT(X'" + value.encode("utf-8").hex() + "' USING utf8mb4)"
    )
