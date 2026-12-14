from tests.test_pilot import Base
import core


class DoNotContact(Base):
    def setUp(self):
        super().setUp()
        self.lead = dict(name="Sample", reference="d-1", voice=True, whatsapp=True, evidence="Practice form")
        self.lead_id = self.client.post(self.url + "/leads", json=self.lead).json()["id"]
        self.agent = self.client.get(self.url).json()["agents"][0]["id"]

    def state(self):
        return self.client.get(self.url).json()

    def flag(self, on, version):
        r = self.client.put(self.url + "/leads/" + self.lead_id, json=dict(self.lead, dnc=on, version=version))
        self.assertEqual(r.status_code, 200, r.text)

    def campaign(self, key):
        body = dict(name="Batch", agent=self.agent, language="English", leads=[self.lead_id])
        return self.client.post(self.url + "/campaigns", json=body, headers={"Idempotency-Key": key})

    def test_flag_blocks_campaigns_and_whatsapp_but_keeps_consent(self):
        draft = self.campaign("before").json()["id"]
        call = self.client.post(self.url + "/calls", json=dict(agent=self.agent, lead=self.lead_id, outcome="Callback",
                                language="English"), headers={"Idempotency-Key": "a"}).json()["id"]
        queued = next(j for j in self.state()["jobs"] if j["call"] == call and j["action"] == "whatsapp")
        self.flag(True, 1)
        lead = self.state()["leads"][0]
        self.assertEqual((lead["dnc"], lead["voice"], lead["whatsapp"]), (1, 1, 1))  # consent record unchanged
        self.assertEqual(self.campaign("after").status_code, 403)
        r = self.client.post(self.url + "/campaigns/" + draft + "/run", headers={"Idempotency-Key": "r"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.state()["campaigns"][0]["excluded"], 1)
        delivered = self.client.post(self.url + "/jobs/" + queued["id"] + "/practice", json={"success": True},
                                     headers={"Idempotency-Key": "d"}).json()
        self.assertEqual(delivered["status"], "suppressed")
        call = self.client.post(self.url + "/calls", json=dict(agent=self.agent, lead=self.lead_id, outcome="Callback",
                                language="English"), headers={"Idempotency-Key": "b"}).json()["id"]
        actions = {j["action"] for j in self.state()["jobs"] if j["call"] == call}
        self.assertEqual(actions, {"sheets"})  # inbound practice still works; no WhatsApp
        self.assertIn("lead.do_not_contact", [a["event"] for a in self.state()["audit"]])

    def test_clearing_and_leaving_unchanged(self):
        self.flag(True, 1)
        r = self.client.put(self.url + "/leads/" + self.lead_id, json=dict(self.lead, note="edited", version=2))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.state()["leads"][0]["dnc"], 1)  # omitted means unchanged
        self.flag(False, 3)
        self.assertEqual(self.state()["leads"][0]["dnc"], 0)
        self.assertEqual(self.campaign("again").status_code, 200)

    def test_draft_warns_for_do_not_contact(self):
        self.client.post(self.url + "/calls", json=dict(agent=self.agent, lead=self.lead_id, outcome="Callback",
                         language="English"), headers={"Idempotency-Key": "a"})
        task = self.state()["tasks"][0]["id"]
        draft = lambda: self.client.get(self.url + "/tasks/" + task + "/draft").json()
        self.assertEqual((draft()["whatsapp_opt_in"], draft()["dnc"]), (True, False))
        self.flag(True, 1)
        self.assertEqual((draft()["whatsapp_opt_in"], draft()["dnc"]), (False, True))


class ContactStop(Base):
    """A do-not-contact row with no actor came from the contact's own STOP reply."""
    state, flag = DoNotContact.state, DoNotContact.flag

    def setUp(self):
        super().setUp()
        self.lead = dict(name="Sample", reference="d-1", voice=True, whatsapp=True, evidence="Practice form")
        self.lead_id = self.client.post(self.url + "/leads", json=self.lead).json()["id"]
        with core.tx() as db:  # as whatsapp.inbound leaves it
            db.execute("INSERT INTO do_not_contact VALUES(?,?,NULL,?)", (self.space, self.lead_id, core.now()))

    def clear(self, client=None, **kw):
        return (client or self.client).put(self.url + "/leads/" + self.lead_id,
                                           json=dict(self.lead, dnc=False, version=1) | kw)

    def consents(self):
        with core.tx(False) as db:
            return core.rows(db, "SELECT evidence,actor FROM consent WHERE lead=? ORDER BY rowid", self.lead_id)

    def test_only_an_owner_with_evidence_clears_it(self):
        self.assertEqual(self.state()["leads"][0]["dnc_by"], "contact")
        staff, staff_id = self.staff()
        self.assertEqual(self.clear(staff).status_code, 403)
        self.assertEqual(self.clear(evidence="").status_code, 422)
        self.assertEqual(self.state()["leads"][0]["dnc"], 1)
        # Other edits by staff still work and leave the flag alone.
        r = staff.put(self.url + "/leads/" + self.lead_id, json=dict(self.lead, note="Called back", version=1))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.state()["leads"][0]["dnc"], 1)
        r = self.clear(evidence="Asked to hear from us again, email 14 Dec", version=2)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.state()["leads"][0]["dnc"], 0)
        owner = self.client.get("/api/me").json()["id"]
        self.assertEqual(self.consents()[-1], {"evidence": "Asked to hear from us again, email 14 Dec", "actor": owner})
        self.assertIn("lead.contact_allowed", [a["event"] for a in self.state()["audit"]])

    def test_staff_set_rows_behave_as_before(self):
        with core.tx() as db:
            db.execute("DELETE FROM do_not_contact")
        self.flag(True, 1)
        self.assertEqual(self.state()["leads"][0]["dnc_by"], "staff")
        staff, _ = self.staff()
        r = staff.put(self.url + "/leads/" + self.lead_id, json=dict(self.lead, dnc=False, evidence="", version=2))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.state()["leads"][0]["dnc"], 0)
        self.assertIsNone(self.state()["leads"][0]["dnc_by"])
