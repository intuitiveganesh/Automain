"""Warm transfer to staff: the agent's transfer setting, the intent's transfer block and the completed call's
transfer result. Mocked HTTP only. Fictional +91 00000 numbers."""
import json
import os
from unittest.mock import patch

import core
import live
from tests.test_live_voice import NUMBER, Live, reply

STAFF = "+910000000777"


class Transfer(Live):
    def agent_body(self, **changes):
        agent = self.state()["agents"][0]
        body = {k: agent[k] for k in ("name", "provider", "model", "active", "greeting", "answer", "version")}
        return body | changes

    def save(self, client=None, **changes):
        return (client or self.client).put(self.url + "/agents/" + self.agent, json=self.agent_body(**changes))

    def saved(self):
        return self.query("SELECT number,hours_start,hours_end,announce FROM agent_transfers WHERE agent=?", self.agent)


class Settings(Transfer):
    def test_saved_in_full_server_side_and_masked_everywhere_the_browser_sees(self):
        r = self.save(transfer={"number": STAFF, "hours": {"start": 9, "end": 18}, "announce": False})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.saved(), [{"number": STAFF, "hours_start": 9, "hours_end": 18, "announce": 0}])
        snapshot = self.client.get(self.url)
        self.assertNotIn(STAFF, snapshot.text)
        self.assertEqual(snapshot.json()["agents"][0]["transfer"],
                         {"number": "+91••••••0777", "hours": {"start": 9, "end": 18}, "announce": False})
        # A call keeps a snapshot of the agent's config: it never holds the staff number.
        call = self.client.post(self.url + "/calls", json=dict(agent=self.agent, lead=self.lead_id, language="English",
                                                               outcome="Callback"), headers={"Idempotency-Key": "p1"})
        self.assertNotIn(STAFF, self.client.get(self.url + "/calls/" + call.json()["id"]).text)
        self.assertNotIn(STAFF, json.dumps(self.query("SELECT snapshot FROM calls")))
        self.assertIn("agent.transfer_set", [a["event"] for a in self.state()["audit"]])

    def test_omitted_keeps_a_blank_number_keeps_the_number_and_null_removes(self):
        self.save(transfer={"number": STAFF})
        self.assertEqual(self.saved(), [{"number": STAFF, "hours_start": None, "hours_end": None, "announce": 1}])
        self.assertEqual(self.state()["agents"][0]["transfer"]["hours"], None)  # the workspace's calling hours
        self.assertEqual(self.save(name="Renamed").status_code, 200)
        self.assertEqual(len(self.saved()), 1)
        self.save(transfer={"hours": {"start": 10, "end": 17}, "announce": False})
        self.assertEqual(self.saved(), [{"number": STAFF, "hours_start": 10, "hours_end": 17, "announce": 0}])
        self.assertEqual(self.save(transfer=None).status_code, 200)
        self.assertEqual((self.saved(), self.state()["agents"][0]["transfer"]), ([], None))
        self.assertIn("agent.transfer_cleared", [a["event"] for a in self.state()["audit"]])

    def test_validation(self):
        for bad in ({"number": "9876543210"}, {"number": "+91 00000 00777"}, {"number": STAFF, "hours": {"start": 18, "end": 9}},
                    {"number": STAFF, "hours": {"start": 9, "end": 25}}, {"number": STAFF, "hours": {"start": "9", "end": 18}},
                    {"number": STAFF, "announce": "yes"}, {"number": STAFF, "extra": 1}, "+910000000777"):
            self.assertEqual(self.save(transfer=bad).status_code, 422, bad)
        r = self.save(transfer={"hours": {"start": 9, "end": 18}})  # nothing saved to keep
        self.assertEqual((r.status_code, r.json()["detail"]), (422, "Add the staff number for transfers"))
        self.assertEqual(self.saved(), [])

    def test_owner_only(self):
        staff, _ = self.staff()
        self.assertEqual(self.save(client=staff, transfer={"number": STAFF}).status_code, 403)
        self.assertEqual(self.saved(), [])


@patch("live.httpx.post")
class Intents(Transfer):
    def test_intent_carries_the_transfer_and_the_leads_name_and_reference(self, post):
        post.return_value = reply()
        self.save(transfer={"number": STAFF, "hours": {"start": 9, "end": 18}})
        self.start(self.campaign([self.lead_id]))
        self.assertEqual(post.call_args.kwargs["json"]["transfer"], {
            "number": STAFF, "hours": {"start": 9, "end": 18}, "announce": True,
            "caller": {"name": "Sample", "reference": "l-1"}})

    def test_no_transfer_no_field(self, post):
        post.return_value = reply()
        self.start(self.campaign([self.lead_id]))
        self.assertNotIn("transfer", post.call_args.kwargs["json"])

    def test_default_hours_are_the_workspaces_calling_hours(self, post):
        self.save(transfer={"number": STAFF})
        with core.tx(False) as db:
            self.assertEqual(live.transfer(db, self.space, self.agent)["hours"], {"start": 0, "end": 24})  # override
            del os.environ["VOICE_CALLING_HOURS"]
            self.assertEqual(live.transfer(db, self.space, self.agent)["hours"], {"start": 9, "end": 21})


class Results(Transfer):
    def tasks(self):
        return [t["note"] for t in self.query("SELECT note FROM tasks")]

    def test_connected_transfer_is_stored_shown_and_gets_the_lighter_task(self):
        r = self.deliver(self.event(outcome="Escalated", seconds=95,
                                    transfer={"attempted": True, "connected": True, "seconds": 65}))
        self.assertEqual(r.status_code, 200, r.text)
        call = r.json()["call"]
        self.assertEqual(self.client.get(self.url + "/calls/" + call).json()["transfer"],
                         {"attempted": 1, "connected": 1, "seconds": 65})
        self.assertEqual(self.tasks(), [live.TRANSFERRED])
        self.assertEqual(self.state()["balance"]["remaining"], 6000 - 95)  # the caller leg only

    def test_unanswered_transfer_keeps_the_human_handoff(self):
        call = self.deliver(self.event(outcome="Escalated",
                                       transfer={"attempted": True, "connected": False, "seconds": 0})).json()["call"]
        self.assertEqual(self.client.get(self.url + "/calls/" + call).json()["transfer"]["connected"], 0)
        self.assertEqual(self.tasks(), ["Human handoff"])

    def test_without_a_transfer_nothing_changes(self):
        call = self.deliver(self.event(outcome="Escalated")).json()["call"]
        self.assertIsNone(self.client.get(self.url + "/calls/" + call).json()["transfer"])
        self.assertEqual((self.tasks(), self.query("SELECT * FROM live_transfers")), (["Human handoff"], []))

    def test_malformed_transfer_is_refused(self):
        for bad in ({"attempted": True, "connected": True}, {"attempted": True, "connected": True, "seconds": -1},
                    {"attempted": False, "connected": True, "seconds": 5}, {"attempted": "yes", "connected": True, "seconds": 5},
                    {"attempted": True, "connected": True, "seconds": 5, "number": STAFF}):
            self.assertEqual(self.deliver(self.event(transfer=bad)).status_code, 422, bad)
        self.assertEqual(self.query("SELECT * FROM calls"), [])
