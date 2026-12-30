"""Connecting Notion, Slack and Google Calendar. Founder only; secrets go in and never come out."""

import base64
import hashlib
import json
import logging
import re
import secrets as random
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, SecretStr, StringConstraints
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app import audit, outbox
from app.api.deps import Auth, require
from app.db import get_db
from app.integrations import IntegrationError, Rejected, google
from app.integrations.notion import Notion
from app.integrations.slack import Slack
from app.models import Delivery, Integration, OAuthState, Team
from app.permissions import Permission
from app.schemas import Input
from app.security.tokens import digest, new_token

router = APIRouter(prefix="/api", tags=["integrations"])
log = logging.getLogger("behest.integrations")
owner = require(Permission.MANAGE_CONNECTIONS)
creator = require(Permission.CREATE_TASKS)

Provider = Literal["notion", "slack", "google"]
Chooses = Literal["notion", "slack"]  # these two are chosen per team
NAMES = {"notion": "Notion", "slack": "Slack", "google": "Google Calendar"}
TOKENS = {
    "notion": (re.compile(r"(ntn_|secret_)[A-Za-z0-9]{20,200}"), "A Notion token starts with ntn_"),
    "slack": (re.compile(r"xoxb-[A-Za-z0-9-]{20,200}"), "A Slack bot token starts with xoxb-"),
}
CLIENT_ID = re.compile(r"[0-9A-Za-z_-]{5,150}\.apps\.googleusercontent\.com")
CLIENT_SECRET = re.compile(r"[\x21-\x7e]{10,200}")  # printable, no spaces
SIGN_IN_TIME = timedelta(minutes=10)


class TokenIn(Input):
    token: SecretStr


class GoogleClientIn(Input):
    client_id: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]
    client_secret: SecretStr


class PlaceIn(Input):
    place_id: Annotated[str, StringConstraints(max_length=100)] | None


class Place(BaseModel):
    id: str
    name: str


class ProviderOut(BaseModel):
    connected: bool
    account: str
    hint: str
    teams: dict[str, Place]


class IntegrationsOut(BaseModel):
    ready: bool  # can the server store secrets safely?
    redirect_uri: str  # to paste into Google Cloud
    notion: ProviderOut | None
    slack: ProviderOut | None
    google: ProviderOut | None


class DestinationsOut(BaseModel):
    teams: dict[str, list[str]]  # team id: where an approved task is copied
    calendar: bool  # do follow-ups go to Google Calendar?


def _redirect_uri(request: Request) -> str:
    return f"{request.app.state.settings.app_origin}/api/integrations/google/callback"


def _overview(request: Request, db: Session, workspace_id: uuid.UUID) -> IntegrationsOut:
    rows = db.scalars(select(Integration).where(Integration.workspace_id == workspace_id))
    found = {
        row.provider: ProviderOut(
            connected=row.connected,
            account=row.account,
            hint=row.hint,
            teams=row.settings.get("teams", {}),
        )
        for row in rows
    }
    return IntegrationsOut(
        ready=request.app.state.vault.ready,
        redirect_uri=_redirect_uri(request),
        **{name: found.get(name) for name in NAMES},
    )


def _limit(request: Request, auth: Auth) -> None:
    request.app.state.limiter.check(f"integrate:{auth.user.id}", 20, 60)


def _need_vault(request: Request):
    vault = request.app.state.vault
    if not vault.ready:
        raise HTTPException(503, "This server cannot store keys yet: SECRETS_KEY is not set.")
    return vault


def _refused(error: IntegrationError) -> HTTPException:
    return HTTPException(422 if isinstance(error, Rejected) else 502, str(error))


def _load(request: Request, db: Session, workspace_id: uuid.UUID, provider: str) -> tuple[Integration, dict]:
    row = db.get(Integration, (workspace_id, provider))
    if row is None:
        raise HTTPException(409, f"{NAMES[provider]} is not connected")
    try:
        return row, json.loads(request.app.state.vault.open(workspace_id, row.sealed))
    except Exception:
        raise HTTPException(409, "The saved connection cannot be opened. Connect it again.") from None


def withdraw(app: FastAPI, row: Integration) -> None:
    """Ends the access at Slack or Google too. Removing our copy must work even if this does not."""
    state = app.state
    try:
        credentials = json.loads(state.vault.open(row.workspace_id, row.sealed))
        if row.provider == "slack":
            Slack(state.http, state.settings.slack_base_url, credentials["token"]).revoke()
        elif row.provider == "google" and credentials.get("refresh_token"):
            google.revoke(state.http, state.settings, credentials["refresh_token"])
    except Exception:
        log.warning("revoke_failed provider=%s workspace=%s", row.provider, row.workspace_id)


def _client(request: Request, provider: str, token: str):
    settings, http = request.app.state.settings, request.app.state.http
    if provider == "notion":
        return Notion(http, settings.notion_base_url, token)
    return Slack(http, settings.slack_base_url, token)


def _save(request: Request, db: Session, auth: Auth, provider: str, secret: dict, **fields) -> None:
    """Replaces any earlier connection. Team choices start again, as the account may differ."""
    workspace_id = auth.user.workspace_id
    sealed = _need_vault(request).seal(workspace_id, json.dumps(secret))
    db.execute(
        delete(Integration).where(Integration.workspace_id == workspace_id, Integration.provider == provider)
    )
    db.add(
        Integration(
            workspace_id=workspace_id,
            provider=provider,
            sealed=sealed,
            settings={},
            created_by=auth.user.id,
            **fields,
        )
    )


@router.get("/integrations", response_model=IntegrationsOut)
def overview(request: Request, auth: Auth = Depends(owner), db: Session = Depends(get_db)):
    return _overview(request, db, auth.user.workspace_id)


@router.get("/destinations", response_model=DestinationsOut)
def destinations(auth: Auth = Depends(creator), db: Session = Depends(get_db)):
    """What approving a card will send, so the person approving knows."""
    workspace_id = auth.user.workspace_id
    teams: dict[str, list[str]] = {}
    for provider in ("notion", "slack"):
        row = outbox.connection(db, workspace_id, provider)
        for team_id, place in (row.settings.get("teams", {}) if row else {}).items():
            label = f"Slack {place['name']}" if provider == "slack" else f"Notion ({place['name']})"
            teams.setdefault(team_id, []).append(label)
    return DestinationsOut(teams=teams, calendar=outbox.connection(db, workspace_id, "google") is not None)


@router.put("/integrations/google", response_model=IntegrationsOut)
def save_google_client(
    body: GoogleClientIn, request: Request, auth: Auth = Depends(owner), db: Session = Depends(get_db)
):
    _limit(request, auth)
    secret = body.client_secret.get_secret_value().strip()
    if not CLIENT_ID.fullmatch(body.client_id):
        problem = {"field": "client_id", "message": "A client ID ends in .apps.googleusercontent.com"}
        raise HTTPException(422, [problem])
    if not CLIENT_SECRET.fullmatch(secret):
        raise HTTPException(422, [{"field": "client_secret", "message": "Paste the client secret"}])
    credentials = {"client_id": body.client_id, "client_secret": secret}
    _save(request, db, auth, "google", credentials, hint=secret[-4:], connected=False)
    audit.record(db, auth.user.workspace_id, auth.user.id, "integration.added", "Google Calendar")
    db.commit()
    return _overview(request, db, auth.user.workspace_id)


@router.post("/integrations/google/connect")
def google_sign_in(request: Request, auth: Auth = Depends(owner), db: Session = Depends(get_db)):
    _limit(request, auth)
    user = auth.user
    _, credentials = _load(request, db, user.workspace_id, "google")
    state, verifier = new_token(), random.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    db.execute(
        delete(OAuthState).where(
            (OAuthState.user_id == user.id) | (OAuthState.expires_at <= datetime.now(UTC))
        )
    )
    db.add(
        OAuthState(
            state_hash=digest(state),
            workspace_id=user.workspace_id,
            user_id=user.id,
            sealed=_need_vault(request).seal(user.workspace_id, verifier),
            expires_at=datetime.now(UTC) + SIGN_IN_TIME,
        )
    )
    db.commit()
    settings = request.app.state.settings
    url = google.authorisation_url(
        settings, credentials["client_id"], _redirect_uri(request), state, challenge
    )
    return {"url": url}


@router.get("/integrations/google/callback", include_in_schema=False)
def google_return(
    request: Request,
    state: str = "",
    code: str = "",
    auth: Auth = Depends(owner),
    db: Session = Depends(get_db),
):
    """Where Google sends the founder back. Only the person who started it can finish it."""
    _limit(request, auth)
    app, user = request.app.state, auth.user
    back = f"{app.settings.app_origin}/connections?google="
    attempt = db.scalar(
        select(OAuthState)
        .where(
            OAuthState.state_hash == digest(state),
            OAuthState.user_id == user.id,
            OAuthState.workspace_id == user.workspace_id,
            OAuthState.expires_at > datetime.now(UTC),
        )
        .with_for_update()
    )
    if attempt is None or not code or len(code) > 2000:  # also covers pressing "Cancel" at Google
        if attempt is not None:
            db.delete(attempt)
            db.commit()
        return RedirectResponse(back + "failed", 303)
    verifier = app.vault.open(user.workspace_id, attempt.sealed)
    db.delete(attempt)  # a state works once
    db.commit()
    row, credentials = _load(request, db, user.workspace_id, "google")
    try:
        refresh = google.exchange(app.http, app.settings, credentials, code, _redirect_uri(request), verifier)
    except IntegrationError as error:
        log.warning("google_sign_in_failed workspace=%s reason=%s", user.workspace_id, error)
        return RedirectResponse(back + "failed", 303)
    row.sealed = app.vault.seal(user.workspace_id, json.dumps(credentials | {"refresh_token": refresh}))
    row.connected, row.account = True, "Primary calendar"
    audit.record(db, user.workspace_id, user.id, "integration.signed_in", "Google Calendar")
    db.commit()
    return RedirectResponse(back + "connected", 303)


@router.put("/integrations/{provider}", response_model=IntegrationsOut)
def save_token(
    provider: Chooses,
    body: TokenIn,
    request: Request,
    auth: Auth = Depends(owner),
    db: Session = Depends(get_db),
):
    _limit(request, auth)
    _need_vault(request)
    token = body.token.get_secret_value().strip()
    pattern, message = TOKENS[provider]
    if not pattern.fullmatch(token):
        raise HTTPException(422, [{"field": "token", "message": message}])
    try:
        account = _client(request, provider, token).check()
    except IntegrationError as error:
        if isinstance(error, Rejected):
            raise HTTPException(422, [{"field": "token", "message": str(error)}]) from None
        raise _refused(error) from None
    _save(request, db, auth, provider, {"token": token}, hint=token[-4:], account=account, connected=True)
    audit.record(db, auth.user.workspace_id, auth.user.id, "integration.added", NAMES[provider])
    db.commit()
    return _overview(request, db, auth.user.workspace_id)


@router.get("/integrations/{provider}/places", response_model=list[Place])
def places(provider: Chooses, request: Request, auth: Auth = Depends(owner), db: Session = Depends(get_db)):
    """The databases or channels that can be chosen for a team."""
    _limit(request, auth)
    _, credentials = _load(request, db, auth.user.workspace_id, provider)
    client = _client(request, provider, credentials["token"])
    try:
        return client.data_sources() if provider == "notion" else client.channels()
    except IntegrationError as error:
        raise _refused(error) from None


@router.put("/integrations/{provider}/teams/{team_id}", response_model=IntegrationsOut)
def choose(
    provider: Chooses,
    team_id: uuid.UUID,
    body: PlaceIn,
    request: Request,
    auth: Auth = Depends(owner),
    db: Session = Depends(get_db),
):
    _limit(request, auth)
    workspace_id = auth.user.workspace_id
    team = db.scalar(select(Team).where(Team.id == team_id, Team.workspace_id == workspace_id))
    if team is None:
        raise HTTPException(404, "That team was not found")
    row, credentials = _load(request, db, workspace_id, provider)
    chosen = None
    if body.place_id is not None:
        client = _client(request, provider, credentials["token"])
        try:
            listed = client.data_sources() if provider == "notion" else client.channels()
            # Only something the service itself lists can be saved, so no made-up id is ever sent.
            chosen = next((p for p in listed if p["id"] == body.place_id), None)
            if chosen is None:
                raise HTTPException(422, [{"field": "place_id", "message": "Choose one from the list"}])
            if provider == "notion":
                chosen = chosen | {"title": client.prepare(chosen["id"])}
        except IntegrationError as error:
            raise _refused(error) from None
    teams = {key: value for key, value in row.settings.get("teams", {}).items() if key != str(team_id)}
    if chosen:
        teams[str(team_id)] = chosen
    row.settings = {**row.settings, "teams": teams}
    target = f"{NAMES[provider]} for {team.name}"
    audit.record(db, workspace_id, auth.user.id, "integration.changed", target)
    db.commit()
    return _overview(request, db, workspace_id)


@router.post("/integrations/{provider}/test")
def test_connection(
    provider: Provider, request: Request, auth: Auth = Depends(owner), db: Session = Depends(get_db)
):
    _limit(request, auth)
    row, credentials = _load(request, db, auth.user.workspace_id, provider)
    try:
        if provider == "google":
            if not row.connected:
                raise Rejected("Sign in with Google first.")
            google.access_token(request.app.state.http, request.app.state.settings, credentials)
        else:
            _client(request, provider, credentials["token"]).check()
    except IntegrationError as error:
        raise _refused(error) from None
    return {"message": f"{NAMES[provider]} is working."}


@router.delete("/integrations/{provider}", response_model=IntegrationsOut)
def disconnect(
    provider: Provider, request: Request, auth: Auth = Depends(owner), db: Session = Depends(get_db)
):
    _limit(request, auth)
    workspace_id = auth.user.workspace_id
    row = db.get(Integration, (workspace_id, provider))
    if row is None:
        return _overview(request, db, workspace_id)
    withdraw(request.app, row)
    db.delete(row)
    kinds = [kind for kind, name in outbox.PROVIDERS.items() if name == provider]
    db.execute(
        update(Delivery)
        .where(
            Delivery.workspace_id == workspace_id,
            Delivery.kind.in_(kinds),
            Delivery.state.in_(("pending", "sending")),
        )
        .values(state="failed", error=f"{NAMES[provider]} was disconnected.")
    )
    audit.record(db, workspace_id, auth.user.id, "integration.removed", NAMES[provider])
    db.commit()
    return _overview(request, db, workspace_id)
