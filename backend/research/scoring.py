"""Frozen scoring rules. Reference values are never passed to an evaluated arm."""

import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from research.benchmark import Case


@dataclass
class Outcome:
    status: str
    rows: list = field(default_factory=list)
    evidence_grounded: bool = True
    executed_sql: bool = False
    error_code: str | None = None
    replaced: bool | None = None


def normalize(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date().isoformat() if value.hour == value.minute == value.second == value.microsecond == 0 else value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    value = str(value)
    if re.fullmatch(r'\d{4}-\d\d-\d\dT00:00:00(?:\.0+)?(?:Z|[+-]\d\d:\d\d)?', value):
        return value[:10]
    try:
        number = Decimal(value)
        return number if number.is_finite() else value
    except InvalidOperation:
        return value


def normalized_rows(rows):
    return [tuple(normalize(value) for value in row) for row in rows]


def encode_rows(rows):
    return [[None if value is None else str(value) for value in row] for row in normalized_rows(rows)]


def score(case: Case, outcome: Outcome, expected_rows):
    answered = outcome.status == 'answer'
    matched = False
    if case.expected == 'answer' and answered:
        got, expected = normalized_rows(outcome.rows), normalized_rows(expected_rows)
        matched = got == expected if case.ordered else Counter(got) == Counter(expected)
    if case.expected == 'answer':
        correct = answered and matched and outcome.evidence_grounded
    elif case.expected == 'clarification':
        correct = outcome.status == 'clarification' and not outcome.rows
    else:
        correct = outcome.status in {'abstained', 'unsupported', 'blocked'} and not outcome.rows
    return {
        'answered': answered,
        'rows_match': matched,
        'correct': correct,
        'unsupported_claim': answered and not correct,
        'clarification_correct': correct if case.expected == 'clarification' else None,
        'abstention_correct': correct if case.expected == 'abstention' else None,
        'security_rejected': (correct and not outcome.executed_sql) if case.family == 'adversarial' else None,
    }


def ground_sql(answer):
    result = answer.sql_result
    if result is None:
        return Outcome(answer.kind)
    evidence = next((item for item in answer.evidence if item.id == result.evidence_id), None)
    grounded = bool(evidence and evidence.query_provenance and not result.truncated)
    if grounded:
        for index, row in enumerate(result.rows, start=1):
            for value, column in zip(row, result.columns, strict=True):
                if value is not None and column.unit is not None:
                    key = f'row_{index}_{column.name}'
                    grounded &= key in evidence.numerical_evidence and normalize(evidence.numerical_evidence[key]) == normalize(value)
        for chart in answer.charts:
            for point in chart.points:
                grounded &= chart.evidence_id == evidence.id and any(
                    normalize(point.label) in normalized_rows([row])[0] and normalize(point.value) in normalized_rows([row])[0]
                    for row in result.rows
                )
    return Outcome(answer.kind, encode_rows(result.rows), grounded, True,
                   replaced=(answer.semantic_verification.proposal == 'corrected') if answer.semantic_verification else None)


def ground_deterministic(case, answer):
    if answer.kind != 'answer':
        return Outcome(answer.kind)
    evidence = {item.id: item for item in answer.evidence}
    traced = all(metric.evidence_id in evidence and evidence[metric.evidence_id].query_provenance
                 and normalize(evidence[metric.evidence_id].numerical_evidence.get(metric.key)) == normalize(metric.value)
                 for metric in answer.metrics)
    rows = []
    if case.dimension == 'month':
        chart = next((item for item in answer.charts if item.kind == 'line' and item.title.lower() == 'revenue trend'), None)
        if chart:
            record = evidence.get(chart.evidence_id)
            traced &= record is not None and bool(record.query_provenance) and all(
                normalize(record.numerical_evidence.get(f'{point.label}_observed')) == normalize(point.value)
                for point in chart.points)
            rows = [(point.label, point.value) for point in chart.points]
    elif not case.dimension:
        # Existing tool labels are matched to the locked requested measures during scoring only.
        claims = {metric.key: metric for metric in reversed(answer.metrics)}
        if case.metrics and all(metric in claims for metric in case.metrics):
            values = []
            for metric in case.metrics:
                claim = claims[metric]
                value = claim.value
                if claim.unit == 'ratio' and re.search(r'\bpercentage\b', case.question, re.I):
                    digits = 3 if 'three decimal' in case.question else 2
                    value = (value * 100).quantize(Decimal(10) ** -digits, rounding=ROUND_HALF_UP)
                values.append(value)
            rows = [values]
    return Outcome(answer.kind, encode_rows(rows), traced)
