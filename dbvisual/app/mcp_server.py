"""MCP stdio and stateless Streamable HTTP. This is separate from the desktop app."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import sys
import threading


from fastapi import FastAPI, Request, Response

from dbvisual.app.ai.conversation import dumps
from dbvisual.app.mcp_access import Registry, require
from dbvisual.app.mcp_tools import Gateway, describe_tools

VERSION = "2026-07-28"
LEGACY = ("2025-11-25", "2025-06-18", "2025-03-26")
META = "io.modelcontextprotocol/"
INFO = {"name": "DBVisual", "version": "1"}
CAPABILITIES = {"tools": {}}
MAX_BODY = 65536
SLOTS = threading.BoundedSemaphore(4)


def fail(call, code, message, details=None):
    error = dict(code=code, message=message)
    if details is not None:
        error["data"] = details
    return dict(jsonrpc="2.0", id=call, error=error)


def valid_name(header):
    if header.startswith("=?base64?") and header.endswith("?="):
        return base64.b64decode(header[9:-2], validate=True).decode()
    return header


class Session:
    def __init__(self, gateway, token, transport):
        self.gateway = gateway
        self.token = token
        self.transport = transport
        self.legacy = False

    def authorize(self):
        return self.gateway.registry.check(self.token, self.transport)[1]

    def process(self, msg, headers=None):
        # A live stdio client still needs to match a denial to its pending request.
        request_id = msg.get("id") if isinstance(msg, dict) else None
        call = request_id if type(request_id) in (str, int) else None
        if not SLOTS.acquire(False):
            return fail(call, -32000, "Busy")
        try:
            grant = self.authorize()
            require(isinstance(msg, dict) and msg.get("jsonrpc") == "2.0")
            method = msg["method"]
            params = msg.get("params", {})
            require(isinstance(method, str) and isinstance(params, dict))
            if "id" not in msg:
                return None
            require(call is not None)
            meta = params.get("_meta", {})
            version = meta.get(META + "protocolVersion")
            modern = bool(
                version
                or method == "server/discover"
                or (headers and headers.get("mcp-protocol-version") == VERSION)
            )
            if modern:
                if headers is not None and (
                    headers.get("mcp-protocol-version") != version
                    or headers.get("mcp-method") != method
                    or method == "tools/call"
                    and valid_name(headers.get("mcp-name", "")) != params.get("name")
                ):
                    return fail(call, -32020, "Header mismatch")
                if version != VERSION:
                    return fail(
                        call,
                        -32022,
                        "Unsupported protocol version",
                        dict(supported=[VERSION, *LEGACY], requested=version),
                    )
                require(isinstance(meta.get(META + "clientCapabilities"), dict))
            elif (
                headers
                and headers.get("mcp-protocol-version", LEGACY[-1]) not in LEGACY
            ):
                return fail(
                    call,
                    -32022,
                    "Unsupported protocol version",
                    dict(
                        supported=[VERSION, *LEGACY],
                        requested=headers.get("mcp-protocol-version"),
                    ),
                )
            if method == "server/discover":
                data = dict(
                    supportedVersions=[VERSION, *LEGACY],
                    capabilities=CAPABILITIES,
                    ttlMs=0,
                    cacheScope="private",
                )
            elif method == "initialize" and not modern:
                requested = params["protocolVersion"]
                self.legacy = True
                data = dict(
                    protocolVersion=requested if requested in LEGACY else LEGACY[0],
                    serverInfo=INFO,
                    capabilities=CAPABILITIES,
                )
            elif not modern and not self.legacy and self.transport == "stdio":
                return fail(call, -32600, "Initialize first")
            elif method == "ping":
                data = {}
            elif method == "tools/list":
                data = {"tools": describe_tools(grant)}
            elif method == "tools/call":
                name = params["name"]
                require(isinstance(name, str))
                try:
                    value = self.gateway.execute(
                        self.token, self.transport, name, params.get("arguments", {})
                    )
                    data = {
                        "content": [dict(type="text", text=dumps(value))],
                        "isError": False,
                    }
                except Exception:
                    data = {
                        "content": [
                            dict(
                                type="text",
                                text="Request denied or invalid. Check scope, types and limits.",
                            )
                        ],
                        "isError": True,
                    }
            else:
                return fail(call, -32601, "Method not found")
            if modern:
                data.update(resultType="complete", _meta={META + "serverInfo": INFO})
            if grant != self.authorize():
                return fail(call, -32000, "Access revoked")
            return dict(jsonrpc="2.0", id=call, result=data)
        except Exception:
            return fail(call, -32602, "Invalid request or access denied")
        finally:
            SLOTS.release()

    async def dispatch(self, raw, headers=None):
        if len(raw) > MAX_BODY:
            return fail(None, -32600, "Request too large")
        try:
            msg = json.loads(raw)
        except Exception:
            return fail(None, -32700, "Invalid JSON")
        try:
            async with asyncio.timeout(10):
                return await asyncio.to_thread(self.process, msg, headers)
        except TimeoutError:
            return fail(
                msg.get("id") if isinstance(msg, dict) else None, -32000, "Timed out"
            )


def http_app(gateway, port):
    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
    host = f"127.0.0.1:{port}"

    @app.middleware("http")
    async def restrict(request, call_next):
        if request.headers.get("host") != host or request.headers.get("origin") not in (
            None,
            "http://" + host,
        ):
            return Response(status_code=403)
        if request.url.query or request.url.path != "/mcp":
            return Response(status_code=404)
        return await call_next(request)

    @app.post("/mcp")
    async def endpoint(request: Request):
        auth = request.headers.get("authorization", "")
        if not auth.startswith("Bearer "):
            return Response(status_code=401, headers={"WWW-Authenticate": "Bearer"})
        session = Session(gateway, auth[7:], "http")
        try:
            await asyncio.to_thread(session.authorize)
        except Exception:
            return Response(status_code=401, headers={"WWW-Authenticate": "Bearer"})
        if request.headers.get("content-type", "").split(";")[0] != "application/json":
            return Response(status_code=415)
        accept = request.headers.get("accept", "")
        if not all(x in accept for x in ("application/json", "text/event-stream")):
            return Response(status_code=406)
        raw = bytearray()
        async for part in request.stream():
            if len(raw) + len(part) > MAX_BODY:
                return Response(status_code=413)
            raw.extend(part)
        reply = await session.dispatch(raw, request.headers)
        if reply is None:
            return Response(status_code=202)
        code = reply.get("error", {}).get("code")
        return Response(
            dumps(reply),
            media_type="application/json",
            status_code=404 if code == -32601 else 400 if code else 200,
            headers={"Cache-Control": "no-store"},
        )

    return app


class Listener:
    def __init__(self):
        self.thread = None
        self.server = None
        self.port = None

    @property
    def active(self):
        return bool(self.thread and self.thread.is_alive() and self.server.started)

    def start(self, gateway, port):
        import uvicorn

        require(1024 <= port <= 65535 and not (self.thread and self.thread.is_alive()))
        self.port = port
        config = uvicorn.Config(
            http_app(gateway, port),
            host="127.0.0.1",
            port=port,
            access_log=False,
            log_config=None,
            proxy_headers=False,
            limit_concurrency=16,
            timeout_keep_alive=4,
        )
        self.server = uvicorn.Server(config)
        self.thread = threading.Thread(
            target=self.server.run, daemon=True, name="DBVisual MCP"
        )
        self.thread.start()

    def stop(self):
        if self.server:
            self.server.should_exit = True
        if self.thread:
            self.thread.join(timeout=3)


listener = Listener()


async def stdio(gateway, token):
    session = Session(gateway, token, "stdio")
    session.authorize()
    tasks = {}

    async def handle(line, call):
        reply = await session.dispatch(line)
        if reply is not None:
            sys.stdout.buffer.write(dumps(reply).encode() + b"\n")
            sys.stdout.buffer.flush()

    while True:
        line = await asyncio.to_thread(sys.stdin.buffer.readline, MAX_BODY + 1)
        if not line:
            if tasks:
                await asyncio.wait(list(tasks.values()), timeout=2)
            break
        if len(line) > MAX_BODY:
            break
        try:
            msg = json.loads(line)
            if msg.get("method") == "notifications/cancelled":
                task = tasks.get(msg["params"]["requestId"])
                if task:
                    task.cancel()
                continue
            call = msg.get("id")
            if call is None:
                continue
            if type(call) not in (int, str) or call in tasks:
                break
            if len(tasks) >= 8:
                reply = fail(call, -32000, "Busy")
                sys.stdout.buffer.write(dumps(reply).encode() + b"\n")
                sys.stdout.buffer.flush()
                continue
        except Exception:
            await handle(line, None)
            continue
        task = asyncio.create_task(handle(line, call))
        tasks[call] = task
        task.add_done_callback(lambda _, k=call: tasks.pop(k, None))
    for task in list(tasks.values()):
        task.cancel()


def main():
    from dbvisual.app.state import get_state

    try:
        token = os.environ.pop("DBVISUAL_MCP_TOKEN", "")
        registry = Registry()
        registry.check(token, "stdio")
        asyncio.run(stdio(Gateway(get_state(), registry), token))
    except Exception:
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
