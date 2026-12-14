"""End to end with the real app in-process: a campaign run in saas/ posts intents through saas/live.py to this
engine, the fake call runs, and the signed event goes back to the app's own /api/control-plane/events handler.
No network: both sides are TestClients. Fictional +91 00000 numbers."""
import json
import os
import secrets
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from engine import agent
from tests.helpers import BUSY, NUMBER, Base as EngineBase

# The app to test against: this checkout's saas/, or VOICE_ENGINE_APP_SOURCE (e.g. an integration checkout's saas/).
SAAS = Path(os.getenv("VOICE_ENGINE_APP_SOURCE") or Path(__file__).resolve().parent.parent.parent / "saas")
sys.path.append(str(SAAS))  # appended, so this folder's own `tests` and `engine` packages win
import core  # noqa: E402  (the app's modules)
import limits  # noqa: E402
import live  # noqa: E402
from app import app as saas  # noqa: E402

FEE = "The course fee is 45000 rupees for the year."


class WithApp(EngineBase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        secret = secrets.token_hex(16)
        for cm in (patch.object(core, "PATH", Path(tmp.name) / "app.db"),
                   patch.dict(os.environ, {"VOICE_SETUP_CODE": secrets.token_hex(20), "VOICE_CALLING_HOURS": "0-24"},
                              clear=True)):
            cm.start()
            self.addCleanup(cm.stop)
        core.init()
        limits.hits.clear()
        self.app = self.browser()
        self.app.post("/api/signup", json=dict(code=os.environ["VOICE_SETUP_CODE"], name="Owner",
                                               email="owner@example.test", password=secrets.token_hex(16)))
        self.space = self.app.post("/api/spaces", json={"name": "Pilot", "plan": "Reception"}).json()["id"]
        self.url = "/api/spaces/" + self.space
        os.environ.update(VOICE_LIVE_CALLS="1", VOICE_CP_SPACE=self.space, VOICE_CP_TENANT="sandbox",
                          VOICE_CP_URL="https://engine.test", VOICE_CP_SECRET=secret)
        state = self.app.get(self.url).json()
        configured = {k: state["agents"][0][k] for k in ("name", "provider", "model", "active", "greeting", "answer",
                                                          "version")}
        configured.update(knowledge=[{"question": "What are the fees?", "answer": FEE, "keywords": ["fees", "फीस"]}],
                          escalation={"keywords": ["refund", "प्रतिनिधी"], "on_unanswered": False})
        self.agent = state["agents"][0]["id"]
        res = self.app.put(self.url + "/agents/" + self.agent, json=configured)
        self.assertEqual(res.status_code, 200, res.text)
        saved = self.app.get(self.url).json()
        config = {k: saved["agents"][0][k] for k in ("name", "provider", "model", "active", "greeting", "answer",
                                                     "knowledge", "escalation")}
        # The engine's profile is the app's saved agent plus the workspace's language and outcome names.
        self.profiles = {"assistant@draft": config | {"languages": saved["solution"]["languages"],
                                                      "outcomes": list(saved["solution"]["outcomes"])}}
        super().setUp()
        self.secret = secret
        self.env |= {"VOICE_ENGINE_SECRET": secret, "VOICE_ENGINE_INBOUND_PROFILE": "assistant@draft"}
        self.engine = self.build()
        poster = patch.object(live.httpx, "post", self.to_engine)
        poster.start()
        self.addCleanup(poster.stop)

    def browser(self):
        client = TestClient(saas, headers={"X-Voice-Client": "web", "Idempotency-Key": "first"})
        self.addCleanup(client.close)
        return client

    def to_engine(self, url, json=None, headers=None, **options):
        self.assertEqual(url, "https://engine.test/v1/calls")
        self.assertEqual((options["follow_redirects"], options["trust_env"]), (False, False))
        return self.client.post("/v1/calls", json=json, headers=headers)

    def app_client(self):
        """Engine callbacks land on the app's real event handler, through a plain client like the Control Plane's."""
        plain = TestClient(saas)
        self.addCleanup(plain.close)

        def handle(request):
            raw = request.read()
            res = plain.post(request.url.path, content=raw, headers={k: request.headers[k] for k in (
                "content-type", "x-voice-time", "x-voice-signature")})
            self.sent.append((request.headers, raw))
            self.replies.append(res)
            return httpx.Response(res.status_code, content=res.content)
        return httpx.Client(transport=httpx.MockTransport(handle))

    def query(self, sql, *args):
        with core.tx(False) as db:
            return core.rows(db, sql, *args)

    def lead(self, ref, phone):
        res = self.app.post(self.url + "/leads", headers={"Idempotency-Key": ref}, json=dict(
            name="Sample " + ref, reference=ref, voice=True, whatsapp=False, evidence="Practice form", phone=phone))
        self.assertEqual(res.status_code, 200, res.text)
        return res.json()["id"]

    def campaign(self, language, leads, key):
        res = self.app.post(self.url + "/campaigns", headers={"Idempotency-Key": key},
                            json=dict(name="Batch " + key, agent=self.agent, language=language, leads=leads))
        self.assertEqual(res.status_code, 200, res.text)
        ident = res.json()["id"]
        res = self.app.post(self.url + "/campaigns/" + ident + "/run", headers={"Idempotency-Key": "run" + key})
        self.assertEqual(res.status_code, 200, res.text)
        return ident

    def test_campaign_call_is_recorded_by_the_app(self):
        answered, busy = self.lead("l-1", NUMBER), self.lead("l-2", BUSY)
        self.media.script = ["What are the fees?", "Thank you, bye"]
        campaign = self.campaign("English", [answered, busy], "c1")
        rows = {r["lead"]: r for r in self.query("SELECT * FROM live_audience WHERE campaign=?", campaign)}
        self.assertTrue(all(r["remote"].startswith("c_fake_") for r in rows.values()), rows)  # accepted by live.py
        self.run_jobs()
        replies = [r.json() for r in self.replies]
        self.assertEqual([r.status_code for r in self.replies], [200, 200])
        calls = self.query("SELECT * FROM calls")
        self.assertEqual(len(calls), 1)
        call = calls[0]
        self.assertEqual((call["outcome"], call["language"], call["lead"], call["campaign"]),
                         ("Callback", "English", answered, campaign))
        self.assertIn(FEE, [line["text"] for line in json.loads(call["transcript"])])
        self.assertEqual(self.app.get(self.url).json()["balance"]["remaining"], 6000 - call["seconds"])
        states = {r["lead"]: r["state"] for r in self.query("SELECT * FROM live_audience WHERE campaign=?", campaign)}
        self.assertEqual(states[answered], "done")
        # The app applies call.failed: the busy lead is marked unreached with the engine's reason.
        self.assertEqual(states[busy], "unreached")
        self.assertEqual(rows[busy]["intent"], self.query("SELECT intent FROM live_audience WHERE lead=?", busy)[0]["intent"])
        self.assertEqual(self.query("SELECT reason FROM live_audience WHERE lead=?", busy)[0]["reason"], "busy")
        # Idempotency: a repeated intent is the original call, and a second event for it is a duplicate.
        sent = self.query("SELECT * FROM live_audience WHERE lead=?", answered)[0]
        again = self.client.post("/v1/calls", json={
            "tenant": "sandbox", "direction": "outbound", "channel": "pstn", "to": NUMBER, "test": False,
            "owner_approved": True, "reason": "campaign", "profile": "assistant@draft", "language": "English",
            "intent_id": sent["intent"], "idempotency_key": f"voice:{self.space}:{campaign}:{answered}"})
        self.assertEqual((again.status_code, again.json()["call_id"]), (200, sent["remote"]))

    def test_marathi_escalation_becomes_a_priority_handoff(self):
        lead = self.lead("l-3", NUMBER)
        self.media.script = ["फीसबद्दल सांगा", "मला प्रतिनिधीशी बोलायचे आहे"]
        self.campaign("Marathi", [lead], "c2")
        self.run_jobs()
        call, = self.query("SELECT * FROM calls")
        lines = [line["text"] for line in json.loads(call["transcript"])]
        self.assertEqual((call["outcome"], call["language"]), ("Escalated", "Marathi"))
        self.assertIn(FEE, lines)
        self.assertEqual(lines[-1], agent.HANDOFF["Marathi"])
        task, = self.query("SELECT * FROM tasks WHERE call=?", call["id"])
        self.assertEqual(task["note"], "Human handoff")

    def test_inbound_call_files_under_the_callers_lead(self):
        lead = self.lead("l-4", NUMBER)
        self.media.script = ["What are the fees?", "bye"]
        self.engine.inbound("u-in", NUMBER)
        self.run_jobs()
        self.assertEqual(self.replies[0].status_code, 200, self.replies[0].text)
        call, = self.query("SELECT * FROM calls")
        self.assertEqual(call["lead"], lead)
        self.assertEqual(self.query("SELECT direction FROM live_calls"), [{"direction": "inbound"}])

    def test_the_detected_language_reaches_the_apps_call_record(self):
        lead = self.lead("l-6", NUMBER)
        self.media.script = ["मुझे फीस के बारे में बताइए", "अलविदा"]
        self.engine.inbound("u-in3", NUMBER)
        self.run_jobs()
        self.assertEqual(self.replies[0].status_code, 200, self.replies[0].text)
        call, = self.query("SELECT * FROM calls")
        lines = [line["text"] for line in json.loads(call["transcript"])]
        # Hindi is in the workspace's catalog, so the app keeps the suggested outcome instead of escalating.
        self.assertEqual((call["language"], call["outcome"], call["lead"]), ("Hindi", "Callback", lead))
        self.assertEqual(lines[-1], agent.FAREWELL["Hindi"])
        self.assertEqual(self.query("SELECT * FROM call_insights WHERE call=?", call["id"]), [])

    def test_the_app_refuses_an_event_signed_with_another_key(self):
        self.engine.settings.__dict__["secret"] = "z" * 32  # frozen dataclass: bypass only in this test
        self.lead("l-5", NUMBER)
        self.engine.inbound("u-in2", NUMBER)
        self.media.script = ["bye"]
        self.run_jobs()
        self.assertEqual([r.status_code for r in self.replies], [401])
        self.assertEqual(self.query("SELECT * FROM calls"), [])

    def test_escalated_campaign_call_is_transferred_and_recorded_with_the_lighter_task(self):
        saved = self.app.get(self.url).json()["agents"][0]
        body = {k: saved[k] for k in ("name", "provider", "model", "active", "greeting", "answer", "knowledge",
                                      "escalation", "version")}
        res = self.app.put(self.url + "/agents/" + self.agent, json=body | {"transfer": {"number": "+910000000777"}})
        self.assertEqual(res.status_code, 200, res.text)
        lead = self.lead("l-6", NUMBER)
        self.media.script = ["I want a refund"]
        self.campaign("English", [lead], "c6")
        self.run_jobs()
        self.assertEqual([r.status_code for r in self.replies], [200])
        ident = json.loads(self.sent[0][1])["data"]["call_id"]
        self.assertEqual(self.telephony.staff, [(ident, "+910000000777", ident + "-staff", 25)])
        self.assertIn(b"Caller: Sample l-6. Reference: l-6. Language: English.", self.media.played[ident + "-staff"][0])
        call, = self.query("SELECT * FROM calls")
        self.assertEqual(call["outcome"], "Escalated")
        self.assertEqual(json.loads(call["transcript"])[-1]["text"], agent.CONNECTING["English"])
        self.assertEqual(self.query("SELECT attempted,connected FROM live_transfers WHERE call_id=?", call["id"]),
                         [{"attempted": 1, "connected": 1}])
        task, = self.query("SELECT * FROM tasks WHERE call=?", call["id"])
        self.assertEqual(task["note"], "Note the outcome of the transferred call")
        detail = self.app.get(self.url + "/calls/" + call["id"])
        self.assertEqual(detail.json()["transfer"]["connected"], 1)
        self.assertNotIn("+910000000777", detail.text + self.app.get(self.url).text)
