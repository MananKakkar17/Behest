"""Settings, read from environment variables (and `.env` in development)."""

from functools import lru_cache
from typing import Literal

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    env: Literal["development", "test", "production"] = "development"
    # The app connects as a role that cannot change the schema or edit the audit log.
    database_url: str = "postgresql+psycopg://behest_app:behest_dev@127.0.0.1:54329/behest"
    app_origin: str = "http://localhost:5173"
    cookie_secure: bool = True
    # How many proxies sit in front of the API. 0 means "use the connecting address".
    trusted_proxy_hops: int = 0
    turnstile_site_key: str = ""
    turnstile_secret_key: str = ""

    @property
    def is_production(self) -> bool:
        return self.env == "production"

    @property
    def session_cookie(self) -> str:
        # The __Host- prefix makes browsers refuse the cookie unless it is Secure and host-only.
        return "__Host-behest_session" if self.cookie_secure else "behest_session"

    @model_validator(mode="after")
    def refuse_unsafe_production(self) -> Settings:
        """Fail at start-up instead of running a weakened production server."""
        if not self.is_production:
            return self
        problems = []
        if not self.app_origin.startswith("https://"):
            problems.append("APP_ORIGIN must use https")
        if not self.cookie_secure:
            problems.append("COOKIE_SECURE must be true")
        if not (self.turnstile_site_key and self.turnstile_secret_key):
            problems.append("Turnstile keys are required")
        if not any(f"sslmode={m}" in self.database_url for m in ("require", "verify-ca", "verify-full")):
            problems.append("DATABASE_URL must set sslmode=require or stricter")
        if problems:
            raise ValueError("Unsafe production settings: " + "; ".join(problems))
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
