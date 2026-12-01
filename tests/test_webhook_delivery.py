"""Webhook delivery: one ordered sender, a bounded queue, http(s) URLs only
and a test send that reports the endpoint's answer.
"""

from __future__ import annotations

import json
import threading
import urllib.error

import pytest

from dbvisual.app import state as app_state
from dbvisual.app.webhooks import (
    WebhookService,
    check_webhook_url,
    send_test,
    webhook_secret_key,
)
from dbvisual.core.events import CrudEvent


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def service(tmp_path, monkeypatch):
    monkeypatch.setattr(app_state, "_state", None)
    return app_state.init_state(
        tmp_path / "metadata.db", use_keyring=False, data_dir=tmp_path
    )


def _sheet(connection_id: int, **spec) -> dict:
    return {
        "connection_id": connection_id,
        "spec": {"main_table": "orders", **spec},
    }


# -- M09: webhook delivery ---------------------------------------------------


def _hooked_service(service, poster, **options) -> tuple[WebhookService, int]:
    store = service.store
    cid = store.create_connection("c", "sqlite")
    app_id = store.create_application("Sales")
    did = store.create_definition(app_id, "sheet", "Orders", json.dumps(_sheet(cid)))
    hook = store.create_webhook(did, "orders", "h", ["created"])
    service.secrets.set_secret(webhook_secret_key(hook), "https://example.test/hook")
    return WebhookService(store, service.secrets, poster, **options), did


def test_webhooks_are_sent_in_order_by_one_worker(service) -> None:
    sent: list[int] = []
    threads: set[str] = set()

    def poster(_url: str, body: str) -> None:
        threads.add(threading.current_thread().name)
        sent.append(json.loads(body)["n"])

    hooks, did = _hooked_service(service, poster)
    for n in range(50):
        hooks.handle_event(CrudEvent("created", "orders", {"n": n}, did))
    hooks.close(timeout=10)
    assert sent == list(range(50))
    assert threads == {"dbvisual-webhooks"}


def test_full_webhook_queue_drops_instead_of_growing(service, caplog) -> None:
    release = threading.Event()
    sent: list[int] = []

    def slow_poster(_url: str, body: str) -> None:
        release.wait(5)
        sent.append(json.loads(body)["n"])

    hooks, did = _hooked_service(service, slow_poster, max_pending=2)
    for n in range(10):
        hooks.handle_event(CrudEvent("created", "orders", {"n": n}, did))
    release.set()
    hooks.close(timeout=10)
    # One in flight plus at most two queued; the rest were dropped and logged.
    assert 1 <= len(sent) <= 3 and sent == sorted(sent)
    assert "notification was dropped" in caplog.text
    assert "example.test" not in caplog.text  # the URL is a secret


def test_webhook_url_must_be_http_and_test_send_reports_outcome() -> None:
    for bad in ("file:///etc/passwd", "ftp://host/x", "example.test/hook", ""):
        with pytest.raises(ValueError):
            check_webhook_url(bad)
    check_webhook_url(" https://example.test/hook ")

    assert send_test("https://example.test", "{}", lambda u, b: None) is None

    def rejected(url, _body):
        raise urllib.error.HTTPError(url, 403, "Forbidden", None, None)

    def unreachable(_url, _body):
        raise urllib.error.URLError("no route")

    message = send_test("https://example.test/secret-token", "{}", rejected)
    assert message == "The endpoint answered HTTP 403."
    assert send_test("https://example.test", "{}", unreachable) == (
        "The endpoint could not be reached."
    )
    assert "must start with http" in send_test("file:///x", "{}")
