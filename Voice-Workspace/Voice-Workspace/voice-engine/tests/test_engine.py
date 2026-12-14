"""The engine with fake providers: intents, the conversation, terminal events, retries, webhooks and settings."""
import base64
import hashlib
import hmac
import json
import time
from pathlib import Path

import httpx

from engine import agent, config, real
from engine.service import fit
from tests.helpers import BUSY, NUMBER, SILENT, Base, intent, valid

ROOT = Path(__file__).resolve().parent.parent


class Knowledge(Base):
    def test_matching_is_the_apps_own_file(self):
        mine = (ROOT / "engine" / "knowledge.py").read_bytes()
        self.assertEqual(mine, (ROOT.parent / "saas" / "knowledge.py").read_bytes())

    def test_handoff_lines_match_the_app(self):
        source = (ROOT.parent / "saas" / "business.py").read_text(encoding="utf-8")
        for line in agent.HANDOFF.values():
            self.assertIn(line, source)


class Intents(Base):
    def test_auth_tenant_and_validation(self):
        self.assertEqual(self.client.post("/v1/calls", json=intent(), headers={"Authorization": ""}).status_code, 401)
        self.assertEqual(self.client.post("/v1/calls", json=intent(), headers={"Authorization": "Bearer " + "x" * 32}).status_code, 401)
        self.assertEqual(self.client.post("/v1/calls", json=intent(tenant="other")).status_code, 403)
        self.assertEqual(self.client.post("/v1/calls", json=intent(to="9876543210")).status_code, 422)
        self.assertEqual(self.client.post("/v1/calls", json=intent(to="")).status_code, 422)
        self.assertEqual(self.client.post("/v1/calls", json=intent(owner_approved=False)).status_code, 403)
        self.assertEqual(self.client.post("/v1/calls", json=intent(profile="other@draft")).status_code, 422)
        self.assertEqual(self.client.post("/v1/calls", json=intent(language="Tamil")).status_code, 422)
        self.assertEqual(self.client.post("/v1/calls", json=intent(workspace_id="w1")).status_code, 422)
        self.assertEqual(self.client.post("/v1/calls", json=intent(test="false")).status_code, 422)
        big = intent(reason="x" * 20000)
        self.assertEqual(self.client.post("/v1/calls", json=big).status_code, 413)
        self.run_jobs()
        self.assertEqual(self.telephony.placed, [])

    def test_accepted_reply_passes_the_apps_checks(self):
        res = self.client.post("/v1/calls", json=intent())
        self.assertEqual(res.status_code, 201)
        body = res.json()
        # saas/live.py send(): tenant_id, test exactly false, channel pstn, call_id and state patterns.
        self.assertEqual((body["tenant_id"], body["test"], body["channel"]), ("sandbox", False, "pstn"))
        self.assertRegex(body["call_id"], r"^c_[a-zA-Z0-9_-]{1,96}$")
        self.assertRegex(body["state"], r"^[a-zA-Z0-9_.-]{1,48}$")
        self.assertEqual(self.telephony.placed, [])  # dialling happens after the reply
        self.run_jobs()
        self.assertEqual(self.telephony.placed, [body["call_id"]])
        read = self.client.get("/v1/calls/" + body["call_id"]).json()
        self.assertEqual((read["state"], read["outcome"]), ("completed", "Callback"))
        self.assertEqual(self.client.get("/v1/calls/c_missing").status_code, 404)
        self.assertEqual(self.client.get("/v1/calls/" + body["call_id"], headers={"Authorization": ""}).status_code, 401)

    def test_idempotent_intents_return_the_same_call_and_dial_once(self):
        first = self.call(script=["What are the fees?", "bye"])
        again = self.call()
        self.assertEqual((first.status_code, again.status_code), (201, 200))
        self.assertEqual(again.json()["call_id"], first.json()["call_id"])
        self.assertEqual(self.telephony.placed, [first.json()["call_id"]])
        self.assertEqual(len(self.events()), 1)
        self.assertEqual(self.client.post("/v1/calls", json=intent(to="+910000099999")).status_code, 409)

    def test_test_and_sim_intents_never_reach_telephony(self):
        # Exactly what saas/connectors.py control_plane() sends, and a test flag on a pstn intent.
        sim = {"tenant": "sandbox", "direction": "outbound", "channel": "sim", "to": "", "test": True,
               "owner_approved": False, "reason": "test", "profile": "assistant@draft", "idempotency_key": "voice:s:c1"}
        res = self.client.post("/v1/calls", json=sim)
        self.assertEqual(res.status_code, 201, res.text)
        flagged = self.client.post("/v1/calls", json=intent(test=True, idempotency_key="voice:s:c2"))
        self.run_jobs()
        for reply, channel, test in ((res, "sim", True), (flagged, "pstn", True)):
            body = reply.json()
            self.assertEqual((body["channel"], body["test"], body["state"]), (channel, test, "simulated"))
            # The app's sim bridge polls with GET and checks the same fields.
            read = self.client.get("/v1/calls/" + body["call_id"]).json()
            self.assertEqual((read["tenant_id"], read["test"], read["channel"]), ("sandbox", test, channel))
        self.assertEqual((self.telephony.placed, self.media.rooms, self.brain.calls, self.sent), ([], [], [], []))


class Conversation(Base):
    def test_fee_question_gets_the_approved_answer(self):
        self.call(script=["What are the fees?", "Thank you, bye"])
        event, = self.events()
        self.assertEqual(event["type"], "call.completed")
        lines = event["data"]["transcript"]
        self.assertEqual(lines[0], {"speaker": "agent", "text": self.profiles["assistant@draft"]["greeting"]})
        self.assertIn("The course fee is 45000 rupees for the year.", self.said(event))
        self.assertEqual(self.said(event)[-1], agent.FAREWELL["English"])
        # The Brain answered nothing; it only suggested the outcome, which is in the list.
        self.assertEqual([system.split(".")[0] for system, _ in self.brain.calls], ["Classify this phone call"])
        data = event["data"]
        self.assertEqual((data["outcome"], data["language"], data["number"], data["direction"]),
                         ("Callback", "English", NUMBER, "outbound"))
        self.assertEqual(data["intent_id"], "5f0c1a2b3c4d5e6f7a8b9c0d")
        self.assertEqual(self.telephony.hung, ["fake-" + data["call_id"]])

    def test_marathi_fee_question_with_suffix(self):
        self.call(script=["फीसबद्दल सांगा", "धन्यवाद, बाय"], language="Marathi")
        event, = self.events()
        self.assertIn("The course fee is 45000 rupees for the year.", self.said(event))
        self.assertEqual(self.said(event)[-1], agent.FAREWELL["Marathi"])
        self.assertEqual(event["data"]["language"], "Marathi")

    def test_escalation_keyword_ends_in_escalated(self):
        self.brain.reply = lambda system, turns: "Booked"  # must not be asked
        self.call(script=["What are the fees?", "मला प्रतिनिधीशी बोलायचे आहे"], language="Marathi")
        event, = self.events()
        self.assertEqual(event["data"]["outcome"], "Escalated")
        self.assertEqual(self.said(event)[-1], agent.HANDOFF["Marathi"])
        self.assertEqual(self.brain.calls, [])
        self.assertEqual(self.engine.store.call(event["data"]["call_id"])["reason"], "Caller said “प्रतिनिधी”")

    def test_keyword_wins_over_an_answer_in_english(self):
        self.call(script=["I want a refund of the fees"])
        self.assertEqual(self.events()[0]["data"]["outcome"], "Escalated")

    def test_brain_answers_only_unmatched_questions_inside_the_prompt(self):
        self.brain.reply = lambda system, turns: ("Booked" if system.startswith("Classify")
                                                  else "We offer a science course.")
        self.call(script=["Do you teach science?", "bye"])
        event, = self.events()
        self.assertIn("We offer a science course.", self.said(event))
        system, turns = self.brain.calls[0]
        self.assertIn("The course fee is 45000 rupees for the year.", system)
        self.assertIn("Never invent fees", system)
        self.assertIn("A member of our team will confirm.", system)
        self.assertEqual(turns, [{"role": "user", "text": "Do you teach science?"}])
        self.assertEqual(event["data"]["outcome"], "Booked")

    def test_brain_number_not_in_approved_text_becomes_the_fallback(self):
        self.brain.reply = lambda system, turns: "Callback" if system.startswith("Classify") else "Admission closes on 12 May."
        self.call(script=["When does admission close?", "bye"])
        self.assertIn("A member of our team will confirm.", self.said(self.events()[0]))
        self.assertNotIn("Admission closes on 12 May.", self.said(self.events()[0]))

    def test_brain_unsure_or_down_hands_over(self):
        self.call(script=["Can you waive the deposit?"])  # the default fake says HANDOFF
        self.assertEqual(self.events()[0]["data"]["outcome"], "Escalated")
        self.assertEqual(self.said(self.events()[0])[-1], agent.HANDOFF["English"])

        def down(system, turns):
            raise httpx.ConnectTimeout("down")
        self.brain.reply = down
        self.call(script=["Can you waive the deposit?"], idempotency_key="k2")
        self.assertEqual(self.events()[1]["data"]["outcome"], "Escalated")

    def test_suggested_outcome_outside_the_list_is_escalated(self):
        self.brain.reply = lambda system, turns: "Enrolled"
        self.call(script=["What are your hours?", "bye"])
        call = self.engine.store.call(self.events()[0]["data"]["call_id"])
        self.assertEqual((call["outcome"], call["reason"]), ("Escalated", "Suggested outcome not in the list"))

    def test_on_unanswered_escalates_but_a_goodbye_does_not(self):
        profile = dict(self.profiles["assistant@draft"], escalation={"keywords": [], "on_unanswered": True})
        result = agent.converse(profile, "English", FakeLine(["What are the fees?", "bye"]), self.speech, self.brain,
                                lambda: False)
        self.assertEqual((result.ended, result.outcome), ("goodbye", "Callback"))
        result = agent.converse(profile, "English", FakeLine(["Do you have hostels?"]), self.speech, self.brain,
                                lambda: False)
        self.assertEqual((result.ended, result.reason), ("escalated", "No approved answer matched"))

    def test_silence_hangup_and_max_duration_end_the_call(self):
        profile = self.profiles["assistant@draft"]
        result = agent.converse(profile, "English", FakeLine([None]), self.speech, self.brain, lambda: False)
        self.assertEqual(result.ended, "silence")
        result = agent.converse(profile, "English", FakeLine(["What are the fees?"]), self.speech, self.brain,
                                lambda: True)
        self.assertEqual(result.ended, "hangup")
        ticks = iter(range(0, 10000, 400))
        result = agent.converse(profile, "English", FakeLine(["What are the fees?"] * 5), self.speech, self.brain,
                                lambda: False, clock=lambda: next(ticks), max_seconds=600)
        self.assertEqual(result.ended, "max_duration")

    def test_speech_failure_keeps_the_transcript_and_escalates(self):
        class Broken:
            def speak(self, text, language):
                return text.encode()

            def transcribe(self, audio, language):
                raise httpx.ReadTimeout("slow")
        self.speech = Broken()
        result = agent.converse(self.profiles["assistant@draft"], "English", FakeLine(["hi"]), self.speech,
                                self.brain, lambda: False)
        self.assertEqual((result.outcome, result.ended, len(result.transcript)), ("Escalated", "error", 1))

    def test_caller_hangup_mid_call_completes_with_connected_seconds(self):
        self.client.post("/v1/calls", json=intent())
        self.jobs.pop(0)()  # dial
        self.jobs.pop(0)()  # answer
        ident = self.telephony.placed[0]
        self.clock.now += 42.2
        self.engine.hung_up(ident, "completed")
        self.media.script = ["What are the fees?"]
        self.run_jobs()
        event, = self.events()
        self.assertEqual((event["data"]["seconds"], event["data"]["outcome"]), (43, "Callback"))
        self.assertEqual(self.telephony.hung, [])  # the caller already hung up


class Failed(Base):
    def test_no_answer_and_busy_send_call_failed(self):
        self.call(to=SILENT)
        self.call(to=BUSY, idempotency_key="k2")
        first, second = self.events()
        self.assertEqual((first["type"], first["data"]["reason"]), ("call.failed", "no_answer"))
        self.assertEqual(second["data"]["reason"], "busy")
        self.assertEqual(set(first["data"]), {"call_id", "tenant", "direction", "number", "reason", "started_at", "intent_id"})
        self.assertEqual(self.client.get("/v1/calls/" + first["data"]["call_id"]).json()["reason"], "no_answer")

    def test_provider_refusal_is_a_failed_call(self):
        def refuse(*args):
            raise httpx.ConnectError("refused")
        self.telephony.place_call = refuse
        self.call()
        self.assertEqual(self.events()[0]["data"]["reason"], "failed")


class Callbacks(Base):
    def test_signed_like_the_app_expects(self):
        self.call(script=["What are the fees?", "bye"])
        headers, raw = self.sent[0]
        self.assertTrue(valid(self.secret, headers, raw))
        self.assertFalse(valid("y" * 32, headers, raw))
        self.assertEqual(headers["content-type"], "application/json")
        event = json.loads(raw)
        self.assertRegex(event["id"], r"^[A-Za-z0-9_-]{1,100}$")
        self.assertEqual((set(event), event["version"]), ({"id", "version", "type", "data"}, 1))

    def test_retries_timeouts_and_5xx_with_the_same_event_id_then_clears_the_body(self):
        self.replies = [503, httpx.ReadTimeout("slow"), httpx.ConnectError("down"), 200]
        self.call(script=["bye"])
        ids = {json.loads(raw)["id"] for _, raw in self.sent}
        self.assertEqual((len(self.sent), len(ids), self.waits), (4, 1, [1, 2, 4]))
        self.assertTrue(all(valid(self.secret, h, raw) for h, raw in self.sent))
        with self.engine.store.tx() as db:
            row = db.execute("SELECT * FROM events").fetchone()
        self.assertEqual((row["state"], row["attempts"], row["body"]), ("delivered", 4, None))

    def test_4xx_is_not_retried_and_gives_up_after_the_backoff(self):
        self.replies = [422]
        self.call(script=["bye"])
        self.assertEqual(len(self.sent), 1)
        self.replies = [500] * 10
        self.call(script=["bye"], idempotency_key="k2")
        self.assertEqual(len(self.sent), 1 + 7)
        with self.engine.store.tx() as db:
            states = [r["state"] for r in db.execute("SELECT state FROM events ORDER BY rowid")]
        self.assertEqual(states, ["rejected", "undelivered"])
        # A restart sends the undelivered event again under its own id; calls caught mid-flight go to review.
        self.client.post("/v1/calls", json=intent(idempotency_key="k3"))
        self.engine.recover()
        self.run_jobs()
        self.assertEqual(json.loads(self.sent[-1][1])["id"], json.loads(self.sent[1][1])["id"])
        self.assertEqual(self.client.get("/v1/calls/" + self.client.post("/v1/calls", json=intent(
            idempotency_key="k3")).json()["call_id"]).json()["state"], "review")

    def test_transcript_fits_the_apps_limits(self):
        lines = fit([{"speaker": "caller", "text": "अ" * 5000}] * 800)
        self.assertLessEqual(len(lines), 500)
        self.assertTrue(all(len(line["text"]) <= 2000 for line in lines))
        self.assertLess(len(json.dumps(lines, ensure_ascii=False).encode()), 250_000)


class Webhooks(Base):
    TOKEN = "plivo-test-token"

    def setUp(self):
        super().setUp()
        self.telephony.verify = lambda url, headers: real.plivo_valid(url, headers, self.TOKEN)
        self.telephony.results = {NUMBER: "ringing"}  # the fake waits for webhooks

    def plivo(self, path, params, token=None):
        url = "http://fake.invalid" + path
        nonce = "12345678901234567890"
        mac = base64.b64encode(hmac.new((token or self.TOKEN).encode(), (url + nonce).encode(), hashlib.sha256).digest())
        return self.client.post(path, data=params, headers={"X-Plivo-Signature-V2": mac.decode(),
                                                            "X-Plivo-Signature-V2-Nonce": nonce})

    def placed(self):
        self.client.post("/v1/calls", json=intent())
        self.jobs.pop(0)()  # dial; the fake's own "ringing" job is dropped
        self.jobs.clear()
        return self.engine.store.call(self.telephony.placed[0])

    def test_answer_dials_livekit_and_hangup_fails_an_unanswered_call(self):
        row = self.placed()
        base = f"/plivo/{row['id']}/{row['token']}"
        self.assertEqual(self.plivo(base + "/answer", {"CallUUID": "u1"}, token="wrong").status_code, 401)
        self.assertEqual(self.plivo(f"/plivo/{row['id']}/nottoken/answer", {"CallUUID": "u1"}).status_code, 404)
        res = self.plivo(base + "/hangup", {"CallUUID": "u1", "CallStatus": "busy"})
        self.assertEqual(res.status_code, 204)
        self.assertEqual(self.events()[0]["data"]["reason"], "busy")
        # A late answer for a failed call hangs up instead of joining the room.
        self.assertIn("<Hangup/>", self.plivo(base + "/answer", {"CallUUID": "u1"}).text)

    def test_answer_starts_the_conversation(self):
        row = self.placed()
        res = self.plivo(f"/plivo/{row['id']}/{row['token']}/answer", {"CallUUID": "u1", "CallStatus": "in-progress"})
        self.assertIn(f"<Dial><User>sip:{row['id']}@fake.invalid</User></Dial>", res.text)
        self.media.script = ["bye"]
        self.run_jobs()
        self.assertEqual(self.events()[0]["type"], "call.completed")
        self.assertEqual(self.telephony.hung, ["u1"])

    def test_inbound_off_unless_a_profile_is_named(self):
        self.assertIn("<Hangup/>", self.plivo("/plivo/inbound", {"CallUUID": "u9", "From": "910000012345"}).text)
        self.engine = self.build(VOICE_ENGINE_INBOUND_PROFILE="assistant@draft")
        res = self.plivo("/plivo/inbound", {"CallUUID": "u9", "From": "910000012345"})
        self.assertIn("<Dial><User>sip:c_fake_", res.text)
        self.media.script = ["What are your hours?", "bye"]
        self.run_jobs()
        event, = self.events()
        self.assertEqual((event["data"]["direction"], event["data"]["number"], event["data"]["intent_id"]),
                         ("inbound", NUMBER, None))
        self.assertEqual(self.plivo("/plivo/inbound/hangup", {"CallUUID": "u9", "CallStatus": "completed"}).status_code, 204)


class Settings(Base):
    def test_fake_by_default_and_live_refuses_without_every_key(self):
        self.assertEqual(config.load(self.env).mode, "fake")
        with self.assertRaises(ValueError) as error:
            config.load(self.env | {"VOICE_ENGINE_MODE": "live", "PLIVO_AUTH_ID": "x"})
        message = str(error.exception)
        for name in ("VOICE_ENGINE_PUBLIC_URL", "PLIVO_AUTH_TOKEN", "LIVEKIT_API_SECRET", "SARVAM_API_KEY", "GEMINI_API_KEY"):
            self.assertIn(name, message)
        self.assertNotIn("OPENAI_API_KEY", message)  # no profile uses OpenAI

    def test_refuses_unsafe_or_incomplete_settings(self):
        for change in ({"VOICE_ENGINE_SECRET": "short"}, {"VOICE_ENGINE_TENANT": "bad tenant"},
                       {"VOICE_ENGINE_APP_URL": "http://app.example.test"}, {"VOICE_ENGINE_APP_URL": "https://u:p@app.test"},
                       {"VOICE_ENGINE_MODE": "maybe"}, {"VOICE_ENGINE_PROFILES": str(self.dir / "none.json")},
                       {"VOICE_ENGINE_INBOUND_PROFILE": "other@draft"}, {"VOICE_ENGINE_MAX_SECONDS": "5"}):
            with self.assertRaises(ValueError, msg=change):
                config.load(self.env | change)
        self.assertEqual(config.load(self.env | {"VOICE_ENGINE_APP_URL": "http://127.0.0.1:8133"}).app_url,
                         "http://127.0.0.1:8133")

    def test_profiles_need_escalated_and_supported_languages(self):
        for change in ({"outcomes": ["Callback"]}, {"languages": ["Tamil"]}, {"escalaton": {}}):
            (self.dir / "bad.json").write_text(json.dumps({"assistant@draft": PROFILE_BASE | change}))
            with self.assertRaises(ValueError, msg=change):
                config.load(self.env | {"VOICE_ENGINE_PROFILES": str(self.dir / "bad.json")})

    def test_inactive_profile_refuses_intents(self):
        (self.dir / "off.json").write_text(json.dumps({"assistant@draft": PROFILE_BASE | {"active": False}}))
        self.engine = self.build(VOICE_ENGINE_PROFILES=str(self.dir / "off.json"))
        self.assertEqual(self.client.post("/v1/calls", json=intent()).status_code, 409)

    def test_livekit_token_is_a_signed_jwt(self):
        token = real.livekit_token("APIkey", "s" * 32, "agent-c_1", {"roomJoin": True, "room": "c_1"})
        head, claims, mac = token.split(".")
        expected = base64.urlsafe_b64encode(hmac.new(b"s" * 32, (head + "." + claims).encode(), hashlib.sha256).digest())
        self.assertEqual(mac, expected.rstrip(b"=").decode())
        claims = json.loads(base64.urlsafe_b64decode(claims + "=="))
        self.assertEqual((claims["iss"], claims["sub"], claims["video"]["room"]), ("APIkey", "agent-c_1", "c_1"))
        self.assertGreater(claims["exp"], time.time())


PROFILE_BASE = Base.profiles["assistant@draft"]


class FakeLine:
    def __init__(self, turns):
        self.turns = [None if t is None else t.encode() for t in turns]

    def listen(self, timeout):
        return self.turns.pop(0) if self.turns else None

    def play(self, audio):
        pass

    def close(self):
        pass
