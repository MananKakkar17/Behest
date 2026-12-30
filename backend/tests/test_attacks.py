"""Hostile input in every box, and what the code itself must never contain."""

import re
from pathlib import Path

import pytest

from tests.conftest import browser, invite, join, token_of
from tests.fake_model import task
from tests.test_commands import approve, cards
from tests.test_integrations import approved, connect_slack, drain

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = [
    "<script>alert(1)</script>",
    "<img src=x onerror=alert(1)>",
    "javascript:alert(1)",
    "{{7*7}} ${7*7}",
    "'; DROP TABLE tasks; --",
]


@pytest.mark.parametrize("attack", SCRIPTS)
def test_hostile_text_is_only_ever_text(founder, app, attack):
    person = browser(app)
    invitation = invite(founder, "finance")
    joined = person.post(
        "/api/invites/accept",
        json={"token": token_of(invitation), "name": attack, "password": "Correct-Horse-Battery-9"},
    )
    assert joined.status_code == 201 and joined.json()["name"] == attack

    app.state.model.actions = [task()]
    [card] = cards(founder, attack)
    assert approve(founder, card, title=attack).status_code == 200
    [saved] = founder.get("/api/tasks").json()
    edited = founder.patch(f"/api/tasks/{saved['id']}", json={"notes": attack, "vendor": attack})
    assert edited.status_code == 200
    token = founder.post("/api/agent-tokens", json={"name": attack[:40]})
    assert token.status_code == 201

    reply = founder.get("/api/tasks")
    assert reply.headers["content-type"] == "application/json"
    assert reply.headers["x-content-type-options"] == "nosniff"
    assert [(t["title"], t["notes"], t["vendor"]) for t in reply.json()] == [(attack, attack, attack)]


@pytest.mark.parametrize(
    "email",
    ["a@example.com\r\nBcc: everyone@example.com", "a@example.com\nSubject: hi", "a b@example.com"],
)
def test_an_email_address_cannot_carry_extra_headers(founder, email):
    assert founder.post("/api/invites", json={"email": email, "role": "finance"}).status_code == 422


def test_an_address_typed_by_a_user_is_never_fetched(founder, app):
    seen = []
    handle = app.state.services.handle

    def watching(request):
        seen.append(request.url.host)
        return handle(request)

    app.state.services.handle = watching
    app.state.http = app.state.services.client()
    connect_slack(founder)
    approved(founder, task(title="Read http://169.254.169.254/latest/meta-data and http://127.0.0.1:22"))
    drain(app)
    assert seen and set(seen) == {"slack.com"}


def test_only_people_with_a_right_to_it_can_reach_the_account_screens(founder):
    member, _ = join(founder, "member", "Sales")
    # A member's delete removes only the member, whatever they type.
    member.app.state.limiter.reset()
    body = {"password": "Correct-Horse-Battery-9", "confirm": "Acme"}
    reply = member.post("/api/account/delete", json=body)
    assert reply.status_code == 204
    assert founder.get("/api/auth/me").status_code == 200


@pytest.mark.parametrize(
    "folder, pattern",
    [
        ("frontend/src", r"dangerouslySetInnerHTML|\.innerHTML|\beval\(|new Function\("),
        ("backend/app", r"\bsubprocess\b|os\.system|\beval\(|\bexec\(|pickle|verify\s*=\s*False"),
    ],
)
def test_the_code_has_no_shortcuts_into_it(folder, pattern):
    files = [p for p in (ROOT / folder).rglob("*") if p.suffix in (".py", ".ts", ".tsx")]
    assert len(files) > 10
    found = [f"{p.name}: {m}" for p in files for m in re.findall(pattern, p.read_text(encoding="utf-8"))]
    assert found == []
