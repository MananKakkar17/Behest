"""Attacks on the request itself: forged origin, missing CSRF token, oversized and junk input."""

import re

import pytest
from fastapi.routing import APIRoute

from app.config import Settings
from tests.conftest import APP_URL, browser, make_settings

PUBLIC = {
    ("GET", "/api/health"),
    ("HEAD", "/api/health"),
    ("GET", "/api/auth/config"),
    ("POST", "/api/auth/signup"),
    ("POST", "/api/auth/login"),
    ("POST", "/api/invites/lookup"),
    ("POST", "/api/invites/accept"),
    ("POST", "/api/resets/lookup"),  # the link's own secret is what proves who you are
    ("POST", "/api/resets/accept"),
}
SOME_ID = "00000000-0000-0000-0000-000000000000"


def routes(app):
    for path, operations in app.openapi()["paths"].items():
        for method in operations:
            yield method.upper(), path


def fill(path):
    return re.sub(r"\{\w+\}", SOME_ID, path)


def test_every_route_needs_a_session_unless_listed_as_public(app, client):
    found = list(routes(app))
    assert len(found) >= 14, found
    for method, path in found:
        if (method, path) in PUBLIC:
            continue
        app.state.limiter.reset()
        response = client.request(method, fill(path), json={})
        # 422 would mean input was inspected before the session was.
        assert response.status_code == 401, f"{method} {path} answered {response.status_code}"


@pytest.mark.parametrize("origin", [None, "https://evil.example", "http://testserver", "null"])
def test_changes_from_another_origin_are_refused(founder, origin):
    headers = dict(founder.headers)
    founder.headers.pop("Origin")
    if origin:
        founder.headers["Origin"] = origin
    assert founder.post("/api/auth/logout").status_code == 403
    founder.headers["Origin"] = headers["origin"]
    assert founder.get("/api/auth/me").status_code == 200


@pytest.mark.parametrize("token", [None, "", "wrong-token"])
def test_changes_need_the_csrf_token(founder, token):
    founder.headers.pop("X-CSRF-Token")
    if token is not None:
        founder.headers["X-CSRF-Token"] = token
    assert founder.post("/api/auth/logout").status_code == 403
    body = {"email": "x@example.com", "role": "finance"}
    assert founder.post("/api/invites", json=body).status_code == 403


def test_oversized_bodies_are_refused(client):
    big = b'{"email":"' + b"a" * 70_000 + b'"}'
    headers = {"content-type": "application/json"}
    assert client.post("/api/auth/login", content=big, headers=headers).status_code == 413
    # The same without a declared length.
    chunks = (big[i : i + 1000] for i in range(0, len(big), 1000))
    assert client.post("/api/auth/login", content=chunks, headers=headers).status_code == 413


JUNK = [
    b"",
    b"{",
    b"null",
    b"[]",
    b'"text"',
    b"\xff\xfe",
    b'{"email": 5, "password": {}}',
    b'{"email": "a@example.com", "password": "\\u0000\\u0000\\u0000"}',
    b'{"token": "' + b"A" * 500 + b'"}',
    b"[" * 5000 + b"]" * 5000,
    b'{"email": "\\ud800@example.com", "password": "\\ud800"}',
    b'{"workspace_name": "\\u0000", "name": "\\u202e", "email": "a@example.com", "password": "x"}',
]


def test_junk_never_causes_a_server_error(app, founder):
    attacked = 0
    for method, path in routes(app):
        # Logout takes no body and would end the founder's session; it has its own tests.
        if method == "GET" or path == "/api/auth/logout":
            continue
        for body in JUNK:
            app.state.limiter.reset()
            client = browser(app) if (method, path) in PUBLIC else founder
            response = client.request(
                method, fill(path), content=body, headers={"content-type": "application/json"}
            )
            assert response.status_code < 500, f"{method} {path} {body[:60]!r} -> {response.text}"
            attacked += 1
    assert attacked >= 8 * len(JUNK)
    assert founder.get("/api/auth/me").status_code == 200


@pytest.mark.parametrize("path", ["/api/health", "/api/auth/me", "/api/nothing-here"])
def test_security_headers_are_on_every_reply(client, path):
    headers = client.get(path).headers
    assert headers["strict-transport-security"].startswith("max-age=")
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["x-frame-options"] == "DENY"
    assert "frame-ancestors 'none'" in headers["content-security-policy"]
    assert headers["referrer-policy"] == "no-referrer"
    assert headers["cache-control"] == "no-store"
    assert "access-control-allow-origin" not in headers


def test_uptime_monitors_can_use_head(client):
    assert client.head("/api/health").status_code == 200


def test_crashes_reveal_nothing(app, client):
    @app.get("/api/boom")
    def boom():
        raise RuntimeError("secret connection string postgres://user:pass@host")

    response = client.get("/api/boom")
    assert response.status_code == 500
    assert response.json()["detail"] == "Something went wrong" and response.json()["request_id"]
    assert "secret" not in response.text and "Traceback" not in response.text


def test_api_docs_are_off_in_production(make_app):
    app = make_app(
        env="production",
        app_origin="https://behest.example.com",
        turnstile_site_key="k",
        turnstile_secret_key="s",
        database_url=APP_URL + "?sslmode=require",
    )
    assert app.docs_url is None and app.openapi_url is None
    assert not [r for r in app.routes if isinstance(r, APIRoute) and "docs" in r.path]


@pytest.mark.parametrize(
    "change",
    [
        {"app_origin": "http://behest.example.com"},
        {"cookie_secure": False},
        {"turnstile_secret_key": ""},
        {"database_url": APP_URL},
        {"database_url": APP_URL + "?sslmode=disable"},
    ],
)
def test_unsafe_production_settings_stop_the_server(change):
    safe = {
        "env": "production",
        "app_origin": "https://behest.example.com",
        "turnstile_site_key": "k",
        "turnstile_secret_key": "s",
        "database_url": APP_URL + "?sslmode=require",
    }
    assert isinstance(make_settings(**safe), Settings)
    with pytest.raises(ValueError):
        make_settings(**{**safe, **change})
