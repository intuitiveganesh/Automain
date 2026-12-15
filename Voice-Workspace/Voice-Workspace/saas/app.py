"""Your Brand pilot. Run from saas/ with python -m uvicorn app:app."""
from contextlib import asynccontextmanager
import os

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

import core
import identity
import billing
import business
import automation
import connectors
import cp_tools
import guard
import drafter  # W2
import inbox
import limits
import live
import profiles
import ops
import reports
import security
import solutions
import sources  # W2
import whatsapp


@asynccontextmanager
async def lifespan(app):
    core.init()
    solutions.catalog()
    solutions.hours_override()
    ops.check()
    yield


app = FastAPI(title="Your Brand", lifespan=lifespan, docs_url=None, redoc_url=None)
# Signed server-to-server callbacks authenticate with their own signature instead of the browser header check,
# and keep their own body limits; the browser rate limit does not apply to them.
SIGNED = {"/api/razorpay/webhook", "/api/control-plane/events", "/api/control-plane/tools", whatsapp.WEBHOOK}
app.add_middleware(limits.Limits, exempt=SIGNED)  # runs inside protect(), so its 413 and 429 replies get the same headers


@app.middleware("http")
async def protect(request: Request, call_next):
    if request.method not in ("GET", "HEAD", "OPTIONS") and request.url.path not in SIGNED:
        # Custom header + no CORS. Reject cross-origin form posts too.
        if request.headers.get("x-voice-client") != "web" or request.headers.get("sec-fetch-site") == "cross-site":
            return JSONResponse({"detail": "Untrusted request"}, status_code=403)
        origin = request.headers.get("origin")
        if origin and origin != os.getenv("VOICE_ORIGIN", str(request.base_url).rstrip("/")):
            return JSONResponse({"detail": "Origin mismatch"}, status_code=403)
    result = await call_next(request)
    result.headers["X-Content-Type-Options"] = "nosniff"
    result.headers["Referrer-Policy"] = "no-referrer"
    result.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; " + ops.media_src() +
        "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
    )
    if request.url.path == "/checkout.html":
        result.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self' https://checkout.razorpay.com; "
            "connect-src 'self' https://*.razorpay.com; frame-src https://*.razorpay.com; "
            "img-src 'self' data: https://*.razorpay.com; style-src 'self' 'unsafe-inline'; "
            "object-src 'none'; base-uri 'none'; frame-ancestors 'none'"
        )
    result.headers["Cache-Control"] = "no-store" if request.url.path.startswith("/api/") else "no-cache"
    return result


if os.getenv("VOICE_HOSTS"):
    app.add_middleware(TrustedHostMiddleware,
                       allowed_hosts=[h.strip() for h in os.environ["VOICE_HOSTS"].split(",") if h.strip()])


@app.exception_handler(RequestValidationError)
async def invalid(request, exc):
    return JSONResponse({"detail": "Invalid input"}, status_code=422)


@app.get("/api/health")
def health():
    with core.tx(False) as db:
        return {"schema": db.execute("PRAGMA user_version").fetchone()[0]}


app.include_router(identity.router)
app.include_router(security.router)
app.include_router(billing.router)
app.include_router(business.router)
app.include_router(connectors.router)
app.include_router(solutions.router)
app.include_router(inbox.router)
app.include_router(reports.router)
app.include_router(automation.router)
app.include_router(live.router)
app.include_router(profiles.router)
app.include_router(ops.router)
app.include_router(cp_tools.router)
app.include_router(whatsapp.router)
app.include_router(guard.router)
app.include_router(sources.router)  # W2
app.include_router(drafter.router)  # W2
app.mount("/", StaticFiles(directory=core.ROOT / "static", html=True), name="web")

