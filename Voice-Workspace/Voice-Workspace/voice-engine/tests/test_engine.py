"""The engine with fake providers: intents, the conversation, terminal events, retries, webhooks and settings."""
import asyncio
import base64
import hashlib
import hmac
import json
import time
from dataclasses import replace
from pathlib import Path

import httpx

from engine import agent, config, real, service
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
        self.assertEqual(self.client.post("/v1/calls", json=intent(to="+440000012345")).status_code, 422)
        big = intent(reason="x" * 20000)
        self.assertEqual(self.client.post("/v1/calls", json=big).status_code, 413)
        self.run_jobs()
        self.assertEqual(self.telephony.placed, [])

    def test_allowed_prefixes_can_be_set(self):
        self.engine = self.build(VOICE_ENGINE_ALLOWED_PREFIXES="+9100000, +44")
        self.assertEqual(self.client.post("/v1/calls", json=intent(to="+440000012345")).status_code, 201)
        self.assertEqual(self.client.post("/v1/calls", json=intent(to="+919876543210", idempotency_key="k2")).status_code, 422)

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

    def test_brain_answers_are_off_by_default(self):
        self.brain.reply = lambda system, turns: "Booked" if system.startswith("Classify") else "We offer science."
        self.call(script=["Do you teach science?", "bye"])
        event, = self.events()
        self.assertIn("A member of our team will confirm.", self.said(event))  # the fallback answer
        self.assertNotIn("We offer science.", self.said(event))
        self.assertEqual([system.split(".")[0] for system, _ in self.brain.calls], ["Classify this phone call"])

    def test_brain_answers_only_unmatched_questions_inside_the_prompt(self):
        self.engine = self.build(VOICE_ENGINE_BRAIN="answers")
        self.brain.reply = lambda system, turns: ("Booked" if system.startswith("Classify")
                                                  else "We offer a science course.")
        self.call(script=["Do you teach science?", "bye"])
        event, = self.events()
        self.assertIn("We offer a science course.", self.said(event))
        system, turns = self.brain.calls[0]
        self.assertIn("The course fee is 45000 rupees for the year.", system)
        self.assertIn("Never invent fees", system)
        self.assertIn("Write every number in digits", system)
        self.assertIn("A member of our team will confirm.", system)
        self.assertEqual(turns, [{"role": "user", "text": "Do you teach science?"}])
        self.assertEqual(event["data"]["outcome"], "Booked")

    def test_brain_number_not_in_approved_text_becomes_the_fallback(self):
        self.engine = self.build(VOICE_ENGINE_BRAIN="answers")
        self.brain.reply = lambda system, turns: "Callback" if system.startswith("Classify") else "Admission closes on 12 May."
        self.call(script=["When does admission close?", "bye"])
        self.assertIn("A member of our team will confirm.", self.said(self.events()[0]))
        self.assertNotIn("Admission closes on 12 May.", self.said(self.events()[0]))

    def test_number_words_currency_and_percent_in_any_language_become_the_fallback(self):
        profile = self.profiles["assistant@draft"]
        for reply in ("The fee is 50,000 rupees.", "The fee is fifty thousand rupees.", "फीस पचास हज़ार रुपये है।",
                      "Yes, we give a 9 percent discount.", "We give 10% off.", "The fee is ₹४५०००.",
                      "फी पन्नास हजार रुपये आहे.", "The fee is Rs. 45000.", "Classes start on the first of June."):
            self.assertEqual(agent.guarded(reply, profile), profile["answer"], reply)
        # Numbers and amounts the approved text already has are fine.
        for reply in ("The course fee is 45000 rupees.", "We are open from 9 am to 6 pm.", "We teach science."):
            self.assertEqual(agent.guarded(reply, profile), reply)

    def test_brain_unsure_or_down_hands_over(self):
        self.engine = self.build(VOICE_ENGINE_BRAIN="answers")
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
        self.assertEqual(set(first["data"]), {"call_id", "tenant", "intent_id", "reason"})  # exactly the contract; no number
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
        # The periodic retry sends the undelivered event again under its own id, and never the rejected one.
        self.engine.retry()
        self.assertEqual(len(self.sent), 1 + 7 + 4)
        self.assertEqual({json.loads(raw)["id"] for _, raw in self.sent[1:]}, {json.loads(self.sent[1][1])["id"]})
        with self.engine.store.tx() as db:
            states = [r["state"] for r in db.execute("SELECT state FROM events ORDER BY rowid")]
        self.assertEqual(states, ["rejected", "delivered"])

    def test_start_up_retries_and_then_keeps_retrying_in_the_background(self):
        self.replies = [500] * 7
        self.call(script=["bye"])
        self.client.post("/v1/calls", json=intent(idempotency_key="k3"))  # caught mid-flight by the "restart"
        with self.client:  # lifespan: recover, then the retry thread runs at once
            deadline = time.time() + 5
            while len(self.sent) < 8 and time.time() < deadline:
                time.sleep(0.01)
        self.assertEqual(len(self.sent), 8)
        self.assertEqual(json.loads(self.sent[-1][1])["id"], json.loads(self.sent[0][1])["id"])
        ident = self.client.post("/v1/calls", json=intent(idempotency_key="k3")).json()["call_id"]
        self.assertEqual(self.engine.store.call(ident)["state"], "review")

    def test_transcript_fits_the_apps_limits(self):
        lines = fit([{"speaker": "caller", "text": "अ" * 5000}] * 800)
        self.assertLessEqual(len(lines), 500)
        self.assertTrue(all(len(line["text"]) <= 2000 for line in lines))
        self.assertLess(len(json.dumps(lines, ensure_ascii=False).encode()), 250_000)


class Recovery(Base):
    def test_restart_hangs_up_ringing_and_connected_calls(self):
        self.telephony.results = {NUMBER: "ringing", BUSY: "answered"}
        self.client.post("/v1/calls", json=intent())
        self.client.post("/v1/calls", json=intent(to=BUSY, idempotency_key="k2"))
        self.jobs.pop(0)()  # dial the first: ringing
        self.jobs.pop(0)()  # dial the second
        self.jobs.clear()  # the fake's answer and hang-up reports never arrive
        second = self.telephony.placed[1]
        self.engine.answered(second, "uuid-live")
        self.jobs.clear()  # the conversation never ran: the process "died"
        hung = []

        def hang_up(provider, ringing=False):
            hung.append((provider, ringing))
            if not ringing:
                raise httpx.ConnectError("down")  # a failure is logged and does not stop recovery
        self.telephony.hang_up = hang_up
        self.engine.recover()
        self.assertEqual(sorted(hung), [("fake-" + self.telephony.placed[0], True), ("uuid-live", False)])
        self.assertEqual({self.engine.store.call(i)["state"] for i in self.telephony.placed}, {"review"})


class Webhooks(Base):
    TOKEN = "plivo-test-token"

    def setUp(self):
        super().setUp()
        self.telephony.verify = lambda url, headers, params: real.plivo_valid(url, headers, params, self.TOKEN)
        self.telephony.results = {NUMBER: "ringing"}  # the fake waits for webhooks
        self.nonce = 0

    def plivo(self, path, params, token=None, nonce=None, signed=None):
        """POST form params with a V3 signature over `signed` (default: the params sent) and a fresh nonce."""
        self.nonce += 1
        nonce = nonce or "nonce-%d" % self.nonce
        mac = real.plivo_v3("http://fake.invalid" + path, signed or params, nonce, token or self.TOKEN)
        return self.client.post(path, data=params, headers={"X-Plivo-Signature-V3": "other," + mac,
                                                            "X-Plivo-Signature-V3-Nonce": nonce})

    def placed(self):
        self.client.post("/v1/calls", json=intent())
        self.jobs.pop(0)()  # dial; the fake's own "ringing" job is dropped
        self.jobs.clear()
        return self.engine.store.call(self.telephony.placed[0])

    def test_v3_signature_matches_a_hand_computed_value(self):
        # base: URL + each param as key then value, sorted by key, then "." and the nonce.
        base = "https://e.test/plivo/inboundCallUUIDu1From910000012345.n1"
        expected = base64.b64encode(hmac.new(b"tok", base.encode(), hashlib.sha256).digest()).decode()
        self.assertEqual(real.plivo_v3("https://e.test/plivo/inbound", {"From": "910000012345", "CallUUID": "u1"},
                                       "n1", "tok"), expected)

    def test_answer_dials_livekit_and_hangup_fails_an_unanswered_call(self):
        row = self.placed()
        base = f"/plivo/{row['id']}/{row['token']}"
        self.assertEqual(self.plivo(base + "/answer", {"CallUUID": "u1"}, token="wrong").status_code, 401)
        self.assertEqual(self.plivo(f"/plivo/{row['id']}/nottoken/answer", {"CallUUID": "u1"}).status_code, 404)
        # A signature for other parameters (V2 signed only the URL) is refused, so the body cannot be swapped.
        forged = self.plivo(base + "/hangup", {"CallUUID": "u1", "CallStatus": "busy"},
                            signed={"CallUUID": "u1", "CallStatus": "in-progress"})
        self.assertEqual(forged.status_code, 401)
        res = self.plivo(base + "/hangup", {"CallUUID": "u1", "CallStatus": "busy"})
        self.assertEqual(res.status_code, 204)
        self.assertEqual(self.sent, [])  # delivered on a background job, not inside the webhook
        self.run_jobs()
        self.assertEqual(self.events()[0]["data"]["reason"], "busy")
        # A late answer for a failed call hangs up instead of joining the room.
        self.assertIn("<Hangup/>", self.plivo(base + "/answer", {"CallUUID": "u1"}).text)

    def test_a_reused_nonce_is_refused(self):
        row = self.placed()
        path = f"/plivo/{row['id']}/{row['token']}/answer"
        self.assertEqual(self.plivo(path, {"CallUUID": "u1"}, nonce="once").status_code, 200)
        self.assertEqual(self.plivo(path, {"CallUUID": "u1"}, nonce="once").status_code, 401)

    def test_answer_starts_the_conversation_once_and_a_repeat_does_not_hang_up(self):
        row = self.placed()
        path = f"/plivo/{row['id']}/{row['token']}/answer"
        res = self.plivo(path, {"CallUUID": "u1", "CallStatus": "in-progress"})
        dialled = f"<Dial><User>sip:{row['id']}@fake.invalid</User></Dial>"
        self.assertIn(dialled, res.text)
        self.assertIn(dialled, self.plivo(path, {"CallUUID": "u1", "CallStatus": "in-progress"}).text)
        self.assertEqual(len(self.jobs), 1)  # one conversation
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

    def test_a_repeated_inbound_call_id_is_one_call_and_one_event(self):
        self.engine = self.build(VOICE_ENGINE_INBOUND_PROFILE="assistant@draft")
        first = self.plivo("/plivo/inbound", {"CallUUID": "u7", "From": "910000012345"})
        again = self.plivo("/plivo/inbound", {"CallUUID": "u7", "From": "910000012345"})  # fresh nonce, same call
        self.assertEqual(first.text, again.text)
        self.media.script = ["bye"]
        self.run_jobs()
        self.assertEqual(len(self.events()), 1)
        self.assertEqual(self.media.rooms, [self.events()[0]["data"]["call_id"]])
        with self.engine.store.tx() as db:
            self.assertEqual(db.execute("SELECT count(*) n FROM calls WHERE provider='u7'").fetchone()["n"], 1)

    def test_handlers_run_engine_work_off_the_event_loop(self):
        """SQLite, vendor calls and event delivery never run on the web server's event loop."""
        seen = {}

        def watch(name, work):
            def run(*args, **kwargs):
                try:
                    asyncio.get_running_loop()
                    seen[name] = "event loop"
                except RuntimeError:
                    seen[name] = "worker thread"
                return work(*args, **kwargs)
            return run
        self.engine = self.build(VOICE_ENGINE_INBOUND_PROFILE="assistant@draft")
        for name in ("create", "answered", "hung_up", "inbound"):
            setattr(self.engine, name, watch(name, getattr(self.engine, name)))
        self.engine.store.fresh = watch("nonce", self.engine.store.fresh)
        row = self.placed()
        self.plivo(f"/plivo/{row['id']}/{row['token']}/answer", {"CallUUID": "u1"})
        self.plivo(f"/plivo/{row['id']}/{row['token']}/hangup", {"CallUUID": "u1", "CallStatus": "completed"})
        self.plivo("/plivo/inbound", {"CallUUID": "u2", "From": "910000012345"})
        self.plivo("/plivo/inbound/hangup", {"CallUUID": "u2", "CallStatus": "completed"})
        self.assertEqual(seen, dict.fromkeys(("create", "answered", "hung_up", "inbound", "nonce"), "worker thread"))


class Settings(Base):
    def test_mode_is_required_and_live_refuses_without_every_key(self):
        self.assertEqual(config.load(self.env).mode, "fake")
        with self.assertRaises(ValueError) as error:
            config.load({k: v for k, v in self.env.items() if k != "VOICE_ENGINE_MODE"})
        self.assertIn("VOICE_ENGINE_MODE must be set", str(error.exception))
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
                       {"VOICE_ENGINE_INBOUND_PROFILE": "other@draft"}, {"VOICE_ENGINE_MAX_SECONDS": "5"},
                       {"VOICE_ENGINE_APP_URL": "https://app.example.test"},  # fake mode: this machine only
                       {"VOICE_ENGINE_BRAIN": "on"}, {"VOICE_ENGINE_ALLOWED_PREFIXES": "91"}):
            with self.assertRaises(ValueError, msg=change):
                config.load(self.env | change)
        self.assertEqual(config.load(self.env | {"VOICE_ENGINE_APP_URL": "http://127.0.0.1:8133"}).app_url,
                         "http://127.0.0.1:8133")

    def test_fake_mode_withholds_events_unless_asked(self):
        self.engine = self.build(VOICE_ENGINE_FAKE_EVENTS="")
        self.call(script=["bye"])
        self.assertEqual(self.sent, [])
        with self.engine.store.tx() as db:
            self.assertEqual(db.execute("SELECT state FROM events").fetchone()["state"], "withheld")
        self.engine.retry()
        self.assertEqual(self.sent, [])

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


STAFF = "+910000000777"
TRANSFER = {"number": STAFF, "hours": {"start": 0, "end": 24}, "announce": True,
            "caller": {"name": "Sample Lead", "reference": "l-1"}}
REFUND = ["What are the fees?", "I want a refund"]  # "refund" is an escalation keyword in the example profile


class Transfers(Base):
    def escalated(self, transfer=TRANSFER, **changes):
        """An outbound call that escalates on its second turn. Returns (event data, call id)."""
        self.call(script=REFUND, transfer=transfer, **changes)
        event = self.events()[-1]
        return event["data"], event["data"]["call_id"]

    def test_connected_transfer_briefs_staff_bridges_and_reports_the_staff_leg(self):
        bridge = self.telephony.transfer

        def talk(call_id, room, to_room):  # caller and staff talk for 64.2 s after the bridge, then hang up
            self.clock.now += 64.2
            bridge(call_id, room, to_room)
        self.telephony.transfer = talk
        data, ident = self.escalated()
        self.assertEqual(data["transfer"], {"attempted": True, "connected": True, "seconds": 65})
        self.assertEqual(data["outcome"], "Escalated")
        self.assertEqual(data["seconds"], 65)  # the caller leg, still the billed time
        self.assertEqual(self.said({"data": data})[-1], agent.CONNECTING["English"])
        self.assertNotIn(agent.HANDOFF["English"], self.said({"data": data}))
        self.assertEqual(self.telephony.staff, [(ident, STAFF, ident + "-staff", 25)])
        self.assertEqual(self.telephony.bridged, [(ident, ident + "-staff", ident)])
        self.assertIn(service.HOLD, self.media.played[ident])
        summary = ("Call transfer from the AI assistant. Caller: Sample Lead. Reference: l-1. Language: English. "
                   "Reason: Caller said “refund”. Last question: I want a refund")
        self.assertEqual(self.media.played[ident + "-staff"], [summary.encode()])
        self.assertEqual(self.telephony.hung, [])  # the caller hung up; the engine did not
        self.assertEqual(self.telephony.dropped, [ident])

    def test_unanswered_busy_declined_or_failed_promises_a_call_back(self):
        dial = self.telephony.dial_staff

        def broken(*args):
            raise httpx.ConnectError("down")
        for n, status in enumerate(("no-answer", "busy", "declined", "failed", "error")):
            with self.subTest(status=status):
                self.telephony.results[STAFF] = status
                self.telephony.dial_staff = broken if status == "error" else dial
                with self.assertLogs("voice-engine", "INFO") as logs:
                    data, ident = self.escalated(idempotency_key="k%d" % n)
                self.assertNotIn(STAFF[3:], "\n".join(logs.output))  # never a number in the logs
                self.assertEqual(data["transfer"], {"attempted": True, "connected": False, "seconds": 0})
                self.assertEqual(self.said({"data": data})[-2:], [agent.CONNECTING["English"], agent.HANDOFF["English"]])
                self.assertEqual((data["outcome"], self.engine.store.call(ident)["reason"]), ("Escalated", "Caller said “refund”"))
                self.assertNotIn(ident + "-staff", self.media.played)  # nobody was briefed
                self.assertIn(ident, self.telephony.dropped)
        self.assertEqual(self.telephony.bridged, [])

    def test_a_failed_bridge_also_promises_a_call_back(self):
        def refuse(*args):
            raise httpx.ReadTimeout("slow")
        self.telephony.transfer = refuse
        data, ident = self.escalated()
        self.assertEqual((data["transfer"]["connected"], self.said({"data": data})[-1]), (False, agent.HANDOFF["English"]))
        self.assertEqual(self.telephony.dropped, [ident])

    def test_caller_who_hangs_up_while_staff_rings_is_not_bridged(self):
        def dial(call_id, to, room, ring_timeout):
            self.engine.hung_up(call_id, "completed")
            return "answered"
        self.telephony.dial_staff = dial
        data, ident = self.escalated()
        self.assertEqual(data["transfer"], {"attempted": True, "connected": False, "seconds": 0})
        self.assertEqual(self.said({"data": data})[-1], agent.CONNECTING["English"])  # no promise to someone gone
        self.assertEqual((self.telephony.bridged, self.telephony.dropped), ([], [ident]))
        self.assertNotIn(ident + "-staff", self.media.played)

    def test_staff_who_hang_up_first_end_the_call_without_dead_air(self):
        self.clock.step = 1.0  # every clock read is a second, so a wait until the time limit would show

        def bridge(call_id, room, to_room):  # staff talk for 30 s and hang up; the caller stays on
            self.telephony.bridged.append(call_id)
            self.clock.now += 30
        self.telephony.transfer = bridge
        data, ident = self.escalated()
        self.assertTrue(data["transfer"]["connected"])
        self.assertTrue(30 <= data["transfer"]["seconds"] < 40, data)
        self.assertLess(data["seconds"], 60)  # not the 600 s time limit
        self.assertEqual(self.waits, [])
        self.assertEqual(self.telephony.hung, ["fake-" + ident])  # the engine hung up the caller
        self.assertEqual(self.telephony.dropped, [ident])
        self.assertNotIn(agent.HANDOFF["English"], self.said({"data": data}))  # no promise after a conversation

    def test_a_caller_already_gone_is_never_connected_or_staff_rung(self):
        transcribe, speak = self.speech.transcribe, self.speech.speak

        def heard(audio, language):  # the caller hangs up right after the words that escalate
            text = transcribe(audio, language)
            if "refund" in text:
                self.engine.hung_up(self.telephony.placed[-1], "completed")
            return text
        self.speech.transcribe = heard
        data, _ = self.escalated(idempotency_key="k1")
        self.assertNotIn("transfer", data)
        self.assertNotIn(agent.CONNECTING["English"], self.said({"data": data}))
        self.speech.transcribe = transcribe

        def line(text, language):  # the caller hangs up during the connecting line
            if text == agent.CONNECTING["English"]:
                self.engine.hung_up(self.telephony.placed[-1], "completed")
            return speak(text, language)
        self.speech.speak = line
        data, _ = self.escalated(idempotency_key="k2")
        self.assertEqual(data["transfer"], {"attempted": False, "connected": False, "seconds": 0})
        self.assertEqual(self.said({"data": data})[-1], agent.CONNECTING["English"])
        self.assertEqual(self.telephony.staff, [])

    def test_hold_audio_failing_while_staff_ring_still_drops_a_late_answer(self):
        order, connect, drop = [], self.media.connect, self.telephony.drop_staff

        def dial(call_id, to, room, ring_timeout):
            time.sleep(0.1)
            order.append("answered")
            return "answered"

        def broken_hold(room):
            channel = connect(room)
            play = channel.play

            def hold(audio):
                if audio == service.HOLD:
                    raise RuntimeError("media gone")
                play(audio)
            channel.play = hold
            return channel
        self.telephony.dial_staff, self.media.connect = dial, broken_hold
        self.telephony.drop_staff = lambda *args: (order.append("dropped"), drop(*args))
        data, _ = self.escalated()
        time.sleep(0.2)  # a worker still ringing would answer now
        self.assertEqual(order, ["answered", "dropped"])
        self.assertFalse(data["transfer"]["connected"])

    def test_without_announce_the_staff_member_hears_no_summary(self):
        data, ident = self.escalated(transfer=TRANSFER | {"announce": False})
        self.assertTrue(data["transfer"]["connected"])
        self.assertNotIn(ident + "-staff", self.media.played)

    def test_outside_its_hours_no_number_or_a_disallowed_prefix_is_the_old_call_back(self):
        hour = int(self.clock.now + service.IST) // 3600 % 24
        closed = {"start": 0, "end": hour} if hour else {"start": 1, "end": 24}
        cases = {"outside hours": TRANSFER | {"hours": closed}, "no number": None,
                 "disallowed prefix": TRANSFER | {"number": "+440000000777"}}
        for n, (case, transfer) in enumerate(cases.items()):
            with self.subTest(case):
                data, ident = self.escalated(transfer=transfer, idempotency_key="k%d" % n)
                self.assertNotIn("transfer", data)
                self.assertEqual(self.said({"data": data})[-1], agent.HANDOFF["English"])
                self.assertNotIn(agent.CONNECTING["English"], self.said({"data": data}))
        self.assertEqual((self.telephony.staff, self.telephony.dropped), ([], []))

    def test_transfers_off_in_live_mode_without_a_trunk(self):
        self.engine.settings = replace(self.engine.settings, transfers=False)
        data, _ = self.escalated()
        self.assertNotIn("transfer", data)
        self.assertEqual(self.telephony.staff, [])

    def test_sim_and_test_intents_never_transfer_or_keep_the_staff_number(self):
        sim = intent(channel="sim", to="", test=True, owner_approved=False, transfer=TRANSFER, idempotency_key="s1")
        self.assertEqual(self.client.post("/v1/calls", json=sim).json()["state"], "simulated")
        self.call(script=REFUND, test=True, transfer=TRANSFER, idempotency_key="s2")
        with self.engine.store.tx() as db:
            self.assertEqual(db.execute("SELECT count(*) n FROM transfers").fetchone()["n"], 0)
        self.assertEqual((self.telephony.staff, self.sent), ([], []))

    def test_transfer_fields_are_validated(self):
        for bad in (TRANSFER | {"number": "9876543210"}, TRANSFER | {"hours": {"start": 9, "end": 9}},
                    TRANSFER | {"extra": 1}, TRANSFER | {"announce": "yes"}, TRANSFER | {"caller": {"phone": STAFF}}):
            self.assertEqual(self.client.post("/v1/calls", json=intent(transfer=bad)).status_code, 422, bad)
        # A staff number outside the allowed prefixes is accepted but never dialled (tested above).
        self.assertEqual(self.client.post("/v1/calls", json=intent(transfer=TRANSFER | {"number": "+440000000777"})).status_code, 201)

    def test_inbound_calls_use_the_profiles_transfer(self):
        profiles = {"assistant@draft": PROFILE_BASE | {"transfer": {k: TRANSFER[k] for k in ("number", "hours")}}}
        (self.dir / "transfer.json").write_text(json.dumps(profiles))
        self.engine = self.build(VOICE_ENGINE_PROFILES=str(self.dir / "transfer.json"),
                                 VOICE_ENGINE_INBOUND_PROFILE="assistant@draft", VOICE_ENGINE_TRANSFER_RING_SECONDS="40")
        self.media.script = ["I want a refund"]
        ident = self.engine.inbound("u-t1", NUMBER)
        self.run_jobs()
        self.assertTrue(self.events()[0]["data"]["transfer"]["connected"])
        self.assertEqual(self.telephony.staff, [(ident, STAFF, ident + "-staff", 40)])
        self.assertEqual(self.media.played[ident + "-staff"], [b"Call transfer from the AI assistant. Caller name not known. "
                                                               b"Language: English. Reason: Caller said \xe2\x80\x9crefund\xe2\x80\x9d. "
                                                               b"Last question: I want a refund"])

    def test_a_detected_language_carries_into_the_transfer(self):
        """An inbound caller detected as Hindi hears the connecting line in Hindi, and staff are told Hindi."""
        profiles = {"assistant@draft": PROFILE_BASE | {"transfer": {k: TRANSFER[k] for k in ("number", "hours")}}}
        (self.dir / "transfer.json").write_text(json.dumps(profiles))
        self.engine = self.build(VOICE_ENGINE_PROFILES=str(self.dir / "transfer.json"),
                                 VOICE_ENGINE_INBOUND_PROFILE="assistant@draft")
        self.media.script = ["मुझे फीस के बारे में बताइए", "I want a refund"]
        ident = self.engine.inbound("u-t2", NUMBER)
        self.run_jobs()
        data = self.events()[0]["data"]
        self.assertEqual(data["language"], "Hindi")
        self.assertTrue(data["transfer"]["connected"])
        self.assertIn(agent.CONNECTING["Hindi"], self.said({"data": data}))
        self.assertNotIn(agent.CONNECTING["English"], self.said({"data": data}))
        self.assertIn(b"Language: Hindi.", self.media.played[ident + "-staff"][0])

    def test_summary_is_deterministic_and_has_nothing_the_call_did_not_produce(self):
        transcript = [{"speaker": "agent", "text": "Hello, I am the AI assistant at Sample Academy."},
                      {"speaker": "caller", "text": "My number is +910000012345, what are the fees?"},
                      {"speaker": "agent", "text": "The course fee is 45000 rupees for the year."},
                      {"speaker": "caller", "text": "मला प्रतिनिधीशी बोलायचे आहे"}]
        first = agent.summary("Marathi", "Caller said “प्रतिनिधी”", transcript, {"name": "Sample", "reference": ""})
        self.assertEqual(first, agent.summary("Marathi", "Caller said “प्रतिनिधी”", list(transcript),
                                              {"name": "Sample", "reference": ""}))
        self.assertEqual(first, "Call transfer from the AI assistant. Caller: Sample. Language: Marathi. "
                                "Reason: Caller said “प्रतिनिधी”. Last question: मला प्रतिनिधीशी बोलायचे आहे")
        for absent in ("45000", "+91", "Sample Academy", "Reference"):  # agent lines, earlier turns, empty fields
            self.assertNotIn(absent, first)
        self.assertEqual(agent.summary("English", "No approved answer matched", []),
                         "Call transfer from the AI assistant. Caller name not known. Language: English. "
                         "Reason: No approved answer matched.")

    def test_the_example_profile_turns_on_no_transfer(self):
        self.assertNotIn("transfer", PROFILE_BASE)  # copied as is, it must not ring anyone

    def test_ring_timeout_setting(self):
        self.assertEqual(config.load(self.env).ring_seconds, 25)
        for bad in ("2", "61", "x"):
            with self.assertRaises(ValueError):
                config.load(self.env | {"VOICE_ENGINE_TRANSFER_RING_SECONDS": bad})


class LiveKitSip(Base):
    """The unverified real staff-leg adapter, against a mock transport (no network)."""
    def adapter(self, handle):
        sip = real.PlivoLiveKit("id", "token", "+910000000001", "wss://lk.test", "APIkey", "s" * 32, "ST_trunk")
        sip.http = httpx.Client(transport=httpx.MockTransport(handle))
        return sip

    def test_sip_status_codes_become_dial_results(self):
        seen = []

        def handle(request):
            seen.append(json.loads(request.read()))
            code = seen[-1]["sip_call_to"][-3:]
            return httpx.Response(200, json={}) if code == "200" else httpx.Response(
                400, json={"code": "unavailable", "meta": {"sip_status_code": code}})
        sip = self.adapter(handle)
        results = [sip.dial_staff("c_1", "+910000000" + code, "c_1-staff", 25) for code in ("200", "486", "603", "480", "500")]
        self.assertEqual(results, ["answered", "busy", "declined", "no-answer", "failed"])
        self.assertEqual((seen[0]["participant_identity"], seen[0]["ringing_timeout"], seen[0]["wait_until_answered"]),
                         ("staff-c_1", "25s", True))
