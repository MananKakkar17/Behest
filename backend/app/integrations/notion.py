"""Notion: one data source (database table) per team, one page per task."""

import uuid
from datetime import date

import httpx

from app.integrations import Busy, Rejected, as_dict, send

VERSION = "2026-12-01"
TASK_ID = "App Task ID"
# The columns Behest writes. The page title goes in whatever the database calls its title column.
COLUMNS = {
    TASK_ID: ("rich_text", {}),
    "Priority": ("select", {"options": [{"name": n} for n in ("Low", "Medium", "High")]}),
    "Due": ("date", {}),
    "Progress": ("select", {"options": [{"name": n} for n in ("To do", "In progress", "Done")]}),
}
PROGRESS = {"open": "To do", "in_progress": "In progress", "done": "Done"}


def properties(
    title_column: str, task_id: uuid.UUID, title: str, priority: str, due: date | None, status: str
):
    return {
        title_column: {"title": [{"text": {"content": title}}]},
        TASK_ID: {"rich_text": [{"text": {"content": str(task_id)}}]},
        "Priority": {"select": {"name": priority.title()}},
        "Due": {"date": {"start": due.isoformat()} if due else None},
        "Progress": {"select": {"name": PROGRESS[status]}},
    }


class Notion:
    def __init__(self, client: httpx.Client, base: str, token: str) -> None:
        self.client, self.base, self.token = client, base, token

    def _call(self, method: str, path: str, body: dict | None = None) -> dict:
        headers = {"Authorization": f"Bearer {self.token}", "Notion-Version": VERSION}
        response = send(self.client, method, f"{self.base}{path}", "Notion", headers=headers, json=body)
        status = response.status_code
        if status == 409:
            raise Busy("Notion was busy saving something else.")
        if status == 401:
            raise Rejected("Notion refused the token.")
        if status == 403:
            raise Rejected("The Notion integration lacks a permission. It needs to read, insert and update.")
        if status == 404:
            raise Rejected("Notion cannot find that database. Share it with your integration.")
        if status >= 300:
            raise Rejected("Notion did not accept the request.")
        return as_dict(response, "Notion")

    def check(self) -> str:
        return str(self._call("GET", "/v1/users/me").get("name") or "Notion")[:120]

    def data_sources(self) -> list[dict]:
        found, cursor = [], None
        for _ in range(3):
            body = {"filter": {"property": "object", "value": "data_source"}, "page_size": 100}
            data = self._call("POST", "/v1/search", body | ({"start_cursor": cursor} if cursor else {}))
            for item in data.get("results", []):
                name = "".join(part.get("plain_text", "") for part in item.get("title") or [])
                found.append({"id": str(item["id"]), "name": name[:120] or "Untitled"})
            cursor = data.get("next_cursor")
            if not cursor:
                break
        return found

    def prepare(self, data_source_id: str) -> str:
        """Adds any missing column and returns the name of the title column."""
        columns = self._call("GET", f"/v1/data_sources/{data_source_id}").get("properties") or {}
        title = next((name for name, c in columns.items() if c.get("type") == "title"), None)
        if title is None or title in COLUMNS:
            raise Rejected("That database has no title column Behest can use.")
        missing = {}
        for name, (kind, config) in COLUMNS.items():
            if name not in columns:
                missing[name] = {kind: config}
            elif columns[name].get("type") != kind:
                raise Rejected(f"The column “{name}” in that database has another type. Rename it.")
        if missing:
            self._call("PATCH", f"/v1/data_sources/{data_source_id}", {"properties": missing})
        return title[:100]

    def find_page(self, data_source_id: str, task_id: uuid.UUID) -> tuple[str, str] | None:
        """Notion has no idempotency key, so we look before creating."""
        body = {"filter": {"property": TASK_ID, "rich_text": {"equals": str(task_id)}}, "page_size": 1}
        results = self._call("POST", f"/v1/data_sources/{data_source_id}/query", body).get("results") or []
        return (str(results[0]["id"]), str(results[0].get("url") or "")) if results else None

    def create_page(self, data_source_id: str, values: dict) -> tuple[str, str]:
        parent = {"type": "data_source_id", "data_source_id": data_source_id}
        page = self._call("POST", "/v1/pages", {"parent": parent, "properties": values})
        return str(page.get("id", "")), str(page.get("url") or "")

    def update_page(self, page_id: str, values: dict) -> None:
        self._call("PATCH", f"/v1/pages/{page_id}", {"properties": values})

    def trash_page(self, page_id: str) -> None:
        """Moves it to Notion's trash, where the business can still get it back."""
        self._call("PATCH", f"/v1/pages/{page_id}", {"in_trash": True})
