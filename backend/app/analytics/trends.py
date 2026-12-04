from calendar import monthrange
from datetime import date, timedelta

from sqlalchemy import Connection

from app.analytics.calculations import MISSING_COVERAGE, Aggregate, Observation, observed, trend_point
from app.analytics.queries import Group, SourceCoverage, recorded_buckets, sales_query
from app.analytics.schemas import DateRange, Filters, Grain, QueryProvenance, TrendOptions, TrendPoint

MAX_BUCKETS = 400
DAY = timedelta(days=1)


class TrendLimitError(ValueError):
    """Requested data would exceed the trend result limit."""


def bucket_start(day: date, grain: Grain) -> date:
    if grain == "month":
        return day.replace(day=1)
    if grain == "week":
        return day - timedelta(days=day.weekday())
    return day


def bucket_end(start: date, grain: Grain) -> date:
    if grain == "month":
        return start.replace(day=monthrange(start.year, start.month)[1])
    if grain == "week":
        return date.fromordinal(min(start.toordinal() + 6, date.max.toordinal()))
    return start


def calendar_buckets(period: DateRange, grain: Grain) -> list[tuple[date, DateRange, bool]]:
    result = []
    start = bucket_start(period.start_date, grain)
    while True:
        end = bucket_end(start, grain)
        observed_start, observed_end = max(start, period.start_date), min(end, period.end_date)
        observed_period = DateRange(start_date=observed_start, end_date=observed_end)
        result.append((start, observed_period, start == observed_start and end == observed_end))
        if len(result) > MAX_BUCKETS:
            raise TrendLimitError(f"Trends support at most {MAX_BUCKETS} output buckets. Choose a coarser grain or a shorter range.")
        if end >= period.end_date:
            return result
        start = end + DAY


def load_trends(
    connection: Connection, source: SourceCoverage, period: DateRange, filters: Filters, options: TrendOptions,
    current_data: tuple[dict[date, Group], QueryProvenance] | None = None,
) -> tuple[list[TrendPoint], list[QueryProvenance]]:
    output_buckets = calendar_buckets(period, options.grain)
    first_bucket = output_buckets[0][0]
    history_start = first_bucket
    for _ in range(options.lookback):
        if history_start == date.min:
            break
        history_start = bucket_start(history_start - DAY, options.grain)

    queries = []
    history = []
    empty = Aggregate()

    def load(window, buckets, grouped=None):
        groups, query = grouped if grouped is not None else sales_query(connection, window, filters, options.grain, options.metric)
        recorded, coverage_query = recorded_buckets(connection, window, options.grain)
        queries.extend((query, coverage_query))
        for start, observed_period, complete in buckets:
            aggregate = groups[start].aggregate if start in groups else empty
            if start in recorded:
                # Later order dates must never make this bucket eligible retrospectively.
                coverage = "partial" if source.first_order_date > observed_period.start_date else "covered"
            else:
                coverage = source.for_period(observed_period)
                if coverage not in MISSING_COVERAGE:
                    coverage = "no_bucket_orders"
            yield Observation(observed_period, coverage, complete, observed(aggregate, options.metric, coverage))

    if history_start < first_bucket:
        history_period = DateRange(start_date=history_start, end_date=first_bucket - DAY)
        history.extend(load(history_period, calendar_buckets(history_period, options.grain)))

    points = []
    for observation in load(period, output_buckets, current_data):
        points.append(trend_point(observation, history, options))
        history.append(observation)
    return points, queries
