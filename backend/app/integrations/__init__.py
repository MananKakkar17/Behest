"""Talking to the outside services a business connects.

Every address is fixed by the server's settings, never by a user, so nobody can make Behest call a
machine of their choosing. Failures are sorted by what is safe to do next.
"""

import httpx

TIMEOUT = 10


class IntegrationError(Exception):
    """The message is written for the person using the app. It never holds a token."""


class Rejected(IntegrationError):
    """It will keep failing until someone changes something."""


class Busy(IntegrationError):
    """Nothing was done. Safe to try again later."""

    def __init__(self, message: str, retry_after: int = 0) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class Unsure(IntegrationError):
    """The request may or may not have been carried out."""


def send(client: httpx.Client, method: str, url: str, what: str, **options) -> httpx.Response:
    try:
        response = client.request(method, url, timeout=TIMEOUT, **options)
    except httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout:
        raise Busy(f"Could not reach {what}.") from None
    except httpx.HTTPError:
        raise Unsure(f"{what} did not answer.") from None
    if response.status_code in (429, 529):
        wait = response.headers.get("retry-after", "")
        raise Busy(f"{what} asked us to slow down.", int(wait) if wait.isdigit() else 0)
    if response.status_code >= 500:
        raise Unsure(f"{what} had a problem.")
    return response


def as_dict(response: httpx.Response, what: str) -> dict:
    try:
        data = response.json()
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raise Unsure(f"{what} sent an answer we could not read.")
    return data
