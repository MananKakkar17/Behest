"""Checks against a real server on a real socket, for things the in-process client cannot show."""

import os
import socket
import subprocess
import sys
import time

import httpx
import pytest

from tests.conftest import APP_URL


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def server(owner):
    port = free_port()
    env = {
        **os.environ,
        "ENV": "test",
        "DATABASE_URL": APP_URL,
        "APP_ORIGIN": "http://localhost:5173",
        "TURNSTILE_SITE_KEY": "",
        "TURNSTILE_SECRET_KEY": "",
        "TRUSTED_PROXY_HOPS": "0",
        "PORT": str(port),
    }
    process = subprocess.Popen(
        [sys.executable, "-m", "app.serve"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )
    url = f"http://127.0.0.1:{port}"
    try:
        for _ in range(80):
            try:
                httpx.get(f"{url}/api/health", timeout=1).raise_for_status()
                break
            except httpx.HTTPError:
                time.sleep(0.25)
        else:
            pytest.fail("the server did not start")
        yield url
    finally:
        process.terminate()
        process.wait(timeout=10)


def test_a_forged_address_header_cannot_reset_the_login_limit(server):
    codes = [
        httpx.post(
            f"{server}/api/auth/login",
            json={"email": "nobody@example.com", "password": "wrong-password-000"},
            headers={"Origin": "http://localhost:5173", "X-Forwarded-For": f"9.9.9.{n}"},
        ).status_code
        for n in range(13)
    ]
    assert codes[-1] == 429


def test_a_large_body_sent_in_pieces_is_refused(server):
    reply = httpx.post(
        f"{server}/api/auth/login",
        content=(b"x" * 8192 for _ in range(12)),
        headers={"Origin": "http://localhost:5173", "Content-Type": "application/json"},
    )
    assert reply.status_code == 413


def test_the_server_does_not_name_its_software(server):
    assert "server" not in httpx.get(f"{server}/api/health").headers
