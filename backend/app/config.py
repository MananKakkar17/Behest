"""Settings, read from environment variables (and `.env` in development)."""

from functools import lru_cache
from typing import Literal

from pydantic import SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.security.vault import parse_keys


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
    # The server's own Groq key. A workspace may add its own instead.
    groq_api_key: SecretStr = SecretStr("")
    groq_base_url: str = "https://api.groq.com/openai/v1"
    groq_model: str = "openai/gpt-oss-120b"
    groq_fallback_model: str = "openai/gpt-oss-20b"
    groq_speech_model: str = "whisper-large-v3-turbo"
    groq_speech_fallback_model: str = "whisper-large-v3"
    # The services a business can connect. Fixed here, never taken from a user; tests point them
    # at stand-ins.
    notion_base_url: str = "https://api.notion.com"
    slack_base_url: str = "https://slack.com/api"
    google_auth_url: str = "https://accounts.google.com/o/oauth2/v2/auth"
    google_token_url: str = "https://oauth2.googleapis.com/token"  # noqa: S105  # nosec B105 - an address
    google_revoke_url: str = "https://oauth2.googleapis.com/revoke"
    google_api_url: str = "https://www.googleapis.com/calendar/v3"
    run_worker: bool = True  # sends queued work; tests run it by hand
    # Encrypts the keys businesses give us: 32 random bytes, base64. Required in production.
    secrets_key: SecretStr = SecretStr("")
    # The free tier allows about 100 requests a day for each of the two models.
    commands_per_user_per_day: int = 30
    commands_per_workspace_per_day: int = 100
    commands_in_total_per_day: int = 200
    # Groq's free speech limit is much smaller than its text limit, so these are lower.
    voice_per_user_per_day: int = 20
    voice_per_workspace_per_day: int = 50
    voice_in_total_per_day: int = 90

    @property
    def is_production(self) -> bool:
        return self.env == "production"

    @property
    def session_cookie(self) -> str:
        # The __Host- prefix makes browsers refuse the cookie unless it is Secure and host-only.
        return "__Host-behest_session" if self.cookie_secure else "behest_session"

    @field_validator("secrets_key")
    @classmethod
    def usable(cls, value: SecretStr) -> SecretStr:
        parse_keys(value.get_secret_value())
        return value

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
        for name in (
            "groq_base_url",
            "notion_base_url",
            "slack_base_url",
            "google_auth_url",
            "google_token_url",
            "google_revoke_url",
            "google_api_url",
        ):
            if not getattr(self, name).startswith("https://"):
                problems.append(f"{name.upper()} must use https")
        if not self.secrets_key.get_secret_value():
            problems.append("SECRETS_KEY is required")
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
