from tests.test_pilot import Base


class CalendarAndEmail(Base):
    """Calendar and email are actions an owner can switch on; they stay off until then."""

    def test_off_by_default_then_queued_when_switched_on(self):
        s = self.client.get(self.url).json()
        self.assertIn("calendar", s["solution"]["actions"])
        self.assertIn("email", s["solution"]["actions"])
        self.assertEqual(sorted(s["workspace"]["actions"]), ["sheets", "whatsapp"])
        lead = self.client.post(self.url + "/leads", json=dict(name="L", reference="a-1", voice=True, whatsapp=False,
                                evidence="Form")).json()["id"]
        call = dict(agent=s["agents"][0]["id"], lead=lead, outcome="Booked", language="English")
        first = self.client.post(self.url + "/calls", json=call, headers={"Idempotency-Key": "a"}).json()["id"]
        self.assertEqual({j["action"] for j in self.client.get(self.url).json()["jobs"] if j["call"] == first}, {"sheets"})
        r = self.client.put(self.url + "/settings", json={"actions": ["sheets", "calendar", "email"], "paused": False})
        self.assertEqual(r.status_code, 200, r.text)
        second = self.client.post(self.url + "/calls", json=call, headers={"Idempotency-Key": "b"}).json()["id"]
        self.assertEqual({j["action"] for j in self.client.get(self.url).json()["jobs"] if j["call"] == second},
                         {"sheets", "calendar", "email"})
