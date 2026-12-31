"""Database tables. Every business row carries `workspace_id`; every query filters on it."""

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    LargeBinary,
    Numeric,
    String,
    UniqueConstraint,
    false,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


def _id() -> Mapped[uuid.UUID]:
    return mapped_column(primary_key=True, default=uuid.uuid4)


def _now() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


def _workspace_fk() -> Mapped[uuid.UUID]:
    return mapped_column(ForeignKey("workspaces.id"), index=True, nullable=False)


class Workspace(Base):
    __tablename__ = "workspaces"
    id: Mapped[uuid.UUID] = _id()
    name: Mapped[str] = mapped_column(String(80))
    timezone: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = _now()


class Team(Base):
    __tablename__ = "teams"
    __table_args__ = (UniqueConstraint("workspace_id", "name"),)
    id: Mapped[uuid.UUID] = _id()
    workspace_id: Mapped[uuid.UUID] = _workspace_fk()
    name: Mapped[str] = mapped_column(String(40))


class User(Base):
    __tablename__ = "users"
    id: Mapped[uuid.UUID] = _id()
    workspace_id: Mapped[uuid.UUID] = _workspace_fk()
    team_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("teams.id"))
    email: Mapped[str] = mapped_column(String(254), unique=True)
    name: Mapped[str] = mapped_column(String(80))
    password_hash: Mapped[str] = mapped_column(String(200))
    role: Mapped[str] = mapped_column(String(20))
    is_active: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = _now()
    # Two-step login. The secret is encrypted; backup codes are stored only as hashes.
    totp_enabled: Mapped[bool] = mapped_column(default=False, server_default=false())
    totp_sealed: Mapped[bytes | None] = mapped_column(LargeBinary)
    totp_last_step: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    backup_codes: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]")


class UserSession(Base):
    __tablename__ = "sessions"
    id: Mapped[uuid.UUID] = _id()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    # Only a hash is stored, so a leaked table cannot be used to sign in.
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    csrf_token: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = _now()
    last_seen_at: Mapped[datetime] = _now()
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Invite(Base):
    __tablename__ = "invites"
    id: Mapped[uuid.UUID] = _id()
    workspace_id: Mapped[uuid.UUID] = _workspace_fk()
    team_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("teams.id"))
    email: Mapped[str] = mapped_column(String(254))
    role: Mapped[str] = mapped_column(String(20))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = _now()
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class LoginAttempt(Base):
    __tablename__ = "login_attempts"
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    email: Mapped[str] = mapped_column(String(254), index=True)
    ip: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = _now()


class AuditLog(Base):
    """Insert-only. A database trigger rejects updates and deletes."""

    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    workspace_id: Mapped[uuid.UUID] = mapped_column(index=True)
    actor_id: Mapped[uuid.UUID | None]
    action: Mapped[str] = mapped_column(String(60))
    target: Mapped[str] = mapped_column(String(254), default="")
    detail: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = _now()


class Command(Base):
    """One typed request. The LangGraph thread for it has the same id."""

    __tablename__ = "commands"
    id: Mapped[uuid.UUID] = _id()
    workspace_id: Mapped[uuid.UUID] = _workspace_fk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    text: Mapped[str] = mapped_column(String(1000))
    model: Mapped[str] = mapped_column(String(80), default="")
    latency_ms: Mapped[int] = mapped_column(default=0)
    tokens: Mapped[int] = mapped_column(default=0)
    unclear: Mapped[list] = mapped_column(JSONB, default=list)
    source: Mapped[str] = mapped_column(String(60), default="")  # the agent's name, or "" for typed
    asks: Mapped[dict | None] = mapped_column(JSONB)  # "what's on my list?": the filters asked for
    uses_server_key: Mapped[bool] = mapped_column(default=True)  # did it spend our free quota?
    created_at: Mapped[datetime] = _now()


class ProposedAction(Base):
    """What an approval card shows. Nothing happens until its state becomes approved."""

    __tablename__ = "proposed_actions"
    __table_args__ = (
        UniqueConstraint("command_id", "position"),
        CheckConstraint("state IN ('pending', 'approved', 'rejected')", name="actions_state"),
    )
    id: Mapped[uuid.UUID] = _id()
    workspace_id: Mapped[uuid.UUID] = _workspace_fk()
    command_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("commands.id"), index=True)
    position: Mapped[int]
    type: Mapped[str] = mapped_column(String(40))
    payload: Mapped[dict] = mapped_column(JSONB)
    notes: Mapped[list] = mapped_column(JSONB, default=list)
    depends_on: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("proposed_actions.id"))
    state: Mapped[str] = mapped_column(String(10), default="pending")
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    undo: Mapped[dict | None] = mapped_column(JSONB)  # for a change: the values before and after
    undone_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Task(Base):
    __tablename__ = "tasks"
    __table_args__ = (
        CheckConstraint("priority IN ('low', 'medium', 'high')", name="tasks_priority"),
        CheckConstraint("status IN ('open', 'in_progress', 'done')", name="tasks_status"),
        CheckConstraint("payment_status IN ('unpaid', 'paid')", name="tasks_payment"),
        CheckConstraint("amount >= 0", name="tasks_amount"),
    )
    id: Mapped[uuid.UUID] = _id()
    workspace_id: Mapped[uuid.UUID] = _workspace_fk()
    team_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("teams.id"), index=True)
    assignee_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    title: Mapped[str] = mapped_column(String(200))
    priority: Mapped[str] = mapped_column(String(10))
    due_date: Mapped[date | None]
    status: Mapped[str] = mapped_column(String(20), default="open")
    amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    vendor: Mapped[str] = mapped_column(String(120), default="", server_default="")
    for_finance: Mapped[bool] = mapped_column(default=False, server_default=false())
    payment_status: Mapped[str] = mapped_column(String(10), default="unpaid", server_default="unpaid")
    notes: Mapped[str] = mapped_column(String(2000), default="", server_default="")  # never sent to finance
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    action_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("proposed_actions.id"), unique=True)
    created_at: Mapped[datetime] = _now()
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # undone, not deleted


class FollowUp(Base):
    __tablename__ = "followups"
    id: Mapped[uuid.UUID] = _id()
    workspace_id: Mapped[uuid.UUID] = _workspace_fk()
    task_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tasks.id"), index=True)
    due_date: Mapped[date]
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    action_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("proposed_actions.id"), unique=True)
    created_at: Mapped[datetime] = _now()
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PasswordReset(Base):
    """A one-time link to choose a new password. Only the hash of its token is stored."""

    __tablename__ = "password_resets"
    id: Mapped[uuid.UUID] = _id()
    workspace_id: Mapped[uuid.UUID] = _workspace_fk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = _now()
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class WorkspaceKey(Base):
    """A business's own model key, encrypted. Only its last four characters are ever shown."""

    __tablename__ = "workspace_keys"
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id"), primary_key=True)
    encrypted: Mapped[bytes] = mapped_column(LargeBinary)
    last4: Mapped[str] = mapped_column(String(4))
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = _now()


class AgentToken(Base):
    """Lets a person's own assistant propose work in their name. Only the hash is stored."""

    __tablename__ = "agent_tokens"
    id: Mapped[uuid.UUID] = _id()
    workspace_id: Mapped[uuid.UUID] = _workspace_fk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    name: Mapped[str] = mapped_column(String(40))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    last4: Mapped[str] = mapped_column(String(4))
    created_at: Mapped[datetime] = _now()
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Integration(Base):
    """A service a business connected. Its secrets are encrypted."""

    __tablename__ = "integrations"
    __table_args__ = (
        CheckConstraint("provider IN ('notion', 'slack', 'google')", name="integrations_provider"),
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id"), primary_key=True)
    provider: Mapped[str] = mapped_column(String(10), primary_key=True)
    sealed: Mapped[bytes] = mapped_column(LargeBinary)
    hint: Mapped[str] = mapped_column(String(4), default="", server_default="")
    account: Mapped[str] = mapped_column(String(120), default="", server_default="")
    connected: Mapped[bool] = mapped_column(default=True)  # Google: false until signed in
    settings: Mapped[dict] = mapped_column(JSONB, default=dict)  # which database or channel per team
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = _now()


class OAuthState(Base):
    """One sign-in attempt. Used once, by the same person, within minutes."""

    __tablename__ = "oauth_states"
    state_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id"))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    sealed: Mapped[bytes] = mapped_column(LargeBinary)  # the PKCE verifier
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Delivery(Base):
    """One thing to send to another service. Saved together with the work it copies."""

    __tablename__ = "outbox"
    __table_args__ = (
        CheckConstraint("state IN ('pending', 'sending', 'done', 'failed', 'unknown')", name="outbox_state"),
        Index("ix_outbox_due", "state", "next_try"),
    )
    id: Mapped[uuid.UUID] = _id()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id"))
    kind: Mapped[str] = mapped_column(String(20))
    ref_id: Mapped[uuid.UUID]
    task_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tasks.id"), index=True)
    key: Mapped[str] = mapped_column(String(80), unique=True)  # one per thing sent, ever
    state: Mapped[str] = mapped_column(String(10), default="pending")
    attempts: Mapped[int] = mapped_column(default=0)
    next_try: Mapped[datetime] = _now()
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str] = mapped_column(String(200), default="", server_default="")
    external_id: Mapped[str] = mapped_column(String(200), default="", server_default="")
    url: Mapped[str] = mapped_column(String(500), default="", server_default="")
    extra: Mapped[str] = mapped_column(String(100), default="", server_default="")
    created_at: Mapped[datetime] = _now()


class VoiceUse(Base):
    """One recording turned into text, kept only to count against the daily limits."""

    __tablename__ = "voice_uses"
    id: Mapped[uuid.UUID] = _id()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id"))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    seconds: Mapped[int]
    uses_server_key: Mapped[bool]
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )


class SpentQuota(Base):
    """Use of the server's own Groq key by a business that has since deleted itself.

    Only the kind and the time, so the shared daily limit cannot be reset by deleting and signing up.
    """

    __tablename__ = "spent_quota"
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    kind: Mapped[str] = mapped_column(String(10))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
