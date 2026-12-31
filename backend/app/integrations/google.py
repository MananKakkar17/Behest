"""Google Calendar. The business signs in with its own Google Cloud client."""

from datetime import date, timedelta
from urllib.parse import urlencode

import httpx

from app.config import Settings
from app.integrations import Rejected, as_dict, send

SCOPE = "https://www.googleapis.com/auth/calendar.events"  # events only, the smallest that works
EXPIRED = "The Google sign-in has expired. Connect Google Calendar again."


def authorisation_url(
    settings: Settings, client_id: str, redirect_uri: str, state: str, challenge: str
) -> str:
    query = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": SCOPE,
        "access_type": "offline",
        "prompt": "consent",  # so that Google sends a refresh token every time
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    return f"{settings.google_auth_url}?{urlencode(query)}"


def _token(client: httpx.Client, settings: Settings, data: dict) -> dict:
    response = send(client, "POST", settings.google_token_url, "Google", data=data)
    body = as_dict(response, "Google")
    if response.status_code == 200:
        return body
    error = body.get("error")
    if error == "invalid_grant":
        raise Rejected(EXPIRED)
    if error == "invalid_client":
        raise Rejected("Google refused the client ID or secret.")
    raise Rejected("Google refused the sign-in.")


def exchange(client, settings, credentials: dict, code: str, redirect_uri: str, verifier: str) -> str:
    """Trades the one-time code for a refresh token."""
    body = _token(
        client,
        settings,
        {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "code_verifier": verifier,
            "client_id": credentials["client_id"],
            "client_secret": credentials["client_secret"],
        },
    )
    refresh = body.get("refresh_token")
    if not refresh or SCOPE not in str(body.get("scope", "")).split():
        raise Rejected("Google did not give calendar access. Connect again and allow it.")
    return str(refresh)


def access_token(client: httpx.Client, settings: Settings, credentials: dict) -> str:
    body = _token(
        client,
        settings,
        {
            "grant_type": "refresh_token",
            "refresh_token": credentials["refresh_token"],
            "client_id": credentials["client_id"],
            "client_secret": credentials["client_secret"],
        },
    )
    return str(body.get("access_token", ""))


def insert_event(client, settings, token: str, event_id: str, summary: str, day: date) -> str:
    """An all-day event. The id comes from our follow-up, so a retry cannot make a second one."""
    event = {
        "id": event_id,
        "summary": summary,
        "start": {"date": day.isoformat()},
        "end": {"date": (day + timedelta(1)).isoformat()},  # Google's end date is not included
    }
    response = send(
        client,
        "POST",
        f"{settings.google_api_url}/calendars/primary/events",
        "Google Calendar",
        headers={"Authorization": f"Bearer {token}"},
        json=event,
    )
    if response.status_code == 409:  # it is already there
        return ""
    if response.status_code == 401:
        raise Rejected(EXPIRED)
    if response.status_code >= 300:
        raise Rejected("Google Calendar did not accept the event.")
    return str(as_dict(response, "Google Calendar").get("htmlLink") or "")


def delete_event(client, settings, token: str, event_id: str) -> None:
    response = send(
        client,
        "DELETE",
        f"{settings.google_api_url}/calendars/primary/events/{event_id}",
        "Google Calendar",
        headers={"Authorization": f"Bearer {token}"},
    )
    if response.status_code in (404, 410):  # already gone
        return
    if response.status_code == 401:
        raise Rejected(EXPIRED)
    if response.status_code >= 300:
        raise Rejected("Google Calendar did not remove the event.")


def revoke(client: httpx.Client, settings: Settings, refresh_token: str) -> None:
    send(client, "POST", settings.google_revoke_url, "Google", data={"token": refresh_token})
