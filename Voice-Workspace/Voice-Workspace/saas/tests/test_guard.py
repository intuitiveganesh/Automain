"""Calling rules and compliance outcomes (W4). Fictional +91 00000 numbers and example.test addresses only."""
import json
import os
from unittest.mock import patch

from fastapi import HTTPException

from tests.test_live_voice import ACCEPTED, NUMBER, STAFF, Live, reply
from tests.test_pilot import Base
import core
import guard
import live
import solutions

DESK, OTHER_DESK = "+910000088888", "+910000088889"
T = 1_800_000_000  # a fixed "now" for the boundary tests


class Rules(Base):
    def setUp(self):
        super().setUp()
        self.agent = self.client.get(self.url).json()["agents"][0]["id"]
        self.refs = 0

    def lead(self, phone=None, url=None):
        self.refs += 1
        body = dict(name="Lead %d" % self.refs, reference="g-%d" % self.refs, voice=True, whatsapp=False,
                    evidence="Practice form", **({"phone": phone} if phone else {}))
        r = self.client.post((url or self.url) + "/leads", json=body)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def protect(self, numbers, key, client=None, url=None):
        return (client or self.client).put((url or self.url) + "/protected-numbers", json={"numbers": numbers},
                                          headers={"Idempotency-Key": key})

    def campaign(self, leads, key):
        r = self.client.post(self.url + "/campaigns", json=dict(name="Batch", agent=self.agent, language="English",
                             leads=leads), headers={"Idempotency-Key": key})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def go(self, campaign, key):
        r = self.client.post(self.url + "/campaigns/" + campaign + "/run", headers={"Idempotency-Key": key})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def query(self, sql, *args):
        with core.tx(False) as db:
            return core.rows(db, sql, *args)

    def audience(self, campaign):
        return {r["lead"]: r["state"] for r in self.query("SELECT lead,state FROM audience WHERE campaign=?", campaign)}

    def attempt(self, lead, at, state="done"):
        """A past live campaign attempt on the lead at time `at`, as live.prepare and the events leave it."""
        with core.tx() as db:
            campaign = core.uid()
            db.execute("INSERT INTO campaigns VALUES(?,?,'Old',?,'English','done',?)",
                       (self.space, campaign, self.agent, at))
            db.execute("INSERT INTO audience VALUES(?,?,?,?)", (self.space, campaign, lead, state))
            db.execute("INSERT INTO live_audience VALUES(?,?,?,?,?,NULL,NULL,?)",
                       (self.space, campaign, lead, core.uid(), state, at))

    def reason(self, lead, phone=None):
        with patch("guard.now", return_value=T), core.tx(False) as db:
            return guard.block_reason(db, self.space, lead, phone)

    def call(self, lead, outcome, key):
        r = self.client.post(self.url + "/calls", json=dict(agent=self.agent, lead=lead, language="English",
                             outcome=outcome), headers={"Idempotency-Key": key})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]


class Protected(Rules):
    def test_owner_only_limit_masked_and_audited_without_the_number(self):
        staff, _ = self.staff()
        self.assertEqual(staff.get(self.url + "/protected-numbers").status_code, 403)
        self.assertEqual(self.protect([{"phone": DESK}], "s", client=staff).status_code, 403)
        too_many = [{"phone": "+9100000880%02d" % i} for i in range(11)]
        self.assertEqual(self.protect(too_many, "big").status_code, 422)
        r = self.protect(too_many[:10], "ten")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(len(r.json()["numbers"]), 10)
        r = self.protect([{"phone": DESK, "label": "Front desk"}], "one")
        listed = self.client.get(self.url + "/protected-numbers").json()
        self.assertEqual(r.json(), listed)
        self.assertEqual([(n["phone"], n["label"]) for n in listed["numbers"]], [("+91••••••8888", "Front desk")])
        self.assertNotIn("0000088888", json.dumps(listed))
        self.assertEqual(self.query("SELECT phone FROM protected_numbers"), [{"phone": DESK}])
        # Same key and body: the stored answer. Same key, other body: refused.
        self.assertEqual(self.protect([{"phone": DESK, "label": "Front desk"}], "one").json(), listed)
        self.assertEqual(self.protect([{"phone": OTHER_DESK}], "one").status_code, 409)
        # A saved number is kept by its id (the client never sees it in full) and can be relabelled.
        saved = listed["numbers"][0]["id"]
        r = self.protect([{"id": saved, "label": "Reception"}, {"phone": OTHER_DESK}], "keep")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual({row["phone"] for row in self.query("SELECT phone FROM protected_numbers")}, {DESK, OTHER_DESK})
        for bad in ([{"id": "f" * 24}], [{"id": saved, "phone": DESK}], [{}], [{"phone": DESK}, {"phone": DESK}],
                    [{"id": saved}, {"phone": DESK}], [{"phone": "0000088888"}], [{"phone": DESK, "label": "x" * 41}]):
            self.assertEqual(self.protect(bad, "bad" + json.dumps(bad)).status_code, 422, bad)
        events = [a for a in self.client.get(self.url).json()["audit"] if a["event"] == "protected_numbers.saved"]
        self.assertEqual([a["target"] for a in events][:3], ["2", "1", "10"])
        self.assertFalse(self.query("SELECT * FROM audit WHERE target LIKE '%00000888%'"))
        self.assertEqual(self.protect([], "clear").json()["numbers"], [])

    def test_practice_campaign_never_calls_a_protected_number(self):
        desk, other = self.lead(DESK), self.lead("+910000012345")
        self.assertEqual(self.protect([{"phone": DESK, "label": "Desk"}], "p").status_code, 200)
        campaign = self.campaign([desk, other], "c")
        self.assertEqual(self.go(campaign, "r")["status"], "done")
        self.assertEqual(self.audience(campaign), {desk: "excluded", other: "done"})
        self.assertEqual(self.query("SELECT reason FROM live_audience WHERE lead=?", desk), [{"reason": "protected"}])
        self.assertEqual([c["lead"] for c in self.query("SELECT lead FROM calls")], [other])
        report = self.client.get(self.url + "/reports").json()["campaigns"][0]
        self.assertEqual(report["excluded_by"], {"protected": 1})

    def test_isolated_per_workspace(self):
        other = self.create("Other")
        other_url = "/api/spaces/" + other
        self.assertEqual(self.protect([{"phone": DESK}], "p").status_code, 200)
        self.assertEqual(self.client.get(other_url + "/protected-numbers").json()["numbers"], [])
        with core.tx(False) as db:
            self.assertEqual(guard.block_reason(db, self.space, "x", DESK), "protected")
            self.assertIsNone(guard.block_reason(db, other, "x", DESK))
        # A member of only the other workspace cannot read or change this one's list.
        stranger = self.client_for()
        self.signup(stranger, self.client.post(other_url + "/invitations", json={"email": "s@example.test"}).json()["code"],
                    "s@example.test")
        self.assertEqual(stranger.get(self.url + "/protected-numbers").status_code, 404)
        self.assertEqual(self.protect([], "x", client=stranger).status_code, 404)


class Attempts(Rules):
    def test_limit_of_three_in_seven_days_with_window_edges(self):
        lead = self.lead()
        self.attempt(lead, T - 86400)
        self.attempt(lead, T - 2 * 86400)
        self.assertIsNone(self.reason(lead))  # two attempts
        self.attempt(lead, T - 7 * 86400)  # exactly seven days ago: outside the window
        self.assertIsNone(self.reason(lead))
        self.attempt(lead, T - 7 * 86400 + 1)  # the third inside the window
        self.assertEqual(self.reason(lead), "attempts")
        excluded = self.lead()  # rows that were never dialled are not attempts
        for at in (T - 3600, T - 7200, T - 86400):
            self.attempt(excluded, at, state="excluded")
        self.assertIsNone(self.reason(excluded))
        self.assertEqual(guard.MAX_ATTEMPTS, 3)

    def test_spacing_boundary_of_four_hours(self):
        lead = self.lead()
        self.attempt(lead, T - 4 * 3600 + 1)
        self.assertEqual(self.reason(lead), "spacing")
        with core.tx() as db:
            db.execute("UPDATE live_audience SET updated=?", (T - 4 * 3600,))
        self.assertIsNone(self.reason(lead))
        self.assertEqual((guard.SPACING, guard.WINDOW), (14400, 604800))

    def test_practice_campaign_calls_count_and_spacing_leaves_the_lead_queued(self):
        lead, fresh = self.lead(), self.lead()
        self.call(lead, "Callback", "inbound")  # a practice call outside a campaign is not a campaign attempt
        with core.tx(False) as db:
            self.assertIsNone(guard.block_reason(db, self.space, lead, None))
        first = self.campaign([lead], "c1")
        self.go(first, "r1")
        second = self.campaign([lead, fresh], "c2")
        result = self.go(second, "r2")
        self.assertEqual((result["status"], result["spacing"]), ("running", 1))
        self.assertEqual(self.audience(second), {lead: "queued", fresh: "done"})
        self.assertFalse(self.query("SELECT * FROM live_audience WHERE campaign=?", second))
        # Four hours later the same campaign picks the lead up.
        with core.tx() as db:
            db.execute("UPDATE calls SET created=created-14400")
        result = self.go(second, "r3")
        self.assertEqual(result, {"id": second, "status": "done"})
        self.assertEqual(self.audience(second)[lead], "done")

    def test_a_completed_live_call_counts_once(self):
        lead = self.lead()
        campaign = self.campaign([lead], "c")
        self.go(campaign, "r")
        call = self.query("SELECT id,created FROM calls")[0]
        with core.tx() as db:
            db.execute("INSERT INTO live_calls VALUES(?,?,'sandbox','c_x','outbound',?)", (self.space, call["id"], T))
            db.execute("INSERT INTO live_audience VALUES(?,?,?,?,'done',NULL,'c_x',?)",
                       (self.space, campaign, lead, core.uid(), call["created"]))
            self.assertEqual(len(db.execute(guard.ATTEMPTS_SQL, {"space": self.space, "lead": lead}).fetchall()), 1)

    def test_limits_follow_the_number_across_leads(self):
        first = self.lead("+910000012345")
        for day in (1, 2, 3):
            self.attempt(first, T - day * 86400)
        second, no_phone = self.lead("+910000012345"), self.lead()
        self.assertEqual(self.reason(second), "attempts")  # a new lead for the same person is not a fourth try
        self.assertIsNone(self.reason(no_phone))  # no number: its own attempts only
        with core.tx() as db:
            db.execute("DELETE FROM live_audience WHERE rowid>(SELECT min(rowid) FROM live_audience)")
            db.execute("UPDATE live_audience SET updated=?", (T - 3600,))  # one attempt, an hour ago
        self.assertEqual(self.reason(second), "spacing")

    def test_two_leads_with_one_number_get_one_call_per_run(self):
        a, b = self.lead("+910000077777"), self.lead("+910000077777")
        campaign = self.campaign([a, b], "c")
        self.assertEqual(self.go(campaign, "r")["spacing"], 1)
        self.assertEqual(sorted(self.audience(campaign).values()), ["done", "queued"])
        self.assertEqual(len(self.query("SELECT * FROM calls")), 1)


class Outcomes(Rules):
    def test_opt_out_voice_and_all(self):
        lead = self.lead()
        with core.tx() as db:
            guard.opt_out(db, self.space, lead, "voice", "control-plane")
        row = self.query("SELECT voice,whatsapp,version FROM leads WHERE id=?", lead)[0]
        self.assertEqual((row["voice"], row["version"]), (0, 2))
        consent = self.query("SELECT voice,evidence,actor FROM consent WHERE lead=? ORDER BY rowid DESC", lead)[0]
        self.assertEqual(consent, {"voice": 0, "evidence": guard.OPT_OUT_EVIDENCE, "actor": None})
        self.assertFalse(self.query("SELECT * FROM do_not_contact"))
        other = self.lead()
        with core.tx() as db:
            guard.opt_out(db, self.space, other, "all", "control-plane")
            with self.assertRaises(HTTPException):
                guard.opt_out(db, self.space, other, "sms", "control-plane")
        self.assertEqual(self.query("SELECT lead,actor FROM do_not_contact"), [{"lead": other, "actor": None}])
        self.assertEqual(self.query("SELECT voice FROM leads WHERE id=?", other), [{"voice": 1}])
        targets = [a["target"] for a in self.query("SELECT target FROM audit WHERE event='lead.opted_out' ORDER BY rowid")]
        self.assertEqual(targets, [lead + "/voice", other + "/all"])

    def test_opted_out_outcome_applies_do_not_contact_as_the_contacts_own_request(self):
        lead = self.lead()
        version = self.query("SELECT version FROM leads WHERE id=?", lead)[0]["version"]
        self.client.put(self.url + "/leads/" + lead, json=dict(name="Lead 1", reference="g-1", voice=True, dnc=True,
                                                                version=version))  # staff flag first
        call = self.call(lead, "Opted out", "o")
        state = self.client.get(self.url).json()
        self.assertEqual(next(l for l in state["leads"] if l["id"] == lead)["dnc_by"], "contact")
        self.assertFalse([t for t in state["tasks"] if t["call"] == call])  # no follow-up task

    def test_data_deletion_opens_one_request_applies_do_not_contact_and_deletes_nothing(self):
        lead = self.lead("+910000012345")
        call = self.call(lead, "Data deletion", "d1")
        self.call(lead, "Data deletion", "d2")
        counts = {t: self.query(f"SELECT count(*) n FROM {t}")[0]["n"] for t in ("leads", "lead_phones", "calls", "consent")}
        self.assertEqual(counts, {"leads": 1, "lead_phones": 1, "calls": 2, "consent": 1})
        self.assertEqual(self.query("SELECT actor FROM do_not_contact WHERE lead=?", lead), [{"actor": None}])
        task = next(t for t in self.client.get(self.url).json()["tasks"] if t["call"] == call)
        self.assertEqual(task["note"], "Complete the deletion request")
        listed = self.client.get(self.url + "/deletion-requests").json()["requests"]
        self.assertEqual([(r["lead"], r["status"], r["source"]) for r in listed], [(lead, "open", "call " + call)])
        ident = listed[0]["id"]
        staff, _ = self.staff()
        self.assertEqual(staff.get(self.url + "/deletion-requests").status_code, 403)
        self.assertEqual(staff.post(self.url + "/deletion-requests/" + ident + "/done").status_code, 403)
        done = lambda key: self.client.post(self.url + "/deletion-requests/" + ident + "/done",
                                            headers={"Idempotency-Key": key})
        self.assertEqual(done("k1").json(), {"id": ident, "status": "done"})
        self.assertEqual(done("k1").json(), {"id": ident, "status": "done"})
        self.assertEqual(done("k2").status_code, 200)  # already done: nothing changes
        self.assertEqual(self.client.post(self.url + "/deletion-requests/" + "0" * 24 + "/done").status_code, 404)
        row = self.query("SELECT status,closed IS NOT NULL closed,actor FROM deletion_requests")[0]
        self.assertEqual((row["status"], row["closed"]), ("done", 1))
        self.assertEqual(len(self.query("SELECT * FROM audit WHERE event='deletion_request.done'")), 1)
        self.assertEqual(self.query("SELECT count(*) n FROM leads")[0]["n"], 1)  # still nothing deleted
        # Another workspace sees none of it.
        other = "/api/spaces/" + self.create("Other")
        self.assertEqual(self.client.get(other + "/deletion-requests").json()["requests"], [])
        self.assertEqual(self.client.post(other + "/deletion-requests/" + ident + "/done").status_code, 404)

    def test_outcomes_in_the_default_catalog_and_every_pack(self):
        expected = {"Voicemail": {"next": "Try again later", "due": 14400, "priority": False},
                    "Opted out": {"next": "", "due": 0, "priority": False},
                    "Data deletion": {"next": "Complete the deletion request", "due": 86400, "priority": True}}
        _, packs = solutions.catalog()
        self.assertTrue(packs)
        for ident in ["default", *packs]:
            data = solutions.merged(ident)
            self.assertEqual({k: data["outcomes"][k] for k in expected}, expected, ident)
            for language in data["languages"]:
                for outcome in expected:
                    self.assertNotEqual(solutions.prompt(data, language, outcome), solutions.GENERIC_PROMPT,
                                        (ident, language, outcome))
        for pack in packs.values():  # each pack words the opt-out lines for its own business
            for language, lines in pack.prompts.items():
                self.assertTrue({"Opted out", "Data deletion"} <= set(lines), (pack.id, language))

    def test_catalogs_saved_before_still_load_and_keep_the_compliance_outcomes(self):
        old = {"languages": ["English"], "outcomes": {
            "Callback": {"next": "Ring back", "due": 600, "priority": False},
            "Booked": {"next": "", "due": 0, "priority": False},
            "Answered": {"next": "", "due": 0, "priority": False},
            "Escalated": {"next": "Human handoff", "due": 0, "priority": True}}}
        with core.tx() as db:
            db.execute("INSERT OR REPLACE INTO solutions VALUES(?,?,?,3)", (self.space, "default", json.dumps(old)))
        solution = self.client.get(self.url).json()["solution"]
        self.assertEqual(solution["outcomes"]["Callback"]["next"], "Ring back")  # the owner's edit stays
        self.assertEqual(solution["outcomes"]["Opted out"], {"next": "", "due": 0, "priority": False})
        self.assertEqual(set(solution["outcomes"]), set(solutions.BUILT_IN))
        lead = self.lead()
        self.call(lead, "Opted out", "o")  # usable straight away
        self.assertTrue(self.query("SELECT * FROM do_not_contact WHERE lead=?", lead))
        body = {"languages": ["English"], "outcomes": old["outcomes"], "version": 3}
        r = self.client.put(self.url + "/solution", json=body)
        self.assertEqual((r.status_code, r.json()["detail"]), (422, "Built-in outcomes cannot be removed"))
        body["outcomes"] = solution["outcomes"]
        self.assertEqual(self.client.put(self.url + "/solution", json=body).status_code, 200)

    def test_a_catalog_saved_with_twenty_outcomes_can_still_be_saved(self):
        own = {o: {"next": "", "due": 0, "priority": False} for o in ("Callback", "Booked", "Answered", "Escalated")}
        own |= {"Own %d" % i: {"next": "", "due": 0, "priority": False} for i in range(16)}
        with core.tx() as db:
            db.execute("INSERT OR REPLACE INTO solutions VALUES(?,?,?,1)",
                       (self.space, "default", json.dumps({"languages": ["English"], "outcomes": own})))
        solution = self.client.get(self.url).json()["solution"]
        self.assertEqual(len(solution["outcomes"]), 23)
        body = {"languages": ["English"], "outcomes": solution["outcomes"], "version": 1}
        self.assertEqual(self.client.put(self.url + "/solution", json=body).status_code, 200)
        # The agent's live profile can list all 23, so the Control Plane still knows the compliance outcomes.
        path = self.url + "/agents/" + self.agent + "/profile"
        draft = self.client.get(path).json()["draft"]
        r = self.client.put(path + "/draft", json={"profile": draft["profile"] | {"outcomes": list(solution["outcomes"])},
                                                   "revision": draft["revision"]})
        self.assertEqual(r.status_code, 200, r.text)
        body = {"languages": ["English"], "version": 2, "outcomes": solution["outcomes"] | {"One more": own["Booked"]}}
        self.assertEqual(self.client.put(self.url + "/solution", json=body).status_code, 422)


@patch("live.httpx.post")
class LiveRules(Live):
    def test_fail_safe_until_a_protected_number_is_set(self, post):
        r = self.client.put(self.url + "/protected-numbers", json={"numbers": []}, headers={"Idempotency-Key": "none"})
        self.assertEqual(r.status_code, 200)
        campaign = self.campaign([self.lead_id])
        r = self.start(campaign)
        self.assertEqual((r.status_code, r.json()["detail"]), (409, guard.NO_PROTECTED))
        post.assert_not_called()
        self.assertEqual(self.audience(campaign), {self.lead_id: "queued"})
        self.assertEqual(self.query("SELECT status FROM campaigns WHERE id=?", campaign), [{"status": "draft"}])
        # Practice campaigns (live calling off) do not need the list.
        del os.environ["VOICE_LIVE_CALLS"]
        self.assertEqual(self.start(campaign, key="practice").json()["status"], "done")

    def test_protected_and_attempts_excluded_before_dialling(self, post):
        post.return_value = reply(ACCEPTED)
        r = self.client.put(self.url + "/protected-numbers", json={"numbers": [{"phone": NUMBER}, {"phone": STAFF}]},
                            headers={"Idempotency-Key": "two"})
        self.assertEqual(r.status_code, 200, r.text)
        tired = self.lead("Tired", "l-2", phone="+910000012399")
        with core.tx() as db:
            for n in range(3):
                old = core.uid()
                db.execute("INSERT INTO campaigns VALUES(?,?,'Old',?,'English','done',?)",
                           (self.space, old, self.agent, core.now()))
                db.execute("INSERT INTO audience VALUES(?,?,?,'done')", (self.space, old, tired))
                db.execute("INSERT INTO live_audience VALUES(?,?,?,?,'unreached','no_answer',NULL,?)",
                           (self.space, old, tired, core.uid(), core.now() - 86400 * (n + 1)))
        campaign = self.campaign([self.lead_id, tired])
        self.assertEqual(self.start(campaign).status_code, 200)
        post.assert_not_called()
        reasons = {r["lead"]: r["reason"] for r in self.query("SELECT lead,reason FROM live_audience WHERE campaign=?", campaign)}
        self.assertEqual(reasons, {self.lead_id: "protected", tired: "attempts"})

    def test_a_number_protected_after_the_batch_was_prepared_is_not_dialled(self, post):
        item = {"lead": self.lead_id, "to": NUMBER}
        campaign = self.campaign([self.lead_id])
        with core.tx() as db:
            db.execute("UPDATE campaigns SET status='running' WHERE id=?", (campaign,))
            self.assertIsNone(live.stop_reason(db, self.space, campaign, item))
            db.execute("INSERT INTO protected_numbers VALUES(?,?,?,'',?)", (self.space, core.uid(), NUMBER, core.now()))
            self.assertEqual(live.stop_reason(db, self.space, campaign, item), "protected")

    def test_one_live_dial_per_number_per_batch(self, post):
        post.return_value = reply(ACCEPTED)
        twin = self.lead("Twin", "l-2", phone=NUMBER)
        campaign = self.campaign([self.lead_id, twin])
        self.assertEqual(self.start(campaign).json()["spacing"], 1)
        self.assertEqual(post.call_count, 1)
        self.assertEqual(sorted(self.audience(campaign).values()), ["dialing", "queued"])
