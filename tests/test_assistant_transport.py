import asyncio
import json

import pytest

from dbvisual.app.ai import transport
from dbvisual.app.ai.settings import AIConfig, get_ai_config, set_ai_config


def local(url="http://127.0.0.1:11434"):
    return AIConfig(True, "ollama", "llama3.2:1b", url)


@pytest.mark.parametrize(
    "url",
    [
        "http://example.org",
        "https://user:pass@example.org",
        "file:///tmp/x",
        "http://localhost@evil.example",
        "http://localhost\\@example.org",
        "https://example.org/?key=x",
        "https://example.org/#path",
        "http://127.0.0.1.evil.example",
    ],
)
def test_endpoint_rules(url):
    cfg = local(url)
    cfg.provider = "compatible"
    with pytest.raises(transport.ProviderError):
        transport.scope(cfg)


def test_secrets_and_status_follow_destination(tmp_path):
    a = local()
    b = local("http://[::1]:11434")
    assert transport.scope(a) != transport.scope(b)
    b.provider = "compatible"
    b.endpoint = "https://models.example.org/v1"
    assert transport.endpoint(b) == b.endpoint
    b.tested = True
    set_ai_config(b, tmp_path)
    assert get_ai_config(tmp_path) == b
    set_ai_config(AIConfig(), tmp_path)
    assert not get_ai_config(tmp_path).enabled


def test_local_request_no_key_no_fallback(monkeypatch):
    cfg = local()
    calls = []

    async def exchange(url, headers, body=None):
        calls.append((url, headers, body))
        if body is None:
            return dict(models=[{"name": "llama3.2:1b"}])
        return {"message": {"content": "OK"}}

    monkeypatch.setattr(transport, "exchange", exchange)
    assert asyncio.run(transport.available_models(cfg, "")) == [cfg.model]
    payload = transport.request(cfg, "", "OK", "OK")
    assert asyncio.run(transport.send(cfg, payload)) == "OK"
    assert len(calls) == 2 and all(
        u.startswith(cfg.endpoint + "/api/") and not h for u, h, _ in calls
    )
    assert "schema" not in json.dumps(payload).lower()
    cfg.enabled = False
    with pytest.raises(transport.ProviderError):
        transport.request(cfg, "", "test", "test")
    assert len(calls) == 2


@pytest.mark.parametrize(
    "provider", ["google", "anthropic", "openai", "deepseek", "compatible"]
)
def test_exact_outgoing_content(provider):
    cfg = AIConfig(True, provider, "test-model", "https://models.example.org/v1")
    url, headers, payload = transport.request(
        cfg, "private-key", "instructions", "only this"
    )
    assert url.startswith("https://")
    assert "private-key" in str(headers) and "private-key" not in str(payload)
    assert "only this" in str(payload) and "Schema:" not in str(payload)
    if provider != "compatible":
        with pytest.raises(transport.ProviderError):
            transport.request(cfg, "", "", "")
