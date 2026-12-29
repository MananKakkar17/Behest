"""Slack: a bot that only posts, one channel per team."""

import re

import httpx

from app.integrations import Busy, Rejected, Unsure, as_dict, send

REFUSED = ("invalid_auth", "not_authed", "token_revoked", "token_expired", "account_inactive")
PROBLEMS = dict.fromkeys(REFUSED, "Slack refused the token.") | {
    "channel_not_found": "Slack cannot find that channel.",
    "is_archived": "That Slack channel is archived.",
    "not_in_channel": "Invite the app to that channel, or give it the chat:write.public permission.",
    "missing_scope": "The Slack app is missing a permission. It needs chat:write and channels:read.",
}
BUSY = {"ratelimited", "rate_limited"}
MAYBE_SENT = {"fatal_error", "internal_error", "service_unavailable", "request_timeout"}


def escape(text: str) -> str:
    """Stops a task title from mentioning @channel or hiding a link."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


class Slack:
    def __init__(self, client: httpx.Client, base: str, token: str) -> None:
        self.client, self.base, self.token = client, base, token

    def _call(self, method: str, name: str, **options) -> dict:
        headers = {"Authorization": f"Bearer {self.token}"}
        response = send(self.client, method, f"{self.base}/{name}", "Slack", headers=headers, **options)
        data = as_dict(response, "Slack")
        if data.get("ok") is True:
            return data
        code = str(data.get("error", ""))
        if code in BUSY:
            raise Busy("Slack asked us to slow down.")
        if code in MAYBE_SENT:
            raise Unsure("Slack had a problem.")
        code = code if re.fullmatch(r"[a-z_]{1,60}", code) else "unknown error"
        raise Rejected(PROBLEMS.get(code, f"Slack refused the request ({code})."))

    def check(self) -> str:
        return str(self._call("POST", "auth.test").get("team") or "Slack")[:120]

    def channels(self) -> list[dict]:
        found, cursor = [], ""
        for _ in range(5):
            params = {"types": "public_channel", "exclude_archived": "true", "limit": "200"}
            data = self._call(
                "GET", "conversations.list", params=params | ({"cursor": cursor} if cursor else {})
            )
            found += [
                {"id": str(c["id"]), "name": "#" + str(c["name"])[:100]} for c in data.get("channels", [])
            ]
            cursor = (data.get("response_metadata") or {}).get("next_cursor")
            if not cursor:
                break
        return found

    def post(self, channel: str, text: str) -> str:
        body = {"channel": channel, "text": text, "unfurl_links": False, "unfurl_media": False}
        return str(self._call("POST", "chat.postMessage", json=body).get("ts", ""))

    def revoke(self) -> None:
        self._call("GET", "auth.revoke")
