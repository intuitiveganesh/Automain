"""Signed n8n payload, version 2: the fields Sheets, CRM, Calendar and email need, and where the phone may go."""
import json
import secrets
from datetime import datetime
from unittest.mock import patch

import httpx

from tests.test_automation import AutomationBase
import automation
import connectors
import core

NUMBER = "+910000012345"  # fictional: the 00000 prefix is not issued in India
OLD = ("event", "version", "practice", "workspace_id", "call_id", "lead_id", "outcome", "action_id", "action")


class PayloadV2(AutomationBase):
    def setUp(self):
        super().setUp()
        patch.dict("os.environ", {"VOICE_N8N_SPACE": self.space, "VOICE_N8N_SECRET": secrets.token_hex(),
                                  "VOICE_N8N_URL": "https://sandbox.test"}).start()
        self.addCleanup(patch.stopall)
        r = self.client.put(self.url + "/settings", json={"actions": ["crm", "sheets"], "paused": False})
        self.assertEqual(r.status_code, 200, r.text)

    def add_lead(self, reference, **kw):
        body = dict(name="Ravi Example", reference=reference, voice=True, whatsapp=False, evidence="Practice form",
                    phone=NUMBER) | kw
        return self.post("/leads", body)["id"]

    def sent(self):
        """Run every due job through run_job with the HTTP call mocked; the raw bodies by action."""
        bodies = {}
        with patch("connectors.httpx.post") as post:
            post.side_effect = lambda url, content, headers, **kw: (
                bodies.setdefault(json.loads(content)["action"], content),
                httpx.Response(200, json={"accepted": headers["Idempotency-Key"]}))[1]
            while connectors.run_job(self.space) != "idle":
                pass
        return bodies

    def test_new_fields_and_unchanged_old_fields(self):
        lead = self.add_lead("r-1")
        call = self.call(lead=lead, outcome="Booked", language="Hindi")
        jobs = self.jobs(call)
        raw = self.sent()["sheets"]
        payload = json.loads(raw)
        detail = next(c for c in self.state()["calls"] if c["id"] == call)
        task = next(t for t in self.state()["tasks"] if t["call"] == call)
        ist = lambda stamp: datetime.fromtimestamp(stamp, automation.IST).isoformat()
        self.assertEqual({k: payload[k] for k in OLD},
                         {"event": "call.completed", "version": 2, "practice": True, "workspace_id": self.space,
                          "call_id": call, "lead_id": lead, "outcome": "Booked",
                          "action_id": jobs["sheets"]["id"], "action": "sheets"})
        self.assertEqual({k: payload[k] for k in payload if k not in OLD},
                         {"workspace_name": "Pilot", "lead_name": "Ravi Example", "lead_reference": "r-1",
                          "language": "Hindi", "agent_name": self.agent["name"], "call_at": ist(detail["created"]),
                          "call_seconds": detail["seconds"], "next_step": "Confirm visit", "next_due": ist(task["due"])})
        self.assertTrue(payload["next_due"].endswith("+05:30"))
        self.assertNotIn(b"0000012345", raw)

    def test_no_next_step_sends_empty_step_and_no_due(self):
        call = self.call(outcome="Answered")
        payload = json.loads(self.sent()["sheets"])
        self.assertEqual((payload["call_id"], payload["next_step"], payload["next_due"]), (call, "", None))

    def test_phone_only_to_crm_for_an_opted_in_lead(self):
        self.call(lead=self.add_lead("r-1"))
        bodies = self.sent()
        self.assertEqual(json.loads(bodies["crm"])["phone"], NUMBER)
        self.assertNotIn("phone", json.loads(bodies["sheets"]))
        self.assertNotIn(b"0000012345", bodies["sheets"])

    def test_no_phone_without_voice_opt_in(self):
        self.call(lead=self.add_lead("r-2", voice=False))
        self.assertNotIn("phone", json.loads(self.sent()["crm"]))

    def test_no_phone_for_do_not_contact(self):
        lead = self.add_lead("r-3")
        with core.tx() as db:
            db.execute("INSERT INTO do_not_contact VALUES(?,?,NULL,?)", (self.space, lead, core.now()))
        self.call(lead=lead)
        self.assertNotIn("phone", json.loads(self.sent()["crm"]))

    def test_practice_flag_unchanged_for_practice_calls(self):
        self.call()
        self.assertTrue(all(json.loads(b)["practice"] is True for b in self.sent().values()))
