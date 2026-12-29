"""Connecting Notion, Slack and Google Calendar, and what gets sent to them."""

import base64
import logging
import time
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app import outbox
from app.rotate_keys import reseal
from app.security.vault import Vault
from tests.conftest import ORIGIN, SECRETS_KEY, browser, join, signup, team_id
from tests.fake_model import followup, task
from tests.fake_services import (
    CHANNEL,
    CLIENT_ID,
    CLIENT_SECRET,
    DATABASE,
    NOTION_TOKEN,
    REFRESH_TOKEN,
    SLACK_TOKEN,
)
from tests.test_commands import approve, cards, count

SECRETS = (NOTION_TOKEN, SLACK_TOKEN, CLIENT_SECRET, REFRESH_TOKEN)


def call(client, method, path, **kwargs):
    client.app.state.limiter.reset()
    return client.request(method, f"/api{path}", **kwargs)


def ok(response) -> dict:
    assert response.status_code == 200, response.text
    return response.json()


def connect_notion(founder, team="Marketing"):
    ok(call(founder, "PUT", "/integrations/notion", json={"token": NOTION_TOKEN}))
    path = f"/integrations/notion/teams/{team_id(founder, team)}"
    return ok(call(founder, "PUT", path, json={"place_id": DATABASE}))


def connect_slack(founder, team="Marketing"):
    ok(call(founder, "PUT", "/integrations/slack", json={"token": SLACK_TOKEN}))
    path = f"/integrations/slack/teams/{team_id(founder, team)}"
    return ok(call(founder, "PUT", path, json={"place_id": CHANNEL}))


def start_google(founder) -> str:
    """Saves the client and returns the state from the sign-in address."""
    body = {"client_id": CLIENT_ID, "client_secret": CLIENT_SECRET}
    ok(call(founder, "PUT", "/integrations/google", json=body))
    url = ok(call(founder, "POST", "/integrations/google/connect"))["url"]
    query = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
    assert url.startswith("https://accounts.google.com/")
    assert query["scope"] == "https://www.googleapis.com/auth/calendar.events"
    assert query["redirect_uri"] == f"{ORIGIN}/api/integrations/google/callback"
    assert query["code_challenge_method"] == "S256"
    founder.app.state.services.challenge = query["code_challenge"]
    return query["state"]


def come_back(client, state, code="one-time-code") -> str:
    client.app.state.limiter.reset()
    response = client.get(
        "/api/integrations/google/callback", params={"state": state, "code": code}, follow_redirects=False
    )
    if response.status_code != 303:
        return str(response.status_code)
    return response.headers["location"].rsplit("=", 1)[1]


def connect_google(founder):
    assert come_back(founder, start_google(founder)) == "connected"


def approved(founder, *items) -> None:
    founder.app.state.model.actions = list(items or [task()])
    for card in cards(founder):
        assert approve(founder, card).status_code == 200


def drain(app) -> int:
    return app.state.worker.drain()


def make_due(owner) -> None:
    with owner.begin() as c:
        c.execute(text("UPDATE outbox SET next_try = now() WHERE state = 'pending'"))


def saved_task(client) -> dict:
    return call(client, "GET", "/tasks").json()[0]


def states(client) -> dict[str, str]:
    return {d["target"]: d["state"] for d in saved_task(client)["deliveries"]}


# Connecting


def test_nothing_is_sent_when_nothing_is_connected(app, founder, owner):
    approved(founder, task(), followup())
    assert drain(app) == 0 and count(owner, "outbox") == 0


def test_choosing_a_database_adds_the_columns_behest_writes(app, founder):
    result = connect_notion(founder)
    assert set(app.state.services.columns) == {"Name", "App Task ID", "Priority", "Due", "Progress"}
    [place] = result["notion"]["teams"].values()
    assert place["name"] == "Marketing tasks"
    assert result["notion"]["account"] == "Behest test"


def test_a_column_of_the_wrong_type_is_not_overwritten(app, founder):
    app.state.services.columns["Priority"] = {"type": "number"}
    ok(call(founder, "PUT", "/integrations/notion", json={"token": NOTION_TOKEN}))
    path = f"/integrations/notion/teams/{team_id(founder, 'Marketing')}"
    response = call(founder, "PUT", path, json={"place_id": DATABASE})
    assert response.status_code == 422 and "Rename it" in response.text
    assert app.state.services.columns["Priority"] == {"type": "number"}


def test_secrets_go_in_and_never_come_out(founder, owner, caplog):
    with caplog.at_level(logging.DEBUG):
        connect_notion(founder)
        connect_slack(founder)
        connect_google(founder)
        approved(founder, task(), followup())
        drain(founder.app)
    replies = [call(founder, "GET", p).text for p in ("/integrations", "/tasks", "/audit", "/destinations")]
    with owner.connect() as c:
        stored = b"".join(bytes(r) for r in c.execute(text("SELECT sealed FROM integrations")).scalars())
        rows = str(c.execute(text("SELECT * FROM outbox")).all())
    for secret in SECRETS:
        assert secret not in "".join(replies) + caplog.text + rows
        assert secret.encode() not in stored


@pytest.mark.parametrize(
    ("provider", "token"),
    [("notion", "hello"), ("notion", SLACK_TOKEN), ("slack", NOTION_TOKEN), ("slack", "xoxp-" + "a" * 30)],
)
def test_a_wrong_looking_token_is_refused_without_echoing_it(app, founder, provider, token):
    response = call(founder, "PUT", f"/integrations/{provider}", json={"token": token})
    assert response.status_code == 422 and token not in response.text
    assert app.state.services.calls == []  # it was never sent anywhere


def test_a_token_the_service_refuses_is_not_saved(founder):
    bad = "ntn_" + "x" * 30
    assert call(founder, "PUT", "/integrations/notion", json={"token": bad}).status_code == 422
    assert ok(call(founder, "GET", "/integrations"))["notion"] is None


def test_only_something_the_service_lists_can_be_chosen(founder):
    connect_slack(founder)
    path = f"/integrations/slack/teams/{team_id(founder, 'Marketing')}"
    for made_up in ("C999", "../../auth.revoke", "https://evil.example"):
        assert call(founder, "PUT", path, json={"place_id": made_up}).status_code == 422
    cleared = ok(call(founder, "PUT", path, json={"place_id": None}))
    assert cleared["slack"]["teams"] == {}


@pytest.mark.parametrize("role", ["team_lead", "member", "finance"])
def test_only_the_founder_touches_connections(founder, role):
    connect_slack(founder)
    person, _ = join(founder, role, None if role == "finance" else "Marketing")
    team = "00000000-0000-0000-0000-000000000000"
    for method, path, body in [
        ("GET", "/integrations", None),
        ("PUT", "/integrations/slack", {"token": SLACK_TOKEN}),
        ("PUT", "/integrations/google", {"client_id": CLIENT_ID, "client_secret": CLIENT_SECRET}),
        ("GET", "/integrations/slack/places", None),
        ("PUT", f"/integrations/slack/teams/{team}", {"place_id": CHANNEL}),
        ("POST", "/integrations/slack/test", None),
        ("POST", "/integrations/google/connect", None),
        ("GET", "/integrations/google/callback", None),
        ("DELETE", "/integrations/slack", None),
    ]:
        assert call(person, method, path, json=body).status_code == 403, path


def test_one_business_never_uses_anothers_connections(app, founder):
    connect_notion(founder)
    connect_slack(founder)
    other = browser(app)
    signup(other, workspace="Other")
    assert ok(call(other, "GET", "/integrations"))["slack"] is None
    assert ok(call(other, "GET", "/destinations"))["teams"] == {}
    marketing = team_id(founder, "Marketing")
    path = f"/integrations/slack/teams/{marketing}"
    assert call(other, "PUT", path, json={"place_id": CHANNEL}).status_code == 404
    approved(other)
    assert drain(app) == 0 and app.state.services.messages == []


def test_changing_the_encryption_key_keeps_every_connection(app, founder):
    connect_slack(founder)
    old = app.state.vault
    new_key = base64.urlsafe_b64encode(b"n" * 32).decode()
    assert reseal(app.state.sessions, Vault(f"{new_key},{SECRETS_KEY}")) == 1
    app.state.vault = Vault(new_key)  # the old key is gone
    assert ok(call(founder, "POST", "/integrations/slack/test"))
    app.state.vault = old
    assert call(founder, "POST", "/integrations/slack/test").status_code == 409


# Signing in with Google


def test_google_sign_in_works_once(founder):
    state = start_google(founder)
    assert come_back(founder, state) == "connected"
    assert ok(call(founder, "GET", "/integrations"))["google"]["connected"] is True
    assert come_back(founder, state) == "failed"


@pytest.mark.parametrize("how", ["wrong state", "expired", "cancelled", "stolen code"])
def test_a_bad_return_from_google_connects_nothing(founder, owner, how):
    state = start_google(founder)
    if how == "wrong state":
        state += "x"
    if how == "expired":
        with owner.begin() as c:
            c.execute(text("UPDATE oauth_states SET expires_at = now() - interval '1 second'"))
    if how == "stolen code":  # a code issued for another sign-in does not match our PKCE verifier
        founder.app.state.services.challenge = "someone-elses"
    assert come_back(founder, state, "" if how == "cancelled" else "code") == "failed"
    assert ok(call(founder, "GET", "/integrations"))["google"]["connected"] is False


def test_another_person_cannot_finish_your_sign_in(app, founder):
    state = start_google(founder)
    stranger = browser(app)
    signup(stranger, workspace="Other")
    assert come_back(stranger, state) == "failed"
    assert come_back(browser(app), state) == "401"  # signed out
    assert come_back(founder, state) == "connected"  # and yours still works


def test_the_access_log_does_not_keep_the_sign_in_code(app):
    record = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        "",
        0,
        '%s - "%s %s HTTP/%s" %d',
        ("1.2.3.4:5", "GET", "/api/integrations/google/callback?code=abc123&state=xyz789", "1.1", 303),
        None,
    )
    assert logging.getLogger("uvicorn.access").filter(record)
    assert "/google/callback" in record.getMessage()
    assert "abc123" not in record.getMessage() and "xyz789" not in record.getMessage()


# Sending


def test_an_approved_task_reaches_notion_slack_and_calendar(app, founder):
    connect_notion(founder)
    connect_slack(founder)
    connect_google(founder)
    marketing = team_id(founder, "Marketing")
    destinations = ok(call(founder, "GET", "/destinations"))
    assert destinations == {
        "teams": {marketing: ["Notion (Marketing tasks)", "Slack #marketing"]},
        "calendar": True,
    }
    services = app.state.services
    approved(founder, task(priority="high", due_phrase="next week"), followup(when_phrase="two days later"))
    assert services.pages == [] and services.messages == []  # approving does not wait for them

    assert drain(app) == 3
    [page], [message], [event] = services.pages, services.messages, services.events.values()
    values = page["properties"]
    assert values["Name"]["title"][0]["text"]["content"] == "Influencer review"
    assert values["Priority"] == {"select": {"name": "High"}}
    assert values["Progress"] == {"select": {"name": "To do"}}
    assert message["channel"] == CHANNEL and "*Influencer review*" in message["text"]
    assert event["summary"] == "Follow up: Influencer review"
    assert event["start"]["date"] < event["end"]["date"]
    assert states(founder) == {"Notion": "done", "Slack": "done", "Calendar": "done"}
    assert all(d["url"].startswith("https://") for d in saved_task(founder)["deliveries"] if d["url"])
    assert drain(app) == 0


def test_a_team_without_a_database_or_channel_sends_nothing_there(app, founder):
    connect_slack(founder)
    approved(founder, task(team="Sales"))
    assert drain(app) == 0 and app.state.services.messages == []


def test_a_title_cannot_mention_everyone_or_hide_a_link(app, founder):
    connect_slack(founder)
    approved(founder, task(title="<!channel> <https://evil.example|your bank> & co"))
    drain(app)
    sent = app.state.services.messages[0]["text"]
    assert "<" not in sent and "&lt;!channel&gt;" in sent and "&amp; co" in sent


def test_money_and_notes_are_never_posted(app, founder):
    connect_slack(founder)
    connect_notion(founder)
    approved(founder)
    call(founder, "PATCH", f"/tasks/{saved_task(founder)['id']}", json={"amount": "987", "notes": "secret"})
    drain(app)
    everything = str(app.state.services.messages) + str(app.state.services.pages)
    assert "987" not in everything and "secret" not in everything


def test_later_changes_update_the_same_notion_page(app, founder):
    connect_notion(founder)
    approved(founder)
    drain(app)
    path = f"/tasks/{saved_task(founder)['id']}"
    ok(call(founder, "PATCH", path, json={"status": "done", "title": "Reviewed"}))
    drain(app)
    [page] = app.state.services.pages
    assert page["properties"]["Progress"] == {"select": {"name": "Done"}}
    assert page["properties"]["Name"]["title"][0]["text"]["content"] == "Reviewed"
    assert states(founder) == {"Notion": "done"}


def test_a_change_made_before_the_page_exists_is_not_lost(app, founder, owner):
    connect_notion(founder)
    app.state.services.fail("/v1/pages", 500)
    approved(founder)
    drain(app)
    ok(call(founder, "PATCH", f"/tasks/{saved_task(founder)['id']}", json={"status": "in_progress"}))
    drain(app)
    make_due(owner)
    drain(app)
    make_due(owner)
    drain(app)
    [page] = app.state.services.pages
    assert page["properties"]["Progress"] == {"select": {"name": "In progress"}}


# Failures


@pytest.mark.parametrize("problem", [httpx.ReadTimeout, 500, 503])
def test_a_lost_reply_never_makes_a_second_notion_page_or_event(app, founder, owner, problem):
    connect_notion(founder)
    connect_google(founder)
    app.state.services.fail("/v1/pages", problem, after=True)
    app.state.services.fail("/events", problem, after=True)
    approved(founder, task(), followup())
    drain(app)
    assert states(founder) == {"Notion": "pending", "Calendar": "pending"}
    make_due(owner)
    drain(app)
    assert len(app.state.services.pages) == 1 and len(app.state.services.events) == 1
    assert states(founder) == {"Notion": "done", "Calendar": "done"}


@pytest.mark.parametrize("problem", [httpx.ReadTimeout, 500, "internal_error"])
def test_slack_is_never_repeated_when_it_may_have_arrived(app, founder, owner, problem):
    connect_slack(founder)
    app.state.services.fail("chat.postMessage", problem, after=True)
    approved(founder)
    drain(app)
    make_due(owner)
    assert drain(app) == 0 and len(app.state.services.messages) == 1
    [delivery] = saved_task(founder)["deliveries"]
    assert delivery["state"] == "unknown" and "Check Slack" in delivery["error"]
    assert call(founder, "POST", f"/deliveries/{delivery['id']}/retry").status_code == 204
    drain(app)
    assert len(app.state.services.messages) == 2  # because a person asked


@pytest.mark.parametrize("problem", [httpx.ConnectError, 429, "ratelimited"])
def test_what_was_certainly_not_sent_is_retried(app, founder, owner, problem):
    connect_slack(founder)
    app.state.services.fail("chat.postMessage", problem)
    approved(founder)
    drain(app)
    assert states(founder) == {"Slack": "pending"}
    assert drain(app) == 0  # it waits before trying again
    make_due(owner)
    drain(app)
    assert states(founder) == {"Slack": "done"} and len(app.state.services.messages) == 1


def test_a_rate_limit_waits_as_long_as_asked(app, founder, owner):
    connect_slack(founder)
    app.state.services.fail("chat.postMessage", 429)  # Retry-After: 90
    approved(founder)
    drain(app)
    with owner.connect() as c:
        wait = c.execute(text("SELECT extract(epoch FROM next_try - now()) FROM outbox")).scalar_one()
    assert 80 < wait <= 90


def test_it_gives_up_after_five_tries_and_can_be_retried(app, founder, owner):
    connect_notion(founder)
    app.state.services.fail("/query", 500, times=5)
    approved(founder)
    for _ in range(5):
        drain(app)
        make_due(owner)
    [delivery] = saved_task(founder)["deliveries"]
    assert delivery["state"] == "failed" and drain(app) == 0
    assert call(founder, "POST", f"/deliveries/{delivery['id']}/retry").status_code == 204
    drain(app)
    assert states(founder) == {"Notion": "done"}
    assert call(founder, "POST", f"/deliveries/{delivery['id']}/retry").status_code == 409


def test_one_failure_does_not_stop_the_others(app, founder):
    connect_notion(founder)
    connect_slack(founder)
    app.state.services.fail("chat.postMessage", "not_in_channel")
    approved(founder)
    drain(app)
    assert states(founder) == {"Notion": "done", "Slack": "failed"}
    slack = next(d for d in saved_task(founder)["deliveries"] if d["target"] == "Slack")
    assert "Invite the app" in slack["error"]


def test_an_expired_google_sign_in_says_so(app, founder):
    connect_google(founder)
    app.state.services.refresh_error = "invalid_grant"
    approved(founder, task(), followup())
    drain(app)
    [delivery] = saved_task(founder)["deliveries"]
    assert delivery["state"] == "failed" and "Connect Google Calendar again" in delivery["error"]


@pytest.mark.parametrize(("connector", "expected"), [(connect_slack, "unknown"), (connect_notion, "done")])
def test_a_server_that_stopped_while_sending(app, founder, owner, connector, expected):
    connector(founder)
    approved(founder)
    with owner.begin() as c:
        c.execute(text("UPDATE outbox SET state = 'sending', locked_until = now() - interval '1 second'"))
    drain(app)
    [delivery] = saved_task(founder)["deliveries"]
    assert delivery["state"] == expected


def test_the_task_and_what_to_send_are_saved_together_or_not_at_all(app, founder, owner, monkeypatch):
    connect_slack(founder)
    [card] = cards(founder)

    def crash(*_):
        raise RuntimeError("database gone")

    monkeypatch.setattr(outbox, "for_new_task", crash)
    assert approve(founder, card).status_code == 500
    assert (count(owner, "tasks"), count(owner, "outbox")) == (0, 0)


# Who sees and retries


def test_retrying_needs_a_task_you_can_see(app, founder):
    connect_slack(founder, "Sales")
    app.state.services.fail("chat.postMessage", "channel_not_found")
    approved(founder, task(team="Sales"))
    drain(app)
    path = f"/deliveries/{saved_task(founder)['deliveries'][0]['id']}/retry"
    lead, _ = join(founder, "team_lead", "Marketing")
    member, _ = join(founder, "member", "Sales")
    other = browser(app)
    signup(other, workspace="Other")
    assert call(lead, "POST", path).status_code == 404
    assert call(other, "POST", path).status_code == 404
    assert call(member, "POST", path).status_code == 403


def test_finance_is_told_nothing_about_deliveries(app, founder):
    connect_slack(founder)
    approved(founder)
    call(founder, "PATCH", f"/tasks/{saved_task(founder)['id']}", json={"amount": "5"})
    finance, _ = join(founder, "finance")
    assert "deliveries" not in saved_task(finance)


# Disconnecting


def test_disconnecting_withdraws_access_and_stops_what_is_waiting(app, founder, owner):
    connect_slack(founder)
    connect_google(founder)
    approved(founder, task(), followup())
    ok(call(founder, "DELETE", "/integrations/slack"))
    ok(call(founder, "DELETE", "/integrations/google"))
    assert app.state.services.revoked == ["slack", "google"]
    assert drain(app) == 0 and app.state.services.messages == []
    assert set(states(founder).values()) == {"failed"}
    assert count(owner, "integrations") == 0


def test_disconnecting_works_even_when_the_service_is_down(app, founder):
    connect_slack(founder)
    app.state.services.fail("auth.revoke", httpx.ConnectError)
    assert ok(call(founder, "DELETE", "/integrations/slack"))["slack"] is None


def test_the_test_button_reports_what_is_wrong(app, founder):
    connect_slack(founder)
    assert ok(call(founder, "POST", "/integrations/slack/test")) == {"message": "Slack is working."}
    app.state.services.fail("auth.test", "token_revoked")
    assert call(founder, "POST", "/integrations/slack/test").status_code == 422


def test_the_running_server_delivers_by_itself(make_app):
    app = make_app(run_worker=True)
    with TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as founder:
        signup(founder)
        connect_slack(founder)
        approved(founder)
        deadline = time.monotonic() + 10
        while not app.state.services.messages:
            assert time.monotonic() < deadline, "the worker sent nothing"
            time.sleep(0.05)
    assert not app.state.worker._thread.is_alive()
