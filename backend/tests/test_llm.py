"""The real model client, with the network replaced."""

import json

import httpx
import pytest

from app.llm import GroqModel, ModelError, NotConfigured, response_schema
from tests.conftest import make_settings

GOOD = {"actions": [], "unclear": ["nothing to do"]}


def model(**more):
    return GroqModel(make_settings(groq_api_key="test-key", **more))


def answers(monkeypatch, *contents):
    calls, replies = [], list(contents)

    def post(url, json=None, headers=None, timeout=None):
        calls.append({"url": url, "body": json, "headers": headers, "timeout": timeout})
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        content = reply if isinstance(reply, str) else dumps(reply)
        data = {"choices": [{"message": {"content": content}}], "usage": {"total_tokens": 42}}
        return httpx.Response(200, json=data, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", post)
    return calls


dumps = json.dumps


def test_no_key_means_no_request(monkeypatch):
    calls = answers(monkeypatch)
    with pytest.raises(NotConfigured):
        GroqModel(make_settings(groq_api_key="")).extract("x", ["Sales"])
    assert calls == []


def test_request_uses_strict_output_and_no_tools(monkeypatch):
    calls = answers(monkeypatch, GOOD)
    reply = model().extract("hello", ["Sales"])
    body = calls[0]["body"]
    assert reply.tokens == 42 and reply.extraction.unclear == ["nothing to do"]
    assert body["response_format"]["json_schema"]["strict"] is True
    assert "tools" not in body and calls[0]["timeout"]
    assert body["messages"][1] == {"role": "user", "content": "hello"}


@pytest.mark.parametrize(
    "bad",
    [httpx.ConnectError("down"), "not json", {"actions": [{"type": "delete_all"}], "unclear": []}, {"x": 1}],
)
def test_a_bad_reply_falls_back_to_the_second_model(monkeypatch, bad):
    calls = answers(monkeypatch, bad, GOOD)
    assert model().extract("x", []).model == "openai/gpt-oss-20b"
    assert [c["body"]["model"] for c in calls] == ["openai/gpt-oss-120b", "openai/gpt-oss-20b"]


def test_the_second_model_reads_the_schema_and_is_held_to_it_just_the_same(monkeypatch):
    invented = {"actions": [{"type": "create_task", "approved": True}], "unclear": []}
    calls = answers(monkeypatch, "not json", invented)
    with pytest.raises(ModelError):
        model().extract("x", ["Sales"])
    second = calls[1]["body"]
    assert second["response_format"] == {"type": "json_object"} and "tools" not in second
    assert json.dumps(response_schema()) in second["messages"][0]["content"]
    assert second["messages"][1] == {"role": "user", "content": "x"}


def test_two_bad_replies_give_up(monkeypatch):
    answers(monkeypatch, "nonsense", "nonsense")
    with pytest.raises(ModelError):
        model().extract("x", [])


def test_every_object_in_the_schema_is_closed():
    def walk(node):
        if isinstance(node, dict):
            if node.get("type") == "object":
                assert node["additionalProperties"] is False
                assert set(node["required"]) == set(node["properties"])
            for value in node.values():
                walk(value)

    walk(response_schema())
