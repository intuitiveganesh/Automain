"""API request body limit and per-client rate limit. Counts are in memory, so each server process limits on its own."""
import math
import os
import re
import time
from collections import defaultdict, deque

from fastapi import HTTPException
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse

import core

BODY = 64 * 1024  # bytes per API request. Webhooks keep their own 256 KB check.
DOCUMENT = (re.compile(r"/api/spaces/[^/]+/agents/[^/]+/sources"), 256 * 1024)  # W2: a source holds up to 200 KB of text
RATE = int(os.getenv("VOICE_RATE_LIMIT", "120"))  # mutating API requests per client per minute
WINDOW = 60
hits = defaultdict(deque)  # client key -> monotonic times of recent mutating requests


def client(request):
    """The session digest for a live session, otherwise the client address. A made-up cookie gets no bucket of its own."""
    token = request.cookies.get(core.COOKIE)
    if token:
        key = core.digest(token)
        with core.tx(False) as db:
            if db.execute("SELECT 1 FROM sessions WHERE digest=? AND expires>?", (key, core.now())).fetchone():
                return key
    return "ip:" + (request.client.host if request.client else "local")


def wait(key):
    """Sliding window: 0 records the request, otherwise the seconds until the next one is allowed."""
    moment = time.monotonic()
    recent = hits[key]
    while recent and recent[0] <= moment - WINDOW:
        recent.popleft()
    if len(recent) >= RATE:
        return max(1, math.ceil(recent[0] + WINDOW - moment))
    recent.append(moment)
    if len(hits) > 10000:
        for stale in [k for k, v in hits.items() if not v or v[-1] <= moment - WINDOW]:
            del hits[stale]
    return 0


class Limits:
    def __init__(self, app, exempt=frozenset()):
        self.app, self.exempt = app, frozenset(exempt)  # signed webhooks keep their own size checks

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope["path"].startswith("/api/") or scope["path"] in self.exempt:
            return await self.app(scope, receive, send)
        request = Request(scope)
        length = request.headers.get("content-length", "0")
        body = DOCUMENT[1] if scope["method"] == "POST" and DOCUMENT[0].fullmatch(scope["path"]) else BODY  # W2
        if not length.isdigit() or int(length) > body:
            return await JSONResponse({"detail": "Request too large"}, 413)(scope, receive, send)
        if scope["method"] not in ("GET", "HEAD", "OPTIONS"):
            seconds = wait(await run_in_threadpool(client, request))
            if seconds:
                return await JSONResponse({"detail": f"Too many requests. Try again in {seconds} seconds."}, 429,
                                          headers={"Retry-After": str(seconds)})(scope, receive, send)
        seen = 0

        async def counted():  # a chunked body has no Content-Length to check up front
            nonlocal seen
            message = await receive()
            seen += len(message.get("body", b""))
            if seen > body:
                raise HTTPException(413, "Request too large")
            return message

        await self.app(scope, counted, send)
