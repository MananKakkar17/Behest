"""What a business connects: its own Groq key, and tokens for its own assistants (MCP)."""

import re
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, SecretStr, StringConstraints, field_validator
from sqlalchemy import delete, func, select, text
from sqlalchemy.orm import Session

from app import audit
from app.api.deps import Auth, require
from app.db import get_db
from app.llm import ModelError
from app.models import AgentToken, User, WorkspaceKey
from app.permissions import Permission, Role
from app.schemas import Input, Name
from app.security.tokens import digest, new_token

router = APIRouter(prefix="/api", tags=["connections"])
owner = require(Permission.MANAGE_CONNECTIONS)
creator = require(Permission.CREATE_TASKS)

TOKEN_PREFIX = "bh_"  # noqa: S105  # nosec B105 - marks our tokens, not a secret
TOKEN_LIFETIME = timedelta(days=90)
TOKENS_PER_PERSON = 5
GROQ_KEY = re.compile(r"gsk_[A-Za-z0-9]{20,196}")


class GroqKeyIn(Input):
    key: SecretStr

    @field_validator("key")
    @classmethod
    def shaped(cls, value: SecretStr) -> SecretStr:
        key = value.get_secret_value().strip()
        if not GROQ_KEY.fullmatch(key):
            raise ValueError("That does not look like a Groq key. It starts with gsk_")
        return SecretStr(key)


class KeyOut(BaseModel):
    last4: str
    added_at: datetime


class ConnectionsOut(BaseModel):
    builtin_ready: bool  # does the server have its own key?
    own_keys_ready: bool  # can the server store yours safely?
    groq: KeyOut | None


class TokenIn(Input):
    name: Annotated[Name, StringConstraints(max_length=40)]


class TokenOut(BaseModel):
    id: uuid.UUID
    name: str
    owner: str
    last4: str
    created_at: datetime
    expires_at: datetime
    last_used_at: datetime | None


class NewTokenOut(TokenOut):
    token: str  # shown this once


def _connections(request: Request, db: Session, workspace_id: uuid.UUID) -> ConnectionsOut:
    row = db.get(WorkspaceKey, workspace_id)
    return ConnectionsOut(
        builtin_ready=bool(request.app.state.settings.groq_api_key.get_secret_value()),
        own_keys_ready=request.app.state.vault.ready,
        groq=KeyOut(last4=row.last4, added_at=row.created_at) if row else None,
    )


@router.get("/connections", response_model=ConnectionsOut)
def connections(request: Request, auth: Auth = Depends(owner), db: Session = Depends(get_db)):
    return _connections(request, db, auth.user.workspace_id)


@router.put("/connections/groq", response_model=ConnectionsOut)
def save_groq_key(
    body: GroqKeyIn, request: Request, auth: Auth = Depends(owner), db: Session = Depends(get_db)
):
    user = auth.user
    request.app.state.limiter.check(f"connect:{user.id}", 5, 60)
    vault = request.app.state.vault
    if not vault.ready:
        raise HTTPException(503, "This server cannot store keys yet: SECRETS_KEY is not set.")
    key = body.key.get_secret_value()
    try:
        accepted = request.app.state.model.check_key(key)
    except ModelError:
        raise HTTPException(502, "Could not reach Groq to check the key. Try again.") from None
    if not accepted:
        raise HTTPException(422, [{"field": "key", "message": "Groq refused this key"}])
    db.execute(delete(WorkspaceKey).where(WorkspaceKey.workspace_id == user.workspace_id))
    db.add(
        WorkspaceKey(
            workspace_id=user.workspace_id,
            encrypted=vault.seal(user.workspace_id, key),
            last4=key[-4:],
            created_by=user.id,
        )
    )
    audit.record(db, user.workspace_id, user.id, "connection.added", "Groq")
    db.commit()
    return _connections(request, db, user.workspace_id)


@router.delete("/connections/groq", response_model=ConnectionsOut)
def remove_groq_key(request: Request, auth: Auth = Depends(owner), db: Session = Depends(get_db)):
    user = auth.user
    if db.execute(delete(WorkspaceKey).where(WorkspaceKey.workspace_id == user.workspace_id)).rowcount:
        audit.record(db, user.workspace_id, user.id, "connection.removed", "Groq")
    db.commit()
    return _connections(request, db, user.workspace_id)


def _token_query(user: User):
    """Your own tokens. The founder also sees, and can revoke, everyone's in the workspace."""
    query = (
        select(AgentToken, User.name)
        .join(User, User.id == AgentToken.user_id)
        .where(AgentToken.workspace_id == user.workspace_id)
    )
    return query if user.role == Role.FOUNDER else query.where(AgentToken.user_id == user.id)


def _token_out(token: AgentToken, owner_name: str) -> dict:
    fields = ("id", "name", "last4", "created_at", "expires_at", "last_used_at")
    return {"owner": owner_name, **{f: getattr(token, f) for f in fields}}


@router.get("/agent-tokens", response_model=list[TokenOut])
def list_tokens(auth: Auth = Depends(creator), db: Session = Depends(get_db)):
    query = _token_query(auth.user).order_by(AgentToken.created_at.desc())
    return [_token_out(token, name) for token, name in db.execute(query)]


@router.post("/agent-tokens", response_model=NewTokenOut, status_code=201)
def create_token(
    body: TokenIn, request: Request, auth: Auth = Depends(creator), db: Session = Depends(get_db)
):
    user = auth.user
    request.app.state.limiter.check(f"token:{user.id}", 5, 60)
    db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:id))"), {"id": str(user.id)})
    db.execute(delete(AgentToken).where(AgentToken.expires_at <= datetime.now(UTC)))
    held = db.scalar(select(func.count()).select_from(AgentToken).where(AgentToken.user_id == user.id))
    if held >= TOKENS_PER_PERSON:
        raise HTTPException(409, f"You have {TOKENS_PER_PERSON} tokens already. Remove one first.")
    secret = TOKEN_PREFIX + new_token()
    token = AgentToken(
        workspace_id=user.workspace_id,
        user_id=user.id,
        name=body.name,
        token_hash=digest(secret),
        last4=secret[-4:],
        expires_at=datetime.now(UTC) + TOKEN_LIFETIME,
    )
    db.add(token)
    audit.record(db, user.workspace_id, user.id, "agent.connected", body.name)
    db.commit()
    db.refresh(token)
    return {"token": secret, **_token_out(token, user.name)}


@router.delete("/agent-tokens/{token_id}", status_code=204)
def revoke_token(token_id: uuid.UUID, auth: Auth = Depends(creator), db: Session = Depends(get_db)):
    user = auth.user
    row = db.execute(_token_query(user).where(AgentToken.id == token_id)).first()
    if row is None:
        raise HTTPException(404, "That token was not found")
    token = row[0]
    audit.record(db, user.workspace_id, user.id, "agent.disconnected", token.name)
    db.delete(token)
    db.commit()
    return Response(status_code=204)
