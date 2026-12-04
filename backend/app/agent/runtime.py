from collections import OrderedDict, deque
from time import monotonic

from psycopg.conninfo import conninfo_to_dict
from pydantic import ValidationError
from sqlalchemy import Engine

from app.agent.config import AgentSettings
from app.agent.mock import MockProvider
from app.agent.providers import CompatibleProvider
from app.agent.runner import Agent, AgentError
from app.agent.schemas import AgentStatus, ChatRequest
from app.agent.tools import ToolExecutor
from app.config import Settings
from app.retail.database import retail_engine
from app.textsql.execution import SqlExecutor
from app.textsql.semantic_workflow import VerifiedTextToSql


class ChatLimits:
    def __init__(self, requests_per_minute: int, max_concurrent: int, global_rate: int | None = None):
        self.requests_per_minute = requests_per_minute
        self.max_concurrent = max_concurrent
        self.global_rate = global_rate
        self.accepted: deque[float] = deque()
        self.clients: OrderedDict[str, deque[float]] = OrderedDict()
        self.active = 0

    def allow(self, address: str) -> bool:
        now = monotonic()
        if self.global_rate is not None:
            while self.accepted and self.accepted[0] <= now - 60:
                self.accepted.popleft()
            if len(self.accepted) >= self.global_rate:
                return False
        while self.clients and next(iter(self.clients.values()))[-1] <= now - 60:
            self.clients.popitem(last=False)
        if self.active >= self.max_concurrent:
            return False
        if address not in self.clients and len(self.clients) >= 1024:
            return False
        stamps = self.clients.setdefault(address, deque())
        while stamps and stamps[0] <= now - 60:
            stamps.popleft()
        if len(stamps) >= self.requests_per_minute:
            return False
        stamps.append(now)
        if self.global_rate is not None:
            self.accepted.append(now)
        self.clients.move_to_end(address)
        self.active += 1
        return True

    def release(self) -> None:
        self.active -= 1


class AgentRuntime:
    def __init__(self, config: AgentSettings, fallback: Engine, settings: Settings | None = None):
        self.agent: Agent | None = None
        self.verified_agent: Agent | None = None
        self.executor: ToolExecutor | None = None
        self.reader: Engine | None = None
        self.cloud: CompatibleProvider | None = None
        public_rate = settings.demo_chat_requests_per_minute if settings and settings.public_demo else None
        self.limits = ChatLimits(config.requests_per_minute, config.max_concurrent, public_rate)
        self.status = AgentStatus(provider=config.provider, state="disabled", database_access="unavailable",
                                  default_mode=config.default_mode)
        public_production = settings and settings.public_demo and settings.app_env == "production"
        if public_production and conninfo_to_dict(settings.connection_info()).get("user") != config.sql_reader_role:
            raise ValueError("Public production DATABASE_URL must use the dedicated PostgreSQL reader.")
        if config.provider == "disabled" and not (config.sql_enabled and config.database_url):
            return

        if config.database_url:
            try:
                pool = ({"db_pool_size": settings.db_pool_size, "db_max_overflow": settings.db_max_overflow,
                         "db_connect_timeout": settings.db_connect_timeout} if settings else {})
                reader_settings = Settings(database_url=config.database_url, _env_file=None, **pool)
                if public_production and conninfo_to_dict(reader_settings.connection_info()).get("user") != config.sql_reader_role:
                    raise ValueError("Public production AI_DATABASE_URL must use the dedicated PostgreSQL reader.")
                self.reader = retail_engine(reader_settings)
            except ValidationError:
                self.status.state = "misconfigured"
                return
        hosted = config.provider not in {"disabled", "mock"}
        self.status.database_access = "dedicated_reader" if self.reader else "read_only_transaction"
        self.executor = ToolExecutor(self.reader or fallback, config.tool_timeout_seconds, config.max_concurrent)
        sql_engine = None
        if config.sql_enabled and self.reader:
            sql_engine = SqlExecutor(self.reader, self.executor.pool, config.sql_reader_role, config.sql_row_limit)
            verified_config = config.model_copy(update={"provider": "disabled"})
            workflow = VerifiedTextToSql(verified_config, None, sql_engine)
            self.verified_agent = Agent(verified_config, MockProvider(), self.executor, workflow)
            self.status.verified = True

        if config.provider == "disabled":
            return
        if hosted:
            if not (config.model and config.api_key and config.provider_url()):
                self.status.state = "misconfigured"
                return
            self.cloud = CompatibleProvider(config)
        provider = self.cloud or MockProvider()
        sql_workflow = None
        if config.provider == "groq" and self.cloud and sql_engine:
            sql_workflow = VerifiedTextToSql(config, self.cloud, sql_engine)
            self.status.text_to_sql = True
        self.agent = Agent(config, provider, self.executor, sql_workflow)
        self.status.state = "ready" if config.provider == "mock" else "configured"

    def uses_verified(self, request: ChatRequest) -> bool:
        return request.query_mode == "verified" or (request.query_mode == "auto" and self.status.default_mode == "verified")

    def available(self, request: ChatRequest) -> bool:
        return (self.verified_agent if self.uses_verified(request) else self.agent) is not None

    async def run(self, request: ChatRequest, emit=lambda _: None):
        if self.uses_verified(request) and self.verified_agent:
            return await self.verified_agent.run(request.model_copy(update={"query_mode": "sql"}), emit)
        if self.agent and not self.uses_verified(request):
            if request.query_mode == "assisted":
                request = request.model_copy(update={"query_mode": "auto"})
            return await self.agent.run(request, emit)
        raise AgentError("analysis_unavailable", "This analysis mode is temporarily unavailable.", 503)

    async def close(self) -> None:
        if self.cloud:
            await self.cloud.close()
        if self.executor:
            self.executor.close()
        if self.reader:
            self.reader.dispose()
