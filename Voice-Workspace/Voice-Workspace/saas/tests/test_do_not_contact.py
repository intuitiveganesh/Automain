import time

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


class NumberLevel(Base):
    """A STOP belongs to the person's number: another lead with the same number is blocked too."""

    def test_second_lead_with_a_stopped_number_is_blocked(self):
        number = "+910000088888"
        first = self.client.post(self.url + "/leads", json=dict(name="First", reference="n-1", voice=True, whatsapp=True,
                                 evidence="Practice form", phone=number)).json()["id"]
        r = self.client.put(self.url + "/leads/" + first, json=dict(name="First", reference="n-1", voice=True,
                            whatsapp=True, dnc=True, version=1))
        self.assertEqual(r.status_code, 200, r.text)
        second = self.client.post(self.url + "/leads", json=dict(name="Again", reference="n-2", voice=True, whatsapp=True,
                                  evidence="New form", phone=number)).json()["id"]
        lead = next(l for l in self.client.get(self.url).json()["leads"] if l["id"] == second)
        self.assertEqual(lead["dnc"], 1)  # shown as do not contact
        agent = self.client.get(self.url).json()["agents"][0]["id"]
        body = dict(name="Batch", agent=agent, language="English", leads=[second])
        self.assertEqual(self.client.post(self.url + "/campaigns", json=body, headers={"Idempotency-Key": "c"}).status_code, 403)
        call = self.client.post(self.url + "/calls", json=dict(agent=agent, lead=second, outcome="Callback", language="English"),
                                headers={"Idempotency-Key": "k"}).json()["id"]
        actions = {j["action"] for j in self.client.get(self.url).json()["jobs"] if j["call"] == call}
        self.assertNotIn("whatsapp", actions)
        # Another workspace with the same number is not affected.
        other = "/api/spaces/" + self.create("Other")
        lead2 = self.client.post(other + "/leads", json=dict(name="Elsewhere", reference="n-1", voice=True, whatsapp=True,
                                 evidence="Form", phone=number)).json()["id"]
        self.assertEqual(next(l for l in self.client.get(other).json()["leads"] if l["id"] == lead2)["dnc"], 0)

    def test_staff_cannot_move_a_stopped_number_off_the_flagged_lead(self):
        number = "+910000077777"
        first = self.client.post(self.url + "/leads", json=dict(name="First", reference="m-1", voice=True, whatsapp=True,
                                 evidence="Practice form", phone=number)).json()["id"]
        with core.tx() as db:  # the contact's own STOP reply (no actor), as the WhatsApp webhook sets it
            db.execute("INSERT INTO do_not_contact VALUES(?,?,NULL,?)", (self.space, first, core.now()))
        staff, _ = self.staff()
        r = staff.put(self.url + "/leads/" + first, json=dict(name="First", reference="m-1", voice=True, whatsapp=True,
                      phone="", version=1))
        self.assertEqual(r.status_code, 403)  # clearing or changing the number needs the owner and evidence
        r = self.client.put(self.url + "/leads/" + first, json=dict(name="First", reference="m-1", voice=True,
                            whatsapp=True, phone="", version=1))
        self.assertEqual(r.status_code, 422)
        with core.tx(False) as db:
            self.assertEqual(core.phone(db, self.space, first), number)

    def test_snapshot_stays_fast_with_many_leads(self):
        with core.tx() as db:
            for i in range(3000):
                ident = "%024x" % (i + 1)
                db.execute("INSERT INTO leads(space,id,name,reference,voice,whatsapp,note,version,updated) "
                           "VALUES(?,?,?,?,1,1,'',1,0)", (self.space, ident, "L%d" % i, "p-%d" % i))
                db.execute("INSERT INTO lead_phones VALUES(?,?,?,0)", (self.space, ident, "+9100000%05d" % (i % 2900)))
                if i % 50 == 0 and i < 2900:  # 58 flagged; leads 2900 and 2950 share two of their numbers
                    db.execute("INSERT INTO do_not_contact VALUES(?,?,NULL,0)", (self.space, ident))
        started = time.perf_counter()
        leads = self.client.get(self.url).json()["leads"]
        self.assertLess(time.perf_counter() - started, 1.5)
        self.assertEqual(sum(l["dnc"] for l in leads), 60)
        self.assertEqual(sum(l["dnc_by"] == "number" for l in leads), 2)

    def test_owner_move_saves_its_evidence_and_dnc_is_always_0_or_1(self):
        number = "+910000066666"
        first = self.client.post(self.url + "/leads", json=dict(name="First", reference="e-1", voice=True, whatsapp=True,
                                 evidence="Form", phone=number)).json()["id"]
        bare = self.client.post(self.url + "/leads", json=dict(name="Bare", reference="e-2")).json()["id"]
        with core.tx() as db:
            db.execute("INSERT INTO do_not_contact VALUES(?,?,NULL,?)", (self.space, first, core.now()))
        r = self.client.put(self.url + "/leads/" + first, json=dict(name="First", reference="e-1", voice=True,
                            whatsapp=True, phone="", evidence="Number reassigned, carrier letter 1 Dec", version=1))
        self.assertEqual(r.status_code, 200, r.text)
        with core.tx(False) as db:
            kept = [row["evidence"] for row in db.execute("SELECT evidence FROM consent WHERE lead=?", (first,))]
        self.assertIn("Number reassigned, carrier letter 1 Dec", kept)
        flags = {l["id"]: l["dnc"] for l in self.client.get(self.url).json()["leads"]}
        self.assertIs(flags[bare], 0)
