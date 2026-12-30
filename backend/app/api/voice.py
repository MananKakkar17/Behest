"""Speech to text. The words come back to the browser; cards are made by the ordinary command route.

The recording is held in memory only and is never written down, and neither are the words.
"""

import logging
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.actions import allowed_teams
from app.api.deps import Auth, require
from app.audio import BadAudio, clean_wav
from app.db import get_db
from app.erase import erased_use
from app.llm import ModelError, NotConfigured
from app.models import User, VoiceUse, WorkspaceKey
from app.permissions import Permission

router = APIRouter(prefix="/api", tags=["voice"])
log = logging.getLogger("behest.voice")
creator = require(Permission.CREATE_TASKS)


class TranscriptOut(BaseModel):
    text: str


def _count_use(request: Request, db: Session, user: User, seconds: float, uses_server_key: bool) -> None:
    settings = request.app.state.settings
    # Counting and adding happen under one lock, so parallel requests cannot pass the limit together.
    db.execute(text("SELECT pg_advisory_xact_lock(hashtext('voice-quota'))"))
    since = datetime.now(UTC) - timedelta(days=1)
    recent = select(func.count()).select_from(VoiceUse).where(VoiceUse.created_at > since)
    limits = [
        (VoiceUse.user_id == user.id, settings.voice_per_user_per_day, 0),
        (VoiceUse.workspace_id == user.workspace_id, settings.voice_per_workspace_per_day, 0),
    ]
    if uses_server_key:
        gone = erased_use(db, "voice", since)
        limits.append((VoiceUse.uses_server_key, settings.voice_in_total_per_day, gone))
    for where, limit, already in limits:
        if db.scalar(recent.where(where)) + already >= limit:
            raise HTTPException(429, "Today's voice limit is used up. You can still type.")
    db.add(
        VoiceUse(
            id=uuid.uuid4(),
            workspace_id=user.workspace_id,
            user_id=user.id,
            seconds=round(seconds),
            uses_server_key=uses_server_key,
        )
    )
    db.commit()


@router.post("/transcriptions", response_model=TranscriptOut)
def transcribe(
    request: Request,
    recording: Annotated[bytes, Body(media_type="audio/wav")],
    auth: Auth = Depends(creator),
    db: Session = Depends(get_db),
):
    user, app = auth.user, request.app.state
    app.limiter.check(f"voice:{user.id}", 6, 60)
    if request.headers.get("content-type") != "audio/wav":
        raise HTTPException(415, "Send the recording as WAV audio")
    teams = [team.name for team in allowed_teams(db, user)]
    if not teams:
        raise HTTPException(409, "You need to be in a team first")
    try:
        wav, seconds = clean_wav(recording)
    except BadAudio as problem:
        raise HTTPException(422, str(problem)) from None

    saved = db.get(WorkspaceKey, user.workspace_id)
    api_key = None
    if saved:
        try:
            api_key = app.vault.open(user.workspace_id, saved.encrypted)
        except Exception:
            raise HTTPException(
                409, "Your saved Groq key cannot be used. Remove it and add it again."
            ) from None
    _count_use(request, db, user, seconds, uses_server_key=api_key is None)

    started = time.monotonic()
    try:
        words = app.model.transcribe(wav, teams, api_key)
    except NotConfigured:
        raise HTTPException(503, "Voice is not set up yet: the server has no Groq key.") from None
    except ModelError:
        if api_key:
            message = "Your Groq key did not work just now. Check it on Connections."
            raise HTTPException(502, message) from None
        raise HTTPException(502, "Could not hear that just now. Try again, or type it.") from None
    log.info("transcribed seconds=%.1f ms=%d", seconds, (time.monotonic() - started) * 1000)
    words = " ".join(words.split())
    if not words:
        raise HTTPException(422, "I did not hear any words. Try again.")
    return TranscriptOut(text=words[:4000])
