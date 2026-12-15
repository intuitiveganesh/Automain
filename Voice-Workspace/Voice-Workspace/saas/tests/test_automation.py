import json
import secrets
from unittest.mock import patch

import httpx

from tests.test_pilot import Base
import automation
import connectors
import core

RULE = dict(name="Callback WhatsApp", outcome="Callback", action="whatsapp",
            template="Hi {name}, {business} here. {next_step} by {due}. – {agent}", delay=600, active=True)


class AutomationBase(Base):
    def setUp(self):
        super().setUp()
        self.lead = dict(name="Asha Sample", reference="a-1", voice=True, whatsapp=True, evidence="Practice form")
        self.lead_id = self.post("/leads", self.lead)["id"]
        self.agent = self.state()["agents"][0]
        self.keys = 0

    def state(self, client=None):
        r = (client or self.client).get(self.url)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def post(self, path, body, status=200, client=None):
        self.keys = getattr(self, "keys", 0) + 1
        r = (client or self.client).post(self.url + path, json=body, headers={"Idempotency-Key": str(self.keys)})
        self.assertEqual(r.status_code, status, r.text)
        return r.json()

    def call(self, key="c", **kw):
        body = dict(agent=self.agent["id"], lead=self.lead_id, outcome="Callback", language="English") | kw
        r = self.client.post(self.url + "/calls", json=body, headers={"Idempotency-Key": key})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def jobs(self, call):
        return {j["action"]: j for j in self.state()["jobs"] if j["call"] == call}

    def deliver(self, job):
        return self.post("/jobs/" + job["id"] + "/practice", {"success": True})["status"]


class Automation(AutomationBase):
    def test_rule_renders_message_and_delays_job(self):
        rule = self.post("/rules", RULE)["id"]
        call = self.call()
        jobs = self.jobs(call)
        self.assertEqual(set(jobs), {"whatsapp", "sheets"})  # sheets has no rule: plain job as before
        task = self.state()["tasks"][0]
        msg = jobs["whatsapp"]["message"]
        self.assertEqual(msg, f"Hi Asha Sample, Pilot here. Return the call by {automation.when(task['due'])}. – "
                              f"{self.agent['name']}")
        self.assertEqual((jobs["whatsapp"]["rule"], jobs["sheets"]["message"]), (rule, None))
        created = next(c["created"] for c in self.state()["calls"] if c["id"] == call)
        self.assertAlmostEqual(jobs["whatsapp"]["due"], created + 600, delta=2)
        self.assertIn("rule.applied", [a["event"] for a in self.state()["audit"]])

    def test_any_outcome_first_rule_wins_and_unmatched_outcome_skips(self):
        self.post("/rules", dict(RULE, name="First", outcome="*", template="first {name}", delay=0))
        self.post("/rules", dict(RULE, name="Second", template="second"))
        jobs = self.jobs(self.call("a"))
        self.assertEqual(jobs["whatsapp"]["message"], "first Asha Sample")
        self.post("/rules", dict(RULE, name="Bookings", action="sheets", outcome="Booked", template="row {name}"))
        jobs = self.jobs(self.call("b"))
        self.assertNotIn("sheets", jobs)  # sheets now has a rule, and this outcome does not match it
        self.assertIn("sheets", self.jobs(self.call("c", outcome="Booked")))

    def test_paused_rule_still_owns_its_action(self):
        rule = self.post("/rules", RULE)["id"]
        self.client.put(self.url + "/rules/" + rule, json=dict(RULE, active=False, version=1))
        for key, outcome in (("a", "Callback"), ("b", "Booked")):
            self.assertNotIn("whatsapp", self.jobs(self.call(key, outcome=outcome)))  # pausing sends fewer, not more
        self.assertIn("sheets", self.jobs(self.call("c")))  # actions without rules are unchanged

    def test_no_rules_is_unchanged(self):
        jobs = self.jobs(self.call())
        self.assertEqual({k: (j["message"], j["status"]) for k, j in jobs.items()},
                         {"whatsapp": (None, "queued"), "sheets": (None, "queued")})

    def test_consent_and_suppression(self):
        self.post("/rules", RULE)
        no_whatsapp = self.post("/leads", dict(self.lead, reference="a-2", whatsapp=False))["id"]
        self.assertNotIn("whatsapp", self.jobs(self.call("a", lead=no_whatsapp)))
        # Deactivated rule
        rule = self.state()["rules"][0]
        job = self.jobs(self.call("b"))["whatsapp"]
        self.client.put(self.url + "/rules/" + rule["id"], json=dict(RULE, active=False, version=rule["version"]))
        self.assertEqual(self.deliver(job), "suppressed")
        # Disabled action
        self.client.put(self.url + "/rules/" + rule["id"], json=dict(RULE, version=rule["version"] + 1))
        job = self.jobs(self.call("c"))["whatsapp"]
        self.client.put(self.url + "/settings", json={"actions": ["sheets"], "paused": False})
        self.assertEqual(self.deliver(job), "suppressed")
        # Withdrawn consent
        self.client.put(self.url + "/settings", json={"actions": ["sheets", "whatsapp"], "paused": False})
        job = self.jobs(self.call("d"))["whatsapp"]
        self.client.put(self.url + "/leads/" + self.lead_id, json=dict(self.lead, whatsapp=False, version=1))
        self.assertEqual(self.deliver(job), "suppressed")

    def test_deleted_rule_suppresses(self):
        self.post("/rules", RULE)
        job = self.jobs(self.call())["whatsapp"]
        with core.tx() as db:
            db.execute("DELETE FROM rules")
        self.assertEqual(self.deliver(job), "suppressed")

    def test_template_safety(self):
        for bad, name in (("Hi {nme}", "{nme}"), ("{name.__class__}", "{name.__class__}"), ("{0}", "{0}"), ("{}", "{}")):
            r = self.client.post(self.url + "/rules", json=dict(RULE, template=bad))
            self.assertEqual(r.status_code, 422)
            self.assertIn(name, r.json()["detail"])
        ok = "Braces { and } stay, {{name}} too"
        self.assertEqual(self.post("/rules/preview", {"template": ok})["text"], "Braces { and } stay, {Asha Sample} too")
        self.post("/rules", dict(RULE, template=ok))
        self.assertEqual(self.jobs(self.call())["whatsapp"]["message"], "Braces { and } stay, {Asha Sample} too")
        self.assertEqual(self.post("/rules/preview", {"template": "Hi {name}"})["text"], "Hi Asha Sample")
        self.post("/rules/preview", {"template": "{due.__init__}"}, 422)

    def test_limits_and_validation(self):
        self.post("/rules", dict(RULE, template="x" * 1001), 422)
        self.post("/rules", dict(RULE, delay=604801), 422)
        self.post("/rules", dict(RULE, outcome="Nope"), 422)
        self.post("/rules", dict(RULE, action="fax"), 422)
        with core.tx() as db:
            db.executemany("INSERT INTO rules VALUES(?,?,?,?,?,?,?,?,1)",
                           [(self.space, f"r{i}", "n", "*", "sheets", "t", 0, 0) for i in range(50)])
        self.post("/rules", RULE, 409)

    def test_owner_only_and_workspace_scoped(self):
        rule = self.post("/rules", RULE)["id"]
        staff, _ = self.staff()
        self.post("/rules", RULE, 403, client=staff)
        self.assertEqual(staff.put(self.url + "/rules/" + rule, json=dict(RULE, version=1)).status_code, 403)
        self.post("/rules/preview", {"template": "x"}, 403, client=staff)
        self.assertNotIn("rules", self.state(client=staff))
        other = "/api/spaces/" + self.create("Other")
        self.assertEqual(self.client.put(other + "/rules/" + rule, json=dict(RULE, version=1)).status_code, 409)
        self.assertEqual(self.client_for().post(self.url + "/rules", json=RULE).status_code, 401)

    def test_stale_version(self):
        rule = self.post("/rules", RULE)["id"]
        self.assertEqual(self.client.put(self.url + "/rules/" + rule, json=dict(RULE, version=1)).status_code, 200)
        self.assertEqual(self.client.put(self.url + "/rules/" + rule, json=dict(RULE, version=1)).status_code, 409)

    def test_replay_does_not_double_queue(self):
        self.post("/rules", RULE)
        self.assertEqual(self.call("same"), self.call("same"))
        self.assertEqual(len(self.state()["jobs"]), 2)

    @patch("connectors.httpx.post")
    def test_staging_payload_carries_message(self, post):
        self.post("/rules", dict(RULE, delay=0))
        call = self.call()
        for k, v in {"VOICE_N8N_SPACE": self.space, "VOICE_N8N_SECRET": secrets.token_hex(),
                     "VOICE_N8N_URL": "https://sandbox.test"}.items():
            patch.dict("os.environ", {k: v}).start()
        self.addCleanup(patch.stopall)
        job = self.jobs(call)["whatsapp"]
        with core.tx() as db:
            db.execute("UPDATE jobs SET due=due+999 WHERE id!=?", (job["id"],))
        post.return_value = httpx.Response(200, json={"accepted": job["id"]})
        self.assertEqual(connectors.run_job(self.space), "delivered")
        sent = json.loads(post.call_args.kwargs["content"])
        self.assertEqual((sent["action_id"], sent["message"]), (job["id"], job["message"]))


class RemovedOutcome(AutomationBase):
    def test_rule_with_removed_outcome_can_still_be_paused(self):
        sol = self.state()["solution"]
        outcomes = dict(sol["outcomes"], Quoted={"next": "Send quote", "due": 60, "priority": False})
        self.client.put(self.url + "/solution", json={"languages": sol["languages"], "outcomes": outcomes,
                                                      "version": sol["version"]})
        rule = self.post("/rules", dict(RULE, outcome="Quoted"))["id"]
        del outcomes["Quoted"]
        self.client.put(self.url + "/solution", json={"languages": sol["languages"], "outcomes": outcomes,
                                                      "version": sol["version"] + 1})
        r = self.client.put(self.url + "/rules/" + rule, json=dict(RULE, outcome="Quoted", active=False, version=1))
        self.assertEqual(r.status_code, 200, r.text)
        r = self.client.put(self.url + "/rules/" + rule, json=dict(RULE, outcome="Gone", version=2))
        self.assertEqual(r.status_code, 422)  # a new outcome name must still exist


class DeleteRule(AutomationBase):
    def delete(self, rule, version, client=None):
        return (client or self.client).delete(self.url + "/rules/" + rule, params={"version": version})

    def test_owner_deletes_rule_and_its_queued_jobs_are_suppressed(self):
        rule = self.post("/rules", RULE)["id"]
        job = self.jobs(self.call("a"))["whatsapp"]
        staff, _ = self.staff()
        self.assertEqual(self.delete(rule, 1, staff).status_code, 403)
        self.assertEqual(self.delete(rule, 2).status_code, 409)  # stale version
        other = "/api/spaces/" + self.create("Other")
        self.assertEqual(self.client.delete(other + "/rules/" + rule, params={"version": 1}).status_code, 404)
        self.assertEqual(self.delete(rule, 1).status_code, 200)
        self.assertEqual(self.state()["rules"], [])
        self.assertEqual(self.deliver(job), "suppressed")
        self.assertIn("rule.deleted", [a["event"] for a in self.state()["audit"]])
        self.assertEqual(self.jobs(self.call("b"))["whatsapp"]["message"], None)  # no rules left: plain job again
