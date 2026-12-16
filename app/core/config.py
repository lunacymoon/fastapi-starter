"""Application settings, loaded from environment variables (and an optional .env file)."""

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

Environment = Literal["local", "test", "staging", "production"]
LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]

# !!! DEVELOPMENT ONLY !!! This value is public (it is in the repository). It is
# accepted in local/test environments so the app runs out of the box, and rejected
# in staging/production, where SECRET_KEY must be set to a long random value.
DEV_SECRET_KEY = "dev-only-insecure-secret-key-do-not-use-in-production"
MIN_SECRET_KEY_LENGTH = 32
_STRICT_ENVIRONMENTS = ("staging", "production")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "fastapi-starter"
    environment: Environment = "local"
    log_level: LogLevel = "INFO"
    log_json: bool = Field(default=True, description="Emit structured JSON logs.")

    database_url: str = "sqlite+aiosqlite:///./dev.db"
    database_echo: bool = False
    database_pool_size: int = Field(default=5, ge=1)
    database_max_overflow: int = Field(default=10, ge=0)

    api_prefix: str = "/api/v1"

    # ---------------------------------------------------------------- auth
    secret_key: SecretStr = Field(
        default=SecretStr(DEV_SECRET_KEY),
        description="HMAC key for signing JWTs. Required (and >= 32 chars) in staging/production.",
    )
    jwt_issuer: str = "fastapi-starter"
    jwt_audience: str = "fastapi-starter-api"
    access_token_ttl_seconds: int = Field(default=15 * 60, ge=1)
    refresh_token_ttl_seconds: int = Field(default=14 * 24 * 3600, ge=1)

    # Argon2id cost parameters (defaults: RFC 9106 "low memory" profile, argon2-cffi's default).
    argon2_time_cost: int = Field(default=3, ge=1)
    argon2_memory_cost_kib: int = Field(default=64 * 1024, ge=8)
    argon2_parallelism: int = Field(default=4, ge=1)

    # Login brute-force protection (in-process; see README for multi-instance caveats).
    login_max_failures_per_account: int = Field(default=5, ge=1)
    login_max_failures_per_ip: int = Field(default=20, ge=1)
    login_failure_window_seconds: int = Field(default=15 * 60, ge=1)

    @model_validator(mode="after")
    def _require_real_secret_outside_dev(self) -> "Settings":
        if self.environment in _STRICT_ENVIRONMENTS:
            secret = self.secret_key.get_secret_value()
            if secret == DEV_SECRET_KEY or len(secret) < MIN_SECRET_KEY_LENGTH:
                raise ValueError(
                    f"SECRET_KEY must be set to a random value of at least "
                    f"{MIN_SECRET_KEY_LENGTH} characters when ENVIRONMENT={self.environment}"
                )
        return self

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")

    @property
    def uses_dev_secret_key(self) -> bool:
        return self.secret_key.get_secret_value() == DEV_SECRET_KEY


@lru_cache
def get_settings() -> Settings:
    """Return a cached Settings instance (one per process)."""
    return Settings()
