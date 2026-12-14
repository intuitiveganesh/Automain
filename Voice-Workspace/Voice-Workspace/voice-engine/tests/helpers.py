"""A fake-provider engine in a temporary folder. No network: the app callback goes to an httpx.MockTransport (or
the app itself, in-process). Fictional +91 00000 numbers only."""
import hashlib
import hmac
import json
import secrets
import tempfile
import time
import unittest
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from engine import config, providers
from engine.api import create_app
from engine.service import Engine
from engine.store import Store

NUMBER, BUSY, SILENT = "+910000012345", "+910000000486", "+910000000404"
PROFILE = json.loads((Path(__file__).resolve().parent.parent / "profiles.example.json").read_text(encoding="utf-8"))


class Clock:
    """Call time that moves only when told to (or by `step` on every read)."""
    def __init__(self, step=0.0):
        self.now, self.step = time.time(), step

    def __call__(self):
        self.now += self.step
        return self.now


def intent(**changes):
    body = {"tenant": "sandbox", "direction": "outbound", "channel": "pstn", "to": NUMBER, "test": False,
            "owner_approved": True, "reason": "campaign", "profile": "assistant@draft", "language": "English",
            "intent_id": "5f0c1a2b3c4d5e6f7a8b9c0d", "idempotency_key": "voice:space:campaign:lead"}
    return body | changes


def valid(secret, headers, raw):
    """The app's check, line for line from saas/live.py: sha256= + HMAC over X-Voice-Time, '.', raw body."""
    stamp = headers.get("X-Voice-Time", "")
    expected = "sha256=" + hmac.new(secret.encode(), stamp.encode() + b"." + bytes(raw), hashlib.sha256).hexdigest()
    return abs(int(time.time()) - int(stamp)) <= 300 and hmac.compare_digest(
        expected.encode(), headers.get("X-Voice-Signature", "").encode())


class Base(unittest.TestCase):
    profiles = PROFILE

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        (self.dir / "profiles.json").write_text(json.dumps(self.profiles, ensure_ascii=False), encoding="utf-8")
        self.secret = secrets.token_hex(16)
        self.env = {"VOICE_ENGINE_MODE": "fake", "VOICE_ENGINE_FAKE_EVENTS": "1", "VOICE_ENGINE_TENANT": "sandbox",
                    "VOICE_ENGINE_SECRET": self.secret, "VOICE_ENGINE_APP_URL": "http://127.0.0.1:8133",
                    "VOICE_ENGINE_PROFILES": str(self.dir / "profiles.json"),
                    "VOICE_ENGINE_DB": str(self.dir / "engine.sqlite3"), "VOICE_ENGINE_SILENCE_SECONDS": "5"}
        self.replies = []  # what the app answers, in order; default 200
        self.sent = []  # (headers, raw body) of every callback attempt
        self.jobs, self.waits = [], []
        self.clock = Clock()
        self.telephony = providers.FakeTelephony({BUSY: "busy", SILENT: "no-answer"})
        self.media, self.speech = providers.FakeMedia(), providers.FakeSpeech()
        self.brain = providers.FakeBrain()
        self.engine = self.build()

    def build(self, **env):
        settings = config.load(self.env | env)
        engine = Engine(settings, Store(settings.db), self.telephony, self.media, self.speech,
                        {"Gemini": self.brain, "OpenAI": self.brain}, http=self.app_client(),
                        spawn=self.jobs.append, sleep=self.waits.append, clock=self.clock)
        self.client = TestClient(create_app(engine), headers={"Authorization": "Bearer " + self.secret})
        self.addCleanup(self.client.close)
        return engine

    def app_client(self):
        def handle(request):
            self.sent.append((request.headers, request.read()))
            reply = self.replies.pop(0) if self.replies else 200
            if isinstance(reply, Exception):
                raise reply
            return httpx.Response(reply, json={"received": "ok"})
        return httpx.Client(transport=httpx.MockTransport(handle))

    def run_jobs(self):
        while self.jobs:
            self.jobs.pop(0)()

    def call(self, script=None, **changes):
        """Post an intent and let the call run to its end. Returns the intent response."""
        if script is not None:
            self.media.script = script
        res = self.client.post("/v1/calls", json=intent(**changes))
        self.run_jobs()
        return res

    def events(self):
        return [json.loads(raw) for _, raw in self.sent]

    def said(self, event):
        return [line["text"] for line in event["data"]["transcript"] if line["speaker"] == "agent"]
