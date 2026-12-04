from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

type ProviderName = Literal["disabled", "mock", "groq", "gemini", "openai"]

HOSTED_ENDPOINTS = {
    "groq": "https://api.groq.com/openai/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai",
    "openai": "https://api.openai.com/v1",
}


class AgentSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="AI_", env_file=".env", env_file_encoding="utf-8-sig",
        env_ignore_empty=True, extra="ignore", hide_input_in_errors=True,
    )

    provider: ProviderName = "disabled"
    endpoint: SecretStr | None = None
    model: str | None = Field(default=None, max_length=120)
    api_key: SecretStr | None = None
    database_url: SecretStr | None = None
    token_parameter: Literal["max_tokens", "max_completion_tokens"] = "max_tokens"
    timeout_seconds: float = Field(default=45, gt=0, le=90)
    provider_timeout_seconds: float = Field(default=20, gt=0, le=90)
    tool_timeout_seconds: float = Field(default=8, gt=0, le=20)
    max_tool_calls: int = Field(default=6, ge=1, le=12)
    max_tokens: int = Field(default=40000, ge=256, le=64000)
    requests_per_minute: int = Field(default=12, ge=1, le=120)
    max_concurrent: int = Field(default=4, ge=1, le=16)
    default_mode: Literal["auto", "verified"] = "auto"
    provider_quota_enabled: bool = False
    provider_rpm: int = Field(default=20, ge=1, le=30)
    provider_rpd: int = Field(default=400, ge=1, le=1000)
    provider_tpm: int = Field(default=6000, ge=100, le=8000)
    provider_tpd: int = Field(default=100000, ge=100, le=200000)
    sql_enabled: bool = False
    sql_reader_role: str = Field(default="insightforge_ai_reader", pattern=r"^[a-z][a-z0-9_]{0,62}$")
    sql_row_limit: int = Field(default=50, ge=10, le=100)

    def provider_url(self) -> str | None:
        raw = self.endpoint.get_secret_value() if self.endpoint else HOSTED_ENDPOINTS.get(self.provider, "")
        try:
            url = urlsplit(raw)
            if (not url.hostname or url.scheme != "https" or url.hostname in {"localhost", "127.0.0.1", "::1"}
                    or url.username or url.password or url.query or url.fragment or url.port == 0):
                return None
            base = raw.rstrip("/")
            return base + "/chat/completions"
        except ValueError:
            return None
