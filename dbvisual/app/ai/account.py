"""Private stdio adapter for the optional, installed Codex App Server."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from urllib.parse import urlsplit

from dbvisual.app.ai.transport import ProviderError
from dbvisual.app.app_settings import data_dir

ACCOUNT = "chatgpt"
DESTINATION = "ChatGPT · Codex App Server (stdio)"
LIMIT = 1024 * 1024
ISOLATION = {
    "environments": [],
    "approvalPolicy": "never",
    "runtimeWorkspaceRoots": [],
}
POLICY = {
    "type": "readOnly",
    "access": {
        "type": "restricted",
        "includePlatformDefaults": False,
        "readableRoots": [],
    },
    "networkAccess": False,
}
OPTIONS = {
    "web_search": "disabled",
    "project_doc_max_bytes": 0,
    "mcp_servers": {},
    "plugins": {},
    "features.shell_tool": False,
    "features.unified_exec": False,
    "features.shell_snapshot": False,
    "features.plugins": False,
    "features.apps": False,
    "features.multi_agent": False,
    "features.memories": False,
    "features.skills": False,
    "features.js_repl": False,
    "features.image_generation": False,
    "features.code_mode": False,
    "history.persistence": "none",
    "analytics.enabled": False,
    "feedback.enabled": False,
    "cli_auth_credentials_store": "file",
}


def executable():
    path = shutil.which("codex.exe" if os.name == "nt" else "codex")
    if not path or not Path(path).is_absolute() or Path(path).parent == Path.cwd():
        raise ProviderError("runtime")
    return str(Path(path).resolve(strict=True))


def _spawn(work, home):
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    if (home / "config.toml").exists() or (home / "AGENTS.md").exists():
        raise ProviderError("runtime")
    env = {
        k: os.environ[k]
        for k in ("SystemRoot", "SYSTEMROOT", "WINDIR", "LANG", "LC_ALL")
        if k in os.environ
    }
    env.update(
        CODEX_HOME=str(home),
        HOME=work,
        USERPROFILE=work,
        TMPDIR=work,
        TEMP=work,
        TMP=work,
        APPDATA=work,
        LOCALAPPDATA=work,
        XDG_CONFIG_HOME=work,
        PATH=os.defpath,
    )
    exe = executable()
    opts = dict(
        cwd=work,
        env=env,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    version = (
        subprocess.check_output([exe, "--version"], timeout=30, **opts).decode().strip()
    )
    # Older builds can silently ignore the empty environment selection.
    match = re.fullmatch(r"codex-cli 0\.(\d+)\.\d+", version)
    if not match or int(match[1]) < 177:
        raise ProviderError("runtime")
    args = [exe, "app-server", "--listen", "stdio://"]
    for key, value in OPTIONS.items():
        args.extend(["-c", key + "=" + json.dumps(value)])
    return subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, **opts)


class Account:
    def __init__(self, base=None):
        self.home = data_dir(base) / "assistant-account"
        self.proc = None
        self.serial = 0
        self.events = []

    async def __aenter__(self):
        self.directory = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        try:
            self.proc = await asyncio.to_thread(_spawn, self.directory.name, self.home)
            await self.call(
                "initialize",
                {
                    "clientInfo": {
                        "name": "dbvisual",
                        "title": "DBVisual",
                        "version": "1",
                    },
                    "capabilities": {"experimentalApi": True},
                },
                timeout=20,
            )
            self.write({"method": "initialized"})
            return self
        except BaseException as exc:
            await self.__aexit__()
            if isinstance(exc, asyncio.CancelledError):
                raise
            raise ProviderError("runtime") from None

    async def __aexit__(self, *args):
        if self.proc:
            proc = self.proc
            if proc.poll() is None:
                proc.terminate()
            try:
                await asyncio.to_thread(proc.wait, timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                await asyncio.to_thread(proc.wait)
            proc.stdin.close()
            proc.stdout.close()
        self.directory.cleanup()

    def write(self, payload):
        try:
            raw = json.dumps(payload, ensure_ascii=False).encode()
            if len(raw) > LIMIT:
                raise ProviderError("limit")
            self.proc.stdin.write(raw + b"\n")
            self.proc.stdin.flush()
        except OSError:
            raise ProviderError("offline") from None

    async def read(self):
        try:
            line = await asyncio.to_thread(self.proc.stdout.readline, LIMIT + 1)
            if not line or len(line) > LIMIT:
                raise ProviderError("reply")
            event = json.loads(line)
            if not isinstance(event, dict):
                raise ProviderError("reply")
            if "method" in event and "id" in event:
                self.write(
                    {
                        "id": event["id"],
                        "error": {"code": -32601, "message": "Unavailable"},
                    }
                )
                raise ProviderError("runtime")
            return event
        except (OSError, json.JSONDecodeError):
            raise ProviderError("offline") from None

    async def call(self, method, params=None, timeout=30):
        self.serial += 1
        self.write({"method": method, "id": self.serial, "params": params})
        try:
            async with asyncio.timeout(timeout):
                while True:
                    event = await self.read()
                    if event.get("id") == self.serial:
                        if "error" in event:
                            raise ProviderError(
                                "quota"
                                if event["error"].get("code") in (429, -32001)
                                else "account_failed"
                            )
                        return event.get("result") or {}
                    if len(self.events) > 512:
                        raise ProviderError("reply")
                    self.events.append(event)
        except TimeoutError:
            raise ProviderError("timeout") from None

    async def event(self):
        return self.events.pop(0) if self.events else await self.read()

    async def account(self):
        result = await self.call("account/read", {"refreshToken": False})
        account = result.get("account") or {}
        return account if account.get("type") == "chatgpt" else {}

    async def login(self, open_page):
        result = await self.call("account/login/start", {"type": "chatgpt"})
        url = result["authUrl"]
        if urlsplit(url).scheme != "https" or urlsplit(url).netloc not in (
            "auth.openai.com",
            "auth0.openai.com",
            "chatgpt.com",
        ):
            raise ProviderError("account_failed")
        open_page(url)
        try:
            async with asyncio.timeout(240):
                while True:
                    event = await self.event()
                    params = event.get("params") or {}
                    if (
                        event.get("method") == "account/login/completed"
                        and params.get("loginId") == result["loginId"]
                    ):
                        if not params.get("success"):
                            raise ProviderError("account_failed")
                        return
        except (asyncio.CancelledError, TimeoutError):
            self.write(
                {
                    "method": "account/login/cancel",
                    "id": self.serial + 1,
                    "params": {"loginId": result["loginId"]},
                }
            )
            raise

    async def models(self):
        if not await self.account():
            raise ProviderError("account_failed")
        names = []
        cursor = None
        for _ in range(10):
            page = await self.call("model/list", {"cursor": cursor, "limit": 100})
            names.extend(
                m["model"]
                for m in page["data"]
                if not m.get("hidden") and "text" in m.get("inputModalities", ["text"])
            )
            cursor = page.get("nextCursor")
            if not cursor:
                break
        return sorted(set(names))

    async def answer(self, body, progress=None):
        if body["model"] not in await self.models():
            raise ProviderError("model")
        system, user = body["messages"]
        initial = await self.call(
            "thread/start",
            {
                **ISOLATION,
                "model": body["model"],
                "ephemeral": True,
                "sandbox": "read-only",
                "cwd": self.directory.name,
                "baseInstructions": system["content"],
                "dynamicTools": [],
                "allowProviderModelFallback": False,
            },
        )
        if initial.get("instructionSources") or initial.get("model") != body["model"]:
            raise ProviderError("runtime")
        tid = initial["thread"]["id"]
        result = await self.call(
            "turn/start",
            {
                **ISOLATION,
                "sandboxPolicy": POLICY,
                "threadId": tid,
                "input": [{"type": "text", "text": user["content"]}],
            },
        )
        turn = result["turn"]["id"]
        chunks = []
        size = 0
        final = ""
        try:
            async with asyncio.timeout(120):
                while True:
                    event = await self.event()
                    params = event.get("params") or {}
                    if (
                        params.get("threadId") != tid
                        or params.get("turnId", turn) != turn
                    ):
                        continue
                    method = event.get("method")
                    if method == "item/agentMessage/delta":
                        delta = params["delta"]
                        size += len(delta)
                        if size > LIMIT:
                            raise ProviderError("reply")
                        chunks.append(delta)
                        if progress:
                            progress("".join(chunks)[-1400:])
                    elif method in ("item/started", "item/completed"):
                        item = params["item"]
                        if item["type"] not in (
                            "userMessage",
                            "agentMessage",
                            "reasoning",
                            "plan",
                        ):
                            raise ProviderError("runtime")
                        if (
                            method == "item/completed"
                            and item["type"] == "agentMessage"
                        ):
                            final = item.get("text", "")
                    elif method == "turn/completed" and params["turn"]["id"] == turn:
                        if params["turn"]["status"] != "completed":
                            error = params["turn"].get("error") or {}
                            raise ProviderError(
                                "quota" if "limit" in str(error).lower() else "reply"
                            )
                        answer = final or "".join(chunks)
                        if not answer.strip():
                            raise ProviderError("reply")
                        return answer.strip()
        except (TimeoutError, asyncio.CancelledError):
            self.write(
                {
                    "method": "turn/interrupt",
                    "id": self.serial + 1,
                    "params": {"threadId": tid, "turnId": turn},
                }
            )
            raise
