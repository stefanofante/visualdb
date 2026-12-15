"""Scoped provider requests. No redirects, retries, proxies or transcript logging."""

from __future__ import annotations

import hashlib
import ipaddress
import json
import re
from urllib.parse import urlsplit

import httpx

from dbvisual.app.ai.provider import get_provider, _MAX_RESPONSE_BYTES
from dbvisual.app.ai.settings import AIConfig
from dbvisual.i18n import t

ENDPOINTS = {
    "ollama": "http://127.0.0.1:11434",
    "compatible": "http://127.0.0.1:8080/v1",
}


class ProviderError(ValueError):
    def __init__(self, reason):
        self.reason = reason
        super().__init__(str(t("workspace.ai_" + reason)))


def endpoint(cfg):
    value = cfg.endpoint.strip().rstrip("/")
    try:
        parts = urlsplit(value)
        host = parts.hostname
        port = parts.port
        if (
            not host
            or parts.username is not None
            or parts.password is not None
            or parts.query
            or parts.fragment
            or any(x in value for x in ("\\", "?", "#", "%"))
            or any(c.isspace() or ord(c) < 32 for c in value)
            or port == 0
        ):
            raise ValueError
        try:
            loop = ipaddress.ip_address(host).is_loopback
        except ValueError:
            loop = host.lower() == "localhost"
        if parts.scheme != "https" and not (parts.scheme == "http" and loop):
            raise ValueError
        if cfg.provider == "ollama" and not loop:
            raise ValueError
        if any(s in (".", "..") for s in parts.path.split("/")):
            raise ValueError
    except ValueError:
        raise ProviderError("url") from None
    return value


def scope(cfg):
    if cfg.provider not in ENDPOINTS:
        return cfg.provider
    return cfg.provider + ":" + hashlib.sha256(endpoint(cfg).encode()).hexdigest()


def request(cfg: AIConfig, key, system, user):
    if not cfg.enabled:
        raise ProviderError("disabled")
    if (
        not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_./:@+-]{0,180}", cfg.model)
        or ".." in cfg.model
    ):
        raise ProviderError("model")
    if cfg.provider == "chatgpt":
        from dbvisual.app.ai.account import DESTINATION

        return (
            DESTINATION,
            {},
            {
                "model": cfg.model,
                "messages": [
                    dict(role="system", content=system),
                    dict(role="user", content=user),
                ],
            },
        )
    if cfg.provider in ENDPOINTS:
        url = endpoint(cfg) + (
            "/api/chat" if cfg.provider == "ollama" else "/chat/completions"
        )
        headers = {"Authorization": "Bearer " + key} if key else {}
        body = {
            "model": cfg.model,
            "stream": False,
            "messages": [
                dict(role="system", content=system),
                dict(role="user", content=user),
            ],
        }
        return url, headers, body
    if not key:
        raise ProviderError("key")
    provider = get_provider(cfg.provider, key, cfg.model, system=system)
    url, headers, body = provider.build_request(user, {})
    # Keep exactly the reviewed user content, with no implicit schema prefix.
    if cfg.provider == "google":
        body["contents"][0]["parts"][0]["text"] = user
    else:
        body["messages"][-1]["content"] = user
    return url, headers, body


async def exchange(url, headers, body=None):
    try:
        async with httpx.AsyncClient(
            follow_redirects=False, trust_env=False, timeout=60
        ) as client:
            async with client.stream(
                "GET" if body is None else "POST", url, headers=headers, json=body
            ) as response:
                code = response.status_code
                if code in (401, 403):
                    raise ProviderError("key")
                if code in (402, 429):
                    raise ProviderError("quota")
                if code in (400, 404, 422):
                    raise ProviderError("model")
                if code != 200:
                    raise ProviderError("offline")
                buf = bytearray()
                async for chunk in response.aiter_bytes(16384):
                    buf.extend(chunk)
                    if len(buf) > _MAX_RESPONSE_BYTES:
                        raise ProviderError("reply")
                return json.loads(buf)
    except ProviderError:
        raise
    except httpx.TimeoutException:
        raise ProviderError("timeout") from None
    except (httpx.HTTPError, httpx.InvalidURL, OSError):
        raise ProviderError("offline") from None
    except (ValueError, TypeError):
        raise ProviderError("reply") from None


async def send(cfg, prepared, progress=None):
    if cfg.provider == "chatgpt":
        from dbvisual.app.ai.account import Account

        try:
            async with Account() as client:
                return await client.answer(prepared[2], progress)
        except TimeoutError:
            raise ProviderError("timeout") from None
        except (TypeError, KeyError, OSError):
            raise ProviderError("account_failed") from None
    data = await exchange(*prepared)
    try:
        if cfg.provider == "ollama":
            answer = data["message"]["content"]
        elif cfg.provider == "compatible":
            answer = data["choices"][0]["message"]["content"]
        else:
            answer = get_provider(cfg.provider, "", cfg.model).extract_sql(data)
        if not isinstance(answer, str) or not answer.strip():
            raise ValueError
        return answer.strip()
    except (KeyError, IndexError, TypeError, ValueError):
        raise ProviderError("reply") from None


async def available_models(cfg, key):
    if not cfg.enabled:
        raise ProviderError("disabled")
    if cfg.provider == "chatgpt":
        from dbvisual.app.ai.account import Account

        async with Account() as client:
            return await client.models()
    if cfg.provider in ENDPOINTS:
        url = endpoint(cfg) + ("/api/tags" if cfg.provider == "ollama" else "/models")
        headers = {"Authorization": "Bearer " + key} if key else {}
    else:
        if not key:
            raise ProviderError("key")
        url = {
            "anthropic": "https://api.anthropic.com/v1/models",
            "google": "https://generativelanguage.googleapis.com/v1beta/models",
            "openai": "https://api.openai.com/v1/models",
            "deepseek": "https://api.deepseek.com/models",
        }[cfg.provider]
        _, headers, _ = get_provider(cfg.provider, key, cfg.model).build_request("", {})
    data = await exchange(url, headers)
    try:
        names = sorted(
            {
                str(item.get("id") or item.get("name") or "").removeprefix("models/")
                for item in data.get("models", data.get("data", []))
            }
        )
        return [s for s in names if s][:500]
    except (TypeError, AttributeError):
        raise ProviderError("reply") from None
