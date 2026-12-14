"""HTTP side: the Control Plane contract for the app (POST /v1/calls, GET /v1/calls/{id}) and Plivo's webhooks."""
import hmac
import logging
import re
import threading
import time
from contextlib import asynccontextmanager
from typing import Annotated, Literal
from urllib.parse import parse_qsl
from xml.sax.saxutils import escape

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, StringConstraints, ValidationError

from . import config, providers, real
from .service import RETRY_SECONDS, Engine
from .store import Store

log = logging.getLogger("voice-engine")
E164 = r"\+[1-9][0-9]{7,14}"
LIMIT = 16384  # bytes; intents and Plivo webhooks are small


class Caller(BaseModel):
    """Who the app is calling, for the summary a staff member hears before a warm transfer."""
    model_config = ConfigDict(extra="forbid", strict=True)
    name: Annotated[str, StringConstraints(max_length=100)] = ""
    reference: Annotated[str, StringConstraints(max_length=100)] = ""


class Transfer(config.Transfer):
    model_config = ConfigDict(extra="forbid", strict=True)
    caller: Caller | None = None


class Intent(BaseModel):
    """The app's call intent, exactly the fields saas/live.py and saas/connectors.py send."""
    model_config = ConfigDict(extra="forbid", strict=True)
    tenant: Annotated[str, StringConstraints(pattern="^" + config.TENANT + "$")]
    direction: Literal["outbound"]
    channel: Literal["pstn", "sim"]
    to: Annotated[str, StringConstraints(pattern=f"^({E164})?$")]
    test: bool
    owner_approved: bool = False
    reason: Annotated[str, StringConstraints(max_length=40)] = ""
    profile: Annotated[str, StringConstraints(pattern="^" + config.PROFILE + "$")]
    language: Annotated[str, StringConstraints(min_length=1, max_length=40)] | None = None
    intent_id: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{24}$")] | None = None
    idempotency_key: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9:_.@-]{1,200}$")]
    transfer: Transfer | None = None  # optional warm transfer on escalation (outbound calls)


def xml(*verbs):
    return Response('<?xml version="1.0" encoding="UTF-8"?><Response>' + "".join(verbs) + "</Response>",
                    media_type="application/xml")


def dial(uri):
    return xml(f"<Dial><User>{escape(uri)}</User></Dial>")


async def body(request):
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > LIMIT:
            raise HTTPException(413, "Payload too large")
        raw.extend(chunk)
    return bytes(raw)


def create_app(engine: Engine):
    """Handlers read the request on the event loop and do everything else (SQLite, vendor calls) in the thread
    pool, so a slow app or vendor never stalls other webhooks."""
    @asynccontextmanager
    async def lifespan(app):
        await run_in_threadpool(engine.recover)
        stop = threading.Event()

        def retry():  # undelivered events, now and then every RETRY_SECONDS
            while True:
                try:
                    engine.retry()
                except Exception as error:
                    log.warning("event retry failed: %s", type(error).__name__)
                if stop.wait(RETRY_SECONDS):
                    return
        threading.Thread(target=retry, daemon=True).start()
        yield
        stop.set()

    app = FastAPI(title="Voice engine", lifespan=lifespan, docs_url=None, redoc_url=None)
    s = engine.settings

    def authorised(request):
        given = request.headers.get("authorization", "")
        if not hmac.compare_digest(given.encode(), ("Bearer " + s.secret).encode()):
            raise HTTPException(401, "Invalid key")

    async def plivo(request):
        """Form parameters of a Plivo webhook signed for the public URL Plivo called, with a nonce never seen before."""
        raw = await body(request)
        params = dict(parse_qsl(raw.decode("utf-8", "replace"), keep_blank_values=True))
        nonce = engine.telephony.verify(s.public_url + request.url.path, request.headers, params)
        if not nonce or not await run_in_threadpool(engine.store.fresh, nonce, int(time.time())):
            raise HTTPException(401, "Invalid or repeated signature")
        return params

    def known(ident, token):
        row = engine.store.call(ident) if re.fullmatch(r"c_[a-zA-Z0-9_-]{1,96}", ident) else None
        if not row or not hmac.compare_digest(row["token"].encode(), token.encode()):
            raise HTTPException(404, "Unknown call")
        return row

    @app.post("/v1/calls")
    async def create(request: Request):
        authorised(request)
        try:
            intent = Intent.model_validate_json(await body(request))
        except ValidationError:
            raise HTTPException(422, "Malformed intent") from None
        new, view = await run_in_threadpool(engine.create, intent)
        return JSONResponse(view, status_code=201 if new else 200)

    @app.get("/v1/calls/{ident}")
    def read(request: Request, ident: str):
        authorised(request)
        row = engine.store.call(ident)
        if not row or row["tenant"] != s.tenant:
            raise HTTPException(404, "Unknown call")
        return engine.view(row)

    def answer_call(ident, token, provider):
        known(ident, token)
        # A live call asked for again gets the same room; only a call that is over is hung up.
        return dial(engine.media.sip_uri(ident)) if engine.answered(ident, provider) else xml("<Hangup/>")

    @app.post("/plivo/{ident}/{token}/answer")
    async def answer(request: Request, ident: str, token: str):
        params = await plivo(request)
        return await run_in_threadpool(answer_call, ident, token, params.get("CallUUID") or None)

    def hangup_call(ident, token, status):
        known(ident, token)
        engine.hung_up(ident, status)

    @app.post("/plivo/{ident}/{token}/hangup")
    async def hangup(request: Request, ident: str, token: str):
        params = await plivo(request)
        await run_in_threadpool(hangup_call, ident, token, params.get("CallStatus", ""))
        return Response(status_code=204)

    @app.post("/plivo/inbound")
    async def inbound(request: Request):
        params = await plivo(request)
        caller = params.get("From", "")
        caller = caller if caller.startswith("+") else "+" + caller
        if not s.inbound_profile or not re.fullmatch(E164, caller) or not params.get("CallUUID"):
            return xml("<Speak>Sorry, this line is not taking calls.</Speak>", "<Hangup/>")
        ident = await run_in_threadpool(engine.inbound, params["CallUUID"], caller)
        return dial(engine.media.sip_uri(ident))

    def inbound_ended(provider, status):
        with engine.store.tx() as db:
            row = db.execute("SELECT id FROM calls WHERE provider=? AND direction='inbound'", (provider,)).fetchone()
        if row:
            engine.hung_up(row["id"], status)

    @app.post("/plivo/inbound/hangup")
    async def inbound_hangup(request: Request):
        params = await plivo(request)
        await run_in_threadpool(inbound_ended, params.get("CallUUID", ""), params.get("CallStatus", ""))
        return Response(status_code=204)

    @app.get("/health")
    def health():
        return {"mode": s.mode}

    return app


def from_env():
    """The engine from the environment: fakes in fake mode, the real (unverified) adapters in live mode."""
    settings = config.load()
    if settings.mode == "live":
        telephony, media, speech, brains = real.build(settings.env)
    else:
        telephony, media, speech = providers.FakeTelephony(), providers.FakeMedia(), providers.FakeSpeech()
        brains = {"Gemini": providers.FakeBrain(), "OpenAI": providers.FakeBrain()}
    return Engine(settings, Store(settings.db), telephony, media, speech, brains)
