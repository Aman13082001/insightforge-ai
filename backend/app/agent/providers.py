import json
import re
from dataclasses import dataclass
from typing import Protocol

import httpx2

from app.agent.config import AgentSettings
from app.agent.quota import ProviderQuota


class ProviderError(Exception):
    def __init__(self, message: str, code: str = "provider_failure", status: int = 502, retry_after: int | None = None):
        super().__init__(message)
        self.code, self.status = code, status
        self.retry_after = retry_after


@dataclass(frozen=True)
class ToolCall:
    name: str
    arguments: str
    id: str | None = None
    signature: dict | None = None


@dataclass(frozen=True)
class Turn:
    calls: tuple[ToolCall, ...] = ()
    content: str = ""
    input_tokens: int | None = None
    output_tokens: int | None = None


class Provider(Protocol):
    async def next(self, messages: list[dict], tools: list[dict], max_output: int) -> Turn: ...


class CompatibleProvider:
    """Transport shared by the hosted Chat Completions providers."""

    def __init__(self, config: AgentSettings, transport=None):
        self.config = config
        self.quota = ProviderQuota(config) if config.provider_quota_enabled else None
        self.client = httpx2.AsyncClient(timeout=config.provider_timeout_seconds, follow_redirects=False,
                                         trust_env=False, transport=transport)

    async def close(self) -> None:
        await self.client.aclose()

    async def next(self, messages: list[dict], tools: list[dict], max_output: int) -> Turn:
        if self.config.provider == "groq":
            tools = [{**tool, "function": {**tool["function"], "parameters": compact_schema(tool["function"]["parameters"])}}
                     for tool in tools]
        return await self.post(messages, max_output, tools=tools)

    async def select(self, messages: list[dict], schema: dict, max_output: int) -> Turn:
        # JSON object mode is portable across more tool-capable models than strict schema mode.
        messages = [*messages, {"role": "user", "content": "Return JSON with this schema: " + json.dumps(schema)}]
        return await self.post(messages, max_output, response_format={"type": "json_object"})

    async def post(self, messages: list[dict], max_output: int, **options) -> Turn:
        endpoint = self.config.provider_url()
        if not endpoint or not self.config.model or not self.config.api_key:
            raise ProviderError("The selected cloud provider configuration is incomplete.")
        headers = {"Authorization": f"Bearer {self.config.api_key.get_secret_value()}"}
        body = {"model": self.config.model, "messages": messages, "stream": False,
                self.config.token_parameter: max_output, **options}
        if self.config.provider == "groq" and self.config.model in {"openai/gpt-oss-20b", "openai/gpt-oss-120b"}:
            body["reasoning_effort"] = "low"
            if "tools" in body:
                body["parallel_tool_calls"] = False
        reservation = None
        if self.quota:
            size = len(json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
            reservation, wait = self.quota.reserve((size + 2) // 3 + max_output)
            if reservation is None:
                raise ProviderError("AI assistance reached its demo quota. Try verified analysis or wait before retrying.",
                                    "provider_rate_limit", 429, wait)
        try:
            async with self.client.stream("POST", endpoint, json=body, headers=headers) as response:
                if response.status_code == 429:
                    header = response.headers.get("retry-after", "")
                    wait = max(1, min(86400, int(header))) if header.isdecimal() and len(header) <= 6 else 60
                    if self.quota:
                        self.quota.pause(wait)
                    raise ProviderError("The cloud provider reached its quota. Try verified analysis or wait before retrying.",
                                        "provider_rate_limit", 429, wait)
                if response.status_code in {401, 403}:
                    raise ProviderError("The cloud provider denied access. Check the configured key and model.", "provider_auth")
                if not response.is_success:
                    raise ProviderError("The cloud provider could not complete the request. Check its availability and model settings.")
                contents = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(contents) + len(chunk) > 262144:
                        raise ProviderError("The provider exceeded the response size limit.")
                    contents.extend(chunk)
            turn = parse_response(json.loads(contents))
            if reservation is not None and turn.input_tokens is not None and turn.output_tokens is not None:
                # Keep the conservative reservation for in-flight or unreported turns.
                reservation.tokens = max(1, turn.input_tokens + turn.output_tokens)
            return turn
        except httpx2.TimeoutException:
            raise TimeoutError("The provider timed out.") from None
        except httpx2.HTTPError:
            raise ProviderError("The configured cloud provider could not be reached.") from None
        except (ValueError, KeyError, IndexError, AttributeError, TypeError, RecursionError):
            raise ProviderError("The provider returned an invalid tool-calling response.") from None


def compact_schema(schema: dict) -> dict:
    alternatives = schema.get("anyOf", [])
    if len(alternatives) == 2 and {"type": "null"} in alternatives:
        return compact_schema(next(item for item in alternatives if item != {"type": "null"}))
    return {
        key: ({name: compact_schema(value) for name, value in item.items()} if key == "properties" else item)
        for key, item in schema.items() if key not in {"minLength", "maxLength"}
    }


def parse_response(payload: dict) -> Turn:
    message = payload["choices"][0]["message"]
    calls = message.get("tool_calls") or []
    if not isinstance(calls, list) or len(calls) > 12:
        raise ValueError("Invalid provider tool call list")
    usage = payload.get("usage") or {}
    content = message.get("content") or ""
    if not isinstance(content, str):
        raise ValueError("Invalid provider content")

    def call_data(item: dict) -> ToolCall:
        function = item.get("function") or {}
        name, args = function["name"], function["arguments"]
        if not isinstance(name, str) or not isinstance(args, str):
            raise ValueError("Invalid provider tool call")
        callback_id = item.get("id")
        if not isinstance(callback_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", callback_id):
            callback_id = None
        google = (item.get("extra_content") or {}).get("google") or {}
        signature = google.get("thought_signature")
        # Some Gemini models require the opaque tool signature on subsequent turns.
        extras = {"google": {"thought_signature": signature}} if isinstance(signature, str) and len(signature) <= 16384 else None
        return ToolCall(name, args, callback_id, extras)

    def count(key: str) -> int | None:
        value = usage.get(key)
        return value if type(value) is int and value >= 0 else None

    return Turn(tuple(map(call_data, calls)), content, count("prompt_tokens"), count("completion_tokens"))
