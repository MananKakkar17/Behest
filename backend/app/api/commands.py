"""Typed commands and the approval cards they produce."""

import logging
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from langgraph.types import Command as Resume
from pydantic import BaseModel
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.actions import REGISTRY, allowed_teams
from app.api.deps import Auth, require
from app.db import get_db
from app.erase import erased_use
from app.llm import Extraction, KeyUnreadable, ModelError, NotConfigured
from app.models import Command, ProposedAction, User, Workspace, WorkspaceKey
from app.permissions import Permission, permissions_for
from app.pipeline import Context, today_in
from app.schemas import CommandIn

router = APIRouter(prefix="/api", tags=["commands"])
log = logging.getLogger("behest.commands")
creator = require(Permission.CREATE_TASKS)


class ActionOut(BaseModel):
    id: uuid.UUID
    type: str
    state: str
    payload: dict
    notes: list[str]
    depends_on: uuid.UUID | None


class CommandOut(BaseModel):
    id: uuid.UUID
    text: str
    source: str
    unclear: list[str]
    actions: list[ActionOut]


def _view(db: Session, command: Command) -> CommandOut:
    actions = db.scalars(
        select(ProposedAction)
        .where(ProposedAction.command_id == command.id)
        .order_by(ProposedAction.position)
    )
    return CommandOut(
        id=command.id,
        text=command.text,
        source=command.source,
        unclear=command.unclear,
        actions=[ActionOut.model_validate(a, from_attributes=True) for a in actions],
    )


def _context(app: FastAPI) -> Context:
    return Context(app.state.sessions, app.state.model, app.state.vault)


def _check_quota(app: FastAPI, db: Session, user: User, uses_server_key: bool) -> None:
    settings = app.state.settings
    since = datetime.now(UTC) - timedelta(days=1)
    recent = select(func.count()).select_from(Command).where(Command.created_at > since)
    limits = [
        (Command.user_id == user.id, settings.commands_per_user_per_day, 0),
        (Command.workspace_id == user.workspace_id, settings.commands_per_workspace_per_day, 0),
    ]
    if uses_server_key:  # one free quota, shared by everyone who has no key of their own
        gone = erased_use(db, "command", since)
        limits.append((Command.uses_server_key, settings.commands_in_total_per_day, gone))
    for where, limit, already in limits:
        if db.scalar(recent.where(where)) + already >= limit:
            raise HTTPException(429, "Today's command limit is used up. Try again tomorrow.")


def start_command(
    app: FastAPI, db: Session, user: User, words: str, source: str = "", extraction: Extraction | None = None
) -> CommandOut:
    """Saves a request and runs it up to the point where a person must approve.

    With `extraction`, the request comes from the person's own assistant and no model is called.
    """
    # Counting and adding happen under one lock, so parallel requests cannot pass the limit together.
    db.execute(text("SELECT pg_advisory_xact_lock(hashtext('command-quota'))"))
    uses_server_key = extraction is None and db.get(WorkspaceKey, user.workspace_id) is None
    _check_quota(app, db, user, uses_server_key)
    command = Command(
        id=uuid.uuid4(),
        workspace_id=user.workspace_id,
        user_id=user.id,
        text=words,
        source=source,
        uses_server_key=uses_server_key,
        model="agent" if extraction else "",
    )
    db.add(command)
    db.commit()

    state = {"command_id": str(command.id)}
    if extraction:
        state["extraction"] = extraction.model_dump()
    pipeline = app.state.pipeline
    try:
        pipeline.graph.invoke(state, pipeline.config(command.id), context=_context(app), durability="sync")
    except NotConfigured:
        raise HTTPException(503, "Commands are not set up yet: the server has no Groq key.") from None
    except KeyUnreadable:
        raise HTTPException(409, "Your saved Groq key cannot be used. Remove it and add it again.") from None
    except ModelError:
        log.warning("model_failed command=%s", command.id)
        if not uses_server_key:
            raise HTTPException(
                502, "Your Groq key did not work just now. Check it on Connections."
            ) from None
        raise HTTPException(502, "Could not understand that just now. Try again.") from None
    db.refresh(command)
    return _view(db, command)


@router.post("/commands", response_model=CommandOut, status_code=201)
def create_command(
    body: CommandIn, request: Request, auth: Auth = Depends(creator), db: Session = Depends(get_db)
):
    user = auth.user
    request.app.state.limiter.check(f"command:{user.id}", 10, 60)
    if not allowed_teams(db, user):
        raise HTTPException(409, "You need to be in a team first")
    return start_command(request.app, db, user, body.text)


@router.get("/commands/pending", response_model=list[CommandOut])
def pending_commands(auth: Auth = Depends(creator), db: Session = Depends(get_db)):
    """Your own commands that still have a card waiting, newest first."""
    waiting = select(ProposedAction.command_id).where(ProposedAction.state == "pending")
    commands = db.scalars(
        select(Command)
        .where(
            Command.workspace_id == auth.user.workspace_id,
            Command.user_id == auth.user.id,
            Command.id.in_(waiting),
        )
        .order_by(Command.created_at.desc())
        .limit(20)
    )
    return [_view(db, c) for c in commands]


def _decide(action_id: uuid.UUID, card: dict | None, request: Request, auth: Auth, db: Session) -> CommandOut:
    user = auth.user
    # Only the person who gave the command decides on its cards. Anyone else gets "not found".
    row = db.execute(
        select(ProposedAction, Command)
        .join(Command, Command.id == ProposedAction.command_id)
        .where(
            ProposedAction.id == action_id,
            Command.workspace_id == user.workspace_id,
            Command.user_id == user.id,
        )
    ).first()
    if row is None:
        raise HTTPException(404, "That card was not found")
    action, command = row
    # One decision per command at a time: a double click must not run anything twice.
    db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:id))"), {"id": str(command.id)})
    db.refresh(action)
    if action.state != "pending":
        raise HTTPException(409, "That card has already been decided")
    kind = REGISTRY[action.type]
    if kind.permission not in permissions_for(user.role):
        raise HTTPException(403, "You do not have access to this")

    decision = {"action_id": str(action.id), "approve": card is not None, "card": None}
    if card is not None:
        # Checked before the graph moves, so a mistake on the card leaves it waiting.
        try:
            checked = kind.card.model_validate(card)
        except ValueError as error:
            problems = [
                {"field": str(e["loc"][-1]), "message": e["msg"].removeprefix("Value error, ")}
                for e in error.errors()
            ]
            raise HTTPException(422, problems) from None
        workspace_today = today_in(db.get(Workspace, user.workspace_id).timezone)
        kind.check(db, user, checked, workspace_today, action)
        decision["card"] = checked.model_dump(mode="json")

    pipeline = request.app.state.pipeline
    config = pipeline.config(command.id)
    context = _context(request.app)
    if pipeline.graph.get_state(config).next == ("execute",):
        # An earlier decision failed half way and changed nothing. Drop it and wait again.
        pipeline.graph.update_state(config, {"decision": None, "pending": True}, as_node="execute")
        pipeline.graph.invoke(None, config, context=context, durability="sync")
    pipeline.graph.invoke(Resume(resume=decision), config, context=context, durability="sync")
    request.app.state.worker.wake()  # there may be something to send now
    db.expire_all()  # the graph saved through its own sessions
    return _view(db, command)


@router.post("/actions/{action_id}/approve", response_model=CommandOut)
def approve(
    action_id: uuid.UUID,
    card: dict,
    request: Request,
    auth: Auth = Depends(creator),
    db: Session = Depends(get_db),
):
    return _decide(action_id, card, request, auth, db)


@router.post("/actions/{action_id}/reject", response_model=CommandOut)
def reject(
    action_id: uuid.UUID, request: Request, auth: Auth = Depends(creator), db: Session = Depends(get_db)
):
    return _decide(action_id, None, request, auth, db)
