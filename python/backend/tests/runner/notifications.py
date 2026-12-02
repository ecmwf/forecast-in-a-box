"""Helper for the notification websocket. Needs the `websockets` package, unlike the rest of the runner core."""

import contextlib
import json
import time
from collections.abc import Generator
from typing import Any

import httpx
import websockets.sync.client


class NotificationTimeout(TimeoutError):
    pass


@contextlib.contextmanager
def connect_notifications(client: httpx.Client) -> Generator[websockets.sync.client.ClientConnection, None, None]:
    """Opens a websocket to `/notification/ws` of the backend `client` talks to, authenticated with the cookies of `client`."""
    ws_url = str(client.base_url).rstrip("/").replace("http://", "ws://", 1).replace("https://", "wss://", 1) + "/notification/ws"
    cookies = "; ".join(f"{c.name}={c.value}" for c in client.cookies.jar)
    headers = {"Cookie": cookies} if cookies else None
    with websockets.sync.client.connect(ws_url, open_timeout=5, additional_headers=headers) as websocket:
        yield websocket


def wait_notification(
    websocket: websockets.sync.client.ClientConnection,
    domain: str,
    event: str,
    *,
    deadline_s: float,
    context_match: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Receives notifications until one from `domain`/`event` arrives whose context contains all of `context_match`.

    Other notifications, possibly caused by concurrent scenarios, are discarded. Returns the notification as a dict.
    """
    deadline = time.monotonic() + deadline_s
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise NotificationTimeout(f"no notification {domain}.{event} matching {context_match} within {deadline_s}s")
        try:
            raw = websocket.recv(timeout=remaining)
        except TimeoutError:
            raise NotificationTimeout(f"no notification {domain}.{event} matching {context_match} within {deadline_s}s") from None
        notification = json.loads(raw)
        if notification.get("sourceDomainName") != domain or notification.get("sourceDomainEvent") != event:
            continue
        context = notification.get("context") or {}
        if context_match and any(context.get(k) != v for k, v in context_match.items()):
            continue
        return notification
