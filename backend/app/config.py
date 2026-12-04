from typing import Literal
from urllib.parse import urlsplit

from psycopg import ProgrammingError
from psycopg.conninfo import make_conninfo
from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8-sig",
        env_ignore_empty=True,
        extra="ignore",
        hide_input_in_errors=True,
    )

    app_env: Literal["development", "test", "production"] = "development"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    cors_allowed_origins: list[str] = Field(default_factory=list)
    public_demo: bool = False
    demo_analytics_requests_per_minute: int = Field(default=120, ge=1, le=600)
    demo_analytics_max_concurrent: int = Field(default=6, ge=1, le=12)
    demo_chat_requests_per_minute: int = Field(default=20, ge=1, le=60)
    db_pool_size: int = Field(default=4, ge=1, le=10)
    db_max_overflow: int = Field(default=2, ge=0, le=10)
    db_connect_timeout: int = Field(default=5, ge=2, le=15)
    database_url: SecretStr | None = None
    postgres_host: str = "127.0.0.1"
    postgres_port: int = Field(default=5432, ge=1, le=65535)
    postgres_db: str | None = None
    postgres_user: str | None = None
    postgres_password: SecretStr | None = None

    @model_validator(mode="after")
    def validate_database_settings(self) -> "Settings":
        if self.app_env == "production":
            for origin in self.cors_allowed_origins:
                try:
                    parsed = urlsplit(origin)
                    valid = (parsed.scheme == "https" and parsed.hostname and not parsed.username and not parsed.password
                             and not (parsed.path or parsed.query or parsed.fragment) and "*" not in origin
                             and origin == f"https://{parsed.netloc}")
                except ValueError:
                    valid = False
                if not valid:
                    raise ValueError("Production CORS origins must be exact HTTPS origins")
        if self.database_url:
            try:
                make_conninfo(self.database_url.get_secret_value())
            except ProgrammingError:
                raise ValueError("DATABASE_URL must be a valid PostgreSQL connection string") from None
        elif not (self.postgres_db and self.postgres_user and self.postgres_password):
            raise ValueError("Set DATABASE_URL or all of POSTGRES_DB, POSTGRES_USER and POSTGRES_PASSWORD")
        return self

    def connection_info(self) -> str:
        if self.database_url:
            return self.database_url.get_secret_value()
        return make_conninfo(
            host=self.postgres_host,
            port=self.postgres_port,
            dbname=self.postgres_db,
            user=self.postgres_user,
            password=self.postgres_password.get_secret_value() if self.postgres_password else None,
        )

