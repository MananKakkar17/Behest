"""Sessions, CSRF and permission checks shared by every route."""

import hmac
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from fastapi import Depends, HTTPException, Request, Response
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import User, UserSession
from app.permissions import Permission, permissions_for
from app.security.tokens import digest, new_token

IDLE_LIMIT = timedelta(hours=12)
ABSOLUTE_LIMIT = timedelta(days=7)
log = logging.getLogger("behest.security")


@dataclass
class Auth:
    user: User
    session: UserSession


def current_auth(request: Request, db: Session = Depends(get_db)) -> Auth:
    settings = request.app.state.settings
    token = request.cookies.get(settings.session_cookie)
    if not token:
        raise HTTPException(401, "Sign in to continue")
    row = db.execute(
        select(UserSession, User)
        .join(User, User.id == UserSession.user_id)
        .where(UserSession.token_hash == digest(token))
    ).first()
    now = datetime.now(UTC)
    if row is None:
        raise HTTPException(401, "Sign in to continue")
    session, user = row
    if not user.is_active or session.expires_at <= now or session.last_seen_at <= now - IDLE_LIMIT:
        db.delete(session)
        db.commit()
        raise HTTPException(401, "Your session has ended. Sign in again.")

    request.app.state.limiter.check(f"user:{user.id}", 120, 60)

    # Checked here so that no signed-in route can forget it.
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        sent = request.headers.get("x-csrf-token", "")
        if not hmac.compare_digest(sent.encode(), session.csrf_token.encode()):
            log.warning("csrf_refused user=%s", user.id)
            raise HTTPException(403, "Security check failed. Reload the page.")

    if session.last_seen_at <= now - timedelta(minutes=1):
        session.last_seen_at = now
        db.commit()
    return Auth(user, session)


def require(permission: Permission):
    def check(auth: Auth = Depends(current_auth)) -> Auth:
        if permission not in permissions_for(auth.user.role):
            log.warning("access_refused user=%s permission=%s", auth.user.id, permission)
            raise HTTPException(403, "You do not have access to this")
        return auth

    return check


def start_session(request: Request, response: Response, db: Session, user: User) -> UserSession:
    """Always issues a new token, so a token planted before sign-in is worthless."""
    settings = request.app.state.settings
    end_session(request, response, db)
    db.execute(delete(UserSession).where(UserSession.expires_at <= datetime.now(UTC)))
    token = new_token()
    session = UserSession(
        user_id=user.id,
        token_hash=digest(token),
        csrf_token=new_token(),
        expires_at=datetime.now(UTC) + ABSOLUTE_LIMIT,
    )
    db.add(session)
    response.set_cookie(
        settings.session_cookie,
        token,
        max_age=int(ABSOLUTE_LIMIT.total_seconds()),
        path="/",
        secure=settings.cookie_secure,
        httponly=True,
        samesite="lax",
    )
    return session


def end_session(request: Request, response: Response, db: Session) -> None:
    settings = request.app.state.settings
    token = request.cookies.get(settings.session_cookie)
    if token:
        db.execute(delete(UserSession).where(UserSession.token_hash == digest(token)))
    response.delete_cookie(
        settings.session_cookie, path="/", secure=settings.cookie_secure, httponly=True, samesite="lax"
    )
