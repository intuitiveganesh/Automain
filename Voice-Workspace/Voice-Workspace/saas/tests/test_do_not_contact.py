from tests.test_pilot import Base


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
