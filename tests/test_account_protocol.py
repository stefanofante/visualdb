"""Protocol fixtures. No login, accounts, provider requests or billing."""

import asyncio
from types import SimpleNamespace

import pytest

from dbvisual.app.ai import transport
from dbvisual.app.ai.account import Account, DESTINATION, OPTIONS
from dbvisual.app.ai.settings import AIConfig


class Fixture(Account):
    def __init__(self):
        self.serial = 0
        self.calls = []
        self.events = []
        self.directory = SimpleNamespace(name="/isolated")
        self.sent = []

    def write(self, payload):
        self.sent.append(payload)

    async def call(self, method, params=None, timeout=30):
        self.calls.append((method, params))
        return {
            "account/read": {"account": {"type": "chatgpt"}},
            "model/list": {
                "data": [{"model": "supported"}, {"model": "other", "hidden": True}]
            },
            "thread/start": {"thread": {"id": "thread"}, "model": "supported"},
            "turn/start": {"turn": {"id": "turn"}},
        }[method]

    async def read(self):
        raise asyncio.CancelledError


def body():
    dest, headers, request = transport.request(
        AIConfig(True, "chatgpt", "supported"), "", "context", "reviewed"
    )
    assert dest == DESTINATION and not headers
    return request


def test_isolated_stream():
    account = Fixture()
    for delta in ("a", "b"):
        account.events.append(
            {
                "method": "item/agentMessage/delta",
                "params": {"threadId": "thread", "turnId": "turn", "delta": delta},
            }
        )
    account.events.append(
        {
            "method": "turn/completed",
            "params": {
                "threadId": "thread",
                "turn": {"id": "turn", "status": "completed"},
            },
        }
    )
    parts = []
    assert asyncio.run(account.answer(body(), parts.append)) == "ab"
    assert parts == ["a", "ab"]
    calls = dict(account.calls)
    assert calls["thread/start"]["ephemeral"]
    assert (
        calls["thread/start"]["environments"]
        == calls["turn/start"]["environments"]
        == []
    )
    assert calls["turn/start"]["sandboxPolicy"]["access"]["readableRoots"] == []
    assert not OPTIONS["features.shell_tool"] and not OPTIONS["features.unified_exec"]
    assert calls["turn/start"]["input"] == [{"type": "text", "text": "reviewed"}]


def test_interrupt_and_tool_denial():
    account = Fixture()
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(account.answer(body()))
    assert account.sent[-1]["method"] == "turn/interrupt"
    account.events.append(
        {
            "method": "item/started",
            "params": {"threadId": "thread", "item": {"type": "commandExecution"}},
        }
    )
    with pytest.raises(transport.ProviderError):
        asyncio.run(account.answer(body()))


def test_browser_callback_is_restricted():
    account = Fixture()

    async def spoof(*args):
        return {"authUrl": "https://unrelated.invalid/callback", "loginId": "login"}

    account.call = spoof
    with pytest.raises(transport.ProviderError):
        asyncio.run(account.login(lambda url: pytest.fail(url)))
