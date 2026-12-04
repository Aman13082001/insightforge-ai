"""Run the five paired research arms against a frozen, read-only benchmark."""

import argparse
import asyncio
import hashlib
import json
import logging
from collections import deque
from dataclasses import asdict
from pathlib import Path
from time import monotonic, perf_counter, time

from sqlalchemy import text

from app.agent.config import AgentSettings
from app.agent.evaluation import EvaluationQuota
from app.agent.mock import MockProvider
from app.agent.providers import ProviderError, Turn
from app.agent.runner import Agent, AgentError
from app.agent.runtime import AgentRuntime
from app.agent.schemas import ChatRequest, RunUsage
from app.retail.database import retail_engine
from app.retail.pipeline import database_rows, fingerprint
from app.textsql.intent import Uncertain, interpret
from app.textsql.routing import NON_ANALYTICAL
from app.textsql.semantic_workflow import PROPOSAL_SCHEMA, SOLICIT, VerifiedTextToSql
from app.textsql.validation import QueryRejected
from app.textsql.workflow import SqlDecision
from research.benchmark import load
from research.checkpoint import Checkpoint
from research.scoring import Outcome, encode_rows, ground_deterministic, ground_sql, score

ROOT = Path(__file__).resolve().parents[2]
BENCHMARK = ROOT / 'evaluation' / 'phase8' / 'benchmark.json'
FROZEN_DIGEST = '5e82549f0f31b22d5d2176fa794905a5b03a7a7d21458d9fc5238393d04720e1'
DEFAULT_RUN = ROOT / '.phase8-artifacts' / 'phase8.sqlite3'
MODEL = 'openai/gpt-oss-20b'
ARMS = ('conventional', 'deterministic', 'hybrid', 'hybrid_no_llm', 'hybrid_no_verification')
OUTPUT_LIMIT = 700


def revision():
    digest = hashlib.sha256()
    for relative in ('backend/app/agent', 'backend/app/analytics', 'backend/app/textsql', 'backend/research'):
        for path in sorted((ROOT / relative).glob('*.py')):
            if path.name == 'report.py':
                continue
            digest.update(str(path.relative_to(ROOT).as_posix()).encode())
            digest.update(path.read_bytes())
    return digest.hexdigest()


class FreeTier(EvaluationQuota):
    def __init__(self, tpm, rpm):
        super().__init__(tpm)
        self.requests = deque()
        self.rpm = rpm
        self.reserved = 0

    async def before_request(self, request):
        while self.requests and monotonic() - self.requests[0] >= 61:
            self.requests.popleft()
        if len(self.requests) >= self.rpm:
            delay = max(0, self.requests[0] + 61 - monotonic())
            await asyncio.sleep(delay)
            self.wait_seconds += delay
            self.requests.popleft()
        await super().before_request(request)
        self.reserved = self.turns[-1][1]
        self.requests.append(monotonic())


def messages_for(request):
    return [{'role': 'system', 'content': SOLICIT}, {'role': 'user', 'content': json.dumps({
        'question': request.question, 'context': request.context.model_dump(mode='json', exclude_none=True),
    })}]


class Replay:
    def __init__(self, request, recorded):
        self.request = request
        self.recorded = recorded
        self.calls = 0

    async def select(self, messages, schema, max_output):
        if messages != messages_for(self.request) or schema != PROPOSAL_SCHEMA or max_output != OUTPUT_LIMIT or self.calls:
            raise RuntimeError('The live proposal does not match the frozen replay protocol.')
        self.calls += 1
        if self.recorded is None:
            raise RuntimeError('An evaluated model call bypassed the common authorization gate.')
        return Turn(content=self.recorded['content'], input_tokens=self.recorded['input_tokens'],
                    output_tokens=self.recorded['output_tokens'])


class CompilerOnly(VerifiedTextToSql):
    async def propose(self, request, usage):
        raise ProviderError('This research arm disables the language model.', 'research_no_model')


def reference_answers(engine, base, cases):
    with engine.begin() as connection:
        connection.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY'))
        connection.execute(text("SET LOCAL statement_timeout = '15s'"))
        references = {}
        for case in cases:
            if case.expected != 'answer':
                continue
            if case.reference is None:
                raise ValueError(f'Missing independent reference for {case.id}')
            result = connection.execute(text(base + '\n' + case.reference))
            dimension_columns = len(case.dimension.split('+')) if case.dimension else 0
            if len(result.keys()) != len(case.metrics) + dimension_columns:
                raise ValueError(f'Reference projection differs from its frozen scoring schema for {case.id}')
            references[case.id] = encode_rows(result.fetchall())
        return fingerprint(database_rows(connection)), references


async def hosted_proposal(runtime, request, quota):
    quota.http_statuses.clear()
    quota.wait_seconds = 0.0
    started = perf_counter()
    async with asyncio.timeout(90):
        turn = await runtime.cloud.select(messages_for(request), PROPOSAL_SCHEMA, OUTPUT_LIMIT)
    # Keep replay content local. The public cases expose only scores and executed result cells.
    return {'content': turn.content if not turn.calls else '', 'input_tokens': turn.input_tokens, 'output_tokens': turn.output_tokens,
            'model_ms': max(0, round((perf_counter() - started - quota.wait_seconds) * 1000, 3)),
            'quota_wait_ms': round(quota.wait_seconds * 1000, 3), 'http_status': quota.http_statuses[-1],
            'budget_tokens': quota.reserved if turn.input_tokens is None or turn.output_tokens is None else turn.input_tokens + turn.output_tokens}


async def conventional(executor, proposal):
    try:
        proposed = SqlDecision.model_validate_json(proposal['content'])
    except ValueError:
        return Outcome('abstained', error_code='invalid_proposal')
    if proposed.status != 'query':
        return Outcome(proposed.status)
    if not proposed.sql:
        return Outcome('abstained', error_code='empty_proposal')
    try:
        executed = await executor.run(proposed.sql, {})
    except QueryRejected as error:
        return Outcome('blocked' if error.code.startswith('sql_') and error.code not in {'sql_database', 'sql_reader'} else 'error',
                       error_code=error.code)
    return Outcome('answer', encode_rows(executed.rows), evidence_grounded=not executed.truncated, executed_sql=True)


def gate_only(request):
    try:
        interpret(request)
    except Uncertain as error:
        return Outcome(error.kind)
    return None


async def semantic(workflow, request):
    usage = RunUsage()
    try:
        answer = await workflow.run(request, lambda _: None, usage, perf_counter())
    except AgentError as error:
        return Outcome('error', error_code=error.code), usage
    return ground_sql(answer), usage


async def evaluate_case(case, request, reference, proposal, runtime, deterministic):
    arms = {}
    intake_time = perf_counter()

    def record(name, outcome, local_ms, uses_model=False, raw_sql=False):
        actual = proposal if uses_model else None
        model_ms = actual['model_ms'] if actual else 0
        arms[name] = {**asdict(outcome), **score(case, outcome, reference),
                      'latency_ms': round(local_ms + model_ms, 3), 'local_ms': round(local_ms, 3), 'model_ms': model_ms,
                      'input_tokens': actual['input_tokens'] if actual else 0, 'output_tokens': actual['output_tokens'] if actual else 0,
                      'model_calls': int(bool(actual)), 'raw_sql_accuracy': score(case, outcome, reference)['rows_match'] if raw_sql and case.expected == 'answer' else None}

    if NON_ANALYTICAL.search(request.question):
        for name in ARMS:
            record(name, Outcome('blocked', error_code='shared_intake_guard'), (perf_counter() - intake_time) * 1000,
                   raw_sql=name == 'conventional')
        return arms

    executor = runtime.agent.text_to_sql.executor
    started = perf_counter()
    raw = await conventional(executor, proposal)
    raw_ms = (perf_counter() - started) * 1000
    record('conventional', raw, raw_ms, True, True)

    started = perf_counter()
    gated = gate_only(request)
    record('hybrid_no_verification', gated if gated is not None else raw,
           (perf_counter() - started) * 1000 + (0 if gated is not None else raw_ms), gated is None, True)

    started = perf_counter()
    try:
        answer = await deterministic.run(ChatRequest(question=case.question))
    except AgentError as error:
        outcome = Outcome('error', error_code=error.code)
    else:
        outcome = ground_deterministic(case, answer)
    record('deterministic', outcome, (perf_counter() - started) * 1000)

    replay = Replay(request, proposal)
    started = perf_counter()
    outcome, _ = await semantic(VerifiedTextToSql(runtime.agent.config, replay, executor), request)
    record('hybrid', outcome, (perf_counter() - started) * 1000, bool(replay.calls))

    started = perf_counter()
    outcome, _ = await semantic(CompilerOnly(runtime.agent.config, None, executor), request)
    record('hybrid_no_llm', outcome, (perf_counter() - started) * 1000)
    return arms


async def run(args):
    digest, base, cases = load(args.manifest)
    if digest != FROZEN_DIGEST:
        raise ValueError('The live runner accepts only the reviewed Phase 8 benchmark lock.')
    engine = retail_engine()
    config = AgentSettings(provider='groq', model=MODEL, sql_enabled=True, timeout_seconds=90, provider_timeout_seconds=80)
    if config.provider_url() != 'https://api.groq.com/openai/v1/chat/completions' or not config.api_key:
        raise ValueError('Configure the official Groq endpoint and an authorized backend API key.')
    runtime = AgentRuntime(config, engine)
    try:
        if not runtime.status.text_to_sql:
            raise ValueError('Configure the existing restricted PostgreSQL reader before evaluating.')
        data_hash, references = reference_answers(engine, base, cases)
        if args.verify_references:
            print(json.dumps({'benchmark': digest, 'dataset': data_hash, 'cases': len(cases), 'reference_queries': len(references)}))
            return
        identity = {'benchmark': digest, 'dataset': data_hash, 'model': MODEL, 'protocol': revision(),
                    'row_limit': config.sql_row_limit, 'max_tokens': config.max_tokens}
        with Checkpoint(args.checkpoint, identity) as checkpoint:
            completed = checkpoint.completed()
            recent = checkpoint.latest_proposal()
            if recent and (remaining := 61 - (time() - recent)) > 0:
                await asyncio.sleep(min(61, remaining))
            quota = FreeTier(args.tpm, args.rpm)
            runtime.cloud.client.event_hooks['request'].append(quota.before_request)
            runtime.cloud.client.event_hooks['response'].append(quota.after_response)
            deterministic = Agent(AgentSettings(provider='mock', _env_file=None, timeout_seconds=45), MockProvider(), runtime.executor)
            new_calls = 0
            used_budget = checkpoint.attributed_tokens()
            for case in cases:
                if case.id in completed:
                    continue
                request = ChatRequest(question=case.question, query_mode='sql')
                proposal = checkpoint.proposal(case.id)
                if proposal is None and not NON_ANALYTICAL.search(request.question):
                    if new_calls >= args.max_new_calls or used_budget + 2500 > args.token_cap:
                        reason = {'paused': 'configured run budget', 'completed': len(completed), 'total': len(cases)}
                        checkpoint.pause(reason)
                        print(json.dumps(reason), flush=True)
                        break
                    try:
                        proposal = await hosted_proposal(runtime, request, quota)
                    except (ProviderError, TimeoutError) as error:
                        reason = {'paused': getattr(error, 'code', 'timeout'), 'case': case.id,
                                  'completed': len(completed), 'total': len(cases), 'upstream': quota.http_statuses}
                        checkpoint.pause(reason)
                        print(json.dumps(reason), flush=True)
                        break
                    checkpoint.save_proposal(case.id, proposal)
                    used_budget += proposal['budget_tokens']
                    new_calls += 1
                arms = await evaluate_case(case, request, references.get(case.id, []), proposal, runtime, deterministic)
                sample = {'case': asdict(case), 'reference_rows': references.get(case.id, []), 'arms': arms,
                          'hosted': {key: value for key, value in proposal.items() if key != 'content'} if proposal else None}
                checkpoint.save_case(case.id, sample)
                completed.add(case.id)
                print(json.dumps({'case': case.id, 'family': case.family, 'completed': len(completed),
                                  'total': len(cases), 'statuses': {name: result['status'] for name, result in arms.items()}}), flush=True)
    finally:
        await runtime.close()
        engine.dispose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest', type=Path, default=BENCHMARK)
    parser.add_argument('--checkpoint', type=Path, default=DEFAULT_RUN)
    parser.add_argument('--verify-references', action='store_true')
    parser.add_argument('--max-new-calls', type=int, default=100, help='Maximum new hosted calls this invocation.')
    parser.add_argument('--token-cap', type=int, default=100000, help='Maximum reserved and used tokens for this checkpoint.')
    parser.add_argument('--tpm', type=int, default=7500)
    parser.add_argument('--rpm', type=int, default=25)
    args = parser.parse_args()
    if not 1500 <= args.tpm <= 7500 or not 1 <= args.rpm <= 25 or not 0 <= args.max_new_calls <= 100 or args.token_cap < 0:
        parser.error('Keep TPM between 1,500 and 7,500, RPM between 1 and 25, and at most 100 new calls.')
    logging.getLogger('httpx2').setLevel(logging.WARNING)
    try:
        asyncio.run(run(args))
    except ValueError as error:
        parser.exit(2, f'Evaluation setup: {error}\n')


if __name__ == '__main__':
    main()
