from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from sqlalchemy import text

from tests.conftest import PASSWORD, browser, join, new_email, signup

COOKIE = "__Host-behest_session"


def login(client, email, password=PASSWORD, **extra):
    return client.post("/api/auth/login", json={"email": email, "password": password, **extra})


def signup_body(**changes):
    body = {"workspace_name": "Acme", "name": "Asha", "email": new_email(), "password": PASSWORD}
    return {**body, **changes}


def test_signup_creates_a_workspace_and_signs_in(client):
    me = signup(client, workspace="Lotus")
    assert me["role"] == "founder" and me["workspace_name"] == "Lotus"
    assert [t["name"] for t in client.get("/api/teams").json()] == ["Finance", "Marketing", "Sales"]
    assert client.get("/api/auth/me").json()["email"] == me["email"]


def test_session_cookie_is_locked_down(client):
    response = client.post("/api/auth/signup", json=signup_body())
    cookie = response.headers["set-cookie"]
    for part in (f"{COOKIE}=", "HttpOnly", "Secure", "SameSite=lax", "Path=/"):
        assert part.lower() in cookie.lower()
    assert "domain=" not in cookie.lower()


def test_password_and_token_are_never_stored_readable(client, owner):
    signup(client)
    with owner.connect() as c:
        stored = c.execute(text("SELECT password_hash FROM users")).scalar_one()
        token_hash = c.execute(text("SELECT token_hash FROM sessions")).scalar_one()
    assert stored.startswith("$argon2id$") and PASSWORD not in stored
    assert client.cookies[COOKIE] != token_hash and len(token_hash) == 64


@pytest.mark.parametrize(
    "password", ["short", "password1234", "aaaaaaaaaaaaaaaa", "x" * 129, "rohit.sharma-2026"]
)
def test_weak_passwords_are_refused(client, password):
    response = client.post(
        "/api/auth/signup", json=signup_body(email="rohit.sharma@example.com", password=password)
    )
    assert response.status_code == 422, response.text


@pytest.mark.parametrize("extra", [{"role": "founder"}, {"workspace_id": "x"}, {"is_active": True}])
def test_unknown_fields_are_refused(client, extra):
    assert client.post("/api/auth/signup", json=signup_body(**extra)).status_code == 422


def test_bot_that_fills_the_hidden_field_is_refused(client):
    body = signup_body(website="https://spam.example")
    assert client.post("/api/auth/signup", json=body).status_code == 400
    assert login(client, body["email"]).status_code == 401  # nothing was created


def test_validation_errors_do_not_repeat_the_password(client):
    secret = "Very-Secret-Value-123456"
    response = client.post(
        "/api/auth/signup", json=signup_body(password=secret, email="not-an-email", extra=secret)
    )
    assert response.status_code == 422 and secret not in response.text


def test_duplicate_email_gets_a_vague_answer(client, app):
    email = new_email()
    signup(client, email)
    response = browser(app).post("/api/auth/signup", json=signup_body(email=email.upper()))
    assert response.status_code == 400
    assert "exist" not in response.text.lower() and "already" not in response.text.lower()


def test_wrong_password_and_unknown_email_look_identical(client, app):
    email = new_email()
    signup(client, email)
    other = browser(app)
    known = login(other, email, "not-the-password-123")
    unknown = login(other, new_email(), "not-the-password-123")
    assert (known.status_code, known.json()["detail"]) == (unknown.status_code, unknown.json()["detail"])


def test_logout_really_ends_the_session(founder, app):
    stolen = founder.cookies[COOKIE]
    assert founder.post("/api/auth/logout").status_code == 204
    thief = browser(app)
    thief.cookies.set(COOKIE, stolen)
    assert thief.get("/api/auth/me").status_code == 401


def test_signing_in_again_replaces_the_old_token(client):
    me = signup(client)
    old = client.cookies[COOKIE]
    assert login(client, me["email"]).status_code == 200
    assert client.cookies[COOKIE] != old
    replay = browser(client.app)
    replay.cookies.set(COOKIE, old)
    assert replay.get("/api/auth/me").status_code == 401


@pytest.mark.parametrize("column, age", [("last_seen_at", "13 hours"), ("expires_at", "1 second")])
def test_old_sessions_expire(founder, owner, column, age):
    with owner.begin() as c:
        c.execute(text(f"UPDATE sessions SET {column} = now() - interval '{age}'"))
    assert founder.get("/api/auth/me").status_code == 401


def test_password_change_signs_out_other_devices(client, app):
    me = signup(client)
    other = browser(app)
    assert login(other, me["email"]).status_code == 200
    changed = client.post(
        "/api/auth/password",
        json={"current_password": PASSWORD, "new_password": "A-New-Longer-Passphrase-7"},
    )
    assert changed.status_code == 200
    assert other.get("/api/auth/me").status_code == 401
    assert client.get("/api/auth/me").status_code == 200
    assert login(browser(app), me["email"]).status_code == 401


def test_password_change_needs_the_current_password(founder):
    response = founder.post(
        "/api/auth/password",
        json={"current_password": "guess-guess-guess", "new_password": "A-New-Longer-Passphrase-7"},
    )
    assert response.status_code == 422


def test_five_wrong_passwords_lock_the_account_for_that_address(client, app):
    email = signup(client)["email"]
    other = browser(app)
    codes = [login(other, email, "wrong-password-000").status_code for _ in range(5)]
    assert codes == [401] * 5
    assert login(other, email).status_code == 429  # even the right password waits


def test_parallel_guessing_cannot_slip_past_the_lock(client, app):
    email = signup(client)["email"]
    with ThreadPoolExecutor(10) as pool:
        codes = list(
            pool.map(lambda _: login(browser(app), email, "wrong-password-000").status_code, range(10))
        )
    assert codes.count(401) == 5 and codes.count(429) == 5


def test_guessing_from_many_addresses_is_also_stopped(make_app):
    app = make_app(trusted_proxy_hops=1)
    client = browser(app)
    email = signup(client)["email"]
    codes = []
    for n in range(22):
        client.headers["X-Forwarded-For"] = f"203.0.113.{n}"
        codes.append(login(client, email, "wrong-password-000").status_code)
    assert codes.count(401) == 20 and codes[-1] == 429


def test_a_forged_forwarding_header_does_not_reset_limits(client):
    codes = []
    for n in range(12):
        client.headers["X-Forwarded-For"] = f"198.51.100.{n}"
        codes.append(login(client, new_email(), "wrong-password-000").status_code)
    assert codes[-1] == 429


def test_signups_are_rate_limited(client):
    codes = [client.post("/api/auth/signup", json=signup_body()).status_code for _ in range(6)]
    assert codes[:5] == [201] * 5 and codes[5] == 429


def test_every_route_shares_an_overall_limit(client):
    codes = [client.get("/api/auth/config").status_code for _ in range(121)]
    assert codes[-1] == 429 and client.get("/api/health").status_code == 200


class FakeReply:
    def __init__(self, success):
        self.success = success

    def raise_for_status(self):
        pass

    def json(self):
        return {"success": self.success}


def captcha_app(make_app):
    return make_app(turnstile_site_key="site", turnstile_secret_key="secret")


def fake_turnstile(monkeypatch):
    monkeypatch.setattr(httpx, "post", lambda url, data, timeout: FakeReply(data["response"] == "human"))


def test_signup_needs_the_human_check_when_configured(make_app, monkeypatch):
    fake_turnstile(monkeypatch)
    client = browser(captcha_app(make_app))
    assert client.get("/api/auth/config").json() == {"captcha_site_key": "site"}
    assert client.post("/api/auth/signup", json=signup_body()).status_code == 400
    assert client.post("/api/auth/signup", json=signup_body(captcha_token="bot")).status_code == 400
    assert client.post("/api/auth/signup", json=signup_body(captcha_token="human")).status_code == 201


def test_login_asks_for_the_human_check_after_two_failures(make_app, monkeypatch):
    fake_turnstile(monkeypatch)
    client = browser(captcha_app(make_app))
    body = signup_body(captcha_token="human")
    client.post("/api/auth/signup", json=body)
    for _ in range(2):
        assert login(client, body["email"], "wrong-password-000").status_code == 401
    assert login(client, body["email"]).status_code == 400
    assert login(client, body["email"], captcha_token="human").status_code == 200


def test_signup_is_refused_if_the_captcha_service_is_down(make_app, monkeypatch):
    def down(*args, **kwargs):
        raise httpx.ConnectError("down")

    monkeypatch.setattr(httpx, "post", down)
    client = browser(captcha_app(make_app))
    assert client.post("/api/auth/signup", json=signup_body(captcha_token="human")).status_code == 400


def test_a_deactivated_person_is_signed_out_and_stays_out(founder):
    member, me = join(founder, "member", "Sales")
    assert founder.patch(f"/api/members/{me['id']}", json={"is_active": False}).status_code == 200
    assert member.get("/api/auth/me").status_code == 401
    assert login(browser(founder.app), me["email"]).status_code == 401
