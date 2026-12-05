import asyncio
import json
from time import perf_counter

from app.agent.providers import ProviderError
from app.agent.runner import AgentError, estimate_tokens
from app.agent.schemas import SemanticVerification, ToolProgress
from app.agent.tools import unique_object
from app.textsql.catalog import CATALOG_PROMPT
from app.textsql.compiler import compile_intent
from app.textsql.intent import Uncertain, interpret
from app.textsql.routing import NON_ANALYTICAL
from app.textsql.validation import QueryRejected
from app.textsql.verification import prepare, reconcile
from app.textsql.workflow import TOOL, SqlDecision, TextToSql, render

SOLICIT = (
    'Propose a PostgreSQL analytical SELECT or mark the question as ambiguous. Use the approved view only. '
    'Use completed-order semantics, distinct keys for entity counts, safe numeric division, date literals, '
    'lowercase aliases, and explicit date scope. For ratios use the specified weighting grain and full denominator. '
    'Return query with SQL, clarification, or unsupported. Do not provide reasoning. ' + CATALOG_PROMPT
)
PROPOSAL_SCHEMA = {'type': 'object', 'properties': {'status': {'enum': ['query', 'clarification', 'unsupported']},
                   'sql': {'type': ['string', 'null']}}, 'required': ['status', 'sql']}


class VerifiedTextToSql(TextToSql):
    async def propose(self, request, usage):
        messages = [{'role': 'system', 'content': SOLICIT}, {'role': 'user', 'content': json.dumps({
            'question': request.question, 'context': request.context.model_dump(mode='json', exclude_none=True),
        })}]
        estimated = estimate_tokens([messages, PROPOSAL_SCHEMA])
        remaining = self.config.max_tokens - estimated
        if remaining < 64:
            raise AgentError('token_budget', 'The SQL proposal reached its token budget.')
        usage.provider_calls += 1
        async with asyncio.timeout(self.config.provider_timeout_seconds):
            turn = await self.provider.select(messages, PROPOSAL_SCHEMA, min(700, remaining))
        usage.budget_tokens = (turn.input_tokens if turn.input_tokens is not None else estimated) + (
            turn.output_tokens if turn.output_tokens is not None else estimate_tokens(turn.content))
        if usage.budget_tokens > self.config.max_tokens:
            raise AgentError('token_budget', 'The SQL proposal reached its token budget.')
        if turn.input_tokens is not None and turn.output_tokens is not None:
            usage.input_tokens, usage.output_tokens, usage.usage_source = turn.input_tokens, turn.output_tokens, 'reported'
        else:
            usage.usage_source = 'estimated'
        try:
            decision = SqlDecision.model_validate(json.loads(turn.content, object_pairs_hook=unique_object))
        except (ValueError, RecursionError):
            return None
        return decision.sql if not turn.calls and decision.status == 'query' else None

    async def run(self, request, emit, usage, started):
        events = []

        def progress(state, **kwargs):
            event = ToolProgress(name=TOOL, state=state, **kwargs)
            events.append(event)
            emit(event)

        if NON_ANALYTICAL.search(request.question):
            progress('rejected', message='The request is outside the approved retail catalog.')
            return self.terminal('unsupported', 'I can analyze completed retail sales from the approved view.', usage, events, started)
        try:
            intent = interpret(request)
        except Uncertain as reason:
            return self.terminal(reason.kind, str(reason), usage, events, started)
        if intent.top and intent.top > self.config.sql_row_limit:
            return self.terminal('clarification', f'Request no more than {self.config.sql_row_limit} ranked rows.', usage, events, started)
        compiled = compile_intent(intent)
        proposal = None
        proposal_available = self.provider is not None
        if proposal_available:
            try:
                proposal = await self.propose(request, usage)
            except (ProviderError, TimeoutError):
                proposal_available = False
        try:
            proof = prepare(compiled, proposal, self.config.sql_row_limit)
            if not proof.proposed_match and proposal_available:
                usage.rejected_plans += 1
                progress('rejected', message='The proposal differed from the verified intent. Using the canonical calculation.')
            progress('started')
            usage.tool_attempts += 1
            execution = await self.executor.run(compiled.sql, {}, cohort_join=compiled.cohort_join)
            reconcile(intent, proof, execution)
        except QueryRejected as reason:
            if reason.code in {'sql_reader', 'sql_database'}:
                raise AgentError('database_unavailable', 'The analytical database is temporarily unavailable. Try again shortly.', 503) from None
            progress('rejected', message=str(reason))
            return self.terminal('abstained', 'I could not verify a complete result for this question. ' + str(reason),
                                 usage, events, started)
        usage.tool_calls += 1
        progress('completed', evidence_ids=['E1'], elapsed_ms=execution.elapsed_ms)
        filters = {key: value for key, value in intent.filters.items() if key in {'region', 'category', 'segment', 'product_id'}}
        answer = render(self.config, execution, filters, usage, events, started, intent=intent, compiled=compiled)
        if self.provider is not None and not proposal_available:
            answer.limitations.append('The hosted proposal was unavailable. This result uses the verified calculation.')
        observations = [compiled.method]
        if intent.top:
            direction = 'descending' if intent.descending else 'ascending'
            observations.append(f'Ranked in {direction} order by {intent.rank_by.replace("_", " ")} within the selected scope.')
        answer.semantic_verification = SemanticVerification(
            proposal='matched' if proof.proposed_match else 'corrected' if proposal_available else 'unavailable',
            metrics=list(intent.metrics), dimensions=list(intent.groups), filters=intent.filters, observations=observations,
        )
        answer.elapsed_ms = round((perf_counter() - started) * 1000)
        return answer
