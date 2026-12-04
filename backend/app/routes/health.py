import logging
from typing import Literal

from fastapi import APIRouter, Request, Response, status
from psycopg import Error
from pydantic import BaseModel

from app.db import check_database, connection_failure

router = APIRouter(tags=["health"])
logger = logging.getLogger(__name__)


class HealthResponse(BaseModel):
    status: Literal["healthy", "unavailable"]


@router.get("/live", include_in_schema=False)
def liveness(response: Response) -> dict[str, str]:
    response.headers["Cache-Control"] = "no-store"
    return {"status": "alive"}


@router.get(
    "/health",
    response_model=HealthResponse,
    responses={503: {"model": HealthResponse, "description": "Database unavailable"}},
)
def get_health(request: Request, response: Response) -> HealthResponse:
    response.headers["Cache-Control"] = "no-store"

    try:
        check_database(request.app.state.settings)
    except Error as error:
        logger.warning("Database readiness check failed (%s)", connection_failure(error))
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return HealthResponse(status="unavailable")

    return HealthResponse(status="healthy")
