"""Literal colons in custom SQL never become undeclared bind parameters."""

import pytest
from sqlalchemy import MetaData

from dbvisual.app.report_service import ReportParam, ReportSpec, load_report, run_custom_sql
from dbvisual.core.readonly import bound_query


@pytest.mark.parametrize("literal", ['{"a":1}', ':wanted', '08:30:00'])
def test_readonly_query_preserves_colons_in_literals(engine, literal):
    fields, rows = run_custom_sql(engine, f"SELECT '{literal}' AS value, :wanted AS n",
                                  {"wanted": 7})
    assert fields == ["value", "n"]
    assert rows == [{"value": literal, "n": 7}]


def test_report_binds_only_declared_parameters(engine):
    report = ReportSpec(connection_id=1, source="custom",
                        custom_sql="SELECT '{\"a\":1}' AS value, :wanted AS n",
                        params=[ReportParam(name="wanted", type="integer")])
    loaded = load_report(engine, MetaData(), report, {"wanted": 7})
    assert loaded.rows == [{"value": '{"a":1}', "n": 7}]


def test_postgres_slices_casts_and_dollar_quotes_are_not_parameters():
    query = bound_query("SELECT (array[1,2,3])[:2], :wanted::int, $$:wanted$$ "
                        "-- :wanted\n", ["wanted"])
    assert set(query.compile().params) == {"wanted"}
    assert "[:2]" in str(query)
