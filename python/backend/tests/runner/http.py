"""Client construction for scenarios. Every request has a finite timeout by construction."""

import httpx

DEFAULT_TIMEOUT_S = 30.0
ROUTE_PREFIX = "/api/v1"


def _reject_unbounded_timeout(request: httpx.Request) -> None:
    timeout = request.extensions.get("timeout", {})
    if any(value is None for value in timeout.values()):
        raise ValueError(f"unbounded timeout is not allowed: {request.method} {request.url} has {timeout}")


def make_client(base_url: str, timeout_s: float = DEFAULT_TIMEOUT_S) -> httpx.Client:
    """A client for the api under `base_url` (without the route prefix), refusing any request with a `None` timeout."""
    return httpx.Client(
        base_url=base_url.rstrip("/") + ROUTE_PREFIX,
        follow_redirects=True,
        timeout=timeout_s,
        event_hooks={"request": [_reject_unbounded_timeout]},
    )


def login(client: httpx.Client, email: str, password: str) -> None:
    """Logs in and stores the auth cookie in the client."""
    response = client.post("/auth/jwt/login", data={"username": email, "password": password})
    assert response.is_success, f"login of {email} failed: {response.status_code} {response.text}"
    token = response.cookies.get("forecastbox_auth")
    if token is None:
        token = next((r.cookies.get("forecastbox_auth") for r in response.history if r.cookies.get("forecastbox_auth")), None)
    assert token is not None, f"login of {email} did not yield an auth cookie"
    client.cookies.set("forecastbox_auth", token)


def register(client: httpx.Client, email: str, password: str) -> None:
    response = client.post("/auth/register", json={"email": email, "password": password})
    assert response.is_success, f"registration of {email} failed: {response.status_code} {response.text}"
