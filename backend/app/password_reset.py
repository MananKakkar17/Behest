"""One-time links for choosing a new password.

The founder makes one for someone in their business. For the founder, whoever runs the server does:

    cd backend
    uv run python -m app.password_reset someone@example.com

There is no reset by email: Behest sends none. Two-step login stays on, so a link alone does not get
past it.
"""

import sys
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, sessionmaker

from app import audit
from app.config import Settings
from app.db import make_session_factory
from app.models import PasswordReset, User
from app.security.tokens import digest, new_token

LIFETIME = timedelta(hours=1)


def create(db: Session, user: User, origin: str) -> tuple[str, datetime]:
    """A new link replaces any earlier one. The caller commits."""
    db.execute(delete(PasswordReset).where(PasswordReset.user_id == user.id))
    token = new_token()
    expires = datetime.now(UTC) + LIFETIME
    db.add(
        PasswordReset(
            workspace_id=user.workspace_id, user_id=user.id, token_hash=digest(token), expires_at=expires
        )
    )
    # The part after # is never sent to a server, so the token stays out of access logs.
    return f"{origin}/reset#{token}", expires


def link_for(sessions: sessionmaker[Session], origin: str, email: str) -> str | None:
    with sessions() as db:
        user = db.scalar(select(User).where(User.email == email.lower().strip(), User.is_active))
        if user is None:
            return None
        link, _ = create(db, user, origin)
        audit.record(db, user.workspace_id, user.id, "password.link_created", user.email)
        db.commit()
        return link


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit("Give the email address: python -m app.password_reset someone@example.com")
    settings = Settings()
    link = link_for(make_session_factory(settings.database_url), settings.app_origin, sys.argv[1])
    print(link or "No active account has that address.")


if __name__ == "__main__":
    main()
