"""Check proposals against the independent contract and reconcile executed evidence."""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from app.textsql.compiler import Compiled
from app.textsql.intent import Intent
from app.textsql.validation import CheckedQuery, QueryRejected, validate


@dataclass(frozen=True)
class Proof:
    compiled: Compiled
    checked: CheckedQuery
    proposed_match: bool


def prepare(compiled, proposal, row_limit):
    checked = validate(compiled.sql, row_limit=row_limit, cohort_join=compiled.cohort_join)
    if checked.columns != compiled.columns:
        raise QueryRejected('semantic_projection', 'The output columns did not match the verified intent.')
    try:
        # The model-facing validator has no access to the trusted join permission.
        candidate = validate(proposal, row_limit=row_limit) if proposal else None
    except QueryRejected:
        candidate = None
    return Proof(compiled, checked, candidate == checked)


def reconcile(intent: Intent, proof: Proof, result):
    if result.query != proof.checked or result.truncated:
        raise QueryRejected('semantic_result', 'The database result could not be reconciled with the complete verified query.')
    seen = set()
    group_size = len(intent.groups)
    if (not group_size and len(result.rows) != 1) or (intent.top and len(result.rows) > intent.top):
        raise QueryRejected('semantic_grain', 'The result did not match the verified reporting grain.')
    for row in result.rows:
        if len(row) != len(proof.compiled.columns) or row[:group_size] in seen:
            raise QueryRejected('semantic_grain', 'The returned dimensions were duplicated or incomplete.')
        seen.add(row[:group_size])
        for value, unit, name in zip(row, proof.compiled.units, proof.compiled.columns, strict=True):
            if unit is None:
                if (name == 'month_start' and (not isinstance(value, date) or isinstance(value, datetime))
                        or name != 'month_start' and not isinstance(value, str)):
                    raise QueryRejected('semantic_type', 'The result used an unexpected dimension type.')
            elif value is not None:
                if not (type(value) is int or isinstance(value, Decimal) and value.is_finite()):
                    raise QueryRejected('semantic_type', 'The result contained a non-exact numeric type.')
                if unit == 'count' and (value < 0 or Decimal(value) % 1 != 0):
                    raise QueryRejected('semantic_count', 'A count was negative or fractional.')
    if intent.rank_by:
        index = proof.compiled.columns.index(intent.rank_by)
        values = [row[index] for row in result.rows]
        present = [value for value in values if value is not None]
        if values != sorted(present, reverse=intent.descending) + [None] * (len(values) - len(present)):
            raise QueryRejected('semantic_order', 'The result did not follow the verified ranking order.')
    if intent.kind == 'share':
        values = [Decimal(row[-1]) for row in result.rows if row[-1] is not None]
        if any(value < 0 or value > 100 for value in values):
            raise QueryRejected('semantic_share', 'The calculated shares fell outside a valid percentage range.')
        if intent.groups and values:
            tolerance = (Decimal(10) ** -(intent.decimals or 0)) * Decimal(len(values)) / 2
            if abs(sum(values) - 100) > tolerance:
                raise QueryRejected('semantic_share', 'The displayed shares did not reconcile to the full denominator.')
