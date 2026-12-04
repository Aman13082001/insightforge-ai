import logging
from contextlib import contextmanager
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.analytics.queries import analytics_options
from app.analytics.schemas import (
    AnalyticsOptions, BreakdownQuery, BreakdownResponse, CompareRequest, ComparisonPeriods, ComparisonResponse, InvestigateRequest,
    InvestigationResponse, KpiQuery, KpiResponse, Periods, TrendQuery, TrendsResponse,
)
from app.analytics.service import Analytics
from app.analytics.trends import TrendLimitError

router = APIRouter(prefix="/analytics", tags=["analytics"])
logger = logging.getLogger(__name__)


@contextmanager
def read_analytics(request: Request):
    try:
        with request.app.state.analytics_engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
            with connection.begin():
                connection.execute(text("SET TRANSACTION READ ONLY"))
                connection.execute(text("SET LOCAL statement_timeout = '8s'"))
                yield Analytics(connection)
    except TrendLimitError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None
    except SQLAlchemyError as error:
        code = getattr(getattr(error, "orig", None), "sqlstate", None)
        logger.warning("Analytics query failed (SQLSTATE %s)", code)
        if code == "57014":
            raise HTTPException(status_code=504, detail="Analytics query exceeded its time limit") from None
        if code == "42P01":
            raise HTTPException(status_code=503, detail="Retail schema unavailable. Apply the database migrations.") from None
        raise HTTPException(status_code=503, detail="Analytics database temporarily unavailable",
                            headers={"Retry-After": "10"}) from None


@router.get("/options")
def options(request: Request) -> AnalyticsOptions:
    with read_analytics(request) as analytics:
        return analytics_options(analytics.connection, analytics.source)


@router.get("/kpis")
def kpis(query: Annotated[KpiQuery, Query()], request: Request) -> KpiResponse:
    with read_analytics(request) as analytics:
        return analytics.kpis(query.period(), query.filters())


@router.get("/trends")
def trends(query: Annotated[TrendQuery, Query()], request: Request) -> TrendsResponse:
    with read_analytics(request) as analytics:
        return analytics.trends(query.period(), query.filters(), query.options())


@router.get("/breakdown")
def breakdown(query: Annotated[BreakdownQuery, Query()], request: Request) -> BreakdownResponse:
    periods = Periods(current=query.period(), previous=query.previous_period())
    with read_analytics(request) as analytics:
        return analytics.breakdown(periods, query.filters(), query.dimension, query.metric, query.limit)


@router.post("/compare")
def compare(payload: CompareRequest, request: Request) -> ComparisonResponse:
    with read_analytics(request) as analytics:
        return analytics.compare(ComparisonPeriods(current=payload.current, previous=payload.previous), payload.filters)


@router.post("/investigate")
def investigate(payload: InvestigateRequest, request: Request) -> InvestigationResponse:
    with read_analytics(request) as analytics:
        return analytics.investigate(payload)
