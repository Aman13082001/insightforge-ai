import asyncio
import json
from time import monotonic

from fastapi import APIRouter, HTTPException, Request
from starlette.responses import Response, StreamingResponse

from app.agent.runner import AgentError
from app.agent.schemas import AgentStatus, ChatAnswer, ChatRequest

router = APIRouter(prefix="/ai", tags=["AI analyst"])


class AgentStream(StreamingResponse):
    def __init__(self, runtime, payload):
        self.limits = runtime.limits
        super().__init__(event_stream(runtime, payload), media_type="application/x-ndjson",
                         headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            self.limits.release()
            await self.body_iterator.aclose()


def line(event: str, **payload) -> bytes:
    return (json.dumps({"type": event, **payload}, ensure_ascii=False) + "\n").encode("utf-8")


@router.get("/status", response_model=AgentStatus)
def status(request: Request):
    return request.app.state.ai.status


async def event_stream(runtime, payload):
    queue = asyncio.Queue()
    task = asyncio.create_task(runtime.run(payload, queue.put_nowait))
    last = monotonic()
    try:
        yield line("started", provider="disabled" if runtime.uses_verified(payload) else runtime.status.provider)
        while not task.done() or not queue.empty():
            try:
                update = await asyncio.wait_for(queue.get(), 0.25)
                last = monotonic()
                yield line("tool", tool=update.model_dump(mode="json"))
            except TimeoutError:
                if monotonic() - last >= 2:
                    last = monotonic()
                    yield line("heartbeat")
        answer = await task
        yield line("answer", answer=answer.model_dump(mode="json"))
    except AgentError as error:
        yield line("error", **error.detail())
    finally:
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@router.post("/chat", response_model=ChatAnswer, responses={
    200: {"content": {"application/x-ndjson": {}}, "description": "JSON answer or an NDJSON event stream"},
})
async def chat(payload: ChatRequest, request: Request):
    runtime = request.app.state.ai
    if not runtime.available(payload):
        raise HTTPException(503, "This analysis mode is temporarily unavailable. See the analyst status.")
    if not runtime.limits.allow(request.client.host if request.client else "unknown"):
        raise HTTPException(429, "Chat rate or concurrency limit reached. Try again shortly.", headers={"Retry-After": "10"})
    if payload.stream:
        return AgentStream(runtime, payload)

    task = asyncio.create_task(runtime.run(payload))
    try:
        while not task.done():
            await asyncio.wait({task}, timeout=0.2)
            if not task.done() and await request.is_disconnected():
                return Response(status_code=499)
        return await task
    except AgentError as error:
        headers = {"Retry-After": str(error.retry_after or 10)} if error.status == 429 else None
        raise HTTPException(error.status, error.detail(), headers=headers) from None
    finally:
        try:
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        finally:
            runtime.limits.release()
