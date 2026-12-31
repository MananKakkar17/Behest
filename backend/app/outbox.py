"""Sending approved work to the business's other tools.

The row that says "send this" is saved in the same transaction as the task, so an approval can never
be half recorded. A background worker then delivers it, retrying what is safe to retry. Behest's
database stays the source of truth; the other tools hold copies.
"""

import json
import logging
import threading
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from app import audit
from app.integrations import Busy, IntegrationError, Rejected, Unsure, google
from app.integrations.notion import Notion, properties
from app.integrations.slack import Slack, escape
from app.models import Delivery, FollowUp, Integration, Task, Team, User

log = logging.getLogger("behest.outbox")

PROVIDERS = {
    "notion.page": "notion",
    "notion.update": "notion",
    "slack.message": "slack",
    "google.event": "google",
    "notion.remove": "notion",
    "slack.cancel": "slack",
    "google.remove": "google",
}
TARGETS = {"notion.page": "Notion", "notion.update": "Notion update", "slack.message": "Slack",
           "google.event": "Calendar", "notion.remove": "Notion removal",
           "slack.cancel": "Slack cancellation", "google.remove": "Calendar removal"}  # fmt: skip
# Each removal, and the delivery it takes back.
REMOVES = {"notion.remove": "notion.page", "slack.cancel": "slack.message", "google.remove": "google.event"}
UNDONE = "Undone."
ATTEMPTS = 5
DELAYS = (30, 120, 600, 3600)
LEASE = timedelta(minutes=2)
IN_NOTION = {"title", "priority", "due_date", "status"}
# A second Slack message is visible to the whole team, so it is never repeated without being asked.
NOT_REPEATABLE = {"slack.message", "slack.cancel"}
INTERRUPTED = "Behest stopped while sending this. Check Slack before sending again."


class Wait(Exception):
    """Something else has to be delivered first."""


def connection(db: Session, workspace_id: uuid.UUID, provider: str) -> Integration | None:
    row = db.get(Integration, (workspace_id, provider))
    return row if row and row.connected else None


def place_for(db: Session, workspace_id: uuid.UUID, provider: str, team_id: uuid.UUID) -> dict | None:
    """The team's Notion database or Slack channel, if one was chosen."""
    row = connection(db, workspace_id, provider)
    return row.settings.get("teams", {}).get(str(team_id)) if row else None


def _queue(db: Session, workspace_id: uuid.UUID, kind: str, ref_id: uuid.UUID, task_id: uuid.UUID) -> None:
    key = f"{kind}:{ref_id}"
    row = db.scalar(select(Delivery).where(Delivery.key == key).with_for_update())
    if row is None:
        row = Delivery(workspace_id=workspace_id, kind=kind, ref_id=ref_id, task_id=task_id, key=key)
        db.add(row)
    row.state, row.attempts, row.error, row.next_try = "pending", 0, "", datetime.now(UTC)


def for_new_task(db: Session, task: Task) -> None:
    for kind in ("notion.page", "slack.message"):
        if place_for(db, task.workspace_id, PROVIDERS[kind], task.team_id):
            _queue(db, task.workspace_id, kind, task.id, task.id)


def for_followup(db: Session, followup: FollowUp) -> None:
    if connection(db, followup.workspace_id, "google"):
        _queue(db, followup.workspace_id, "google.event", followup.id, followup.task_id)


def for_task_change(db: Session, task: Task, changed: set[str]) -> None:
    if not (changed & IN_NOTION) or not connection(db, task.workspace_id, "notion"):
        return
    if db.scalar(select(Delivery.id).where(Delivery.key == f"notion.page:{task.id}")):
        _queue(db, task.workspace_id, "notion.update", task.id, task.id)


def _take_back(db: Session, task: Task, rows: list[Delivery]) -> None:
    """Stops what is still waiting, and queues the removal of what may already be out there."""
    for row in rows:
        if row.state == "pending":
            tried = row.attempts > 0
            row.state, row.error = "failed", UNDONE
            if not tried:
                continue  # it never left, so there is nothing to remove
        kind = next((removal for removal, made in REMOVES.items() if made == row.kind), None)
        if kind and connection(db, row.workspace_id, PROVIDERS[kind]):
            _queue(db, row.workspace_id, kind, row.ref_id, task.id)


def for_removed_task(db: Session, task: Task, followups: list[FollowUp]) -> None:
    rows = db.scalars(select(Delivery).where(Delivery.task_id == task.id).with_for_update())
    _take_back(db, task, [r for r in rows if r.kind not in REMOVES])


def for_removed_followup(db: Session, followup: FollowUp) -> None:
    key = f"google.event:{followup.id}"
    rows = db.scalars(select(Delivery).where(Delivery.key == key).with_for_update())
    _take_back(db, db.get(Task, followup.task_id), list(rows))


@dataclass
class Job:
    id: uuid.UUID
    kind: str
    attempts: int


class Worker:
    def __init__(self, app) -> None:
        self.app = app
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="outbox", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread:
            self._thread.join(timeout=15)

    def wake(self) -> None:
        self._wake.set()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.drain()
            except Exception:
                log.exception("outbox_failed")
            self._wake.wait(timeout=15)
            self._wake.clear()

    def drain(self) -> int:
        """Delivers everything that is due now. Returns how many were tried."""
        done = 0
        while not self._stop.is_set() and (job := self._claim()):
            self._deliver(job)
            done += 1
        return done

    def _claim(self) -> Job | None:
        now = datetime.now(UTC)
        with self.app.state.sessions() as db:
            while True:
                row = db.scalar(
                    select(Delivery)
                    .where(
                        or_(
                            and_(Delivery.state == "pending", Delivery.next_try <= now),
                            and_(Delivery.state == "sending", Delivery.locked_until < now),
                        )
                    )
                    .order_by(Delivery.next_try)
                    .limit(1)
                    .with_for_update(skip_locked=True)
                )
                if row is None:
                    return None
                if row.state == "sending" and row.kind in NOT_REPEATABLE:
                    # The server stopped mid-send. Only a person can tell whether it arrived.
                    row.state, row.error = "unknown", INTERRUPTED
                    db.commit()
                    continue
                row.state, row.locked_until, row.attempts = "sending", now + LEASE, row.attempts + 1
                job = Job(row.id, row.kind, row.attempts)
                db.commit()
                return job

    def _deliver(self, job: Job) -> None:
        try:
            external_id, url, extra = self._send(job)
        except Wait:
            self._record(job, "pending", delay=30, count=False)
        except Rejected as error:
            self._record(job, "failed", str(error))
        except Unsure as error:
            if job.kind in NOT_REPEATABLE:
                self._record(job, "unknown", f"{error} Check Slack before sending again.")
            else:
                self._retry(job, str(error))
        except Busy as error:
            self._retry(job, str(error), error.retry_after)
        except Exception:
            log.exception("delivery_crashed id=%s kind=%s", job.id, job.kind)
            self._record(job, "unknown" if job.kind in NOT_REPEATABLE else "failed", "Something went wrong.")
        else:
            self._record(job, "done", external=(external_id, url, extra))

    def _retry(self, job: Job, message: str, retry_after: int = 0) -> None:
        if job.attempts >= ATTEMPTS:
            return self._record(job, "failed", message)
        delay = DELAYS[min(job.attempts, len(DELAYS)) - 1]
        self._record(job, "pending", message, delay=min(max(delay, retry_after), 3600))

    def _record(
        self, job: Job, state: str, error: str = "", delay: int = 0, count: bool = True, external=None
    ):
        with self.app.state.sessions() as db:
            row = db.get(Delivery, job.id, with_for_update=True)
            if row is None or row.state != "sending":
                return  # disconnected, or queued again while we were sending
            row.state, row.error = state, error[:200]
            if job.kind in REMOVES and state in ("failed", "unknown"):
                # The task is hidden by now, so this is the only place the person can learn of it.
                task = db.get(Task, row.task_id)
                what = f"{task.title} ({PROVIDERS[job.kind].title()})"[:254]
                audit.record(db, row.workspace_id, task.created_by, "removal.failed", what)
            row.next_try = datetime.now(UTC) + timedelta(seconds=delay)
            if not count:
                row.attempts -= 1
            if external:
                external_id, url, extra = external
                row.external_id, row.extra = external_id[:200], extra[:100]
                # Shown as a link, so only ever a web address.
                row.url = url[:500] if url.startswith("https://") else ""
            db.commit()
        log.info("delivery id=%s kind=%s state=%s attempt=%s", job.id, job.kind, state, job.attempts)

    def _send(self, job: Job) -> tuple[str, str, str]:
        """Reads what to send, then makes the call with no database connection held."""
        state = self.app.state
        settings, client = state.settings, state.http
        with state.sessions() as db:
            row = db.get(Delivery, job.id)
            if row is None:
                raise Rejected("This was deleted.")
            provider = PROVIDERS[job.kind]
            link = connection(db, row.workspace_id, provider)
            if link is None:
                raise Rejected(f"{provider.title()} is not connected.")
            try:
                secrets = json.loads(state.vault.open(row.workspace_id, link.sealed))
            except Exception:
                raise Rejected("The saved connection cannot be opened. Connect it again.") from None
            task = db.get(Task, row.task_id)
            team = db.get(Team, task.team_id).name
            place = link.settings.get("teams", {}).get(str(task.team_id))
            person = db.get(User, task.assignee_id).name if task.assignee_id else None
            followup = db.get(FollowUp, row.ref_id) if provider == "google" else None
            made = None
            if job.kind in REMOVES:
                made = db.scalar(select(Delivery).where(Delivery.key == f"{REMOVES[job.kind]}:{row.ref_id}"))
                if made is None:
                    return "", "", ""
                if made.state in ("pending", "sending"):
                    raise Wait  # let it finish or give up first, so that nothing arrives afterwards
            elif task.cancelled_at or (followup and followup.cancelled_at):
                raise Rejected(UNDONE)
            page = None
            if job.kind == "notion.update":
                page = db.scalar(select(Delivery).where(Delivery.key == f"notion.page:{task.id}"))
                if page is None or page.state in ("failed", "unknown"):
                    raise Rejected("The Notion page was never created.")
                if page.state != "done":
                    raise Wait
            db.expunge_all()

        if job.kind == "google.remove":
            token = google.access_token(client, settings, secrets)
            google.delete_event(client, settings, token, followup.id.hex)
            return "", "", ""
        if job.kind == "notion.remove":
            notion = Notion(client, settings.notion_base_url, secrets["token"])
            page_id = made.external_id
            if not page_id and place:  # the reply was lost, so look for the page by the task's id
                page_id, _ = notion.find_page(place["id"], task.id) or ("", "")
            if page_id:
                notion.trash_page(page_id)
            return page_id, "", ""
        if job.kind == "slack.cancel":
            if made.state == "failed":
                return "", "", ""  # nothing was posted
            if place is None:
                raise Rejected(f"Nothing is chosen for the {team} team.")
            text = f"Cancelled: *{escape(task.title)}*"
            sent = Slack(client, settings.slack_base_url, secrets["token"]).post(place["id"], text)
            return sent, "", ""
        if job.kind == "google.event":
            token = google.access_token(client, settings, secrets)
            url = google.insert_event(
                client, settings, token, followup.id.hex, f"Follow up: {task.title}", followup.due_date
            )
            return followup.id.hex, url, ""
        if job.kind == "notion.update":
            values = properties(page.extra, task.id, task.title, task.priority, task.due_date, task.status)
            Notion(client, settings.notion_base_url, secrets["token"]).update_page(page.external_id, values)
            return page.external_id, "", page.extra
        if place is None:
            raise Rejected(f"Nothing is chosen for the {team} team.")
        if job.kind == "notion.page":
            notion = Notion(client, settings.notion_base_url, secrets["token"])
            found = notion.find_page(place["id"], task.id)
            values = properties(
                place["title"], task.id, task.title, task.priority, task.due_date, task.status
            )
            page_id, url = found or notion.create_page(place["id"], values)
            return page_id, url, place["title"]
        details = [f"{task.priority.title()} priority"]
        if task.due_date:
            details.append(f"Due {task.due_date:%d %b %Y}")
        if person:
            details.append(f"Assigned to {escape(person)}")
        text = f"New task for {escape(team)}: *{escape(task.title)}*\n{' · '.join(details)}"
        sent = Slack(client, settings.slack_base_url, secrets["token"]).post(place["id"], text)
        return sent, "", ""


__all__ = ["Worker", "IntegrationError", "for_new_task", "for_followup", "for_task_change"]
