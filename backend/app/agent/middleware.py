import asyncio

from starlette.datastructures import MutableHeaders
from starlette.responses import JSONResponse

from app.agent.runtime import ChatLimits

CHAT_PATH = "/api/v1/ai/chat"
ANALYTICS_PREFIX = "/api/v1/analytics/"
MAX_BODY = 24 * 1024


class ChatBodyLimit:
    def __init__(self, app, public_demo=False):
        self.app = app
        self.public_demo = public_demo

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] != "POST":
            await self.app(scope, receive, send)
            return
        path = scope["path"].rstrip("/")
        is_chat = path == CHAT_PATH
        if not is_chat and not (self.public_demo and path.startswith(ANALYTICS_PREFIX)):
            await self.app(scope, receive, send)
            return

        maximum = MAX_BODY if is_chat else 8 * 1024
        label = "Chat" if is_chat else "Analytics"
        headers = dict(scope["headers"])
        length = headers.get(b"content-length", b"0")
        if length.isdigit() and (len(length) > 8 or int(length) > maximum):
            await self.reject(scope, receive, send, maximum, label)
            return
        content = bytearray()
        try:
            async with asyncio.timeout(5 if self.public_demo else None):
                while True:
                    message = await receive()
                    if message["type"] == "http.disconnect":
                        return
                    chunk = message.get("body", b"")
                    if len(content) + len(chunk) > maximum:
                        await self.reject(scope, receive, send, maximum, label)
                        return
                    content.extend(chunk)
                    if not message.get("more_body", False):
                        break
        except TimeoutError:
            await JSONResponse({"detail": "Request upload timed out."}, status_code=408)(scope, receive, send)
            return

        delivered = False

        async def replay():
            nonlocal delivered
            if delivered:
                return await receive()
            delivered = True
            return {"type": "http.request", "body": bytes(content), "more_body": False}

        await self.app(scope, replay, send)

    @staticmethod
    async def reject(scope, receive, send, maximum, label):
        await JSONResponse({"detail": f"{label} request exceeds the {maximum // 1024} KiB size limit."},
                           status_code=413)(scope, receive, send)


class PublicAnalyticsLimit:
    def __init__(self, app, requests_per_minute: int, max_concurrent: int):
        self.app = app
        self.limits = ChatLimits(requests_per_minute, max_concurrent)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] not in {"GET", "POST"} or not (
            scope["path"].startswith(ANALYTICS_PREFIX) or scope["path"].rstrip("/") == "/api/v1/health"
        ):
            await self.app(scope, receive, send)
            return
        if not self.limits.allow("analytics"):
            await JSONResponse({"detail": "The public analytics service is busy. Wait and try again."},
                               status_code=429, headers={"Retry-After": "10"})(scope, receive, send)
            return
        try:
            await self.app(scope, receive, send)
        finally:
            self.limits.release()


class ApiSecurityHeaders:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        async def secure_response(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers.setdefault("X-Content-Type-Options", "nosniff")
                headers.setdefault("Referrer-Policy", "no-referrer")
                headers.setdefault("Cache-Control", "no-store")
            await send(message)

        await self.app(scope, receive, secure_response)
