"""Your Brand pilot. Run from saas/ with python -m uvicorn app:app."""
from contextlib import asynccontextmanager
import os

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

import core
import identity
import billing
import business
import automation
import connectors
import inbox
import live
import solutions
import whatsapp


@asynccontextmanager
async def lifespan(app):
    core.init()
    solutions.catalog()
    solutions.hours_override()
    yield


app = FastAPI(title="Your Brand", lifespan=lifespan, docs_url=None, redoc_url=None)
# Signed server-to-server callbacks authenticate with their own signature instead of the browser header check.
SIGNED = {"/api/razorpay/webhook", "/api/control-plane/events", whatsapp.WEBHOOK}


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
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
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


@app.exception_handler(RequestValidationError)
async def invalid(request, exc):
    return JSONResponse({"detail": "Invalid input"}, status_code=422)


@app.get("/api/health")
def health():
    with core.tx(False) as db:
        return {"schema": db.execute("PRAGMA user_version").fetchone()[0]}


app.include_router(identity.router)
app.include_router(billing.router)
app.include_router(business.router)
app.include_router(connectors.router)
app.include_router(solutions.router)
app.include_router(inbox.router)
app.include_router(automation.router)
app.include_router(live.router)
app.include_router(whatsapp.router)
app.mount("/", StaticFiles(directory=core.ROOT / "static", html=True), name="web")

