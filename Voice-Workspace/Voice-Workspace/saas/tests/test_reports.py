import csv
import io
import sqlite3
from contextlib import closing
from datetime import date, datetime, timedelta

from tests.test_pilot import Base
import core
import reports
import solutions
from inbox import IST

T0 = int(datetime(2026, 3, 1, tzinfo=IST).timestamp())  # 1 March 2026, 00:00 IST
DAY = 86400
RANGE = {"from": "2026-03-01", "to": "2026-03-03"}


class Reports(Base):
    def setUp(self):
        super().setUp()
        self.agent = self.client.get(self.url).json()["agents"][0]["id"]
        self.lead = self.post("/leads", dict(name="Sample", reference="r-1", voice=True, whatsapp=True,
                                             evidence="Practice form"))["id"]

    def post(self, path, body=None, key="1"):
        r = self.client.post(self.url + path, json=body, headers={"Idempotency-Key": key})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def sql(self, statement, *args):
        with closing(sqlite3.connect(core.PATH)) as db:
            found = db.execute(statement, args).fetchall()
            db.commit()
        return found

    def call(self, key, at, outcome="Callback", language="Marathi", lead=None):
        """A practice call moved to a fixed time, with its ledger debit at the same time."""
        ident = self.post("/calls", dict(agent=self.agent, lead=lead or self.lead, outcome=outcome,
                                         language=language), key=key)["id"]
        self.sql("UPDATE calls SET created=? WHERE space=? AND id=?", at, self.space, ident)
        self.sql("UPDATE ledger SET at=? WHERE space=? AND event=?", at, self.space, "call/" + ident)
        return ident

    def close(self, call, closed=True, note="Done"):
        (ident, version), = self.sql("SELECT id,version FROM tasks WHERE space=? AND call=?", self.space, call)
        r = self.client.put(self.url + "/tasks/" + ident, json=dict(owner=self.owner_id(), note=note, closed=closed,
                                                                    due=T0 + 30 * DAY, version=version))
        self.assertEqual(r.status_code, 200, r.text)
        return ident

    def owner_id(self):
        return self.client.get("/api/me").json()["id"]

    def report(self, client=None, status=200, **params):
        r = (client or self.client).get(self.url + "/reports", params=params)
        self.assertEqual(r.status_code, status, r.text)
        return r.json()

    def test_metrics_match_hand_counts_at_ist_day_boundaries(self):
        a = self.call("a", T0)  # first second of 1 March IST: inside
        self.call("b", T0 - 1, "Escalated", "Hindi")  # last second of 28 February IST: outside
        c = self.call("c", T0 + DAY - 1, "Booked", "English")  # still 1 March
        d = self.call("d", T0 + DAY, "Escalated")  # 2 March
        e = self.call("e", T0 + 2 * DAY + 3600, "Answered", "English")  # 3 March, made live below, no task
        g = self.call("g", T0 + DAY + 60)  # 2 March
        self.call("f", T0 + 3 * DAY)  # 4 March: outside
        self.sql("INSERT INTO live_calls VALUES(?,?,?,?,?,?)", self.space, e, "tenant", "c_1", "inbound", T0)
        self.sql("UPDATE ledger SET delta=-30 WHERE space=? AND event=?", self.space, "call/" + e)  # partial debit
        # Resolution times: a after 3600 s, g after 600 s, c resolved before times were kept, d open and overdue.
        for call, wait in ((a, 3600), (g, 600), (c, None)):
            ident = self.close(call)
            if wait is None:
                self.sql("DELETE FROM task_resolutions WHERE space=? AND task=?", self.space, ident)
            else:
                self.sql("UPDATE task_resolutions SET at=? WHERE space=? AND task=?",
                         self.sql("SELECT created FROM calls WHERE id=?", call)[0][0] + wait, self.space, ident)
        self.sql("UPDATE tasks SET due=? WHERE space=? AND call=?", core.now() - 60, self.space, d)
        self.sql("UPDATE jobs SET status='delivered' WHERE space=? AND call=? AND action='whatsapp'", self.space, a)
        self.sql("UPDATE jobs SET status='failed' WHERE space=? AND call=? AND action='whatsapp'", self.space, d)

        r = self.report(**RANGE)
        self.assertEqual(r["range"], {"from": "2026-03-01", "to": "2026-03-03", "days": 3, "timezone": "Asia/Kolkata"})
        calls = r["calls"]
        self.assertEqual((calls["total"], calls["practice"], calls["live"], calls["escalated"]), (5, 4, 1, 1))
        self.assertEqual(calls["escalation_rate"], 0.2)
        self.assertEqual(calls["daily"], [{"day": "2026-03-01", "practice": 2, "live": 0},
                                          {"day": "2026-03-02", "practice": 2, "live": 0},
                                          {"day": "2026-03-03", "practice": 0, "live": 1}])
        self.assertEqual([(o["name"], o["calls"]) for o in calls["outcomes"]],
                         [("Callback", 2), ("Answered", 1), ("Booked", 1), ("Escalated", 1)])
        self.assertEqual([(o["name"], o["calls"]) for o in calls["languages"]], [("Marathi", 3), ("English", 2)])
        self.assertTrue(all(o["current"] for o in calls["outcomes"] + calls["languages"]))
        self.assertEqual(r["followups"], {"created": 4, "resolved": 3, "open": 1, "overdue": 1, "measured": 2,
                                          "median_seconds": 2100, "p90_seconds": 3600})
        self.assertEqual(r["whatsapp"], {"delivered": 1, "failed": 1, "queued": 3})
        self.assertEqual(r["minutes"], {"used_seconds": 91 * 4 + 30, "daily": [
            {"day": "2026-03-01", "seconds": 182}, {"day": "2026-03-02", "seconds": 182},
            {"day": "2026-03-03", "seconds": 30}]})
        self.assertEqual(r["campaigns"], [])
        self.assertEqual(r["money"], {"seconds_bought": 0, "paid_orders": 0, "paid_paise": 0})  # trial is not bought

        # One day only, and the day before the range.
        self.assertEqual(self.report(**{"from": "2026-03-03", "to": "2026-03-03"})["calls"]["total"], 1)
        self.assertEqual(self.report(**{"from": "2026-02-28", "to": "2026-02-28"})["calls"]["outcomes"],
                         [{"name": "Escalated", "calls": 1, "current": True}])

    def test_percentile_is_nearest_rank(self):
        self.assertEqual(reports.nearest_rank(list(range(10, 0, -1)), 90), 9)
        self.assertEqual(reports.nearest_rank([5, 1, 3], 90), 5)
        self.assertEqual(reports.nearest_rank([7], 90), 7)
        self.assertEqual(reports.nearest_rank(list(range(1, 71)), 90), 63)  # rank ceil(0.9 * 70) = 63
        self.assertIsNone(reports.nearest_rank([], 90))

    def test_resolution_time_is_kept_cleared_on_reopen_and_not_reset_by_edits(self):
        call = self.call("a", T0)
        ident = self.close(call)
        (first,), = self.sql("SELECT at FROM task_resolutions WHERE space=? AND task=?", self.space, ident)
        self.sql("UPDATE task_resolutions SET at=? WHERE task=?", first - 500, ident)
        self.close(call, note="Edited after closing")  # still closed: the time stays
        self.assertEqual(self.sql("SELECT at FROM task_resolutions WHERE task=?", ident), [(first - 500,)])
        self.close(call, closed=False)
        self.assertEqual(self.sql("SELECT at FROM task_resolutions WHERE task=?", ident), [])
        self.assertEqual(self.report(**RANGE)["followups"]["measured"], 0)
        self.close(call)
        self.assertEqual(len(self.sql("SELECT at FROM task_resolutions WHERE task=?", ident)), 1)
        self.assertEqual(self.report(**RANGE)["followups"]["measured"], 1)

    def test_empty_range_default_range_and_limits(self):
        r = self.report(**{"from": "2020-01-01", "to": "2020-01-02"})
        self.assertEqual(r["calls"]["total"], 0)
        self.assertIsNone(r["calls"]["escalation_rate"])
        self.assertEqual(r["calls"]["daily"], [{"day": "2020-01-01", "practice": 0, "live": 0},
                                               {"day": "2020-01-02", "practice": 0, "live": 0}])
        self.assertEqual((r["calls"]["outcomes"], r["campaigns"], r["whatsapp"]), ([], [], {}))
        self.assertEqual(r["followups"], {"created": 0, "resolved": 0, "open": 0, "overdue": 0, "measured": 0,
                                          "median_seconds": None, "p90_seconds": None})
        self.assertEqual(r["minutes"]["used_seconds"], 0)
        today = datetime.now(IST).date()
        self.assertEqual(self.report()["range"], {"from": (today - timedelta(days=6)).isoformat(),
                                                  "to": today.isoformat(), "days": 7, "timezone": "Asia/Kolkata"})
        self.assertEqual(self.report(to="2026-03-10")["range"]["from"], "2026-03-04")
        start = date(2026, 1, 1)
        self.assertEqual(self.report(**{"from": start.isoformat(),
                                        "to": (start + timedelta(days=91)).isoformat()})["range"]["days"], 92)
        for bad in ({"from": start.isoformat(), "to": (start + timedelta(days=92)).isoformat()},  # 93 days
                    {"from": "2026-03-02", "to": "2026-03-01"}, {"from": "2026-02-30"}, {"from": "2026-3-1"},
                    {"to": "9999-12-31"}, {"from": ""}, {"from": "2026-03-01T00:00"}):
            self.report(status=422, **bad)
            self.assertEqual(self.client.get(self.url + "/reports.csv", params=bad).status_code, 422, bad)

    def test_removed_custom_outcome_and_language_still_count(self):
        settings = self.client.get(self.url).json()["solution"]
        outcomes = {k: {f: v[f] for f in ("next", "due", "priority")} for k, v in settings["outcomes"].items()}
        put = lambda languages, outcomes, version: self.client.put(self.url + "/solution", json=dict(
            languages=languages, outcomes=outcomes, version=version))
        self.assertEqual(put(settings["languages"] + ["Tamil"],
                             outcomes | {"Quote sent": {"next": "", "due": 0, "priority": False}},
                             settings["version"]).status_code, 200)
        self.call("a", T0, "Quote sent", "Tamil")
        self.assertEqual(put(settings["languages"], outcomes, settings["version"] + 1).status_code, 200)
        calls = self.report(**RANGE)["calls"]
        self.assertEqual(calls["outcomes"], [{"name": "Quote sent", "calls": 1, "current": False}])
        self.assertEqual(calls["languages"], [{"name": "Tamil", "calls": 1, "current": False}])

    def test_campaign_results_by_state_and_exclusion_reason(self):
        leads = [self.lead] + [self.post("/leads", dict(name=f"Lead {i}", reference=f"c-{i}", voice=True,
                                                        evidence="Practice form"))["id"] for i in range(2)]
        first = self.post("/campaigns", dict(name="=HYPERLINK(1)", agent=self.agent, language="Marathi",
                                             leads=leads), key="c1")["id"]
        record = self.client.get(self.url).json()
        later = next(l for l in record["leads"] if l["id"] == leads[1])
        self.assertEqual(self.client.put(self.url + "/leads/" + leads[1], json=dict(
            name=later["name"], reference=later["reference"], version=later["version"])).status_code, 200)  # no opt-in
        later = next(l for l in record["leads"] if l["id"] == leads[2])
        self.assertEqual(self.client.put(self.url + "/leads/" + leads[2], json=dict(
            name=later["name"], reference=later["reference"], voice=True, dnc=True, version=later["version"])
        ).status_code, 200)
        self.post("/campaigns/" + first + "/run", key="r1")
        # A second campaign in each live state, set directly: one dialing, one in review, one excluded, one queued.
        self.sql("DELETE FROM do_not_contact WHERE lead=?", leads[2])
        self.sql("UPDATE leads SET voice=1")
        extra = self.post("/leads", dict(name="Lead 3", reference="c-3", voice=True, evidence="Form"))["id"]
        second = self.post("/campaigns", dict(name="Live", agent=self.agent, language="English",
                                              leads=leads + [extra]), key="c2")["id"]
        for lead, state, reason in ((leads[0], "dialing", None), (leads[1], "review", None),
                                    (leads[2], "excluded", "no_phone")):
            self.sql("UPDATE audience SET state=? WHERE campaign=? AND lead=?", state, second, lead)
            self.sql("INSERT INTO live_audience VALUES(?,?,?,?,?,?,NULL,?)", self.space, second, lead,
                     None if reason else lead + "i", state, reason, core.now())
        self.sql("UPDATE campaigns SET created=created+1 WHERE id=?", second)  # a fixed order
        got = {c["name"]: c for c in self.report()["campaigns"]}
        self.assertEqual([c["id"] for c in self.report()["campaigns"]], [first, second])
        pick = lambda c: {k: c[k] for k in ("audience", "queued", "dialed", "done", "unreached", "excluded",
                                            "excluded_by")}
        self.assertEqual(pick(got["=HYPERLINK(1)"]), {"audience": 3, "queued": 0, "dialed": 1, "done": 1,
                                                      "unreached": 0, "excluded": 2,
                                                      "excluded_by": {"not_recorded": 2}})
        self.assertEqual(pick(got["Live"]), {"audience": 4, "queued": 1, "dialed": 2, "done": 0, "unreached": 2,
                                             "excluded": 1, "excluded_by": {"no_phone": 1}})
        self.assertEqual(self.report(**RANGE)["campaigns"], [])  # created today, not in March

        r = self.client.get(self.url + "/reports.csv")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.content.startswith("﻿".encode()))
        self.assertTrue(r.headers["content-type"].startswith("text/csv"))
        self.assertRegex(r.headers["content-disposition"],
                         r'attachment; filename="reports-\d{4}-\d{2}-\d{2}-to-\d{4}-\d{2}-\d{2}\.csv"')
        table = list(csv.reader(io.StringIO(r.content.decode("utf-8-sig"))))
        self.assertEqual(table[0], ["Metric", "Day or group", "Value"])
        self.assertIn(["campaign.done", "'=HYPERLINK(1)", "1"], table)
        self.assertIn(["campaign.excluded.not_recorded", "'=HYPERLINK(1)", "2"], table)
        self.assertIn(["campaign.excluded.no_phone", "Live", "1"], table)
        self.assertIn(["calls.total", "", "1"], table)
        self.assertFalse([row for row in table if row[1].startswith(("=", "+", "-", "@"))])
        self.assertTrue(all(len(row) == 3 for row in table))

    def test_csv_neutralises_formulas_in_groups(self):
        settings = self.client.get(self.url).json()["solution"]
        outcomes = {k: {f: v[f] for f in ("next", "due", "priority")} for k, v in settings["outcomes"].items()}
        r = self.client.put(self.url + "/solution", json=dict(languages=settings["languages"] + ["@SUM(A1)", "+1"],
                                                              outcomes=outcomes | {"-2+3": outcomes["Answered"]},
                                                              version=settings["version"]))
        self.assertEqual(r.status_code, 200, r.text)
        self.call("a", T0, "-2+3", "@SUM(A1)")
        self.call("b", T0, "Callback", "+1")
        r = self.client.get(self.url + "/reports.csv", params=RANGE)
        table = list(csv.reader(io.StringIO(r.content.decode("utf-8-sig"))))
        self.assertIn(["calls.by_outcome", "'-2+3", "1"], table)
        self.assertIn(["calls.by_language", "'@SUM(A1)", "1"], table)
        self.assertIn(["calls.by_language", "'+1", "1"], table)
        self.assertIn(["calls.practice", "2026-03-01", "2"], table)
        self.assertIn(["minutes.used_seconds", "2026-03-01", "182"], table)
        self.assertIn(["followups.median_seconds", "", ""], table)

    def test_money_only_for_owners(self):
        order = self.post("/orders", {"item": "Pack"}, key="o1")["id"]
        self.post("/orders/" + order + "/practice", {"success": True}, key="o2")
        paise, seconds, _ = solutions.prices()["Pack"]
        self.assertEqual(self.report()["money"], {"seconds_bought": seconds, "paid_orders": 1, "paid_paise": paise})
        money = [row for row in csv.reader(io.StringIO(self.client.get(self.url + "/reports.csv").text))
                 if row[0].startswith("money.")]
        self.assertEqual(money, [["money.seconds_bought", "", str(seconds)], ["money.paid_orders", "", "1"],
                                 ["money.paid_paise", "", str(paise)]])
        staff, _ = self.staff()
        self.call("a", core.now())
        seen = self.report(client=staff)
        self.assertNotIn("money", seen)
        # Campaigns and jobs are owner-only in the snapshot, so their totals are too.
        self.assertNotIn("campaigns", seen)
        self.assertNotIn("whatsapp", seen)
        self.assertEqual(seen["calls"]["total"], 1)
        text = staff.get(self.url + "/reports.csv").text
        self.assertNotIn("money.", text)
        self.assertNotIn("campaign.", text)
        self.assertNotIn("whatsapp.", text)
        self.assertIn("calls.total", text)

    def test_access_is_workspace_scoped(self):
        self.call("a", T0)
        anonymous = self.client_for()
        for path in ("/reports", "/reports.csv"):
            self.assertEqual(anonymous.get(self.url + path).status_code, 401, path)
        staff, _ = self.staff()
        other = staff.post("/api/spaces", json={"name": "Other", "plan": "Reception"}).json()["id"]
        code = staff.post("/api/spaces/" + other + "/invitations", json={"email": "out@example.test"}).json()["code"]
        outsider = self.client_for()
        self.signup(outsider, code, "out@example.test")
        for path in ("/reports", "/reports.csv"):
            self.assertEqual(outsider.get(self.url + path, params=RANGE).status_code, 404, path)
        # The outsider's own workspace shows none of this workspace's calls.
        self.assertEqual(outsider.get("/api/spaces/" + other + "/reports", params=RANGE).json()["calls"]["total"], 0)
