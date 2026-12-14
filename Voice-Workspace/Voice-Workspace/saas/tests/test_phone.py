import json

from tests.test_pilot import Base
import core

# Fictional numbers: +91 followed by a 00000 prefix, which no Indian operator issues.
NUMBER = "+910000012345"


class Phone(Base):
    def setUp(self):
        super().setUp()
        self.lead = dict(name="Sample", reference="p-1", voice=True, whatsapp=True, evidence="Practice form")
        self.lead_id = self.client.post(self.url + "/leads", json=dict(self.lead, phone=NUMBER)).json()["id"]

    def put(self, version, client=None, **kw):
        return (client or self.client).put(self.url + "/leads/" + self.lead_id, json=dict(self.lead, version=version) | kw)

    def stored(self):
        with core.tx(False) as db:
            return core.phone(db, self.space, self.lead_id)

    def test_stored_in_full_but_only_shown_masked(self):
        self.assertEqual(self.stored(), NUMBER)
        snapshot = self.client.get(self.url).text
        self.assertNotIn("0000012345", snapshot)
        self.assertEqual(json.loads(snapshot)["leads"][0]["phone"], "+91••••••2345")
        staff, _ = self.staff()
        self.assertNotIn("0000012345", staff.get(self.url).text)
        self.assertNotIn("0000012345", json.dumps(self.client.get(self.url).json()["audit"]))

    def test_unchanged_when_omitted_cleared_with_empty(self):
        self.assertEqual(self.put(1, note="edited").status_code, 200)
        self.assertEqual(self.stored(), NUMBER)
        self.assertEqual(self.put(2, phone="+910000099999").status_code, 200)
        self.assertEqual(self.stored(), "+910000099999")
        self.assertEqual(self.put(3, phone="").status_code, 200)
        self.assertIsNone(self.stored())
        self.assertIsNone(self.client.get(self.url).json()["leads"][0]["phone"])

    def test_format_checked(self):
        for bad in ("9876543210", "+0123456789", "+91 98765 43210", "+91abc", "+" + "1" * 16):
            self.assertEqual(self.put(1, phone=bad).status_code, 422, bad)

    def test_workspace_scoped(self):
        other = self.create("Other")
        with core.tx(False) as db:
            self.assertIsNone(core.phone(db, other, self.lead_id))
