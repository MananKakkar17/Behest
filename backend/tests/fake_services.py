"""Stands in for Notion, Slack and Google: the same paths and shapes, plus failures on demand."""

import base64
import hashlib
import json
from urllib.parse import parse_qs

import httpx

NOTION_TOKEN = "ntn_" + "n" * 30
SLACK_TOKEN = "xoxb-" + "test-" + "s" * 30
CLIENT_ID = "1234567-behest.apps.googleusercontent.com"
CLIENT_SECRET = "test-client-secret-value"
REFRESH_TOKEN = "test-refresh-token-value"
DATABASE = "1a2b3c4d-0000-0000-0000-000000000001"
CHANNEL = "C0123MARKETING"


class FakeServices:
    def __init__(self) -> None:
        self.columns = {"Name": {"type": "title"}}
        self.pages: list[dict] = []
        self.messages: list[dict] = []
        self.events: dict[str, dict] = {}
        self.calls: list[str] = []
        self.revoked: list[str] = []
        self.failures: list[tuple[str, object, bool]] = []
        self.challenge = ""  # from the sign-in address, checked when the code is exchanged
        self.refresh_error = ""

    def fail(self, path: str, what, after: bool = False, times: int = 1) -> None:
        """`what` is a status code, a Slack error name or an exception. `after`: the work is done
        first and only the reply is lost."""
        self.failures += [(path, what, after)] * times

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.handle))

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.calls.append(f"{request.method} {request.url.host}{path}")
        for index, (wanted, what, after) in enumerate(self.failures):
            if path.endswith(wanted):
                del self.failures[index]
                if after:
                    self._route(request)
                if isinstance(what, type) and issubclass(what, Exception):
                    raise what("injected", request=request)
                if isinstance(what, str):
                    return httpx.Response(200, json={"ok": False, "error": what})
                return httpx.Response(what, json={}, headers={"Retry-After": "90"} if what == 429 else {})
        return self._route(request)

    def _route(self, request: httpx.Request) -> httpx.Response:
        host, path = request.url.host, request.url.path
        if host == "api.notion.com":
            return self._notion(request, path)
        if host == "slack.com":
            return self._slack(request, path.rsplit("/", 1)[-1])
        return self._google(request, host, path)

    def _notion(self, request: httpx.Request, path: str) -> httpx.Response:
        if request.headers["authorization"] != f"Bearer {NOTION_TOKEN}":
            return httpx.Response(401, json={})
        assert request.headers["notion-version"] == "2026-12-01"
        body = json.loads(request.content or b"{}")
        if path == "/v1/users/me":
            return httpx.Response(200, json={"name": "Behest test"})
        if path == "/v1/search":
            found = {"id": DATABASE, "title": [{"plain_text": "Marketing tasks"}]}
            return httpx.Response(200, json={"results": [found], "next_cursor": None})
        if path == f"/v1/data_sources/{DATABASE}":
            if request.method == "PATCH":
                for name, config in body["properties"].items():
                    self.columns[name] = {"type": next(iter(config))}
            return httpx.Response(200, json={"properties": self.columns})
        if path == f"/v1/data_sources/{DATABASE}/query":
            wanted = body["filter"]["rich_text"]["equals"]
            found = [p for p in self.pages if p["task_id"] == wanted]
            return httpx.Response(200, json={"results": found})
        if path == "/v1/pages":
            values = body["properties"]
            number = len(self.pages) + 1
            page = {
                "id": f"page-{number}",
                "url": f"https://www.notion.so/page-{number}",
                "task_id": values["App Task ID"]["rich_text"][0]["text"]["content"],
                "properties": values,
            }
            self.pages.append(page)
            return httpx.Response(200, json=page)
        for page in self.pages:
            if path == f"/v1/pages/{page['id']}":
                if "in_trash" in body:
                    page["in_trash"] = body["in_trash"]
                else:
                    page["properties"] = body["properties"]
                return httpx.Response(200, json=page)
        return httpx.Response(404, json={})

    def _slack(self, request: httpx.Request, method: str) -> httpx.Response:
        if request.headers["authorization"] != f"Bearer {SLACK_TOKEN}":
            return httpx.Response(200, json={"ok": False, "error": "invalid_auth"})
        if method == "auth.test":
            return httpx.Response(200, json={"ok": True, "team": "Lotus"})
        if method == "conversations.list":
            channels = [{"id": CHANNEL, "name": "marketing"}]
            return httpx.Response(200, json={"ok": True, "channels": channels})
        if method == "chat.postMessage":
            self.messages.append(json.loads(request.content))
            return httpx.Response(200, json={"ok": True, "ts": f"1.{len(self.messages)}"})
        self.revoked.append("slack")
        return httpx.Response(200, json={"ok": True, "revoked": True})

    def _google(self, request: httpx.Request, host: str, path: str) -> httpx.Response:
        if path == "/token":
            form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
            assert form["client_secret"] == CLIENT_SECRET
            if form["grant_type"] == "refresh_token":
                if self.refresh_error:
                    return httpx.Response(400, json={"error": self.refresh_error})
                return httpx.Response(200, json={"access_token": "short-lived"})
            digest = hashlib.sha256(form["code_verifier"].encode()).digest()
            if base64.urlsafe_b64encode(digest).decode().rstrip("=") != self.challenge:
                return httpx.Response(400, json={"error": "invalid_grant"})
            scope = "https://www.googleapis.com/auth/calendar.events"
            return httpx.Response(200, json={"refresh_token": REFRESH_TOKEN, "scope": scope})
        if path == "/revoke":
            self.revoked.append("google")
            return httpx.Response(200, json={})
        if request.method == "DELETE":
            gone = self.events.pop(path.rsplit("/", 1)[-1], None)
            return httpx.Response(204 if gone else 410)
        event = json.loads(request.content)
        if event["id"] in self.events:
            return httpx.Response(409, json={})
        self.events[event["id"]] = event
        return httpx.Response(200, json={"htmlLink": f"https://calendar.google.com/e/{event['id']}"})
