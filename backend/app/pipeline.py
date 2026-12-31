"""The command pipeline, as a LangGraph graph.

    extract -> resolve -> wait for approval -> execute
    (skipped for an agent)     ^                  |
                               +--- while any card is still pending

`wait` uses LangGraph's interrupt: the run stops, its state is saved in PostgreSQL, and it carries on
only when a person approves or rejects a card.
"""

import os
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import TypedDict
from zoneinfo import ZoneInfo

# Set before LangGraph is imported: never send commands to a tracing service, and only ever rebuild
# plain data from a saved checkpoint.
os.environ["LANGSMITH_TRACING"] = "false"
os.environ["LANGCHAIN_TRACING_V2"] = "false"
os.environ["LANGGRAPH_STRICT_MSGPACK"] = "true"

from langgraph.checkpoint.postgres import PostgresSaver  # noqa: E402
from langgraph.graph import END, START, StateGraph  # noqa: E402
from langgraph.runtime import Runtime  # noqa: E402
from langgraph.types import interrupt  # noqa: E402
from psycopg.rows import dict_row  # noqa: E402
from psycopg_pool import ConnectionPool  # noqa: E402
from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session, sessionmaker  # noqa: E402

from app import audit, dates, undo  # noqa: E402
from app.actions import REGISTRY, allowed_teams  # noqa: E402
from app.llm import Extracted, Extraction, GroqModel, KeyUnreadable  # noqa: E402
from app.models import Command, ProposedAction, Task, Team, User, Workspace, WorkspaceKey  # noqa: E402
from app.permissions import Role  # noqa: E402
from app.security.vault import Unreadable, Vault  # noqa: E402
from app.task_access import ordered, visible  # noqa: E402

SMALL_WORDS = {"a", "an", "the", "task", "to", "for", "of", "on", "my", "our", "that", "one"}


class State(TypedDict, total=False):
    command_id: str
    extraction: dict
    decision: dict | None
    pending: bool  # is any card still waiting?


@dataclass
class Context:
    sessions: sessionmaker[Session]
    model: GroqModel
    vault: Vault


def today_in(timezone: str) -> date:
    try:
        return datetime.now(ZoneInfo(timezone)).date()
    except KeyError, ValueError:
        return datetime.now(UTC).date()


def _start(state: State) -> str:
    # A person's own assistant sends the form already filled in, so no model is needed.
    return "resolve" if state.get("extraction") else "extract"


def extract(state: State, runtime: Runtime[Context]) -> State:
    with runtime.context.sessions() as db:
        command = db.get(Command, uuid.UUID(state["command_id"]))
        text = command.text
        teams = list(db.scalars(select(Team.name).where(Team.workspace_id == command.workspace_id)))
        own_key = None
        if not command.uses_server_key:
            stored = db.get(WorkspaceKey, command.workspace_id)
            try:
                # Kept in a local variable only: it must never reach the saved graph state.
                own_key = runtime.context.vault.open(command.workspace_id, stored.encrypted)
            except Unreadable, AttributeError:
                raise KeyUnreadable("saved key cannot be used") from None
    # No database connection is held while waiting for the model.
    reply = runtime.context.model.extract(text, sorted(teams), own_key)
    with runtime.context.sessions() as db:
        command = db.get(Command, uuid.UUID(state["command_id"]))
        command.model, command.tokens, command.latency_ms = reply.model, reply.tokens, reply.latency_ms
        db.commit()
    return {"extraction": reply.extraction.model_dump()}


def _find_person(db: Session, user: User, name: str) -> list[User]:
    people = select(User).where(User.workspace_id == user.workspace_id, User.is_active)
    if user.role != Role.FOUNDER:
        people = people.where(User.team_id == user.team_id)
    wanted = name.casefold().strip()
    everyone = list(db.scalars(people))
    full = [p for p in everyone if p.name.casefold() == wanted]
    return full or [p for p in everyone if p.name.casefold().split()[0] == wanted]


def _words(text: str) -> set[str]:
    found = (w for w in re.findall(r"\w+", text.casefold()) if w not in SMALL_WORDS)
    return {w[:-1] if len(w) > 3 and w.endswith("s") else w for w in found}


def matching(tasks: list[Task], said: str) -> list[Task]:
    """The tasks those words could mean. Done by code, so task titles are never sent to the model."""
    wanted = _words(said)
    if not wanted:
        return []
    exact = [t for t in tasks if _words(t.title) == wanted]
    found = exact or [t for t in tasks if wanted <= _words(t.title)]
    return [t for t in found if t.status != "done"] or found


def _change_card(item: Extracted, tasks: list[Task], today: date) -> tuple[dict, list[str]]:
    notes: list[str] = []
    found = matching(tasks, item.task or "")
    if not item.task:
        notes.append("Choose a task.")
    elif not found:
        notes.append(f"No task matches “{item.task}”. Choose which.")
    elif len(found) > 1:
        notes.append(f"More than one task matches “{item.task}”. Choose which.")
    due = dates.resolve(item.due_phrase, today) if item.due_phrase else None
    if item.due_phrase and not due:
        notes.append(f"Could not work out “{item.due_phrase}”. Pick a date.")
    if not (item.status or item.priority or item.due_phrase):
        notes.append("Say what to change, or pick it below.")
    payload = {
        "task_id": str(found[0].id) if len(found) == 1 else None,
        "status": item.status,
        "priority": item.priority,
        "due_date": due.isoformat() if due else None,
    }
    return payload, notes


def _list_filters(item: Extracted, teams: list[Team], today: date) -> tuple[dict, str | None]:
    """What "what's on my list?" asked for. The answer itself is read fresh each time it is shown."""
    team = next((t for t in teams if item.team and t.name.casefold() == item.team.casefold()), None)
    phrase = " ".join((item.due_phrase or "").lower().split())
    status = None if item.status == "open" else item.status  # "open" means unfinished, started or not
    asks = {"team_id": str(team.id) if team else None, "status": status, "until": None}
    asks["overdue"] = phrase == "overdue"
    note = None
    if phrase and not asks["overdue"]:
        sunday = today + timedelta(6 - today.weekday())
        until = sunday if phrase == "this week" else dates.resolve(phrase, today)
        asks["until"] = until.isoformat() if until else None
        if not until:
            note = f"Could not work out “{item.due_phrase}”, so this is the whole list."
    return asks, note


def _undo_target(db: Session, user: User, said: str | None, used: set) -> ProposedAction | None:
    recent = [a for a in undo.recent(db, user) if a.id not in used]
    if said:
        recent = [a for a in recent if (t := undo.task_of(db, a)) and matching([t], said)]
        # Naming a task means the task itself, not the follow-up made with it.
        recent.sort(key=lambda a: a.type != "create_task")
    return recent[0] if recent else None


def resolve(state: State, runtime: Runtime[Context]) -> State:
    """Turns the model's words into real teams, people and dates, and saves one card per action."""
    extraction = Extraction.model_validate(state["extraction"])
    with runtime.context.sessions() as db:
        command = db.get(Command, uuid.UUID(state["command_id"]))
        if db.scalar(select(ProposedAction.id).where(ProposedAction.command_id == command.id)):
            return {"pending": _pending(db, state["command_id"])}  # already saved; a replay
        user = db.get(User, command.user_id)
        today = today_in(db.get(Workspace, command.workspace_id).timezone)
        teams = allowed_teams(db, user)
        unclear = [note[:200] for note in extraction.unclear]
        saved: dict[int, tuple[uuid.UUID, date | None]] = {}  # task position: its card and date
        undoing: set[uuid.UUID] = set()
        command.asks = None

        for position, item in enumerate(extraction.actions):
            notes: list[str] = []
            depends_on = None
            if item.type == "create_task":
                team = next(
                    (t for t in teams if item.team and t.name.casefold() == item.team.casefold()), None
                )
                if user.role == Role.TEAM_LEAD and teams:
                    if item.team and not team:
                        notes.append("You can only add tasks to your own team.")
                    team = team or teams[0]
                if not team:
                    notes.append("Choose a team.")
                assignee = None
                if item.assignee:
                    found = _find_person(db, user, item.assignee)
                    if len(found) == 1:
                        assignee = found[0]
                    else:
                        which = "More than one person is" if found else "Nobody is"
                        notes.append(f"{which} called “{item.assignee}”. Choose who.")
                due = dates.resolve(item.due_phrase, today) if item.due_phrase else None
                if item.due_phrase and not due:
                    notes.append(f"Could not work out “{item.due_phrase}”. Pick a date.")
                title = " ".join((item.title or "").split())[:200]
                if not title:
                    notes.append("Add a title.")
                payload = {
                    "title": title,
                    "team_id": str(team.id) if team else None,
                    "assignee_id": str(assignee.id) if assignee else None,
                    "priority": item.priority or "medium",
                    "due_date": due.isoformat() if due else None,
                }
            elif item.type == "update_task":
                existing = list(db.scalars(ordered(visible(user), today).limit(500)))
                payload, notes = _change_card(item, existing, today)
            elif item.type == "show_list":
                command.asks, note = _list_filters(item, teams, today)
                if note:
                    unclear.append(note)
                continue
            elif item.type == "undo":
                target = _undo_target(db, user, item.task, undoing)
                if target is None:
                    what = f"matches “{item.task}”" if item.task else "is left to undo"
                    unclear.append(f"Nothing you approved in the last 24 hours {what}.")
                    continue
                undoing.add(target.id)
                payload = {"target_id": str(target.id)}
            else:
                task = saved.get(item.refers_to if item.refers_to is not None else position - 1)
                if task is None:
                    unclear.append("A follow-up had no task to belong to, so it was left out.")
                    continue
                depends_on, task_due = task
                phrase = item.when_phrase
                due = dates.resolve_follow_up(phrase, today, task_due) if phrase else None
                if not due:
                    notes.append("Pick a date for the follow-up.")
                payload = {"due_date": due.isoformat() if due else None}

            action = ProposedAction(
                id=uuid.uuid4(),
                workspace_id=command.workspace_id,
                command_id=command.id,
                position=position,
                type=item.type,
                payload=payload,
                notes=notes,
                depends_on=depends_on,
            )
            db.add(action)
            db.flush()
            if item.type == "create_task":
                saved[position] = (action.id, due)
        command.unclear = unclear
        db.commit()
        return {"pending": _pending(db, state["command_id"])}


def _pending(db: Session, command_id: str) -> bool:
    query = select(ProposedAction.id).where(
        ProposedAction.command_id == uuid.UUID(command_id), ProposedAction.state == "pending"
    )
    return db.scalar(query.limit(1)) is not None


def wait_for_approval(state: State) -> State:
    # Nothing else may happen in this node: LangGraph runs it again from the top when it resumes.
    return {"decision": interrupt("approval")}


def execute(state: State, runtime: Runtime[Context]) -> State:
    """Applies one decision. Checked again here, and safe to run twice."""
    decision = state["decision"]
    with runtime.context.sessions() as db:
        action = db.scalar(
            select(ProposedAction)
            .where(
                ProposedAction.id == uuid.UUID(decision["action_id"]),
                ProposedAction.command_id == uuid.UUID(state["command_id"]),
            )
            .with_for_update()
        )
        if action is None or action.state != "pending":
            return {"decision": None, "pending": _pending(db, state["command_id"])}
        user = db.get(User, db.get(Command, action.command_id).user_id)
        kind = REGISTRY[action.type]
        action.decided_at = datetime.now(UTC)
        if decision["approve"]:
            card = kind.card.model_validate(decision["card"])
            today = today_in(db.get(Workspace, user.workspace_id).timezone)
            kind.check(db, user, card, today, action)
            target = kind.run(db, user, card, action)
            action.state = "approved"
            action.payload = card.model_dump(mode="json")
            audit.record(db, user.workspace_id, user.id, kind.audit_name, target)
        else:
            action.state = "rejected"
            audit.record(db, user.workspace_id, user.id, "action.rejected")
            # A follow-up cannot outlive the task it belongs to.
            for child in db.scalars(select(ProposedAction).where(ProposedAction.depends_on == action.id)):
                if child.state == "pending":
                    child.state, child.decided_at = "rejected", action.decided_at
        db.commit()
        return {"decision": None, "pending": _pending(db, state["command_id"])}


def _next(state: State) -> str:
    return "wait" if state.get("pending") else END


class Pipeline:
    def __init__(self, database_url: str) -> None:
        self.pool = ConnectionPool(
            database_url.replace("+psycopg", ""),
            min_size=0,
            max_size=5,
            timeout=10,
            open=True,
            kwargs={
                "autocommit": True,
                "prepare_threshold": 0,
                "row_factory": dict_row,
                "connect_timeout": 5,
            },
        )
        builder = StateGraph(State, context_schema=Context)
        builder.add_node("extract", extract)
        builder.add_node("resolve", resolve)
        builder.add_node("wait", wait_for_approval)
        builder.add_node("execute", execute)
        builder.add_conditional_edges(START, _start, ["extract", "resolve"])
        builder.add_edge("extract", "resolve")
        builder.add_conditional_edges("resolve", _next, ["wait", END])
        builder.add_edge("wait", "execute")
        builder.add_conditional_edges("execute", _next, ["wait", END])
        self.graph = builder.compile(checkpointer=PostgresSaver(self.pool))

    @staticmethod
    def config(command_id: uuid.UUID) -> dict:
        return {"configurable": {"thread_id": str(command_id)}}

    def close(self) -> None:
        self.pool.close()
