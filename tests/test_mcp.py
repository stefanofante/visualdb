"""Integration against the published Python MCP client on both transports."""

import asyncio
import json
import socket
import sqlite3
import sys
import time

import httpx
import pytest


from dbvisual.app.mcp_access import Grant, Registry, Denied
from dbvisual.app.mcp_server import Listener, Session, META, VERSION, http_app
from dbvisual.app.mcp_tools import Gateway, TOOLS
from dbvisual.app.state import init_state


@pytest.fixture
def setup(tmp_path):
    state = init_state(tmp_path / "metadata.db", use_keyring=False, data_dir=tmp_path)
    registry = Registry(tmp_path)
    gateway = Gateway(state, registry)

    def create(folder, reading):
        path = tmp_path / folder / "data.db"
        path.parent.mkdir()
        with sqlite3.connect(path) as db:
            db.executescript("""
            create table places(zone text, sensor integer, primary key(zone,sensor));
            create table readings(zone text,sensor integer,value real,secret text,foreign key(zone,sensor) references places(zone,sensor));
            create table hidden(secret text);
            create view summary as select value from readings;
            """)
            db.executemany(
                "insert into readings values(?,?,?,?)",
                [("site", i, reading + i, "hidden") for i in range(10)],
            )
        return state.store.get_connection(
            state.store.create_connection(
                "data.db " + folder, "sqlite", database=str(path)
            )
        )

    first = create("one", 40)
    second = create("two", 900)

    def client(transport, rights=None, **kwargs):
        grant = Grant.create(
            first,
            client="Local",
            transport=transport,
            limit=3,
            fields={
                "readings": ["zone", "sensor", "value"],
                "places": ["zone", "sensor"],
                "summary": ["value"],
            },
            rights=rights
            if rights is not None
            else {
                "schema",
                "rows",
                "formulas",
                "deliver",
                "aggregate",
                "results",
                "propose",
            },
            **kwargs,
        )
        ident, token = registry.issue(grant)
        registry.enable(transport, True)
        return ident, token, grant

    return gateway, client, second


def test_permissions_and_revocation(setup):
    gateway, client, second = setup
    ident, token, grant = client("stdio", {"schema", "rows"})
    call = lambda name, **args: gateway.execute(token, "stdio", name, args)
    db = grant.resource
    assert len(TOOLS) == 34
    assert call("list_databases") == [{"database_id": db, "engine": "sqlite"}]
    assert set(call("list_tables", database_id=db)) == {"readings", "places"}
    assert call("list_views", database_id=db) == ["summary"]
    assert call("list_relationships", database_id=db)["readings"] == [
        [["zone", "places", "zone"], ["sensor", "places", "sensor"]]
    ]
    assert "hidden" not in str(call("describe_database", database_id=db))
    for other in (second["resource_id"], db):
        with pytest.raises(Denied):
            call(
                "query_readonly", database_id=other, table="readings", columns=["value"]
            )
    with pytest.raises(Denied):
        gateway.registry.check(token, "http")
    gateway.registry.revoke(ident)
    with pytest.raises(Denied):
        call("list_databases")
    assert token not in str(gateway.registry.recent())
    _, expired, _ = client("stdio", expires=int(time.time()) - 1)
    with pytest.raises(Denied):
        gateway.registry.check(expired, "stdio")
    _, empty, _ = client("stdio", set())
    with pytest.raises(Denied):
        gateway.execute(empty, "stdio", "list_databases", {})


def test_typed_tools_and_inbox(setup):
    gateway, client, second = setup
    ident, token, grant = client("stdio")

    def call(tool, **args):
        return gateway.execute(
            token, "stdio", tool, dict(database_id=grant.resource, **args)
        )

    rows = call(
        "query_readonly",
        table="readings",
        columns=["value"],
        order_by="sensor",
        descending=True,
        limit=500,
    )
    assert rows == dict(
        rows=[{"value": 49.0}, {"value": 48.0}, {"value": 47.0}], truncated=True
    )
    stats = call("get_data_statistics", table="readings", column="value")["rows"][0]
    assert stats == dict(count=10, avg=44.5, min=40.0, max=49.0)
    assert call(
        "aggregate_data",
        table="readings",
        column="value",
        group_by=["zone"],
        operation="sum",
    )["rows"] == [dict(zone="site", result=445.0)]
    assert call("preview_formula", table="readings", expression="value * 2") == [
        80.0,
        82.0,
        84.0,
    ]
    for payload in (
        {"columns": ["secret"]},
        {"columns": ["value"], "sql": "DELETE FROM readings"},
        {"columns": ["value"], "order_by": "secret"},
    ):
        with pytest.raises(ValueError):
            call("query_readonly", table="readings", **payload)
    with pytest.raises(ValueError):
        call("validate_formula", table="readings", expression="unknown + 2")
    with pytest.raises(ValueError):
        call("describe_table", table="hidden")
    with pytest.raises(ValueError):
        call("propose_query", proposal=dict(kind="schema"))
    for name in (
        "sheet",
        "form",
        "report",
        "query",
        "notebook",
        "chart",
        "dashboard",
        "formula",
    ):
        plan = dict(
            kind={"query": "report", "chart": "report", "formula": "sheet"}.get(
                name, name
            ),
            table="readings",
            columns=["value", "sensor"],
        )
        if name == "notebook":
            plan["code"] = "raise RuntimeError('unexecuted')"
        if name == "chart":
            plan["chart"] = dict(type="scatter", x="sensor", y="value")
        if name == "dashboard":
            plan["blocks"] = [dict(field="value")]
        if name == "formula":
            plan["formulas"] = {"twice": "value * 2"}
        assert (
            call("propose_" + name, proposal=plan)["status"] == "pending_local_review"
        )
    assert not gateway.state.store.list_definitions()
    assert len(gateway.registry.pending()) == 8
    gateway.registry.revoke(ident)
    assert not gateway.registry.pending()


def test_modern_protocol_and_headers(setup):
    gateway, client, _ = setup
    _, token, grant = client("http")
    session = Session(gateway, token, "http")
    params = {
        "_meta": {META + "protocolVersion": VERSION, META + "clientCapabilities": {}}
    }
    msg = dict(jsonrpc="2.0", method="server/discover", id=0, params=params)
    headers = {"mcp-protocol-version": VERSION, "mcp-method": msg["method"]}
    assert VERSION in session.process(msg, headers)["result"]["supportedVersions"]
    msg["method"] = "tools/call"
    params.update(name="list_databases", arguments={})
    assert session.process(msg, headers)["error"]["code"] == -32020
    headers.update({"mcp-name": "list_databases", "mcp-method": "tools/call"})
    result = session.process(msg, headers)["result"]
    assert result["resultType"] == "complete" and grant.resource in str(result)
    from fastapi.testclient import TestClient

    c = TestClient(http_app(gateway, 8501), base_url="http://127.0.0.1:8501")
    assert c.post("/mcp", json=msg).status_code == 401
    assert (
        c.post(
            "/mcp", json=msg, headers={"Origin": "https://external.invalid"}
        ).status_code
        == 403
    )
    assert c.post("/mcp", json=msg, headers={"Host": "wrong"}).status_code == 403
    headers.update(
        {
            "Authorization": "Bearer " + token,
            "Accept": "application/json, text/event-stream",
        }
    )
    assert c.post("/mcp", json=msg, headers=headers).json()["result"] == result
    assert c.get("/docs").status_code == 404
    gateway.registry.enable("http", False)
    assert c.post("/mcp", json=msg, headers=headers).status_code == 401


async def exercise(streams, grant, revoke=None):
    from mcp import ClientSession

    async with ClientSession(*streams[:2]) as session:
        await session.initialize()
        tools = await session.list_tools()
        assert {t.name for t in tools.tools} == set(TOOLS)
        response = await session.call_tool("list_databases", {})
        assert not response.isError and grant.resource in response.content[0].text
        args = dict(
            database_id=grant.resource, table="readings", columns=["sensor", "value"]
        )
        result = await session.call_tool("preview_data", args)
        assert (
            not result.isError and len(json.loads(result.content[0].text)["rows"]) == 3
        )
        args["columns"] = ["secret"]
        assert (await session.call_tool("preview_data", args)).isError
        if revoke is not None:
            from mcp.shared.exceptions import McpError

            revoke()
            async with asyncio.timeout(5):
                with pytest.raises(McpError) as denied:
                    await session.call_tool("list_databases", {})
            assert denied.value.error.code == -32602


def test_stdio_official_client(setup):
    pytest.importorskip("mcp")
    from mcp import StdioServerParameters
    from mcp.client.stdio import stdio_client

    gateway, client, _ = setup
    key, token, grant = client("stdio")
    script = """import sys,platformdirs
platformdirs.user_data_dir=lambda *a,**kw:sys.argv[-1]
from dbvisual.app.mcp_server import main
main()"""
    cmd = StdioServerParameters(
        command=sys.executable,
        args=["-c", script, str(gateway.registry.base)],
        env={"DBVISUAL_MCP_TOKEN": token},
    )

    async def run():
        async with stdio_client(cmd) as streams:
            await exercise(streams, grant, lambda: gateway.registry.revoke(key))

    asyncio.run(run())


def test_http_official_client(setup):
    pytest.importorskip("mcp")
    from mcp.client.streamable_http import streamable_http_client

    gateway, client, _ = setup
    _, token, grant = client("http")
    service = Listener()
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    service.start(gateway, port)

    async def run():
        for _ in range(100):
            if service.active:
                break
            await asyncio.sleep(0.05)
        async with httpx.AsyncClient(
            headers={"Authorization": "Bearer " + token}, trust_env=False
        ) as http:
            async with streamable_http_client(
                f"http://127.0.0.1:{port}/mcp", http_client=http
            ) as streams:
                await exercise(streams, grant)

    try:
        asyncio.run(run())
    finally:
        service.stop()
    assert not service.active
