"""Webhook service: render bodies and POST them after committed record changes.

Listens to core CRUD events, finds the webhooks configured for the originating
definition and POSTs a JSON body to each configured URL. URLs are treated as
secrets (stored in :class:`SecretStore`, never in the DB or the log).

Delivery model
    Notifications are queued and sent by one background thread, in the order
    the changes were committed, so a save never waits for the network and a
    bulk edit cannot start hundreds of threads. The queue is bounded: when it
    is full the notification is dropped and logged. Delivery is best effort:
    ``retries`` is the total number of attempts; the default is one attempt
    with no retry. Whatever is still queued when the process is killed is lost. :meth:`WebhookService.close`
    gives pending notifications a few seconds at normal shutdown.
"""

from __future__ import annotations

from dbvisual.i18n import t as tr

import json
import logging
import queue
import re
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Callable
from urllib.parse import urlsplit

from dbvisual.core.events import CrudEvent
from dbvisual.meta.secrets import SecretStore
from dbvisual.meta.store import MetadataStore

logger = logging.getLogger("dbvisual.webhooks")

# Poster signature: (url, json_body) -> None. Default posts over HTTP.
Poster = Callable[[str, str], None]

_PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z0-9_]+)(?::(formatted|bare))?\s*\}\}")


def webhook_secret_key(webhook_id: int) -> str:
    """Return the SecretStore key holding a webhook's URL."""
    return f"webhook:{webhook_id}"


# -- body rendering ---------------------------------------------------------


def _json_value(value: Any) -> str:
    """Render a value as a valid JSON token (quoted string, number, bool, null)."""
    return json.dumps(value, default=str)


def _bare(value: Any) -> str:
    """Render a value as raw text with JSON string-internals escaped, no quotes."""
    if value is None:
        return ""
    dumped = json.dumps(str(value))
    return dumped[1:-1]  # strip the surrounding quotes


def _formatted(value: Any) -> str:
    """Render a value as an always-quoted human-readable string."""
    return json.dumps("" if value is None else str(value))


def render_body(
    values: dict[str, Any],
    body_mode: str = "default",
    body_template: str | None = None,
) -> str:
    """Render the webhook JSON body from ``values``.

    * ``default``: a JSON object with all query fields (adapts if fields change).
    * ``custom``: ``body_template`` with ``{{field}}`` / ``{{field:formatted}}`` /
      ``{{field:bare}}`` placeholders substituted.
    """
    if body_mode == "custom" and body_template is not None:

        def _sub(match: re.Match[str]) -> str:
            field, flavor = match.group(1), match.group(2)
            value = values.get(field)
            if flavor == "bare":
                return _bare(value)
            if flavor == "formatted":
                return _formatted(value)
            return _json_value(value)

        return _PLACEHOLDER.sub(_sub, body_template)
    # Default: full record as a JSON object.
    return json.dumps(values, default=str)


# -- HTTP posting -----------------------------------------------------------


def check_webhook_url(url: str) -> None:
    """Raise ``ValueError`` unless ``url`` is an absolute http(s) address.

    ``urllib`` would otherwise also open ``file:`` and ``ftp:`` URLs.
    """
    parts = urlsplit(url.strip())
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        raise ValueError(tr("webhooks.a_webhook_url_must_start_with_http_32e09d"))


def http_post(url: str, body: str, timeout: float = 10.0) -> None:
    """POST ``body`` as JSON to ``url`` (used as the default poster)."""
    check_webhook_url(url)
    request = urllib.request.Request(
        url.strip(),
        data=body.encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    # The scheme was restricted to http/https above (bandit S310).
    with urllib.request.urlopen(request, timeout=timeout):  # noqa: S310
        pass


def send_test(url: str, body: str, poster: Poster = http_post) -> str | None:
    """POST once and return ``None`` on success, else a reason without the URL."""
    try:
        poster(url, body)
    except ValueError as exc:
        return str(exc)
    except urllib.error.HTTPError as exc:
        return tr("webhooks.032d762be569", exc_code=exc.code)
    except (urllib.error.URLError, TimeoutError, OSError):
        return tr("webhooks.d4aed8a14136")
    except Exception as exc:
        return tr("webhooks.38fc567860dc", type_exc___name=type(exc).__name__)
    return None


# -- service ----------------------------------------------------------------


class WebhookService:
    """Dispatches CRUD events to configured webhooks without blocking the save.

    ``threaded=False`` sends inline (used by tests). ``max_pending`` bounds the
    number of notifications waiting for the background sender.
    """

    def __init__(
        self,
        store: MetadataStore,
        secrets: SecretStore,
        poster: Poster | None = None,
        *,
        threaded: bool = True,
        retries: int = 1,
        backoff: float = 0.5,
        max_pending: int = 1000,
    ) -> None:
        self._store = store
        self._secrets = secrets
        self._poster = poster or http_post
        self._threaded = threaded
        self._retries = max(1, retries)
        self._backoff = backoff
        self._pending: queue.Queue[tuple[str, str] | None] = queue.Queue(max_pending)
        self._worker: threading.Thread | None = None
        self._worker_lock = threading.Lock()

    def handle_event(self, event: CrudEvent) -> None:
        """Find matching webhooks for ``event`` and dispatch each (never raises)."""
        if event.definition_id is None:
            return
        try:
            hooks = [
                wh
                for wh in self._store.list_webhooks(event.definition_id)
                if wh["table_name"] == event.table and event.kind in wh["events"]
            ]
        except Exception:  # store failure must not break the save
            logger.exception("Failed to load webhooks for %s", event.table)
            return
        for wh in hooks:
            url = self._secrets.get_secret(webhook_secret_key(wh["id"]))
            if not url:
                continue
            body = render_body(event.values, wh["body_mode"], wh.get("body_template"))
            self._send(url, body)

    def _send(self, url: str, body: str) -> None:
        if not self._threaded:
            self._send_now(url, body)
            return
        self._ensure_worker()
        try:
            self._pending.put_nowait((url, body))
        except queue.Full:
            logger.error(
                "Webhook queue is full (%d pending); a notification was dropped",
                self._pending.maxsize,
            )

    def _ensure_worker(self) -> None:
        with self._worker_lock:
            if self._worker is None or not self._worker.is_alive():
                self._worker = threading.Thread(
                    target=self._drain, name="dbvisual-webhooks", daemon=True
                )
                self._worker.start()

    def _drain(self) -> None:
        """Send queued notifications one at a time until ``None`` arrives."""
        while True:
            item = self._pending.get()
            try:
                if item is None:
                    return
                self._send_now(*item)
            finally:
                self._pending.task_done()

    def close(self, timeout: float = 5.0) -> None:
        """Stop the sender after the queued notifications, waiting ``timeout`` s.

        Anything not delivered within the timeout is abandoned with the process.
        """
        with self._worker_lock:
            worker = self._worker
        if worker is None or not worker.is_alive():
            return
        try:
            self._pending.put(None, timeout=timeout)
        except queue.Full:
            logger.error("Webhook queue still full at shutdown; pending sends lost")
            return
        worker.join(timeout)
        if worker.is_alive():
            logger.error("Webhook sender did not finish within %.0f s", timeout)

    def _send_now(self, url: str, body: str) -> None:
        for attempt in range(1, self._retries + 1):
            try:
                self._poster(url, body)
                return
            except Exception:
                # Never log the raw URL (it may contain a token).
                logger.warning("Webhook POST failed (attempt %d)", attempt)
                if attempt < self._retries:
                    time.sleep(self._backoff * attempt)
        logger.error("Webhook delivery gave up after %d attempts", self._retries)
