"""Cloudflare Turnstile. When no secret is set (local development only) the check is skipped."""

import logging

import httpx

from app.config import Settings

VERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
log = logging.getLogger("behest.security")


def verify_captcha(settings: Settings, token: str | None, ip: str) -> bool:
    if not settings.turnstile_secret_key:
        return True
    if not token:
        return False
    try:
        response = httpx.post(
            VERIFY_URL,
            data={"secret": settings.turnstile_secret_key, "response": token, "remoteip": ip},
            timeout=5,
        )
        response.raise_for_status()
        return response.json().get("success") is True
    except httpx.HTTPError, ValueError:
        log.warning("captcha_unreachable")
        return False  # fail closed
