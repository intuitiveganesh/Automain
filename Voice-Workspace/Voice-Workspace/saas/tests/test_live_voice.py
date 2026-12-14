"""Live voice through the Control Plane, with mocked HTTP only. Fictional +91 00000 numbers."""
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
from unittest.mock import patch

import httpx

from tests.test_pilot import Base
import connectors
import core

NUMBER, OTHER, NEW = "+910000012345", "+910000054321", "+910000077777"
STAFF = "+910000099999"
ACCEPTED = {"tenant_id": "sandbox", "test": False, "channel": "pstn", "call_id": "c_live1", "state": "queued"}


def reply(body=ACCEPTED, status=200):
    return httpx.Response(status, json=body, request=httpx.Request("POST", "https://cp.test/v1/calls"))


class Live(Base):
    def setUp(self):
        super().setUp()
        self.secret = secrets.token_hex(16)
        os.environ.update(VOICE_LIVE_CALLS="1", VOICE_CP_SPACE=self.space, VOICE_CP_TENANT="sandbox",
                          VOICE_CP_URL="https://cp.test", VOICE_CP_SECRET=self.secret)
        self.agent = self.state()["agents"][0]["id"]
        self.lead_id = self.lead("Sample", "l-1", phone=NUMBER)
        self.serial = 0
        # Live campaigns need at least one protected staff number (fail-safe); this one is never a lead's.
        r = self.client.put(self.url + "/protected-numbers", json={"numbers": [{"phone": STAFF, "label": "Desk"}]},
                            headers={"Idempotency-Key": "protected"})
        self.assertEqual(r.status_code, 200, r.text)

    def state(self):
        return self.client.get(self.url).json()

    def lead(self, name, ref, voice=True, **kw):
        body = dict(name=name, reference=ref, voice=voice, whatsapp=False, evidence="Practice form", **kw)
        r = self.client.post(self.url + "/leads", json=body, headers={"Idempotency-Key": ref})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def event(self, **data):
        self.serial += 1
        base = dict(call_id="c_in%d" % self.serial, tenant="sandbox", direction="inbound", number=NUMBER,
                    language="English", outcome="Callback", seconds=120, started_at=core.now() - 130,
                    transcript=[{"speaker": "agent", "text": "Hello"}, {"speaker": "caller", "text": "Fees?"}])
        return {"id": "evt_%d" % self.serial, "version": 1, "type": "call.completed", "data": base | data}

    def deliver(self, event, secret=None, at=None, signature=None):
        raw = json.dumps(event).encode()
        ts = str(core.now() if at is None else at)
        mac = hmac.new((secret or self.secret).encode(), ts.encode() + b"." + raw, hashlib.sha256).hexdigest()
        # A plain client: no X-Voice-Client header, like the Control Plane.
        return self.client_for().post("/api/control-plane/events", content=raw, headers={
            "X-Voice-Client": "", "Content-Type": "application/json", "X-Voice-Time": ts,
            "X-Voice-Signature": signature or "sha256=" + mac})

    def query(self, sql, *args):
        with core.tx(False) as db:
            return core.rows(db, sql, *args)

    def campaign(self, leads, key="c"):
        body = dict(name="Batch", agent=self.agent, language="English", leads=leads)
        r = self.client.post(self.url + "/campaigns", json=body, headers={"Idempotency-Key": key})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def start(self, campaign, key="r"):
        return self.client.post(self.url + "/campaigns/" + campaign + "/run", headers={"Idempotency-Key": key})

    def audience(self, campaign):
        return {r["lead"]: r["state"] for r in self.query("SELECT lead,state FROM audience WHERE campaign=?", campaign)}


class Events(Live):
    def test_signature_valid_invalid_stale_and_replayed(self):
        event = self.event()
        self.assertEqual(self.deliver(event, secret="x" * 32).status_code, 401)
        self.assertEqual(self.deliver(event, signature="sha256=" + "0" * 64).status_code, 401)
        self.assertEqual(self.deliver(event, at=core.now() - 301).status_code, 401)
        self.assertEqual(self.deliver(event, at=core.now() + 301).status_code, 401)
        self.assertEqual(self.query("SELECT * FROM calls"), [])
        first = self.deliver(event, at=core.now() - 290)
        self.assertEqual(first.status_code, 200, first.text)
        again = self.deliver(event)
        self.assertEqual(again.json(), {"received": event["id"], "duplicate": True})
        self.assertEqual(len(self.query("SELECT * FROM calls")), 1)
        self.assertEqual(self.state()["balance"]["remaining"], 6000 - 120)

    def test_disabled_without_flag_or_binding(self):
        del os.environ["VOICE_LIVE_CALLS"]
        self.assertEqual(self.deliver(self.event()).status_code, 404)
        os.environ.update(VOICE_LIVE_CALLS="1", VOICE_CP_SECRET="short")
        self.assertEqual(self.deliver(self.event(), secret="short").status_code, 404)

    def test_body_limit(self):
        event = self.event(transcript=[{"speaker": "caller", "text": "x" * 2000}] * 140)
        self.assertEqual(self.deliver(event).status_code, 413)

    def test_payload_cannot_pick_another_workspace(self):
        other = self.create("Other")
        foreign = self.client.post("/api/spaces/" + other + "/leads", json=dict(
            name="Elsewhere", reference="o-1", voice=True, whatsapp=False, evidence="Form", phone=OTHER)).json()["id"]
        event = self.event()
        event["workspace_id"] = other
        self.assertEqual(self.deliver(event).status_code, 422)
        event = self.event()
        event["data"]["workspace_id"] = other
        self.assertEqual(self.deliver(event).status_code, 422)
        self.assertEqual(self.deliver(self.event(tenant="another")).status_code, 403)
        # A number known only in the other workspace is a new caller here; the other workspace is untouched.
        self.assertEqual(self.deliver(self.event(number=OTHER)).status_code, 200)
        self.assertEqual(self.query("SELECT space FROM calls"), [{"space": self.space}])
        self.assertEqual(len(self.query("SELECT * FROM leads WHERE space=?", other)), 1)
        # An intent id from another workspace is unknown here.
        with core.tx() as db:
            campaign = core.uid()
            db.execute("INSERT INTO campaigns VALUES(?,?,?,?,?,'running',?)", (other, campaign, "X",
                       self.client.get("/api/spaces/" + other).json()["agents"][0]["id"], "English", core.now()))
            db.execute("INSERT INTO audience(space,campaign,lead,state) VALUES(?,?,?,'dialing')", (other, campaign, foreign))
            db.execute("INSERT INTO live_audience VALUES(?,?,?,?,'dialing',NULL,NULL,?)",
                       (other, campaign, foreign, "a" * 24, core.now()))
        self.assertEqual(self.deliver(self.event(direction="outbound", intent_id="a" * 24, number=OTHER)).status_code, 422)
        self.assertEqual(self.query("SELECT space FROM calls"), [{"space": self.space}])

    def test_completion_is_idempotent_per_remote_call(self):
        first = self.deliver(self.event(call_id="c_same")).json()
        second = self.deliver(self.event(call_id="c_same")).json()
        self.assertEqual(second["call"], first["call"])
        self.assertTrue(second["duplicate"])
        self.assertEqual(len(self.query("SELECT * FROM calls")), 1)
        self.assertEqual(len(self.query("SELECT * FROM tasks")), 1)
        self.assertEqual(self.state()["balance"]["remaining"], 6000 - 120)

    def test_known_number_matches_lead_and_follows_the_practice_path(self):
        call = self.deliver(self.event()).json()["call"]
        detail = self.client.get(self.url + "/calls/" + call).json()
        self.assertEqual(detail["lead"], self.lead_id)
        self.assertEqual(detail["live"]["direction"], "inbound")
        self.assertEqual(detail["transcript"][1], {"speaker": "caller", "text": "Fees?"})
        self.assertEqual(detail["seconds"], 120)
        s = self.state()
        self.assertTrue(s["live_calls"])
        self.assertEqual([t["call"] for t in s["tasks"]], [call])
        self.assertEqual([j["action"] for j in s["jobs"]], ["sheets"])  # no WhatsApp opt-in
        self.assertIn("live.completed", [a["event"] for a in s["audit"]])
        self.assertNotIn("0000012345", json.dumps(s))

    def test_inbound_unknown_number_creates_lead_without_consent(self):
        call = self.deliver(self.event(number=NEW)).json()["call"]
        lead = self.query("SELECT l.* FROM leads l JOIN calls c ON c.lead=l.id WHERE c.id=?", call)[0]
        self.assertNotEqual(lead["id"], self.lead_id)
        self.assertEqual((lead["voice"], lead["whatsapp"]), (0, 0))
        self.assertEqual(self.query("SELECT * FROM consent WHERE lead=?", lead["id"]), [])
        with core.tx(False) as db:
            self.assertEqual(core.phone(db, self.space, lead["id"]), NEW)
        self.assertNotIn("0000077777", json.dumps(self.state()))

    def test_unknown_outcome_or_language_escalates_with_reason(self):
        call = self.deliver(self.event(outcome="Teleported")).json()["call"]
        detail = self.client.get(self.url + "/calls/" + call).json()
        self.assertEqual(detail["outcome"], "Escalated")
        self.assertEqual(detail["insight"]["reason"], "Outcome not set up for this workspace: Teleported")
        call = self.deliver(self.event(language="Klingon")).json()["call"]
        detail = self.client.get(self.url + "/calls/" + call).json()
        self.assertEqual((detail["outcome"], detail["language"]), ("Escalated", "Klingon"))
        self.assertIn("Language not set up", detail["insight"]["reason"])

    def test_shortfall_records_call_debits_what_is_there_and_audits(self):
        with core.tx() as db:
            db.execute("UPDATE grants SET remaining=30")
        call = self.deliver(self.event(seconds=100)).json()["call"]
        self.assertEqual(self.client.get(self.url + "/calls/" + call).json()["seconds"], 100)
        s = self.state()
        self.assertEqual(s["balance"]["remaining"], 0)
        self.assertEqual([l["delta"] for l in s["ledger"] if l["event"] == "call/" + call], [-30])
        self.assertIn({"event": "billing.shortfall", "target": call + "/70"},
                      [{"event": a["event"], "target": a["target"]} for a in s["audit"]])

    def test_other_event_types_are_ignored_once(self):
        event = {"id": "evt_x", "version": 1, "type": "call.ringing", "data": {}}
        self.assertEqual(self.deliver(event).json(), {"received": "evt_x", "ignored": True})
        self.assertEqual(self.query("SELECT * FROM calls"), [])

    def test_n8n_payload_marks_live_calls(self):
        self.deliver(self.event())
        os.environ.update(VOICE_N8N_SPACE=self.space, VOICE_N8N_URL="https://n8n.test", VOICE_N8N_SECRET=self.secret)
        with patch("connectors.httpx.post", return_value=httpx.Response(200, json={})) as post:
            connectors.run_job(self.space)
        self.assertIs(json.loads(post.call_args.kwargs["content"])["practice"], False)


@patch("live.httpx.post")
class Outbound(Live):
    def test_intent_gating_and_payload(self, post):
        post.return_value = reply()
        withdrawn, blocked = self.lead("Withdrawn", "l-2", phone=OTHER), self.lead("Blocked", "l-3", phone=NEW)
        nophone = self.lead("No phone", "l-4")
        campaign = self.campaign([self.lead_id, withdrawn, blocked, nophone])
        self.client.put(self.url + "/leads/" + withdrawn, json=dict(name="Withdrawn", reference="l-2", voice=False,
                        whatsapp=False, evidence="Asked to stop", version=1))
        self.client.put(self.url + "/leads/" + blocked, json=dict(name="Blocked", reference="l-3", voice=True,
                        whatsapp=False, dnc=True, version=1))
        r = self.start(campaign)
        self.assertEqual(r.json(), {"id": campaign, "status": "running"})
        self.assertEqual(post.call_count, 1)
        body = post.call_args.kwargs["json"]
        self.assertEqual((body["to"], body["test"], body["owner_approved"], body["profile"], body["tenant"]),
                         (NUMBER, False, True, "assistant@draft", "sandbox"))
        self.assertEqual(body["idempotency_key"], f"voice:{self.space}:{campaign}:{self.lead_id}")
        self.assertEqual(post.call_args.args[0], "https://cp.test/v1/calls")
        self.assertEqual(self.audience(campaign), {self.lead_id: "dialing", withdrawn: "excluded",
                                                   blocked: "excluded", nophone: "excluded"})
        reasons = {r["lead"]: r["reason"] for r in self.query("SELECT lead,reason FROM live_audience")}
        self.assertEqual(reasons, {self.lead_id: None, withdrawn: "no_opt_in", blocked: "do_not_contact",
                                   nophone: "no_phone"})
        card = self.state()["campaigns"][0]
        self.assertEqual((card["dialing"], card["no_phone"], card["excluded"], card["review"]), (1, 1, 3, 0))
        self.assertEqual(self.query("SELECT * FROM calls"), [])  # nothing simulated, nothing debited yet
        self.assertEqual(self.state()["balance"]["remaining"], 6000)
        self.assertEqual(self.query("SELECT remote FROM live_audience WHERE lead=?", self.lead_id), [{"remote": "c_live1"}])
        # Replaying the same request sends nothing again.
        self.assertEqual(self.start(campaign).json(), r.json())
        self.assertEqual(post.call_count, 1)

        # The completion event closes the audience row and the campaign.
        intent = body["intent_id"]
        done = self.deliver(self.event(call_id="c_live1", direction="outbound", intent_id=intent))
        self.assertEqual(done.status_code, 200, done.text)
        self.assertEqual(self.audience(campaign)[self.lead_id], "done")
        self.assertEqual(self.state()["campaigns"][0]["status"], "done")
        self.assertEqual(self.query("SELECT campaign FROM calls"), [{"campaign": campaign}])
        self.assertEqual(self.deliver(self.event(call_id="c_other", direction="outbound", intent_id=intent)).status_code, 409)

    def test_outside_calling_hours(self, post):
        del os.environ["VOICE_CALLING_HOURS"]
        campaign = self.campaign([self.lead_id])
        with patch("business.now", return_value=1765650600 + 22 * 3600):  # 22:00 IST
            self.assertEqual(self.start(campaign).status_code, 409)
        post.assert_not_called()
        self.assertEqual(self.audience(campaign), {self.lead_id: "queued"})

    def test_low_balance(self, post):
        post.return_value = reply()
        second = self.lead("Second", "l-2", phone=OTHER)
        campaign = self.campaign([self.lead_id, second])
        with core.tx() as db:
            db.execute("UPDATE grants SET remaining=59")
        self.assertEqual(self.start(campaign).status_code, 402)
        post.assert_not_called()
        # Each call in flight holds a minute: 100 seconds funds one intent, the other stays queued.
        with core.tx() as db:
            db.execute("UPDATE grants SET remaining=100")
        self.assertEqual(self.start(campaign, "r2").status_code, 200)
        self.assertEqual(post.call_count, 1)
        self.assertEqual(sorted(self.audience(campaign).values()), ["dialing", "queued"])

    def test_paused_or_held(self, post):
        campaign = self.campaign([self.lead_id])
        self.client.put(self.url + "/settings", json={"actions": [], "paused": True})
        self.assertEqual(self.start(campaign).status_code, 409)
        self.client.put(self.url + "/settings", json={"actions": [], "paused": False})
        operator = self.client.get("/api/me").json()["id"]
        with core.tx() as db:
            db.execute("INSERT INTO holds VALUES(?,?,?,?)", (self.space, operator, "Review", core.now()))
        self.assertEqual(self.start(campaign, "r2").status_code, 409)
        post.assert_not_called()
        self.assertEqual(self.audience(campaign), {self.lead_id: "queued"})

    def test_flag_off_keeps_the_practice_path(self, post):
        del os.environ["VOICE_LIVE_CALLS"]
        campaign = self.campaign([self.lead_id])
        self.assertEqual(self.start(campaign).json(), {"id": campaign, "status": "done"})
        post.assert_not_called()
        s = self.state()
        self.assertFalse(s["live_calls"])
        self.assertEqual([(c["seconds"], c["outcome"]) for c in s["calls"]], [(91, "Callback")])
        self.assertEqual(self.query("SELECT * FROM live_audience"), [])
        self.assertEqual(self.query("SELECT * FROM live_calls"), [])

    def test_unbound_workspace_keeps_the_practice_path(self, post):
        os.environ["VOICE_CP_SPACE"] = "another"
        campaign = self.campaign([self.lead_id])
        self.assertEqual(self.start(campaign).json()["status"], "done")
        post.assert_not_called()

    def test_ambiguous_failure_goes_to_review_and_is_not_retried(self, post):
        for n, failure in enumerate((httpx.ReadTimeout("timeout"), reply(status=500), reply(dict(ACCEPTED, test=True)))):
            with self.subTest(failure=failure):
                post.reset_mock()
                post.side_effect = failure if isinstance(failure, Exception) else None
                post.return_value = failure
                lead = self.lead("L", "lr-%d" % n, phone="+9100000200%02d" % n)  # one person each
                campaign = self.campaign([lead], key="c%d" % n)
                self.assertEqual(self.start(campaign, "r%d" % n).status_code, 200)
                self.assertEqual(self.audience(campaign), {lead: "review"})
                card = next(c for c in self.state()["campaigns"] if c["id"] == campaign)
                self.assertEqual((card["review"], card["dialing"]), (1, 0))
                self.assertEqual(self.start(campaign, "again%d" % n).status_code, 200)
                self.assertEqual(post.call_count, 1)
        self.assertIn("cp.intent_review", [a["event"] for a in self.state()["audit"]])

    def test_review_intent_can_still_complete(self, post):
        post.side_effect = httpx.ReadTimeout("timeout")
        campaign = self.campaign([self.lead_id])
        self.start(campaign)
        intent = post.call_args.kwargs["json"]["intent_id"]
        self.assertEqual(self.deliver(self.event(direction="outbound", intent_id=intent)).status_code, 200)
        self.assertEqual(self.audience(campaign), {self.lead_id: "done"})

    def test_no_transaction_spans_the_http_call(self, post):
        def free(*args, **kwargs):
            # A write lock is free only if the app holds no open transaction during the request.
            with sqlite3.connect(core.PATH, timeout=0) as db:
                db.execute("BEGIN IMMEDIATE")
                db.rollback()
            return reply()
        post.side_effect = free
        campaign = self.campaign([self.lead_id, self.lead("Second", "l-2", phone=OTHER)])
        self.assertEqual(self.start(campaign).status_code, 200)
        self.assertEqual(post.call_count, 2)

    def test_each_intent_rechecks_just_before_dialling(self, post):
        """A pause, cancel or do-not-contact request made while a batch is dialling stops the remaining calls."""
        second = self.lead("Second", "l-2", phone=OTHER)
        leads = {NUMBER: (self.lead_id, "Sample", "l-1"), OTHER: (second, "Second", "l-2")}

        def flag_dnc(lead, campaign):
            ident, name, ref = lead
            version = self.query("SELECT version FROM leads WHERE id=?", ident)[0]["version"]
            self.client.put(self.url + "/leads/" + ident, json=dict(name=name, reference=ref, voice=True,
                            whatsapp=False, dnc=True, version=version))

        cases = {
            "do_not_contact": flag_dnc,
            "paused": lambda lead, campaign: self.client.put(self.url + "/settings", json={"actions": [], "paused": True}),
            "campaign_stopped": lambda lead, campaign: self.client.post(
                self.url + "/campaigns/" + campaign + "/cancel", headers={"Idempotency-Key": "cancel" + campaign}),
        }
        for n, (reason, stop) in enumerate(cases.items()):
            post.reset_mock()
            campaign = self.campaign([self.lead_id, second], key="c%d" % n)
            waiting = {}

            def side_effect(*args, **kwargs):
                # The dialling order is not fixed, so stop whichever lead has not been called yet.
                if post.call_count == 1:
                    waiting["number"] = OTHER if kwargs["json"]["to"] == NUMBER else NUMBER
                    stop(leads[waiting["number"]], campaign)
                return reply(ACCEPTED | {"call_id": "c_live%d%d" % (n, post.call_count)})

            post.side_effect = side_effect
            self.assertEqual(self.start(campaign, key="r%d" % n).status_code, 200)
            self.assertEqual(len(post.call_args_list), 1, reason)
            stopped = leads[waiting["number"]][0]
            row = self.query("SELECT state,reason FROM live_audience WHERE campaign=? AND lead=?", campaign, stopped)
            self.assertEqual(row, [{"state": "excluded", "reason": reason}])
            self.assertEqual(self.audience(campaign)[stopped], "excluded")
            # Undo for the next case.
            self.client.put(self.url + "/settings", json={"actions": [], "paused": False})
            with core.tx() as db:
                db.execute("DELETE FROM do_not_contact")
                # The leads are reused: move these attempts past the gap between attempts (guard.SPACING).
                db.execute("UPDATE live_audience SET state='done',updated=updated-14400")


@patch("live.httpx.post")
class Unreached(Live):
    """call.failed and the dialing timeout: the row is unreached, nothing is recorded or billed."""

    def failed(self, intent, reason="no_answer", call_id="c_live1", **kw):
        self.serial += 1
        data = dict(call_id=call_id, tenant="sandbox", intent_id=intent, reason=reason) | kw
        return {"id": "evt_f%d" % self.serial, "version": 1, "type": "call.failed", "data": data}

    def dial(self, post, leads=None, key="c"):
        post.return_value = reply()
        campaign = self.campaign(leads or [self.lead_id], key=key)
        self.assertEqual(self.start(campaign, "r" + key).status_code, 200)
        return campaign, post.call_args.kwargs["json"]["intent_id"]

    def test_each_reason_marks_the_row_unreached_without_a_call_or_debit(self, post):
        for n, reason in enumerate(("no_answer", "busy", "failed", "cancelled")):
            lead = self.lead("L", "lf-%d" % n, phone="+9100000300%02d" % n)  # one person each
            campaign, intent = self.dial(post, [lead], key=str(n))
            r = self.deliver(self.failed(intent, reason))
            self.assertEqual(r.json(), {"received": "evt_f%d" % self.serial, "intent": intent, "reason": reason})
            self.assertEqual(self.audience(campaign), {lead: "unreached"})
            self.assertEqual(self.query("SELECT state,reason FROM live_audience WHERE intent=?", intent),
                             [{"state": "unreached", "reason": reason}])
            card = next(c for c in self.state()["campaigns"] if c["id"] == campaign)
            self.assertEqual((card["status"], card["unreached"], card["dialing"]), ("done", 1, 0))
        self.assertEqual(self.query("SELECT * FROM calls"), [])
        self.assertEqual(self.state()["balance"]["remaining"], 6000)
        self.assertIn("cp.intent_unreached", [a["event"] for a in self.state()["audit"]])

    def test_signed_replay_protected_and_matched_to_the_intent(self, post):
        campaign, intent = self.dial(post)
        event = self.failed(intent)
        self.assertEqual(self.deliver(event, secret="x" * 32).status_code, 401)
        self.assertEqual(self.deliver(event, at=core.now() - 301).status_code, 401)
        self.assertEqual(self.deliver(self.failed(intent, tenant="another")).status_code, 403)
        for bad in (dict(reason="voicemail"), dict(intent_id=None), dict(call_id="x"), dict(seconds=5)):
            self.assertEqual(self.deliver(self.failed(intent, **bad)).status_code, 422, bad)
        self.assertEqual(self.deliver(self.failed("b" * 24)).status_code, 422)  # unknown intent
        self.assertEqual(self.deliver(self.failed(intent, call_id="c_someone_else")).status_code, 409)
        self.assertEqual(self.audience(campaign), {self.lead_id: "dialing"})
        self.assertEqual(self.deliver(event).status_code, 200)
        self.assertEqual(self.deliver(event).json(), {"received": event["id"], "duplicate": True})
        again = self.deliver(self.failed(intent, "busy")).json()  # new event id, same intent: no change
        self.assertEqual((again["duplicate"], again["reason"]), (True, "no_answer"))

    def test_late_completion_is_still_recorded(self, post):
        campaign, intent = self.dial(post)
        self.deliver(self.failed(intent))
        done = self.deliver(self.event(call_id="c_live1", direction="outbound", intent_id=intent))
        self.assertEqual(done.status_code, 200, done.text)
        self.assertEqual(self.audience(campaign), {self.lead_id: "done"})
        self.assertEqual(len(self.query("SELECT * FROM calls")), 1)
        self.assertEqual(self.state()["balance"]["remaining"], 6000 - 120)
        # After a completion a failure is a conflict, not a change.
        self.assertEqual(self.deliver(self.failed(intent)).status_code, 409)

    def test_dialing_timeout_frees_the_balance_and_closes_the_campaign(self, post):
        second = self.lead("Second", "l-2", phone=OTHER)
        with core.tx() as db:
            db.execute("UPDATE grants SET remaining=100")  # funds one call in flight
        campaign, intent = self.dial(post, [self.lead_id, second])
        self.assertEqual(sorted(self.audience(campaign).values()), ["dialing", "queued"])
        self.assertEqual(self.start(campaign, "again").status_code, 402)  # the first call still holds a minute
        with core.tx() as db:
            db.execute("UPDATE live_audience SET updated=updated-1799")
        self.assertEqual(self.state()["campaigns"][0]["dialing"], 1)  # not yet past 1800 s
        with core.tx() as db:
            db.execute("UPDATE live_audience SET updated=updated-2")
        self.assertEqual(self.state()["campaigns"][0]["unreached"], 1)  # the snapshot applied the timeout
        self.assertEqual(self.query("SELECT reason FROM live_audience WHERE intent=?", intent), [{"reason": "timeout"}])
        post.return_value = reply(ACCEPTED | {"call_id": "c_live2"})
        # The Control Plane accepted the first call, so it may still be running: it keeps its minute until a result.
        self.assertEqual(self.start(campaign, "third").status_code, 402)
        self.assertEqual(post.call_count, 1)
        # The Control Plane's real reason replaces the local timeout and releases the hold.
        self.assertEqual(self.deliver(self.failed(intent, "busy")).json()["reason"], "busy")
        self.assertEqual(self.start(campaign, "fourth").status_code, 200)
        self.assertEqual(post.call_count, 2)
        # A late completion is still recorded.
        self.assertEqual(self.deliver(self.event(call_id="c_live1", direction="outbound", intent_id=intent)).status_code, 200)
        first = self.query("SELECT lead FROM live_audience WHERE intent=?", intent)[0]["lead"]  # dial order is not fixed
        self.assertEqual(self.audience(campaign)[first], "done")

    def test_an_accepted_call_holds_its_minute_only_until_the_hold_limit(self, post):
        second = self.lead("Second", "l-2", phone=OTHER)
        with core.tx() as db:
            db.execute("UPDATE grants SET remaining=100")
        campaign, intent = self.dial(post, [self.lead_id, second])
        os.environ["VOICE_CP_HOLD_MAX"] = "3600"
        with core.tx() as db:
            db.execute("UPDATE live_audience SET updated=updated-1801")
        self.assertEqual(self.state()["campaigns"][0]["unreached"], 1)
        post.return_value = reply(ACCEPTED | {"call_id": "c_live2"})
        self.assertEqual(self.start(campaign, "held").status_code, 402)
        with core.tx() as db:  # no result ever came back: after the hold limit the minute is released
            db.execute("UPDATE live_audience SET updated=updated-3601 WHERE intent=?", (intent,))
        self.assertEqual(self.start(campaign, "released").status_code, 200)

    def test_the_hold_limit_counts_from_the_timeout_not_from_when_it_was_noticed(self, post):
        second = self.lead("Second", "l-2", phone=OTHER)
        with core.tx() as db:
            db.execute("UPDATE grants SET remaining=100")
        campaign, intent = self.dial(post, [self.lead_id, second])
        os.environ["VOICE_CP_HOLD_MAX"] = "3600"
        with core.tx() as db:  # nobody looked for a long time: the call timed out 1800 s after dialing, long ago
            db.execute("UPDATE live_audience SET updated=updated-1800-3601 WHERE intent=?", (intent,))
        post.return_value = reply(ACCEPTED | {"call_id": "c_live2"})
        self.assertEqual(self.start(campaign, "late").status_code, 200)  # the hold limit has already passed

    def test_a_call_never_accepted_holds_nothing_after_the_timeout(self, post):
        second = self.lead("Second", "l-2", phone=OTHER)
        with core.tx() as db:
            db.execute("UPDATE grants SET remaining=100")
        campaign, intent = self.dial(post, [self.lead_id, second])
        with core.tx() as db:  # as if the Control Plane never answered with a call id
            db.execute("UPDATE live_audience SET remote=NULL, updated=updated-1801 WHERE intent=?", (intent,))
        post.return_value = reply(ACCEPTED | {"call_id": "c_live2"})
        self.assertEqual(self.start(campaign, "go").status_code, 200)

    def test_timeout_also_applies_when_a_campaign_runs(self, post):
        campaign, intent = self.dial(post, [self.lead_id, self.lead("Second", "l-2", phone=OTHER)])
        os.environ["VOICE_CP_DIAL_TIMEOUT"] = "300"
        with core.tx() as db:
            db.execute("UPDATE live_audience SET updated=updated-300")
        other = self.campaign([self.lead("Third", "l-3", phone=NEW)], key="other")
        self.assertEqual(self.start(other, "other").status_code, 200)  # no snapshot in between
        self.assertEqual(set(self.audience(campaign).values()), {"unreached"})
        self.assertEqual(self.query("SELECT status FROM campaigns WHERE id=?", campaign), [{"status": "done"}])

    def test_invalid_timeout_turns_live_calling_off(self, post):
        for bad in ("299", "abc", "-5", "1e3"):
            os.environ["VOICE_CP_DIAL_TIMEOUT"] = bad
            self.assertFalse(self.state()["live_calls"], bad)
        os.environ["VOICE_CP_DIAL_TIMEOUT"] = "1800"
        for bad in ("299", "abc", "-5", "1e3"):
            os.environ["VOICE_CP_HOLD_MAX"] = bad
            self.assertFalse(self.state()["live_calls"], "hold " + bad)
        os.environ["VOICE_CP_HOLD_MAX"] = "7200"
        self.assertTrue(self.state()["live_calls"])
        os.environ["VOICE_CP_DIAL_TIMEOUT"] = "600"
        self.assertTrue(self.state()["live_calls"])


@patch("live.httpx.post")
class Resolve(Live):
    """The owner settles a dial result under review. Nothing is dialled again and no call is recorded."""

    def review(self, post, ref="l-r", key="c"):
        post.side_effect = httpx.ReadTimeout("timeout")
        lead = self.lead("Review", ref, phone="+9100000400%02d" % len(self.query("SELECT 1 FROM leads")))  # one person each
        campaign = self.campaign([lead], key=key)
        self.assertEqual(self.start(campaign, "r" + key).status_code, 200)
        self.assertEqual(self.audience(campaign), {lead: "review"})
        return campaign, lead

    def resolve(self, campaign, lead, resolution, client=None, key=None):
        self.serial += 1
        return (client or self.client).post(self.url + "/campaigns/%s/review/%s" % (campaign, lead),
                                            json={"resolution": resolution},
                                            headers={"Idempotency-Key": key or "k%d" % self.serial})

    def test_mark_called_and_not_called(self, post):
        for n, (resolution, state) in enumerate((("called", "done"), ("not_called", "excluded"))):
            campaign, lead = self.review(post, "l-r%d" % n, str(n))
            self.assertEqual(self.state()["live_review"], [{"campaign": campaign, "lead": lead,
                                                            "updated": self.state()["live_review"][0]["updated"]}])
            r = self.resolve(campaign, lead, resolution)
            self.assertEqual(r.json(), {"state": state}, r.text)
            self.assertEqual(self.audience(campaign), {lead: state})
            self.assertEqual(self.query("SELECT reason FROM live_audience WHERE lead=?", lead), [{"reason": "owner_resolved"}])
            s = self.state()
            self.assertEqual(s["live_review"], [])
            self.assertEqual(next(c for c in s["campaigns"] if c["id"] == campaign)["status"], "done")
            self.assertIn("cp.review_" + resolution, [a["event"] for a in s["audit"]])
        self.assertEqual(post.call_count, 2)  # one intent each; resolving dials nothing
        self.assertEqual(self.query("SELECT * FROM calls"), [])
        self.assertEqual(self.state()["balance"]["remaining"], 6000)

    def test_owner_only_idempotent_and_only_from_review(self, post):
        campaign, lead = self.review(post)
        staff, _ = self.staff()
        self.assertEqual(self.resolve(campaign, lead, "called", client=staff).status_code, 403)
        self.assertEqual(self.resolve(campaign, lead, "maybe").status_code, 422)
        self.assertEqual(self.resolve(campaign, "f" * 24, "called").status_code, 404)
        first = self.resolve(campaign, lead, "called", key="same")
        self.assertEqual(self.resolve(campaign, lead, "called", key="same").json(), first.json())
        self.assertEqual(self.resolve(campaign, lead, "not_called", key="same").status_code, 409)  # key reused
        self.assertEqual(self.resolve(campaign, lead, "called").json(), {"state": "done"})  # same answer, new key
        self.assertEqual(self.resolve(campaign, lead, "not_called").status_code, 409)  # already settled
        events = [a["event"] for a in self.state()["audit"]]
        self.assertEqual(events.count("cp.review_called"), 1)
        # A row that is still dialing is not the owner's to settle.
        post.side_effect, post.return_value = None, reply()
        other = self.campaign([self.lead_id], key="d")
        self.start(other, "rd")
        self.assertEqual(self.resolve(other, self.lead_id, "called").status_code, 409)

    def test_late_completion_after_owner_resolution_is_recorded(self, post):
        campaign, lead = self.review(post)
        intent = self.query("SELECT intent FROM live_audience WHERE lead=?", lead)[0]["intent"]
        self.resolve(campaign, lead, "not_called")
        r = self.deliver(self.event(call_id="c_late", direction="outbound", intent_id=intent))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.audience(campaign), {lead: "done"})
        self.assertEqual(self.state()["balance"]["remaining"], 6000 - 120)
