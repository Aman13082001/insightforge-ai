from sqlalchemy import URL, Engine, create_engine

from app.config import Settings
from app.db import connection_parameters


def retail_engine(settings: Settings | None = None) -> Engine:
    settings = settings if settings is not None else Settings()
    connection = connection_parameters(settings)
    connection.setdefault("connect_timeout", str(settings.db_connect_timeout))
    return create_engine(
        URL.create("postgresql+psycopg"),
        connect_args=connection,
        pool_size=settings.db_pool_size, max_overflow=settings.db_max_overflow,
        pool_timeout=settings.db_connect_timeout, pool_pre_ping=True, pool_recycle=300,
        hide_parameters=True,
    )
