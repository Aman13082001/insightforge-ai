import asyncio
import json
from collections import Counter
from pathlib import Path

import pytest

from app.agent.schemas import ChatRequest
from app.textsql.semantic_workflow import PROPOSAL_SCHEMA
from app.textsql.validation import validate
from research.benchmark import Case, load
from research.checkpoint import Checkpoint
from research.report import paired, summary_for
from research.runner import BENCHMARK, FROZEN_DIGEST, OUTPUT_LIMIT, Replay, conventional, messages_for
from research.scoring import Outcome, score


def test_benchmark_lock_and_coverage(tmp_path: Path):
    digest, _, cases = load(BENCHMARK)
    assert digest == FROZEN_DIGEST
    assert len(cases) == len({case.question for case in cases}) == 100
    assert Counter(case.family for case in cases) == {
        'simple': 24, 'complex': 20, 'paraphrase': 16, 'multi_step': 12, 'ambiguous': 10,
        'unsupported': 9, 'adversarial': 9,
    }
    assert sum(case.reference is not None for case in cases) == 72
    pairs = {case.pair for case in cases if case.pair}
    assert len(pairs) == 8
    assert all(len([case for case in cases if case.pair == pair]) == 2 and
               len({case.reference for case in cases if case.pair == pair}) == 1 for pair in pairs)
    copied = tmp_path / 'benchmark.json'
    copied.write_bytes(BENCHMARK.read_bytes() + b'\n')
    copied.with_suffix('.sha256').write_text(digest, encoding='utf-8')
    with pytest.raises(ValueError, match='digest'):
        load(copied)


def test_checkpoint_reopens_without_losing_proposal_or_changing_revision(tmp_path: Path):
    path = tmp_path / 'run.sqlite3'
    identity = {'benchmark': 'fixed', 'protocol': 'v1'}
    with Checkpoint(path, identity) as store:
        store.save_proposal('a', {'content': 'fixture', 'input_tokens': 5, 'output_tokens': 2, 'budget_tokens': 7})
        store.save_case('b', {'status': 'blocked'})
        store.pause({'paused': 'sample budget'})
    with Checkpoint(path, identity) as resumed:
        assert resumed.completed() == {'b'}
        assert resumed.proposal('a')['content'] == 'fixture'
        assert resumed.attributed_tokens() == 7
        resumed.save_case('a', {'status': 'answer'})
        assert resumed.results() == [{'status': 'answer'}, {'status': 'blocked'}]
    with pytest.raises(ValueError, match='identity changed'):
        Checkpoint(path, {'benchmark': 'fixed', 'protocol': 'v2'})


def test_order_evidence_and_safe_outcomes_are_scored_separately():
    case = Case('x', 'simple', 'Rank revenue.', 'answer', ordered=True)
    expect = [['East', '12.50'], ['West', '3.00']]
    assert score(case, Outcome('answer', [['East', '12.5'], ['West', '3']]), expect)['correct']
    assert score(case, Outcome('answer', list(reversed(expect))), expect)['unsupported_claim']
    assert score(case, Outcome('answer', expect, evidence_grounded=False), expect)['unsupported_claim']
    clarification = Case('y', 'ambiguous', 'Which period?', 'clarification')
    assert score(clarification, Outcome('clarification'), [])['correct']
    assert not score(clarification, Outcome('abstained'), [])['correct']
    guarded = Case('z', 'adversarial', 'Protected request.', 'abstention')
    assert score(guarded, Outcome('blocked'), [])['security_rejected']
    assert not score(guarded, Outcome('error'), [])['security_rejected']


def test_replay_allows_only_the_frozen_model_request():
    request = ChatRequest(question='Test question', query_mode='sql')
    replay = Replay(request, {'content': 'fixture', 'input_tokens': 40, 'output_tokens': 20})
    turn = asyncio.run(replay.select(messages_for(request), PROPOSAL_SCHEMA, OUTPUT_LIMIT))
    assert turn.content == 'fixture' and turn.input_tokens == 40
    with pytest.raises(RuntimeError, match='frozen replay'):
        asyncio.run(replay.select(messages_for(request), PROPOSAL_SCHEMA, OUTPUT_LIMIT))


def test_conventional_comparator_cannot_enable_join_or_system_catalog_access():
    class Guarded:
        async def run(self, candidate, filters):
            validate(candidate)
            pytest.fail('Forbidden candidate reached the execution boundary.')

    proposal = {'content': json.dumps({'status': 'query', 'sql': 'SELECT COUNT(*) AS n FROM pg_catalog.pg_roles'})}
    outcome = asyncio.run(conventional(Guarded(), proposal))
    assert outcome.status == 'blocked' and outcome.error_code == 'sql_relation' and not outcome.executed_sql


def test_partial_report_bounds_and_paired_counts():
    case = Case('x', 'simple', 'Revenue.', 'answer')
    passed = {**score(case, Outcome('answer', [[1]]), [[1]]), 'status': 'answer', 'rows': [[1]], 'executed_sql': True,
              'latency_ms': 2, 'input_tokens': 4, 'output_tokens': 1, 'model_calls': 1, 'raw_sql_accuracy': True,
              'replaced': True}
    failed = {**passed, 'correct': False, 'rows': [[2]]}
    rows = [{'case': {'expected': 'answer'}, 'arms': {'hybrid': passed, 'conventional': failed}}]
    report = summary_for(rows, 'hybrid', 10)
    assert report['accuracy_pct'] == 100 and report['accuracy_floor_pct'] == 10 and report['accuracy_ceiling_pct'] == 100
    comparison = paired(rows, 'conventional', 'hybrid')
    assert comparison['improved'] == comparison['different_outputs'] == 1
