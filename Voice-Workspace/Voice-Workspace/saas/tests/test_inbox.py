import csv
import io

from tests.test_pilot import Base
import core


class Inbox(Base):
    def setUp(self):
        super().setUp()
        self.lead = dict(name="Sample", reference="contact-1", voice=True, whatsapp=True, evidence="Practice form")
        self.call = dict(agent=self.state()["agents"][0]["id"], lead=self.post("/leads", self.lead)["id"],
                         outcome="Callback", language="Marathi")

    def state(self):
        r = self.client.get(self.url)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def post(self, path, body, key="1"):
        r = self.client.post(self.url + path, json=body, headers={"Idempotency-Key": key})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def run_call(self, key, **kw):
        return self.post("/calls", dict(self.call, **kw), key=key)["id"]

    def inbox(self, client=None, status=200, **params):
        r = (client or self.client).get(self.url + "/inbox", params=params)
        self.assertEqual(r.status_code, status, r.text)
        return r.json()

    def put(self, row, **change):
        body = dict(owner=row["owner"], note=row["note"], due=row["due"], closed=bool(row["closed"]),
                    version=row["version"]) | change
        return self.client.put(self.url + "/tasks/" + row["id"], json=body)

    def test_happy_path_counts_resolve_reopen(self):
        self.run_call("a")
        self.run_call("b", outcome="Escalated", language="Hindi")
        self.run_call("c", outcome="Answered")  # no task
        data = self.inbox()
        self.assertEqual(data["counts"], {"open": 2, "priority": 1, "resolved": 0})
        escalated = next(r for r in data["rows"] if r["outcome"] == "Escalated")
        self.assertTrue(escalated["priority"])
        self.assertEqual((escalated["lead_name"], escalated["agent_name"], escalated["owner_name"]),
                         ("Sample", self.state()["agents"][0]["name"], "Owner"))
        _, staff_id = self.staff()
        self.assertEqual(self.put(escalated, owner=staff_id).status_code, 200)
        row = self.inbox(owner=staff_id)["rows"][0]
        self.assertEqual(self.put(row, closed=True).status_code, 200)
        data = self.inbox()
        self.assertEqual(data["counts"], {"open": 1, "priority": 0, "resolved": 1})
        resolved = self.inbox(state="resolved")["rows"]
        self.assertEqual([r["id"] for r in resolved], [escalated["id"]])
        self.assertEqual(self.put(resolved[0], closed=False).status_code, 200)
        self.assertEqual(self.inbox()["counts"], {"open": 2, "priority": 1, "resolved": 0})
        self.assertEqual(self.put(resolved[0], closed=True).status_code, 409)  # stale version

    def test_overdue_is_priority(self):
        self.run_call("a")
        row = self.inbox()["rows"][0]
        self.assertFalse(row["priority"])
        self.assertEqual(self.put(row, due=core.now() - 60).status_code, 200)
        self.assertTrue(self.inbox(priority=1)["rows"][0]["priority"])

    def test_filters_and_search(self):
        self.run_call("a")
        other = self.post("/leads", dict(self.lead, name="Asha 100%_done", reference="ref_2"))["id"]
        self.run_call("b", lead=other, language="English")
        self.assertEqual(len(self.inbox(language="English")["rows"]), 1)
        self.assertEqual(len(self.inbox(language="Hindi")["rows"]), 0)
        self.assertEqual([r["reference"] for r in self.inbox(q="100%_")["rows"]], ["ref_2"])
        self.assertEqual(len(self.inbox(q="%")["rows"]), 1)  # literal, not a wildcard
        self.assertEqual(len(self.inbox(q="return the CALL")["rows"]), 2)
        self.assertEqual(len(self.inbox(state="all")["rows"]), 2)
        self.assertEqual(len(self.inbox(owner="nobody")["rows"]), 0)
        self.inbox(status=422, state="archived")
        self.inbox(status=422, q="x" * 101)

    def test_csv_matches_filters_and_neutralises_formulas(self):
        evil = self.post("/leads", dict(self.lead, name="=HYPERLINK(\"x\")", reference="@ref"))["id"]
        self.run_call("a", lead=evil, language="English")
        self.run_call("b")
        r = self.client.get(self.url + "/inbox.csv", params={"language": "English"})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.headers["content-type"].startswith("text/csv"))
        self.assertRegex(r.headers["content-disposition"], r'attachment; filename="inbox-\d{4}-\d{2}-\d{2}\.csv"')
        table = list(csv.reader(io.StringIO(r.content.decode("utf-8-sig"))))
        self.assertEqual(len(table), 2)
        self.assertEqual(table[0][:3], ["Caller", "Reference", "Language"])
        self.assertEqual(table[1][:2], ["'=HYPERLINK(\"x\")", "'@ref"])
        self.assertEqual(len(list(csv.reader(io.StringIO(
            self.client.get(self.url + "/inbox.csv").content.decode("utf-8-sig"))))), 3)

    def test_draft_language_and_consent(self):
        self.run_call("a")
        row = self.inbox()["rows"][0]
        d = self.client.get(self.url + "/tasks/" + row["id"] + "/draft").json()
        self.assertEqual((d["language"], d["whatsapp_opt_in"]), ("Marathi", True))
        self.assertTrue(d["text"].startswith("नमस्कार Sample, Pilot"))
        self.assertIn("Return the call", d["text"])
        no_whatsapp = self.post("/leads", dict(self.lead, reference="r2", whatsapp=False))["id"]
        self.run_call("b", lead=no_whatsapp, language="English")
        row = next(r for r in self.inbox()["rows"] if r["lead"] == no_whatsapp)
        d = self.client.get(self.url + "/tasks/" + row["id"] + "/draft").json()
        self.assertEqual((d["language"], d["whatsapp_opt_in"]), ("English", False))
        self.assertTrue(d["text"].startswith("Hi Sample, thanks for speaking with Pilot."))

    def test_access_is_workspace_scoped(self):
        self.run_call("a")
        row = self.inbox()["rows"][0]
        staff, _ = self.staff()
        self.assertEqual(len(self.inbox(client=staff)["rows"]), 1)
        anonymous = self.client_for()
        self.assertEqual(anonymous.get(self.url + "/inbox").status_code, 401)
        self.assertEqual(anonymous.get(self.url + "/inbox.csv").status_code, 401)
        # A member of another workspace sees nothing from this one.
        other_space = staff.post("/api/spaces", json={"name": "Other", "plan": "Reception"}).json()["id"]
        outsider_url = "/api/spaces/" + other_space
        code = staff.post(outsider_url + "/invitations", json={"email": "out@example.test"}).json()["code"]
        outsider = self.client_for()
        self.signup(outsider, code, "out@example.test")
        for path in ("/inbox", "/inbox.csv", "/tasks/" + row["id"] + "/draft"):
            self.assertEqual(outsider.get(self.url + path).status_code, 404, path)
        self.assertEqual(outsider.get(outsider_url + "/tasks/" + row["id"] + "/draft").status_code, 404)
        self.assertEqual(outsider.get(outsider_url + "/inbox").json()["rows"], [])

    def test_paging(self):
        for i in range(5):
            lead = self.post("/leads", dict(self.lead, reference=f"page-{i}"))["id"]
            self.run_call(f"p{i}", lead=lead)
        first = self.inbox(limit=2)
        self.assertEqual((len(first["rows"]), first["total"], first["counts"]["open"]), (2, 5, 5))
        rest = self.inbox(limit=2, offset=2)["rows"] + self.inbox(limit=2, offset=4)["rows"]
        self.assertEqual(len({r["id"] for r in first["rows"] + rest}), 5)  # pages do not overlap
        self.assertEqual(self.inbox(limit=2, offset=10)["rows"], [])
        self.inbox(status=422, limit=0)
        self.inbox(status=422, limit=201)
        self.inbox(status=422, offset=-1)
        csv_rows = self.client.get(self.url + "/inbox.csv", params={"limit": 1}).text.strip().splitlines()
        self.assertEqual(len(csv_rows), 6)  # the export is never paged
