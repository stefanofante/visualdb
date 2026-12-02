"""The real startup path restricts HTTP Host headers to loopback names."""

from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.middleware.trustedhost import TrustedHostMiddleware

from dbvisual.app import main


@pytest.mark.parametrize("host,expected", [("127.0.0.1:8080", 200), ("localhost:9001", 200), ("evil.example", 400)])
def test_run_installs_loopback_host_validation(monkeypatch, host, expected):
    server = FastAPI()
    server.on_shutdown = Mock()
    server.get("/probe")(lambda: {"ok": True})
    monkeypatch.setattr(main, "app", server)
    monkeypatch.setattr(main, "bootstrap", Mock())
    monkeypatch.setattr(main.ui, "run", Mock())
    main.run(mode="web")
    middleware, = [m for m in server.user_middleware if m.cls is TrustedHostMiddleware]
    assert middleware.kwargs["allowed_hosts"] == ["127.0.0.1", "localhost", "[::1]"]
    with TestClient(server) as client:
        assert client.get("/probe", headers={"host": host}).status_code == expected
