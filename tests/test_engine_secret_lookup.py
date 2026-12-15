"""Only look up credentials that can be used by the selected database driver."""

import pytest

from dbvisual.app import sheet_service


@pytest.mark.parametrize(
    ("dialect", "queries"),
    [
        ("sqlite", []),
        ("sqlcipher", ["enckey:7"]),
        ("duckdb", ["enckey:7"]),
        ("postgresql", [7]),
        ("mysql", [7]),
        ("mssql", [7]),
        ("oracle", [7]),
    ],
)
def test_saved_engine_credential_routing(monkeypatch, dialect, queries):
    requested = []

    class Store:
        def get_password(self, cid):
            requested.append(cid)
            return "server"

        def get_secret(self, key):
            requested.append(key)
            return "file"

    def resolve(row, password, **kwargs):
        assert row["dialect"] == dialect
        assert password == ("server" if 7 in queries else None)
        assert kwargs["encryption_key"] == ("file" if "enckey:7" in queries else None)
        assert kwargs["table"] == "readings"
        return "resolved"

    monkeypatch.setattr(sheet_service, "resolve_engine", resolve)
    connection = {"id": 7, "dialect": dialect}
    result = sheet_service.resolve_saved_engine(connection, Store(), table="readings")
    assert result == "resolved"
    assert requested == queries
