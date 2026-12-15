"""Live WhatsApp through Meta's Cloud API. Every outbound request is mocked; no network is used."""
import hashlib
import hmac
import io
import json
import os
import secrets
import signal
import sqlite3
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from app import app
from tests.test_automation import RULE, AutomationBase
import connectors
import core
import whatsapp

# Fictional numbers: +91 followed by a 00000 prefix, which no Indian operator issues.
NUMBER = "+910000012345"
TEMPLATED = dict(RULE, delay=0, wa_template="callback_reminder", wa_language="hi", wa_params=["name", "next_step"])


def ok(message="wamid.TEST1"):
    return httpx.Response(200, json={"messaging_product": "whatsapp", "messages": [{"id": message}]})


class LiveBase(AutomationBase):
    def setUp(self):
        super().setUp()
        self.secret, self.verify = secrets.token_hex(16), secrets.token_hex(16)
        self.client.put(self.url + "/leads/" + self.lead_id, json=dict(self.lead, phone=NUMBER, version=1))
        self.env = {"VOICE_WHATSAPP": "meta", "VOICE_WA_SPACE": self.space, "VOICE_WA_TOKEN": "test-token",
                    "VOICE_WA_PHONE_ID": "1234567890", "VOICE_WA_APP_SECRET": self.secret, "VOICE_WA_VERIFY": self.verify}
        os.environ.update(self.env)
        post = patch("whatsapp.httpx.post")
        self.http = post.start()
        self.addCleanup(post.stop)
        self.http.return_value = ok()
        self.bare = TestClient(app)  # Meta sends no X-Voice-Client header and no cookie
        self.addCleanup(self.bare.close)

    def job(self, ident):
        return next(j for j in self.state()["jobs"] if j["id"] == ident)

    def queued(self, key="c", **kw):
        return self.jobs(self.call(key, **kw))["whatsapp"]["id"]

    def hook(self, body, secret=None, signature=None):
        raw = json.dumps(body).encode() if isinstance(body, dict) else body
        sig = signature if signature is not None else \
            "sha256=" + hmac.new((secret or self.secret).encode(), raw, hashlib.sha256).hexdigest()
        return self.bare.post("/api/whatsapp/webhook", content=raw, headers={"X-Hub-Signature-256": sig} if sig else {})

    def change(self, statuses=(), messages=(), phone_id="1234567890"):
        value = {"messaging_product": "whatsapp", "metadata": {"phone_number_id": phone_id},
                 "statuses": list(statuses), "messages": list(messages)}
        return {"object": "whatsapp_business_account", "entry": [{"id": "0", "changes": [
            {"field": "messages", "value": value}]}]}

    def inbound(self, text, ident, sender=NUMBER[1:]):
        return self.change(messages=[{"from": sender, "id": ident, "timestamp": "0", "type": "text",
                                      "text": {"body": text}}])


class Off(LiveBase):
    def test_adapter_off_keeps_practice(self):
        for missing in ("VOICE_WHATSAPP", "VOICE_WA_TOKEN", "VOICE_WA_PHONE_ID", "VOICE_WA_APP_SECRET", "VOICE_WA_VERIFY"):
            with patch.dict(os.environ):
                del os.environ[missing]
                self.assertIsNone(connectors.whatsapp_config(), missing)
        for key, bad in (("VOICE_WA_API", "http://graph.example.test"), ("VOICE_WA_API", "https://u@graph.test"),
                         ("VOICE_WA_PHONE_ID", "12/../34"), ("VOICE_WA_VERIFY", "short")):
            with patch.dict(os.environ, {key: bad}):
                self.assertIsNone(connectors.whatsapp_config(), bad)
        del os.environ["VOICE_WHATSAPP"]
        self.post("/rules", TEMPLATED)
        job = self.queued()
        self.assertFalse(self.state()["whatsapp"]["live"])
        self.assertRaises(ValueError, whatsapp.run_whatsapp, self.space)
        self.assertEqual(self.deliver({"id": job}), "delivered")  # practice delivery as before
        self.assertEqual(self.bare.get("/api/whatsapp/webhook").status_code, 404)
        self.assertEqual(self.hook(self.change()).status_code, 404)
        self.http.assert_not_called()

    def test_bound_to_one_workspace(self):
        other = self.create("Other")
        self.assertRaises(ValueError, whatsapp.run_whatsapp, other)
        self.assertTrue(self.state()["whatsapp"]["live"])
        self.assertFalse(self.client.get("/api/spaces/" + other).json()["whatsapp"]["live"])


class Rules(LiveBase):
    def test_template_fields_validated_and_versioned(self):
        for bad in (dict(action="sheets"), dict(wa_template="Bad-Name"), dict(wa_language="english"),
                    dict(wa_params=["phone"]), dict(wa_language=None), dict(wa_template=None),
                    dict(wa_params=["name"] * 11), dict(wa_template="x" * 513)):
            self.post("/rules", dict(TEMPLATED, **bad), 422)
        rule = self.post("/rules", TEMPLATED)["id"]
        saved = self.state()["rules"][0]
        self.assertEqual((saved["wa_template"], saved["wa_language"], saved["wa_params"]),
                         ("callback_reminder", "hi", ["name", "next_step"]))
        staff, _ = self.staff()
        self.assertEqual(staff.put(self.url + "/rules/" + rule, json=dict(TEMPLATED, version=1)).status_code, 403)
        changed = dict(TEMPLATED, wa_template="other", version=5)
        self.assertEqual(self.client.put(self.url + "/rules/" + rule, json=changed).status_code, 409)
        self.assertEqual(self.state()["rules"][0]["wa_template"], "callback_reminder")
        self.assertEqual(self.client.put(self.url + "/rules/" + rule, json=dict(RULE, version=1)).status_code, 200)
        self.assertIsNone(self.state()["rules"][0]["wa_template"])  # the editor sends the full rule
        self.assertEqual(self.delete_rule(rule, 2), 200)  # the template goes with the rule

    def delete_rule(self, rule, version):
        return self.client.delete(self.url + "/rules/" + rule, params={"version": version}).status_code


class Send(LiveBase):
    def setUp(self):
        super().setUp()
        self.rule = self.post("/rules", TEMPLATED)["id"]

    def test_template_payload_and_sent_state(self):
        job = self.queued()
        self.assertEqual(whatsapp.run_whatsapp(self.space), "sent")
        url = self.http.call_args.args[0]
        kwargs = self.http.call_args.kwargs
        self.assertEqual(url, "https://graph.facebook.com/v21.0/1234567890/messages")
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer test-token")
        self.assertEqual((kwargs["follow_redirects"], kwargs["trust_env"]), (False, False))
        self.assertEqual(kwargs["json"], {
            "messaging_product": "whatsapp", "recipient_type": "individual", "to": "910000012345", "type": "template",
            "template": {"name": "callback_reminder", "language": {"code": "hi"}, "components": [
                {"type": "body", "parameters": [{"type": "text", "text": "Asha Sample"},
                                                {"type": "text", "text": "Return the call"}]}]}})
        self.assertEqual(self.job(job)["status"], "sent")  # delivered only comes from the status webhook
        self.assertEqual(whatsapp.run_whatsapp(self.space), "idle")
        snapshot = self.client.get(self.url).text
        self.assertNotIn("0000012345", snapshot)
        self.assertNotIn("test-token", snapshot)

    def test_custom_api_and_no_params(self):
        os.environ["VOICE_WA_API"] = "https://graph.example.test/v22.0/"
        self.client.put(self.url + "/rules/" + self.rule, json=dict(TEMPLATED, wa_params=[], version=1))
        self.queued()
        self.assertEqual(whatsapp.run_whatsapp(self.space), "sent")
        self.assertEqual(self.http.call_args.args[0], "https://graph.example.test/v22.0/1234567890/messages")
        self.assertNotIn("components", self.http.call_args.kwargs["json"]["template"])

    def test_nothing_sent_without_phone_template_consent_or_active_rule(self):
        self.client.put(self.url + "/leads/" + self.lead_id, json=dict(self.lead, phone="", version=2))
        job = self.queued("a")
        self.assertEqual(whatsapp.run_whatsapp(self.space), "failed")
        self.assertEqual((self.job(job)["status"], self.job(job)["reason"]), ("failed", "No phone number on the lead"))
        self.client.put(self.url + "/leads/" + self.lead_id, json=dict(self.lead, phone=NUMBER, version=3))
        self.client.put(self.url + "/rules/" + self.rule, json=dict(RULE, delay=0, version=1))
        job = self.queued("b")
        self.assertEqual(whatsapp.run_whatsapp(self.space), "failed")
        self.assertEqual(self.job(job)["reason"], "The message rule has no WhatsApp template")
        self.client.put(self.url + "/rules/" + self.rule, json=dict(TEMPLATED, version=2))
        cases = [("c", lambda: self.client.put(self.url + "/rules/" + self.rule,
                                               json=dict(TEMPLATED, active=False, version=3)),
                  lambda: self.client.put(self.url + "/rules/" + self.rule, json=dict(TEMPLATED, version=4))),
                 ("d", lambda: self.client.put(self.url + "/leads/" + self.lead_id,
                                               json=dict(self.lead, whatsapp=False, version=4)),
                  lambda: self.client.put(self.url + "/leads/" + self.lead_id, json=dict(self.lead, version=5))),
                 ("e", lambda: self.client.put(self.url + "/leads/" + self.lead_id,
                                               json=dict(self.lead, dnc=True, version=6)), None)]
        for key, block, unblock in cases:
            job = self.queued(key)
            self.assertEqual(block().status_code, 200)
            self.assertEqual(whatsapp.run_whatsapp(self.space), "suppressed", key)
            self.assertEqual(self.job(job)["status"], "suppressed")
            if unblock:
                self.assertEqual(unblock().status_code, 200)
        self.http.assert_not_called()

    def test_empty_placeholder_is_not_sent(self):
        self.client.put(self.url + "/rules/" + self.rule, json=dict(TEMPLATED, wa_params=["due"], outcome="*",
                                                                     version=1))
        job = self.queued(outcome="Answered")  # no follow-up task, so {due} is empty
        self.assertEqual(whatsapp.run_whatsapp(self.space), "failed")
        self.assertEqual(self.job(job)["reason"], "Placeholder {due} is empty for this call")
        self.http.assert_not_called()

    def test_timeout_or_unclear_reply_goes_to_review_and_is_not_retried(self):
        for key, reply in (("a", httpx.ReadTimeout("slow")), ("b", httpx.Response(500, json={})),
                           ("c", httpx.Response(200, json={"messages": []})), ("d", httpx.Response(302))):
            job = self.queued(key)
            self.http.reset_mock()
            self.http.side_effect, self.http.return_value = (reply, None) if isinstance(reply, Exception) else (None, reply)
            self.assertEqual(whatsapp.run_whatsapp(self.space), "review", key)
            with core.tx() as db:
                db.execute("UPDATE jobs SET due=0 WHERE id=?", (job,))
            self.assertEqual(whatsapp.run_whatsapp(self.space), "idle")
            self.assertEqual(self.http.call_count, 1)
            self.assertEqual(self.job(job)["status"], "review")
            self.assertIn("Check WhatsApp Manager", self.job(job)["reason"])

    def test_interrupted_send_goes_to_review(self):
        job = self.queued()
        with core.tx() as db:  # a worker died after marking it sending
            db.execute("UPDATE jobs SET status='sending',lease='gone',due=0 WHERE id=?", (job,))
        self.assertEqual(whatsapp.run_whatsapp(self.space), "idle")
        self.assertEqual(self.job(job)["status"], "review")
        self.http.assert_not_called()

    def test_clear_rejection_fails_on_the_retry_schedule(self):
        job = self.queued()
        self.http.return_value = httpx.Response(400, json={"error": {"code": 132001, "message": "secret detail"}})
        self.assertEqual(whatsapp.run_whatsapp(self.space), "failed")
        row = self.job(job)
        self.assertEqual((row["status"], row["attempts"]), ("failed", 1))
        self.assertEqual(row["reason"], "Meta rejected the message (HTTP 400, error 132001)")
        self.assertAlmostEqual(row["due"], core.now() + 60, delta=2)
        self.assertEqual(whatsapp.run_whatsapp(self.space), "idle")  # not due yet
        self.http.side_effect = httpx.ConnectError("refused")  # never reached Meta: safe to retry
        for attempt, delay in ((2, 300), (3, 1200), (4, 3600)):
            with core.tx() as db:
                db.execute("UPDATE jobs SET due=0 WHERE id=?", (job,))
            self.assertEqual(whatsapp.run_whatsapp(self.space), "failed")
            self.assertAlmostEqual(self.job(job)["due"], core.now() + delay, delta=2)
        with core.tx() as db:
            db.execute("UPDATE jobs SET due=0 WHERE id=?", (job,))
        self.assertEqual(whatsapp.run_whatsapp(self.space), "dead")
        self.assertEqual(self.http.call_count, 5)

    def test_no_transaction_around_http(self):
        job = self.queued()

        def reply(*args, **kwargs):
            # A write transaction must be available at once and the claim already committed.
            db = sqlite3.connect(core.PATH, timeout=0)
            try:
                db.execute("BEGIN IMMEDIATE")
                self.assertEqual(db.execute("SELECT status FROM jobs WHERE id=?", (job,)).fetchone()[0], "sending")
                db.rollback()
            finally:
                db.close()
            return ok()
        self.http.side_effect = reply
        self.assertEqual(whatsapp.run_whatsapp(self.space), "sent")
        self.assertEqual(self.http.call_count, 1)

    def test_live_jobs_skip_practice_and_staging(self):
        job = self.queued()
        r = self.client.post(self.url + "/jobs/" + job + "/practice", json={"success": True})
        self.assertEqual(r.status_code, 409)
        os.environ.update(VOICE_N8N_SPACE=self.space, VOICE_N8N_SECRET=secrets.token_hex(), VOICE_N8N_URL="https://sandbox.test")
        with core.tx() as db:
            db.execute("UPDATE jobs SET status='delivered' WHERE id!=?", (job,))
        with patch("connectors.httpx.post") as staging:
            self.assertEqual(connectors.run_job(self.space), "idle")
            staging.assert_not_called()
        self.assertEqual(self.job(job)["status"], "queued")


class Webhook(LiveBase):
    def setUp(self):
        super().setUp()
        self.post("/rules", TEMPLATED)

    def test_verification_challenge(self):
        bare = self.bare
        query = {"hub.mode": "subscribe", "hub.verify_token": self.verify, "hub.challenge": "1158201444"}
        r = bare.get("/api/whatsapp/webhook", params=query)
        self.assertEqual((r.status_code, r.text), (200, "1158201444"))
        self.assertTrue(r.headers["content-type"].startswith("text/plain"))
        for bad, code in (({"hub.verify_token": "wrong" * 4}, 403), ({"hub.mode": "unsubscribe"}, 403),
                          ({"hub.challenge": "<script>"}, 400)):
            self.assertEqual(bare.get("/api/whatsapp/webhook", params=query | bad).status_code, code)

    def test_signature_size_and_shape(self):
        body = self.change()
        self.assertEqual(self.hook(body, signature="").status_code, 401)
        self.assertEqual(self.hook(body, secret="another-secret-value").status_code, 401)
        self.assertEqual(self.hook(body, signature="sha256=" + "0" * 64).status_code, 401)
        self.assertEqual(self.hook(body).status_code, 200)  # no X-Voice-Client header needed
        self.assertEqual(self.hook(b"{" + b" " * 262144 + b"}").status_code, 413)
        self.assertEqual(self.hook(b"not json").status_code, 400)
        self.assertEqual(self.hook({"entry": [{"changes": [{"field": "messages", "value": []}]}]}).status_code, 400)
        r = self.bare.post("/api/whatsapp/other", content=b"{}")
        self.assertEqual(r.status_code, 403)  # only the webhook path skips the browser check

    def test_status_updates_move_forward_only(self):
        job = self.queued()
        self.http.return_value = ok("wamid.ABC")
        whatsapp.run_whatsapp(self.space)
        event = lambda s, **kw: self.change(statuses=[{"id": "wamid.ABC", "status": s, "timestamp": "0",
                                                       "recipient_id": NUMBER[1:]} | kw])
        for state, expected in (("sent", "sent"), ("delivered", "delivered"), ("read", "read"),
                                ("delivered", "read"), ("sent", "read"), ("failed", "read"), ("deleted", "read")):
            self.assertEqual(self.hook(event(state)).status_code, 200)
            self.assertEqual(self.job(job)["status"], expected, state)
        events = [a["event"] for a in self.state()["audit"]]
        self.assertEqual((events.count("whatsapp.delivered"), events.count("whatsapp.read")), (1, 1))
        self.hook(self.change(statuses=[{"id": "wamid.UNKNOWN", "status": "read"}]))  # not ours: ignored

    def test_failed_status_uses_retry_schedule(self):
        job = self.queued()
        self.http.return_value = ok("wamid.F1")
        whatsapp.run_whatsapp(self.space)
        failure = {"id": "wamid.F1", "status": "failed", "errors": [{"code": 131026, "title": "Undeliverable"}]}
        for _ in range(2):  # Meta may redeliver
            self.assertEqual(self.hook(self.change(statuses=[failure])).status_code, 200)
        row = self.job(job)
        self.assertEqual((row["status"], row["attempts"], row["reason"]),
                         ("failed", 1, "WhatsApp could not deliver it (error 131026)"))

    def test_stale_lead_edit_cannot_undo_an_inbound_stop(self):
        version = next(l for l in self.state()["leads"] if l["id"] == self.lead_id)["version"]  # editor opened
        self.hook(self.inbound("STOP", "wamid.stale", NUMBER[1:]))  # contact replies STOP meanwhile
        stale = self.client.put(self.url + "/leads/" + self.lead_id, json=dict(self.lead, dnc=False, version=version))
        self.assertEqual(stale.status_code, 409)  # "Lead changed. Refresh before editing."
        self.assertEqual(next(l for l in self.state()["leads"] if l["id"] == self.lead_id)["dnc"], 1)

    def test_stop_words_set_do_not_contact(self):
        other_lead = self.post("/leads", dict(self.lead, reference="a-2", phone="+910000054321"))["id"]
        for number, word in ((NUMBER, "  STOP "), ("+910000054321", "Unsubscribe")):
            self.hook(self.inbound(word, "wamid.in-" + number, number[1:]))
        third = self.post("/leads", dict(self.lead, reference="a-3", phone="+910000011111"))["id"]
        fourth = self.post("/leads", dict(self.lead, reference="a-4", phone="+910000022222"))["id"]
        self.hook(self.inbound("बंद", "wamid.hi", "910000011111"))
        self.hook(self.inbound(" थांबवा", "wamid.mr", "910000022222"))
        flags = {l["id"]: l["dnc"] for l in self.state()["leads"]}
        self.assertEqual([flags[i] for i in (self.lead_id, other_lead, third, fourth)], [1, 1, 1, 1])
        events = [a for a in self.state()["audit"] if a["event"] == "lead.do_not_contact"]
        self.assertEqual(len(events), 4)
        self.assertEqual({a["actor"] for a in events}, {"whatsapp"})
        self.assertNotIn("0000012345", json.dumps(self.state()["audit"]))

    def test_stop_replaces_a_flag_staff_set(self):
        self.client.put(self.url + "/leads/" + self.lead_id, json=dict(self.lead, dnc=True, version=2))
        self.assertEqual(self.state()["leads"][0]["dnc_by"], "staff")
        self.hook(self.inbound("STOP", "wamid.over"))
        self.assertEqual(self.state()["leads"][0]["dnc_by"], "contact")  # now only an owner can clear it
        self.hook(self.inbound("STOP", "wamid.again"))
        events = [a["event"] for a in self.state()["audit"] if a["actor"] == "whatsapp"]
        self.assertEqual(events, ["lead.do_not_contact"])  # a second STOP changes nothing

    def test_stop_suppresses_queued_job_and_other_text_is_only_counted(self):
        job = self.queued()
        for ident, text in (("wamid.1", "Hello, please call me"), ("wamid.1", "Hello, please call me"),
                            ("wamid.2", "stop please"), ("wamid.3", "STOP")):
            self.assertEqual(self.hook(self.inbound(text, ident)).status_code, 200)
        self.assertEqual(self.state()["whatsapp"]["inbound"], 3)  # the replayed message counts once
        with core.tx(False) as db:
            self.assertNotIn("Hello", json.dumps([dict(r) for r in db.execute("SELECT * FROM wa_inbound")]))
        self.assertEqual(self.state()["leads"][0]["dnc"], 1)
        self.assertEqual(whatsapp.run_whatsapp(self.space), "suppressed")
        self.assertEqual(self.job(job)["status"], "suppressed")
        self.http.assert_not_called()

    def test_unknown_number_and_other_phone_id_ignored(self):
        self.hook(self.inbound("STOP", "wamid.u", "910000099999"))
        stray = self.inbound("STOP", "wamid.p")
        stray["entry"][0]["changes"][0]["value"]["metadata"]["phone_number_id"] = "999"
        self.hook(stray)
        self.assertEqual(self.state()["leads"][0]["dnc"], 0)
        self.assertEqual(self.state()["whatsapp"]["inbound"], 1)

    def test_events_for_another_workspace_are_ignored(self):
        other = self.create("Other")
        url = "/api/spaces/" + other
        lead = self.client.post(url + "/leads", json=dict(self.lead, reference="o-1", phone="+910000077777")).json()["id"]
        agent = self.client.get(url).json()["agents"][0]["id"]
        self.client.post(url + "/calls", json=dict(agent=agent, lead=lead, outcome="Callback", language="English"),
                         headers={"Idempotency-Key": "o"})
        job = next(j for j in self.client.get(url).json()["jobs"] if j["action"] == "whatsapp")["id"]
        with core.tx() as db:  # as if another deployment had sent it
            db.execute("UPDATE jobs SET status='sent' WHERE space=? AND id=?", (other, job))
            db.execute("INSERT INTO wa_sends VALUES(?,?,?,?,?)", (other, job, "wamid.OTHER", None, 0))
        self.hook(self.change(statuses=[{"id": "wamid.OTHER", "status": "delivered"}]))
        self.hook(self.inbound("STOP", "wamid.o", "910000077777"))
        state = self.client.get(url).json()
        self.assertEqual(next(j for j in state["jobs"] if j["id"] == job)["status"], "sent")
        self.assertEqual(state["leads"][0]["dnc"], 0)
        self.assertNotIn("whatsapp.delivered", [e["event"] for e in self.state()["audit"]])


class Resolve(LiveBase):
    """The owner settles a WhatsApp job in review. Nothing is sent from the resolve request itself."""

    def setUp(self):
        super().setUp()
        self.post("/rules", TEMPLATED)
        self.job_id = self.queued()
        self.http.side_effect = httpx.ReadTimeout("slow")
        self.assertEqual(whatsapp.run_whatsapp(self.space), "review")
        self.http.reset_mock()
        self.http.side_effect = None

    def resolve(self, resolution, client=None, key=None):
        self.keys += 1
        return (client or self.client).post(self.url + "/jobs/" + self.job_id + "/review", json={"resolution": resolution},
                                            headers={"Idempotency-Key": key or "k%d" % self.keys})

    def test_mark_sent(self):
        self.assertEqual(self.resolve("sent").json(), {"status": "sent"})
        row = self.job(self.job_id)
        self.assertEqual((row["status"], row["reason"]), ("sent", whatsapp.MARKED))
        self.assertEqual(whatsapp.run_whatsapp(self.space), "idle")
        self.http.assert_not_called()
        self.assertIn("whatsapp.marked_sent", [a["event"] for a in self.state()["audit"]])
        self.assertEqual(self.resolve("sent").json(), {"status": "sent"})  # repeat: no change
        self.assertEqual(self.resolve("resend").status_code, 409)

    def test_allow_resend_queues_one_more_send_for_the_sender(self):
        self.assertEqual(self.resolve("resend").json(), {"status": "queued"})
        self.http.assert_not_called()  # the request itself sends nothing
        self.assertEqual(self.job(self.job_id)["reason"], whatsapp.RESENT)
        self.assertEqual(self.resolve("resend").json(), {"status": "queued"})  # repeat: still one job, queued
        self.assertEqual([a["event"] for a in self.state()["audit"]].count("whatsapp.resend_allowed"), 1)
        self.assertEqual(whatsapp.run_whatsapp(self.space), "sent")
        self.assertEqual(self.http.call_count, 1)
        self.assertEqual(self.resolve("resend").status_code, 409)  # sent now: not in review

    def test_owner_only_and_validated(self):
        staff, _ = self.staff()
        self.assertEqual(self.resolve("sent", client=staff).status_code, 403)
        self.assertEqual(self.resolve("delivered").status_code, 422)
        self.assertEqual(self.client.post(self.url + "/jobs/nope/review", json={"resolution": "sent"}).status_code, 404)
        sheets = next(j["id"] for j in self.state()["jobs"] if j["action"] == "sheets")
        r = self.client.post(self.url + "/jobs/" + sheets + "/review", json={"resolution": "sent"},
                             headers={"Idempotency-Key": "sheets"})
        self.assertEqual(r.status_code, 409)
        self.assertEqual(self.job(self.job_id)["status"], "review")

    def test_repeated_resends_reach_the_end_of_the_retry_schedule(self):
        """Each review counts an attempt, so a resent job can be past five attempts when Meta rejects it."""
        with core.tx() as db:
            db.execute("UPDATE jobs SET attempts=5 WHERE id=?", (self.job_id,))
        self.resolve("resend")
        self.http.return_value = httpx.Response(400, json={"error": {"code": 131026}})
        self.assertEqual(whatsapp.run_whatsapp(self.space), "dead")
        self.assertEqual(self.job(self.job_id)["status"], "dead")


class Loop(LiveBase):
    """python whatsapp.py SPACE --loop: one job per tick, clean stop on SIGINT or SIGTERM, nothing personal logged."""

    def run_loop(self, stop_after, sig=signal.SIGTERM):
        real, sends = whatsapp.run_whatsapp, []

        def tick(space):
            before = self.http.call_count
            result = real(space)
            sends.append(self.http.call_count - before)
            if len(sends) == stop_after:
                os.kill(os.getpid(), sig)  # handled at the next instruction, like a real signal
            return result

        with patch("whatsapp.run_whatsapp", side_effect=tick), patch("sys.stdout", new_callable=io.StringIO) as out:
            whatsapp.loop(self.space, 0)
        return sends, out.getvalue()

    def test_one_job_per_tick_until_a_signal(self):
        self.post("/rules", TEMPLATED)
        self.queued("a"), self.queued("b")
        self.http.side_effect = lambda *args, **kwargs: ok("wamid.L%d" % self.http.call_count)
        before = signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGINT)
        sends, output = self.run_loop(3)
        self.assertEqual(sends, [1, 1, 0])
        self.assertEqual(output.count(" sent\n"), 2)
        self.assertTrue(output.rstrip().endswith("Stopped."))
        for secret in ("0000012345", "Asha", "Return the call", "test-token", self.secret):
            self.assertNotIn(secret, output)
        self.assertEqual((signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGINT)), before)
        sends, output = self.run_loop(1, signal.SIGINT)
        self.assertEqual(sends, [0])
        self.assertNotIn("idle", output)  # quiet ticks are not logged

    def test_errors_are_logged_by_kind_and_the_loop_goes_on(self):
        calls = []

        def tick(space):
            calls.append(space)
            if len(calls) == 2:
                os.kill(os.getpid(), signal.SIGTERM)
            raise sqlite3.OperationalError("database is locked")

        with patch("whatsapp.run_whatsapp", side_effect=tick), patch("sys.stdout", new_callable=io.StringIO) as out:
            whatsapp.loop(self.space, 0)
        self.assertEqual(len(calls), 2)
        self.assertEqual(out.getvalue().count("error OperationalError"), 2)

    def test_a_value_error_with_the_binding_intact_does_not_stop_the_loop(self):
        calls = []

        def tick(space):
            calls.append(space)
            if len(calls) == 2:
                os.kill(os.getpid(), signal.SIGTERM)
            raise ValueError("unexpected value")  # not a binding change: the adapter is still configured

        with patch("whatsapp.run_whatsapp", side_effect=tick), patch("sys.stdout", new_callable=io.StringIO) as out:
            whatsapp.loop(self.space, 0)
        self.assertEqual(len(calls), 2)
        self.assertEqual(out.getvalue().count("error ValueError"), 2)

    def test_exits_when_the_adapter_is_off(self):
        for env in ({"VOICE_WHATSAPP": "off"}, {"VOICE_WA_SPACE": "another"}):
            with patch.dict(os.environ, env), patch("whatsapp.run_whatsapp") as run, \
                    patch("sys.stdout", new_callable=io.StringIO) as out:
                whatsapp.loop(self.space, 0)
            run.assert_not_called()
            self.assertIn("not configured", out.getvalue())
