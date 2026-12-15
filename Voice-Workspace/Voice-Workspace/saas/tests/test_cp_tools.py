"""Control Plane bridge (W3): signed profile fetch, the tool gateway, intent profile and slots, and the optional
call.completed extras. Other builders' functions (profiles, sources, guard, ops) are patched. Mocked HTTP only.
Fictional +91 00000 numbers."""
import hashlib
import hmac
import json
import os
from unittest.mock import ANY, patch

import core
from tests.test_live_voice import NEW, NUMBER, OTHER, Live, reply

TOOLS = {"next_batches", "search_knowledge", "save_lead_details", "reserve_seat", "send_whatsapp_details",
         "schedule_callback", "transfer_to_human", "note_unanswered", "opt_out", "data_deletion_request",
         "machine_answered", "end_call"}
MIDNIGHT = 1765650600  # 00:00 IST
HOUR = 3600
STAFF = "+910000000777"


def sign(secret, ts, message):
    return "sha256=" + hmac.new(secret.encode(), ts.encode() + b"." + message, hashlib.sha256).hexdigest()


class Bridge(Live):
    def setUp(self):
        super().setUp()
        self.tools_on = set(TOOLS)
        self.profiles = {}  # (agent, stage) -> profile
        for cm in (patch("profiles.enabled_tools", side_effect=lambda db, space, agent: self.tools_on),
                   patch("profiles.export", side_effect=lambda db, space, agent, stage: self.profiles.get((agent, stage)))):
            cm.start()
            self.addCleanup(cm.stop)

    def profile(self, stage="live", agent=None):
        agent = agent or self.agent
        self.profiles[(agent, stage)] = {"schema": "voice.profile/1", "agent": agent, "stage": stage, "revision": 3,
                                         "facts": ["Next batch starts 5 January. Fee ₹40,000."]}
        return self.profiles[(agent, stage)]

    def body(self, tool, args=None, **changes):
        self.serial += 1
        return dict(id="tool_%d" % self.serial, version=1, tenant="sandbox", call_id="c_call1", agent=self.agent,
                    number=NUMBER, tool=tool, args=args or {}) | changes

    def post(self, body, secret=None, at=None, raw=None, signature=None):
        raw = raw if raw is not None else json.dumps(body).encode()
        ts = str(core.now() if at is None else at)
        return self.client_for().post("/api/control-plane/tools", content=raw, headers={
            "X-Voice-Client": "", "Content-Type": "application/json", "X-Voice-Time": ts,
            "X-Voice-Signature": signature or sign(secret or self.secret, ts, raw)})

    def tool(self, tool, args=None, **changes):
        return self.post(self.body(tool, args, **changes))

    def fetch(self, query="stage=live", agent=None, signed=None, at=None, secret=None):
        path = "/api/control-plane/agents/%s/profile" % (agent or self.agent)
        ts = str(core.now() if at is None else at)
        message = (signed or "GET " + path + "?" + query).encode()
        return self.client_for().get(path + "?" + query, headers={
            "X-Voice-Time": ts, "X-Voice-Signature": sign(secret or self.secret, ts, message)})


class Signing(Bridge):
    def test_tool_signature_bad_stale_and_tampered(self):
        body = self.body("schedule_callback", {"at": core.now() + HOUR, "who": "ai"})
        self.assertEqual(self.post(body, secret="x" * 32).status_code, 401)
        self.assertEqual(self.post(body, signature="sha256=" + "0" * 64).status_code, 401)
        self.assertEqual(self.post(body, at=core.now() - 301).status_code, 401)
        self.assertEqual(self.post(body, at=core.now() + 301).status_code, 401)
        ts = str(core.now())
        tampered = json.dumps(body | {"args": {"at": core.now() + 2 * HOUR, "who": "ai"}}).encode()
        r = self.client_for().post("/api/control-plane/tools", content=tampered, headers={
            "X-Voice-Time": ts, "X-Voice-Signature": sign(self.secret, ts, json.dumps(body).encode())})
        self.assertEqual(r.status_code, 401)
        self.assertEqual(self.query("SELECT * FROM cp_tool_calls"), [])
        self.assertEqual(self.query("SELECT * FROM callbacks"), [])
        self.assertEqual(self.post(body, at=core.now() - 290).status_code, 200)

    def test_live_off_is_404_for_both_endpoints(self):
        self.profile()
        del os.environ["VOICE_LIVE_CALLS"]
        self.assertEqual(self.tool("end_call").status_code, 404)
        self.assertEqual(self.fetch().status_code, 404)
        os.environ.update(VOICE_LIVE_CALLS="1", VOICE_CP_SECRET="short")
        self.assertEqual(self.post(self.body("end_call"), secret="short").status_code, 404)

    def test_tenant_size_and_strict_fields(self):
        self.assertEqual(self.tool("end_call", tenant="another").status_code, 403)
        self.assertEqual(self.tool("end_call", args={"outcome": "x" * 40, "pad": "y" * 33000}).status_code, 413)
        for bad in (self.body("end_call") | {"workspace": self.space}, self.body("end_call") | {"space": self.space},
                    self.body("end_call", {"extra": 1}), self.body("unknown_tool"), self.body("end_call", version=2),
                    self.body("schedule_callback", {"at": "soon", "who": "ai"}),
                    self.body("schedule_callback", {"at": core.now(), "who": "robot"}),
                    self.body("note_unanswered", {"question": "q" * 301}),
                    self.body("save_lead_details", {"goal": "g" * 201}),
                    self.body("opt_out", {"scope": "sms"}), self.body("end_call", number="9876543210"),
                    self.body("end_call", call_id="abc"), self.body("end_call", intent_id="XYZ")):
            self.assertEqual(self.post(bad).status_code, 422, bad)
        body = self.body("end_call")
        del body["number"]
        self.assertEqual(self.post(body).status_code, 422)
        self.assertEqual(self.query("SELECT * FROM cp_tool_calls"), [])


class Profile(Bridge):
    def test_live_and_draft_and_404(self):
        live, draft = self.profile("live"), self.profile("draft")
        self.assertEqual(self.fetch().json(), live)
        self.assertEqual(self.fetch("stage=draft").json(), draft)
        del self.profiles[(self.agent, "draft")]
        self.assertEqual(self.fetch("stage=draft").status_code, 404)
        for query in ("stage=other", "stage=live&stage=draft", "stage=live&x=1", "x=1", ""):
            self.assertEqual(self.fetch(query).status_code, 422, query)

    def test_signature_binds_method_path_query_and_time(self):
        self.profile("live")
        self.profile("draft")
        path = "/api/control-plane/agents/%s/profile" % self.agent
        self.assertEqual(self.fetch(signed="POST " + path + "?stage=live").status_code, 401)
        self.assertEqual(self.fetch(signed="GET /api/control-plane/agents/other/profile?stage=live").status_code, 401)
        self.assertEqual(self.fetch(signed="GET " + path + "?stage=draft").status_code, 401)
        self.assertEqual(self.fetch(signed="GET " + path + "stage=live").status_code, 401)
        self.assertEqual(self.fetch(at=core.now() - 301).status_code, 401)
        self.assertEqual(self.fetch(secret="x" * 32).status_code, 401)
        r = self.client_for().get(path + "?stage=live")
        self.assertEqual(r.status_code, 401)
        self.assertEqual(self.fetch().status_code, 200)

    def test_agent_of_another_workspace_is_unknown(self):
        other = self.create("Other")
        foreign = self.client.get("/api/spaces/" + other).json()["agents"][0]["id"]
        self.profile("live", agent=foreign)
        self.assertEqual(self.fetch(agent=foreign).status_code, 404)


class Gateway(Bridge):
    def test_replay_returns_the_stored_result(self):
        body = self.body("schedule_callback", {"at": core.now() + HOUR, "who": "ai"})
        first = self.post(body)
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(self.post(body).json(), first.json())
        # Same id with other input: still the stored result, nothing new.
        self.assertEqual(self.post(body | {"args": {"at": core.now() + 5 * HOUR, "who": "human"}}).json(), first.json())
        self.assertEqual(len(self.query("SELECT * FROM callbacks")), 1)
        self.assertEqual(self.query("SELECT tool,call_id FROM cp_tool_calls"),
                         [{"tool": "schedule_callback", "call_id": "c_call1"}])

    def test_failed_tool_call_is_not_stored_and_can_be_sent_again(self):
        self.tools_on = {"end_call"}
        body = self.body("note_unanswered", {"question": "Is there a weekend batch?"})
        self.assertEqual(self.post(body).status_code, 403)
        self.tools_on = set(TOOLS)
        self.assertEqual(self.post(body).json(), {"ok": True, "result": {"noted": True}})

    def test_disabled_tool_is_403_except_end_call(self):
        self.tools_on = set()
        for tool, args in (("next_batches", {}), ("opt_out", {}), ("reserve_seat", {})):
            self.assertEqual(self.tool(tool, args).status_code, 403, tool)
        self.assertEqual(self.tool("end_call", {"outcome": "Callback"}).json(),
                         {"ok": True, "result": {"acknowledged": True}})
        self.assertEqual(self.tool("machine_answered").status_code, 403)

    def test_lead_by_number_by_intent_and_new_caller_without_opt_in(self):
        self.tool("end_call")
        self.assertEqual(len(self.query("SELECT * FROM leads")), 1)
        self.tool("end_call", number=NEW)
        created = self.query("SELECT l.voice,l.whatsapp,p.phone FROM leads l JOIN lead_phones p ON p.lead=l.id "
                             "WHERE p.phone=?", NEW)
        self.assertEqual(created, [{"voice": 0, "whatsapp": 0, "phone": NEW}])
        # With an intent: the intent's lead, whatever the number says.
        intent = self.intent()
        self.tool("save_lead_details", {"goal": "Data job"}, intent_id=intent, number=OTHER, call_id="c_live1")
        self.assertEqual(self.query("SELECT lead,goal FROM lead_details"), [{"lead": self.lead_id, "goal": "Data job"}])
        self.assertEqual(self.tool("end_call", intent_id="b" * 24).status_code, 422)
        self.assertEqual(self.tool("end_call", intent_id=intent, call_id="c_other").status_code, 409)

    def intent(self):
        with patch("live.httpx.post", return_value=reply()) as post:
            self.start(self.campaign([self.lead_id]))
        return post.call_args.kwargs["json"]["intent_id"]

    def test_payload_cannot_reach_another_workspace(self):
        other = self.create("Other")
        foreign = self.client.get("/api/spaces/" + other).json()["agents"][0]["id"]
        self.assertEqual(self.tool("end_call", agent=foreign).status_code, 422)
        # An intent of the other workspace is unknown here.
        lead = self.client.post("/api/spaces/" + other + "/leads", json=dict(
            name="Elsewhere", reference="o-1", voice=True, whatsapp=True, evidence="Form", phone=OTHER)).json()["id"]
        with core.tx() as db:
            campaign = core.uid()
            db.execute("INSERT INTO campaigns VALUES(?,?,?,?,?,'running',?)", (other, campaign, "X", foreign, "English",
                                                                               core.now()))
            db.execute("INSERT INTO audience(space,campaign,lead,state) VALUES(?,?,?,'dialing')", (other, campaign, lead))
            db.execute("INSERT INTO live_audience VALUES(?,?,?,?,'dialing',NULL,NULL,?)",
                       (other, campaign, lead, "a" * 24, core.now()))
            # A stored result under the same id in the other workspace is not this workspace's replay.
            db.execute("INSERT INTO cp_tool_calls VALUES(?,?,?,?,?,?)", (other, "tool_x", "c_call1", "end_call",
                                                                         '{"ok": false, "say": "theirs"}', core.now()))
        self.assertEqual(self.tool("end_call", intent_id="a" * 24, number=OTHER).status_code, 422)
        self.assertEqual(self.tool("end_call", id="tool_x").json(), {"ok": True, "result": {"acknowledged": True}})
        # A number known only in the other workspace is a new caller here; nothing lands there.
        self.tool("send_whatsapp_details", number=OTHER)
        self.assertEqual(len(self.query("SELECT * FROM leads WHERE space=?", other)), 1)
        self.assertEqual(self.query("SELECT * FROM whatsapp_details"), [])
        self.assertEqual({r["space"] for r in self.query("SELECT space FROM cp_tool_calls WHERE id!='tool_x'")},
                         {self.space})


class Tools(Bridge):
    def test_next_batches_returns_live_facts(self):
        self.assertEqual(self.tool("next_batches").json(), {"ok": True, "result": {"facts": []}})
        self.profile("draft")
        self.assertEqual(self.tool("next_batches").json()["result"]["facts"], [])  # the draft is not served
        self.profile("live")
        self.assertEqual(self.tool("next_batches").json()["result"]["facts"],
                         ["Next batch starts 5 January. Fee ₹40,000."])

    def test_search_knowledge(self):
        hits = [{"source": "s1", "title": "Fees", "text": "The fee is ₹40,000."}]
        with patch("sources.search", return_value=hits) as search:
            r = self.tool("search_knowledge", {"query": "What are the fees?"})
        search.assert_called_once_with(ANY, self.space, self.agent, "What are the fees?")
        self.assertEqual(r.json(), {"ok": True, "result": {"found": True, "results": hits}})
        self.assertEqual(self.tool("search_knowledge", {"query": "Parking?"}).json(),
                         {"ok": True, "result": {"found": False, "say": "A counsellor will confirm that."}})

    def test_save_lead_details_merges(self):
        self.assertEqual(self.tool("save_lead_details", {"profession": "Teacher", "goal": "Data job"}).json(),
                         {"ok": True, "result": {"saved": ["goal", "profession"]}})
        self.tool("save_lead_details", {"experience": "3 years", "goal": "Analyst"})
        self.assertEqual(self.query("SELECT lead,profession,experience,goal,interest,notes FROM lead_details"),
                         [{"lead": self.lead_id, "profession": "Teacher", "experience": "3 years", "goal": "Analyst",
                           "interest": None, "notes": None}])

    def test_reserve_seat_is_refused(self):
        self.assertEqual(self.tool("reserve_seat", {"programme": "Data"}).json(),
                         {"ok": False, "say": "A counsellor will help you reserve a seat."})

    def test_send_whatsapp_details_once_and_only_with_consent(self):
        refused = {"ok": False, "say": "A counsellor will share the details with you."}
        self.assertEqual(self.tool("send_whatsapp_details").json(), refused)  # no WhatsApp opt-in
        self.client.put(self.url + "/leads/" + self.lead_id, json=dict(name="Sample", reference="l-1", voice=True,
                        whatsapp=True, evidence="Form", version=1, phone=NUMBER))
        self.assertEqual(self.tool("send_whatsapp_details").json(), {"ok": True, "result": {"marked": True}})
        self.assertEqual(self.tool("send_whatsapp_details").json(),
                         {"ok": True, "result": {"marked": True, "duplicate": True}})
        self.tool("send_whatsapp_details", call_id="c_call2")
        self.assertEqual(self.query("SELECT call_id,lead FROM whatsapp_details ORDER BY call_id"),
                         [{"call_id": "c_call1", "lead": self.lead_id}, {"call_id": "c_call2", "lead": self.lead_id}])
        # Do-not-contact wins over the opt-in.
        self.client.put(self.url + "/leads/" + self.lead_id, json=dict(name="Sample", reference="l-1", voice=True,
                        whatsapp=True, dnc=True, version=2))
        self.assertEqual(self.tool("send_whatsapp_details", call_id="c_call3").json(), refused)
        self.assertEqual(len(self.query("SELECT * FROM whatsapp_details")), 2)

    def test_schedule_callback_is_moved_inside_calling_hours(self):
        del os.environ["VOICE_CALLING_HOURS"]  # the default pack's 9:00-21:00 IST
        ten = MIDNIGHT + 10 * HOUR
        with patch("cp_tools.now", return_value=ten):
            cases = ((MIDNIGHT + 22 * HOUR, MIDNIGHT + 33 * HOUR),  # 22:00 → 09:00 next day
                     (MIDNIGHT + 29 * HOUR, MIDNIGHT + 33 * HOUR),  # 05:00 next day → 09:00
                     (MIDNIGHT + 15 * HOUR, MIDNIGHT + 15 * HOUR),  # inside: kept
                     (MIDNIGHT + 7 * HOUR, ten))                    # in the past: now
            for asked, expected in cases:
                r = self.tool("schedule_callback", {"at": asked, "who": "ai"})
                self.assertEqual(r.json(), {"ok": True, "result": {"at": expected, "who": "ai"}}, asked)
        # Shown in the inbox, soonest first.
        with patch("cp_tools.now", return_value=ten):
            shown = self.client.get(self.url + "/inbox").json()["callbacks"]
        self.assertEqual([c["at"] for c in shown], [ten, MIDNIGHT + 15 * HOUR, MIDNIGHT + 33 * HOUR, MIDNIGHT + 33 * HOUR])
        self.assertEqual(set(shown[0]), {"id", "lead", "lead_name", "reference", "at", "who"})
        self.assertEqual(shown[0]["lead_name"], "Sample")

    def test_transfer_to_human(self):
        del os.environ["VOICE_CALLING_HOURS"]
        ten = MIDNIGHT + 10 * HOUR
        with patch("cp_tools.now", return_value=ten):
            # No staff number: a human callback inside the workspace's hours.
            self.assertEqual(self.tool("transfer_to_human").json(),
                             {"ok": True, "result": {"available": False, "callback_at": ten}})
            with core.tx() as db:
                db.execute("INSERT INTO agent_transfers VALUES(?,?,?,?,?,1,?)", (self.space, self.agent, STAFF, 9, 18, ten))
            r = self.tool("transfer_to_human")
            self.assertEqual(r.json(), {"ok": True, "result": {"available": True}})
            self.assertNotIn(STAFF, r.text)
            with core.tx() as db:
                db.execute("UPDATE agent_transfers SET hours_start=14,hours_end=18")
            self.assertEqual(self.tool("transfer_to_human").json(),
                             {"ok": True, "result": {"available": False, "callback_at": MIDNIGHT + 14 * HOUR}})
        self.assertEqual(self.query("SELECT at,who FROM callbacks ORDER BY at"),
                         [{"at": ten, "who": "human"}, {"at": MIDNIGHT + 14 * HOUR, "who": "human"}])

    def test_note_unanswered_is_listed_for_the_owner_only(self):
        self.assertEqual(self.tool("note_unanswered", {"question": "Is there a weekend batch?"}).json(),
                         {"ok": True, "result": {"noted": True}})
        gaps = self.state()["knowledge_gaps"]
        self.assertEqual([(g["agent"], g["question"]) for g in gaps], [(self.agent, "Is there a weekend batch?")])
        staff, _ = self.staff()
        self.assertNotIn("knowledge_gaps", staff.get(self.url).json())
        # The question is never written to the audit log.
        self.assertNotIn("weekend", json.dumps(self.query("SELECT * FROM audit")))

    def test_opt_out_and_deletion_call_guard(self):
        with patch("guard.opt_out") as opt_out, patch("guard.deletion_request") as deletion:
            self.assertEqual(self.tool("opt_out").json(), {"ok": True, "result": {"opted_out": "voice"}})
            self.assertEqual(self.tool("opt_out", {"scope": "all"}).json()["result"], {"opted_out": "all"})
            self.assertEqual(self.tool("data_deletion_request").json(), {"ok": True, "result": {"recorded": True}})
        self.assertEqual(opt_out.call_args_list[0].args[1:], (self.space, self.lead_id, "voice", "control-plane"))
        self.assertEqual(opt_out.call_args_list[1].args[1:], (self.space, self.lead_id, "all", "control-plane"))
        deletion.assert_called_once_with(ANY, self.space, self.lead_id, "call")

    def test_machine_answered_and_end_call_are_acknowledged(self):
        for tool in ("machine_answered", "end_call"):
            self.assertEqual(self.tool(tool).json(), {"ok": True, "result": {"acknowledged": True}})
        self.assertEqual(self.query("SELECT * FROM calls"), [])  # the outcome comes in call.completed


@patch("live.httpx.post")
class Intent(Bridge):
    def run_campaign(self, post):
        post.return_value = reply()
        self.start(self.campaign([self.lead_id]))
        return post.call_args.kwargs["json"]

    def test_draft_profile_without_a_live_one(self, post):
        self.profile("draft")
        body = self.run_campaign(post)
        self.assertEqual(body["profile"], "assistant@draft")
        self.assertEqual(body["slots"], {"lead_name": "Sample", "lead_reference": "l-1", "last_calls_summary": ""})

    def test_live_profile_and_last_two_calls_without_transcripts(self, post):
        self.profile("live")
        for key, outcome in (("p1", "Booked"), ("p2", "Answered"), ("p3", "Callback")):
            r = self.client.post(self.url + "/calls", json=dict(agent=self.agent, lead=self.lead_id, language="English",
                                 outcome=outcome, question="Is the weekend batch open?"), headers={"Idempotency-Key": key})
            self.assertEqual(r.status_code, 200, r.text)
        body = self.run_campaign(post)
        self.assertEqual(body["profile"], self.agent + "@live")
        slots = body["slots"]
        self.assertEqual(set(slots), {"lead_name", "lead_reference", "last_calls_summary"})
        self.assertRegex(slots["last_calls_summary"], r"^Last calls: \d\d \w{3} \d{4} Callback; \d\d \w{3} \d{4} Answered\.$")
        lines = [line for c in self.query("SELECT transcript FROM calls") for line in json.loads(c["transcript"])]
        sent = json.dumps(body)
        self.assertNotIn("weekend", sent)
        for text in lines:
            if len(text) > 12:
                self.assertNotIn(text, sent)

    def test_transfer_caller_still_comes_from_the_lead(self, post):
        with core.tx() as db:
            db.execute("INSERT INTO agent_transfers VALUES(?,?,?,NULL,NULL,1,?)", (self.space, self.agent, STAFF, core.now()))
        body = self.run_campaign(post)
        self.assertEqual(body["transfer"]["caller"], {"name": "Sample", "reference": "l-1"})


class CompletedExtras(Bridge):
    USAGE = {"stt_seconds": 110, "llm_input_tokens": 5200, "llm_output_tokens": 640, "tts_characters": 1800,
             "telephony_seconds": 120, "whatsapp_utility": 1, "whatsapp_marketing": 0}

    def test_extras_go_to_ops_record_in_the_same_transaction(self):
        with patch("ops.record") as record:
            r = self.deliver(self.event(usage=self.USAGE, recording={"key": "calls/2026/12/c_in1.ogg"},
                                        latency={"p50_ms": 850, "p95_ms": 1500, "turns": 9}))
            self.assertEqual(r.status_code, 200, r.text)
            record.assert_called_once_with(ANY, self.space, r.json()["call"], self.USAGE,
                                           {"key": "calls/2026/12/c_in1.ogg"}, {"p50_ms": 850, "p95_ms": 1500, "turns": 9})
            plain = self.deliver(self.event())
            record.assert_called_with(ANY, self.space, plain.json()["call"], None, None, None)
            # A duplicate completion records nothing again.
            self.deliver(self.event(call_id="c_in1"))
            self.assertEqual(record.call_count, 2)
            partial = self.deliver(self.event(usage={"stt_seconds": 5}))
            self.assertEqual(record.call_args.args[3], dict.fromkeys(self.USAGE, 0) | {"stt_seconds": 5})
            self.assertEqual(partial.status_code, 200)

    def test_ops_failure_rolls_the_call_back(self):
        with patch("ops.record", side_effect=RuntimeError("ledger down")):
            with self.assertRaises(RuntimeError):
                self.deliver(self.event(usage=self.USAGE))
        self.assertEqual(self.query("SELECT * FROM calls"), [])
        self.assertEqual(self.query("SELECT * FROM cp_events"), [])

    def test_extras_are_strict(self):
        for extra in ({"usage": self.USAGE | {"stt_seconds": -1}}, {"usage": self.USAGE | {"gpu_seconds": 1}},
                      {"usage": self.USAGE | {"stt_seconds": 1.5}}, {"usage": self.USAGE | {"stt_seconds": "10"}},
                      {"recording": {"key": "../../etc passwd"}}, {"recording": {"key": "a" * 201}},
                      {"recording": {"key": "ok", "url": "https://x.test"}}, {"recording": {}},
                      {"latency": {"p50_ms": 800, "p95_ms": 1500}}, {"latency": {"p50_ms": 1, "p95_ms": 2, "turns": -1}},
                      {"cost": 12}):
            self.assertEqual(self.deliver(self.event(**extra)).status_code, 422, extra)
        self.assertEqual(self.query("SELECT * FROM calls"), [])
