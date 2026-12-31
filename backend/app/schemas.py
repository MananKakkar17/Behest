"""Request and response shapes. Unknown fields are rejected, so nobody can slip in `role`."""

import unicodedata
import uuid
from datetime import datetime
from typing import Annotated, Literal
from zoneinfo import available_timezones

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    StringConstraints,
    field_validator,
)


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _printable(value: str) -> str:
    if any(unicodedata.category(c).startswith("C") for c in value):
        raise ValueError("Remove hidden or control characters")
    return value


def _timezone(value: str) -> str:
    if value not in available_timezones():
        raise ValueError("Unknown time zone")
    return value


Name = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80), AfterValidator(_printable)
]
Email = Annotated[EmailStr, AfterValidator(str.lower)]
Secret = Annotated[str, StringConstraints(min_length=1, max_length=200)]
Token = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{20,100}$")]
Captcha = Annotated[str, StringConstraints(max_length=2048)]
InviteRole = Literal["team_lead", "member", "finance"]


class SignupIn(Input):
    workspace_name: Name
    name: Name
    email: Email
    password: Secret
    timezone: Annotated[str, AfterValidator(_timezone)] = "Asia/Kolkata"
    captcha_token: Captcha | None = None
    website: str = Field("", max_length=200)  # trap field: people never see it, bots fill it


class LoginIn(Input):
    email: Email
    password: Secret
    captcha_token: Captcha | None = None
    website: str = Field("", max_length=200)
    code: str | None = Field(None, max_length=20)  # the second step, for those who switched it on


class PasswordChangeIn(Input):
    current_password: Secret
    new_password: Secret


class CommandIn(Input):
    text: str = Field(max_length=1000)

    @field_validator("text")
    @classmethod
    def readable(cls, value: str) -> str:
        value = " ".join(value.split())
        if not value or not value.isprintable():
            raise ValueError("Type a command")
        return value


class InviteIn(Input):
    email: Email
    role: InviteRole
    team_id: uuid.UUID | None = None


class InviteTokenIn(Input):
    token: Token


class InviteAcceptIn(Input):
    token: Token
    name: Name
    password: Secret


class ResetAcceptIn(Input):
    token: Token
    password: Secret


class ResetLinkOut(BaseModel):
    link: str
    expires_at: datetime


class ResetPreviewOut(BaseModel):
    email: str


class MemberPatch(Input):
    role: InviteRole | None = None
    team_id: uuid.UUID | None = None
    is_active: bool | None = None


class TeamOut(BaseModel):
    id: uuid.UUID
    name: str


class MeOut(BaseModel):
    id: uuid.UUID
    name: str
    email: str
    role: str
    team: TeamOut | None
    workspace_name: str
    timezone: str
    permissions: list[str]
    csrf_token: str
    two_step: bool
    backup_codes_left: int


class MemberOut(BaseModel):
    id: uuid.UUID
    name: str
    role: str
    team: TeamOut | None
    email: str | None = None
    is_active: bool | None = None


class InviteOut(BaseModel):
    id: uuid.UUID
    email: str
    role: str
    team: TeamOut | None
    expires_at: datetime


class InviteCreatedOut(InviteOut):
    link: str


class InvitePreviewOut(BaseModel):
    email: str
    role: str
    workspace_name: str


class AuditOut(BaseModel):
    id: int
    actor: str
    action: str
    target: str
    created_at: datetime
