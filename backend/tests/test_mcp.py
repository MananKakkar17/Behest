"""A person's own assistant, over MCP: what it can do, and everything it cannot."""

import asyncio
import json
import socket
import threading
import time
from contextlib import contextmanager

import httpx2
import pytest
import uvicorn
from fastapi.testclient import TestClient
from mcp.client.client import Client
from mcp.client.streamable_http import streamable_http_client
from sqlalchemy import text

from tests.conftest import ORIGIN, PASSWORD, browser, join, signup
from tests.fake_model import task
from tests.test_commands import approve, cards, count


def token_for(client, name="My assistant") -> str:
    client.app.state.limiter.reset()
    response = client.post("/api/agent-tokens", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()["token"]


@contextmanager
def running(app):
    """An assistant: no cookies, no Origin. Entering it starts the MCP session manager."""
    with TestClient(app, base_url=ORIGIN) as agent:
        yield agent


def rpc(agent, token, method, params=None, **headers):
    agent.app.state.limiter.reset()
    headers = {"Accept": "application/json, text/event-stream", **headers}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
    return agent.post("/api/mcp", json=body, headers=headers)


def call(agent, token, tool, **arguments) -> dict:
    response = rpc(agent, token, "tools/call", {"name": tool, "arguments": arguments})
    assert response.status_code == 200, response.text
    return response.json()["result"]


def answer(result):
    assert not result.get("isError"), result
    data = result.get("structuredContent")
    if data is None:
        data = json.loads(result["content"][0]["text"])
    return data.get("result", data) if isinstance(data, dict) else data


def test_there_is_no_tool_that_approves_changes_or_deletes(app, founder):
    token = token_for(founder)
    with running(app) as agent:
        listed = rpc(agent, token, "tools/list").json()["result"]["tools"]
        assert {t["name"] for t in listed} == {"list_teams", "list_tasks", "propose_tasks"}
        for name in ("approve", "approve_action", "delete_task", "update_task"):
            response = rpc(agent, token, "tools/call", {"name": name, "arguments": {}})
            assert "error" in response.json() or response.json()["result"]["isError"]


def test_a_proposal_waits_for_the_person_and_calls_no_model(app, founder, owner):
    token = token_for(founder, "Claude Code")
    with running(app) as agent:
        proposal = {
            "title": "Reel script",
            "team": "Marketing",
            "due": "tomorrow",
            "follow_up": "two days later",
        }
        result = answer(call(agent, token, "propose_tasks", tasks=[proposal]))
        assert result["waiting_for_approval"] == 2 and result["review_at"] == ORIGIN
        assert (count(owner, "tasks"), count(owner, "followups")) == (0, 0)
        assert founder.app.state.model.seen == []

        founder.app.state.limiter.reset()
        [pending] = founder.get("/api/commands/pending").json()
        assert pending["source"] == "Claude Code"
        first, second = pending["actions"]
        assert second["payload"]["due_date"] > first["payload"]["due_date"]
        assert approve(founder, first).status_code == 200
        assert count(owner, "tasks") == 1
        assert [t["title"] for t in answer(call(agent, token, "list_tasks"))] == ["Reel script"]


def test_an_assistant_never_sees_more_than_its_person(app, founder):
    founder.app.state.model.actions = [task(title="Sales secret", team="Sales")]
    [card] = cards(founder)
    approve(founder, card)
    lead, _ = join(founder, "team_lead", "Marketing")
    token = token_for(lead)
    with running(app) as agent:
        assert answer(call(agent, token, "list_teams")) == ["Marketing"]
        assert answer(call(agent, token, "list_tasks")) == []
        result = answer(call(agent, token, "propose_tasks", tasks=[{"title": "x", "team": "Sales"}]))
        assert "own team" in " ".join(result["please_check"])
        assert founder.get("/api/commands/pending").json() == []  # it is the lead's to approve


def test_the_task_list_leaves_out_notes_and_money(app, founder):
    [card] = cards(founder)
    approve(founder, card)
    task_id = founder.get("/api/tasks").json()[0]["id"]
    founder.patch(f"/api/tasks/{task_id}", json={"notes": "private note", "amount": "750"})
    with running(app) as agent:
        result = call(agent, token_for(founder), "list_tasks")
        assert "private note" not in json.dumps(result) and "750" not in json.dumps(result)


@pytest.mark.parametrize("token", [None, "", "bh_wrong", "Bearer", "bh_" + "a" * 43])
def test_without_a_real_token_nothing_is_reachable(app, founder, token):
    with running(app) as agent:
        response = rpc(agent, token, "tools/list")
        assert response.status_code == 401 and "Bearer" in response.headers["www-authenticate"]


def test_a_browser_session_is_not_a_token(app, founder):
    with running(app):
        founder.app.state.limiter.reset()
        assert rpc(founder, None, "tools/list").status_code == 401


def test_a_web_page_from_elsewhere_is_refused(app, founder):
    token = token_for(founder)
    with running(app) as agent:
        response = rpc(agent, token, "tools/list", Origin="https://evil.example")
        assert response.status_code == 403
        # The exception for assistants is only the MCP address.
        assert agent.post("/api/commands", json={"text": "x"}).status_code == 403


@pytest.mark.parametrize("how", ["revoked", "expired", "disabled", "demoted", "password"])
def test_a_token_stops_working(app, founder, owner, how):
    lead, joined = join(founder, "team_lead", "Marketing")
    token = token_for(lead)
    with running(app) as agent:
        assert rpc(agent, token, "tools/list").status_code == 200
        founder.app.state.limiter.reset()
        if how == "revoked":
            [listed] = founder.get("/api/agent-tokens").json()
            assert founder.delete(f"/api/agent-tokens/{listed['id']}").status_code == 204
        elif how == "expired":
            with owner.begin() as c:
                c.execute(text("UPDATE agent_tokens SET expires_at = now() - interval '1 second'"))
        elif how == "disabled":
            founder.patch(f"/api/members/{joined['id']}", json={"is_active": False})
        elif how == "demoted":
            founder.patch(f"/api/members/{joined['id']}", json={"role": "member"})
        else:
            new = {"current_password": PASSWORD, "new_password": "Another-Long-Passphrase-22"}
            assert lead.post("/api/auth/password", json=new).status_code < 300
        assert rpc(agent, token, "tools/list").status_code == 401


def test_tokens_are_hashed_limited_and_private(founder, owner):
    lead, _ = join(founder, "team_lead", "Marketing")
    member, _ = join(founder, "member", "Marketing")
    assert member.post("/api/agent-tokens", json={"name": "x"}).status_code == 403
    mine = token_for(founder)
    theirs = token_for(lead, "Lead's")
    with owner.connect() as c:
        stored = c.execute(text("SELECT token_hash, last4 FROM agent_tokens")).all()
    assert not any(mine in row or theirs in row for row in stored)
    assert mine not in founder.get("/api/agent-tokens").text
    assert [t["name"] for t in lead.get("/api/agent-tokens").json()] == ["Lead's"]
    founders = next(t for t in founder.get("/api/agent-tokens").json() if t["name"] == "My assistant")
    assert lead.delete(f"/api/agent-tokens/{founders['id']}").status_code == 404
    other = browser(founder.app)
    signup(other, workspace="Other")
    assert other.get("/api/agent-tokens").json() == []
    assert other.delete(f"/api/agent-tokens/{founders['id']}").status_code == 404
    for _ in range(4):
        token_for(founder)
    founder.app.state.limiter.reset()
    assert founder.post("/api/agent-tokens", json={"name": "one too many"}).status_code == 409


def test_an_assistant_cannot_pile_up_cards_or_send_junk(app, founder):
    token = token_for(founder)
    with running(app) as agent:
        for bad in ([], [{"title": "x"}] * 6, [{"title": ""}], [{"title": "x", "approved": True}]):
            assert call(agent, token, "propose_tasks", tasks=bad)["isError"]
        for _ in range(6):
            answer(call(agent, token, "propose_tasks", tasks=[{"title": "x"}] * 5))
        refused = call(agent, token, "propose_tasks", tasks=[{"title": "x"}])
        assert refused["isError"] and "waiting" in refused["content"][0]["text"]


def test_the_official_mcp_client_can_connect_over_http(app, founder):
    token = token_for(founder)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 15
        while not server.started:
            assert time.monotonic() < deadline, "server did not start"
            time.sleep(0.05)

        async def use():
            async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}, timeout=20) as http:
                transport = streamable_http_client(f"http://127.0.0.1:{port}/api/mcp", http_client=http)
                async with Client(transport) as client:
                    tools = await client.list_tools()
                    result = await client.call_tool("propose_tasks", {"tasks": [{"title": "From a client"}]})
                    return {t.name for t in tools.tools}, result

        names, result = asyncio.run(use())
        assert "propose_tasks" in names and not result.is_error
    finally:
        server.should_exit = True
        thread.join(15)
