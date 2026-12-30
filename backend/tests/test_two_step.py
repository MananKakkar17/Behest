"""Two-step login: the codes themselves, and every way of getting past them."""

import base64
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from app import two_step
from app.rotate_keys import reseal
from app.security import totp
from app.security.vault import Vault
from tests.conftest import PASSWORD, SECRETS_KEY, browser, join, signup

RFC_SECRET = base64.b32encode(b"12345678901234567890").decode()  # the example in RFC 6238
NOW = 1_900_000_000.0


@pytest.fixture
def clock(monkeypatch):
    """A clock the test moves, so no code ever expires half way through."""
    now = [NOW]
    monkeypatch.setattr(two_step, "time", SimpleNamespace(time=lambda: now[0]))
    return now


def code(secret: str, clock, steps: int = 0) -> str:
    return totp.code_at(secret, int(clock[0] // totp.STEP) + steps)


def post(client, path, body):
    client.app.state.limiter.reset()
    response = client.post(f"/api{path}", json=body)
    if response.status_code == 200 and "csrf_token" in (data := response.json()).get("me", data):
        client.headers["X-CSRF-Token"] = data.get("me", data)["csrf_token"]
    return response


def switch_on(client, clock) -> tuple[str, list[str]]:
    secret = post(client, "/account/two-step/setup", {"password": PASSWORD}).json()["secret"]
    response = post(client, "/account/two-step/enable", {"code": code(secret, clock)})
    assert response.status_code == 200, response.text
    clock[0] += totp.STEP  # the next sign-in needs a code that has not been used
    return secret, response.json()["backup_codes"]


def sign_in(app, email, password=PASSWORD, **extra):
    app.state.limiter.reset()
    other = browser(app)
    return other, other.post("/api/auth/login", json={"email": email, "password": password, **extra})


def email_of(client) -> str:
    return client.get("/api/auth/me").json()["email"]


@pytest.mark.parametrize(
    "moment, expected",
    [(59, "287082"), (1111111109, "081804"), (1111111111, "050471"), (1234567890, "005924"),
     (2000000000, "279037"), (20000000000, "353130")],
)  # fmt: skip
def test_codes_match_the_published_standard(moment, expected):
    assert totp.code_at(RFC_SECRET, moment // totp.STEP) == expected


def test_setting_up_changes_nothing_until_a_code_is_entered(founder, app):
    reply = post(founder, "/account/two-step/setup", {"password": PASSWORD}).json()
    assert reply["uri"].startswith("otpauth://totp/Behest:") and reply["secret"] in reply["uri"]
    assert founder.get("/api/auth/me").json()["two_step"] is False
    assert sign_in(app, email_of(founder))[1].status_code == 200

    assert post(founder, "/account/two-step/enable", {"code": "000000"}).status_code == 422
    assert founder.get("/api/auth/me").json()["two_step"] is False


def test_setting_up_needs_the_password(founder):
    assert post(founder, "/account/two-step/setup", {"password": "not-my-password-1"}).status_code == 422


def test_signing_in_needs_the_code_once_it_is_on(founder, app, clock):
    secret, _ = switch_on(founder, clock)
    email = email_of(founder)

    for extra in ({}, {"code": "000000"}, {"code": code(secret, clock, -5)}):
        other, refused = sign_in(app, email, **extra)
        assert refused.status_code == 401 and refused.json()["detail"][0]["field"] == "code"
        assert not other.cookies and other.get("/api/auth/me").status_code == 401

    other, done = sign_in(app, email, code=code(secret, clock))
    assert done.status_code == 200 and other.get("/api/auth/me").json()["two_step"] is True


def test_a_wrong_password_learns_nothing_about_the_code(founder, app, clock):
    secret, _ = switch_on(founder, clock)
    email = email_of(founder)
    for extra in ({}, {"code": code(secret, clock)}):
        refused = sign_in(app, email, "wrong-password-000", **extra)[1]
        assert refused.json()["detail"] == "Wrong email or password"


def test_a_code_works_only_once(founder, app, clock):
    secret, _ = switch_on(founder, clock)
    email, used = email_of(founder), code(secret, clock)
    assert sign_in(app, email, code=used)[1].status_code == 200
    assert sign_in(app, email, code=used)[1].status_code == 401


def test_a_slightly_wrong_phone_clock_is_forgiven(founder, app, clock):
    secret, _ = switch_on(founder, clock)
    clock[0] += 10 * totp.STEP
    assert sign_in(app, email_of(founder), code=code(secret, clock, -1))[1].status_code == 200
    assert sign_in(app, email_of(founder), code=code(secret, clock, -3))[1].status_code == 401


def test_a_backup_code_works_once_however_it_is_typed(founder, app, clock):
    _, codes = switch_on(founder, clock)
    email = email_of(founder)
    typed = codes[0].upper().replace("-", " ")
    assert len(set(codes)) == 8
    assert sign_in(app, email, code=typed)[1].status_code == 200
    assert sign_in(app, email, code=codes[0])[1].status_code == 401
    assert founder.get("/api/auth/me").json()["backup_codes_left"] == 7
    assert "two_step.backup_used" in [a["action"] for a in founder.get("/api/audit").json()]


def test_guessing_the_code_locks_the_account(founder, app, clock):
    secret, codes = switch_on(founder, clock)
    email = email_of(founder)
    for _ in range(3):  # asking for the code is not a wrong guess
        assert sign_in(app, email)[1].status_code == 401
    for _ in range(5):
        assert sign_in(app, email, code="000000")[1].status_code == 401
    assert sign_in(app, email, code=code(secret, clock))[1].status_code == 429
    assert sign_in(app, email, code=codes[0])[1].status_code == 429


def test_neither_the_secret_nor_the_backup_codes_are_readable(founder, owner, clock):
    secret, codes = switch_on(founder, clock)
    with owner.connect() as c:
        sealed, hashes = c.execute(text("SELECT totp_sealed, backup_codes FROM users")).one()
    assert secret.encode() not in sealed
    assert not any(code in str(hashes) or totp.plain_backup(code) in str(hashes) for code in codes)


def test_turning_it_on_signs_out_other_devices(founder, app, clock):
    elsewhere, _ = sign_in(app, email_of(founder))
    switch_on(founder, clock)
    assert elsewhere.get("/api/auth/me").status_code == 401
    assert founder.get("/api/auth/me").status_code == 200


def test_turning_it_off_needs_the_password_and_a_code(founder, app, clock):
    secret, _ = switch_on(founder, clock)
    email = email_of(founder)
    for body in (
        {"password": "not-my-password-1", "code": code(secret, clock)},
        {"password": PASSWORD, "code": "000000"},
    ):
        assert post(founder, "/account/two-step/disable", body).status_code == 422
    done = post(founder, "/account/two-step/disable", {"password": PASSWORD, "code": code(secret, clock)})
    assert done.status_code == 200 and done.json()["two_step"] is False
    assert sign_in(app, email)[1].status_code == 200


def test_every_role_can_use_it(founder, app, clock):
    member, _ = join(founder, "member", "Sales")
    secret, _ = switch_on(member, clock)
    assert sign_in(app, email_of(member), code=code(secret, clock))[1].status_code == 200


def test_a_new_encryption_key_keeps_two_step_working(founder, app, clock):
    secret, _ = switch_on(founder, clock)
    new_key = base64.urlsafe_b64encode(b"new-test-only-key-new-test-only!").decode()
    assert reseal(app.state.sessions, Vault(f"{new_key},{SECRETS_KEY}")) == 1
    app.state.vault = Vault(new_key)
    assert sign_in(app, email_of(founder), code=code(secret, clock))[1].status_code == 200


def test_the_server_can_rescue_someone_who_lost_everything(founder, app, clock):
    switch_on(founder, clock)
    email = email_of(founder)
    assert two_step.reset(app.state.sessions, email.upper()) is True
    assert founder.get("/api/auth/me").status_code == 401  # and every device is signed out
    assert sign_in(app, email)[1].status_code == 200
    assert two_step.reset(app.state.sessions, email) is False


def test_without_an_encryption_key_it_cannot_be_set_up(make_app):
    client = browser(make_app(secrets_key=""))
    signup(client)
    assert post(client, "/account/two-step/setup", {"password": PASSWORD}).status_code == 503


def test_the_password_cannot_be_guessed_through_these_screens(founder):
    founder.app.state.limiter.reset()
    body = {"password": "wrong-password-000"}
    codes = [founder.post("/api/account/two-step/setup", json=body).status_code for _ in range(11)]
    assert codes == [422] * 10 + [429]
