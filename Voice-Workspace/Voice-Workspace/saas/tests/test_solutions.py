import json
import os
import shutil
import tempfile
from pathlib import Path
from unittest.mock import patch

from tests.test_pilot import Base
import core
import solutions

PACK = {
    "id": "clinic", "name": "Clinic", "description": "Fictional clinic front desk.",
    "languages": ["Tamil"],
    "outcomes": {"Rescheduled": {"next": "Confirm new slot", "due": 7200, "priority": False},
                 "Callback": {"next": "Call the patient back", "due": 1800, "priority": True}},
    "templates": [{"id": "clinic-desk", "name": "Clinic receptionist", "description": "Book and move appointments.",
                   "greeting": "Hello, this is {business}. How can I help?", "answer": "The front desk will confirm."}],
    "prompts": {"English": {"Rescheduled": "Can I move my appointment?"}},
    "sample_leads": [{"name": "Sample Patient", "reference": "patient-1", "note": "Fictional"}],
}


class Solutions(Base):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        shutil.copy(core.ROOT / "solutions" / "default.json", self.dir / "default.json")
        (self.dir / "packs").mkdir()
        (self.dir / "packs" / "clinic.json").write_text(json.dumps(PACK), encoding="utf-8")
        super().setUp()
        # Base clears the environment, so point at the test catalog after it starts.
        env = patch.dict(os.environ, {"VOICE_SOLUTIONS": str(self.dir)})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(solutions._load.cache_clear)
        solutions._load.cache_clear()

    def state(self, url=None, client=None):
        r = (client or self.client).get(url or self.url)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def clinic(self):
        r = self.client.post("/api/spaces", json={"name": "Clinic One", "plan": "Reception", "pack": "clinic"})
        self.assertEqual(r.status_code, 200, r.text)
        return "/api/spaces/" + r.json()["id"]

    def lead(self, url):
        self.leads = getattr(self, "leads", 0) + 1
        body = dict(name="Caller", reference=f"caller-{self.leads}", voice=True, whatsapp=False, evidence="Practice form")
        return self.client.post(url + "/leads", json=body).json()["id"]

    def call(self, url, **kw):
        s = self.state(url)
        body = dict(agent=s["agents"][0]["id"], lead=self.lead(url), language="English", outcome="Callback") | kw
        return self.client.post(url + "/calls", json=body, headers={"Idempotency-Key": json.dumps(kw)})

    def test_default_matches_previous_behaviour(self):
        sol = self.state()["solution"]
        self.assertEqual(sol["languages"], ["English", "Marathi", "Hindi"])
        self.assertEqual(set(sol["outcomes"]), set(solutions.BUILT_IN))
        self.assertEqual(sol["outcomes"]["Escalated"], {"next": "Human handoff", "due": 0, "priority": True})
        self.assertEqual(solutions.prices(), {"Reception": (149900, 6000, 30), "Admissions": (249900, 15000, 30),
                                              "Pack": (39900, 3000, 90)})
        self.assertEqual(self.call(self.url, language="Marathi").status_code, 200)
        s = self.state()
        self.assertEqual(s["tasks"][0]["note"], "Return the call")
        detail = self.client.get(self.url + "/calls/" + s["calls"][0]["id"]).json()
        self.assertEqual(detail["transcript"][1], "मला नंतर फोन कराल का?")

    def test_pack_merges_and_seeds_workspace(self):
        listing = self.client.get("/api/solutions").json()
        self.assertEqual(listing["packs"], [{"id": "clinic", "name": "Clinic", "description": "Fictional clinic front desk."}])
        self.assertEqual(set(listing["plans"]), {"Reception", "Admissions"})
        self.assertNotIn("paise", json.dumps(listing))
        url = self.clinic()
        s = self.state(url)
        sol = s["solution"]
        self.assertEqual(sol["languages"], ["English", "Marathi", "Hindi", "Tamil"])
        self.assertEqual(sol["outcomes"]["Callback"]["due"], 1800)
        self.assertIn("Rescheduled", sol["outcomes"])
        self.assertEqual(len(sol["templates"]), 4)
        self.assertEqual(s["agents"][0]["name"], "Clinic receptionist")
        self.assertEqual(s["agents"][0]["greeting"], "Hello, this is Clinic One. How can I help?")
        self.assertEqual([(l["reference"], l["voice"], l["whatsapp"]) for l in s["leads"]], [("patient-1", 0, 0)])
        self.assertEqual(self.call(url, outcome="Rescheduled", language="Tamil").status_code, 200)
        task = self.state(url)["tasks"][0]
        self.assertEqual(task["note"], "Confirm new slot")
        detail = self.client.get(url + "/calls/" + self.state(url)["calls"][0]["id"]).json()
        self.assertEqual(detail["transcript"][1], solutions.GENERIC_PROMPT)

    def test_missing_pack_file_falls_back(self):
        url = self.clinic()
        (self.dir / "packs" / "clinic.json").rename(self.dir / "clinic.json.off")
        solutions._load.cache_clear()
        sol = self.state(url)["solution"]
        self.assertEqual((sol["pack"], sol["pack_name"]), ("clinic", "General (pack unavailable)"))
        self.assertNotIn("Rescheduled", sol["outcomes"])
        self.assertEqual(self.call(url).status_code, 200)

    def test_unknown_names_rejected(self):
        self.assertEqual(self.call(self.url, language="Klingon").status_code, 422)
        self.assertEqual(self.call(self.url, outcome="Rescheduled").status_code, 422)
        r = self.client.put(self.url + "/settings", json={"actions": ["fax"], "paused": False})
        self.assertEqual(r.status_code, 422)
        r = self.client.post("/api/spaces", json={"name": "X", "plan": "Reception", "pack": "nope"})
        self.assertEqual(r.status_code, 422)
        r = self.client.post("/api/spaces", json={"name": "X", "plan": "Pack"})
        self.assertEqual(r.status_code, 422)
        r = self.client.post(self.url + "/orders", json={"item": "Gold"})
        self.assertEqual(r.status_code, 422)

    def test_bad_pack_stops_loading(self):
        for bad in ({**PACK, "id": "other"}, {**PACK, "outcomes": {"X": {"next": "", "due": -1}}},
                    {**PACK, "sample_leads": PACK["sample_leads"] * 2}, {**PACK, "unknown": 1},
                    {**PACK, "languages": [f"L{i}" for i in range(18)]},
                    {**PACK, "outcomes": {f"O{i}": {"next": "", "due": 0} for i in range(17)}}):
            (self.dir / "packs" / "clinic.json").write_text(json.dumps(bad), encoding="utf-8")
            solutions._load.cache_clear()
            with self.assertRaises(RuntimeError):
                solutions.catalog()

    def edit_body(self, **extra):
        sol = self.state()["solution"]
        outcomes = {k: dict(v) for k, v in sol["outcomes"].items()} | extra
        return {"languages": ["English", "Hindi", "Gujarati"], "outcomes": outcomes, "version": sol["version"]}

    def test_owner_edit_versioned_and_drives_calls(self):
        body = self.edit_body(Quoted={"next": "Send quotation", "due": 5400, "priority": False})
        self.assertEqual(body["version"], 1)  # new workspaces store their pack at version 1
        self.assertEqual(self.client.put(self.url + "/solution", json=body).json(), {"version": 2})
        self.assertEqual(self.client.put(self.url + "/solution", json=body).status_code, 409)
        sol = self.state()["solution"]
        self.assertEqual((sol["languages"], sol["version"]), (["English", "Hindi", "Gujarati"], 2))
        self.assertEqual(self.call(self.url, language="Marathi").status_code, 422)
        self.assertEqual(self.call(self.url, language="Gujarati", outcome="Quoted").status_code, 200)
        task = self.state()["tasks"][0]
        self.assertEqual(task["note"], "Send quotation")
        self.assertAlmostEqual(task["due"], self.state()["calls"][0]["created"] + 5400, delta=2)
        self.assertIn("solution.saved", [a["event"] for a in self.state()["audit"]])

    def test_edit_limits(self):
        body = self.edit_body()
        del body["outcomes"]["Escalated"]
        self.assertEqual(self.client.put(self.url + "/solution", json=body).status_code, 422)
        for bad in ({"languages": []}, {"languages": ["English", "English"]}, {"languages": ["x" * 41]},
                    {"outcomes": {**self.edit_body()["outcomes"], "Y": {"next": "", "due": 2592001, "priority": False}}}):
            self.assertEqual(self.client.put(self.url + "/solution", json=self.edit_body() | bad).status_code, 422, bad)

    def test_access(self):
        staff, _ = self.staff()
        self.assertIn("solution", self.state(client=staff))
        self.assertNotIn("plans", self.state(client=staff)["solution"])  # prices stay owner-only
        self.assertNotIn("catalog", self.state(client=staff))
        listing = staff.get("/api/solutions").json()["plans"]
        self.assertEqual(listing["Reception"], {"seconds": 6000, "days": 30})
        self.assertEqual(staff.put(self.url + "/solution", json=self.edit_body()).status_code, 403)
        other = self.client_for()
        self.signup(other, self.client.post(self.url + "/invitations", json={"email": "x@example.test"}).json()["code"],
                    "x@example.test")
        mine = other.post("/api/spaces", json={"name": "Mine", "plan": "Reception"}).json()["id"]
        self.assertEqual(other.get(self.url).status_code, 200)  # joined by invitation
        self.assertEqual(staff.get("/api/spaces/" + mine).status_code, 404)
        self.assertEqual(staff.put("/api/spaces/" + mine + "/solution", json=self.edit_body()).status_code, 404)
        anonymous = self.client_for()
        self.assertEqual(anonymous.get("/api/solutions").status_code, 401)

    def test_workspace_from_before_the_catalog(self):
        with core.tx() as db:
            db.execute("DELETE FROM solutions WHERE space=?", (self.space,))
        sol = self.state()["solution"]
        self.assertEqual((sol["pack"], sol["version"]), ("default", 0))
        self.assertEqual(self.call(self.url).status_code, 200)
        self.assertEqual(self.client.put(self.url + "/solution", json=self.edit_body()).json(), {"version": 1})
        self.assertEqual(self.state()["solution"]["languages"], ["English", "Hindi", "Gujarati"])


class ShippedPacks(Base):
    """The packs in solutions/packs that ship with the app."""

    def setUp(self):
        super().setUp()
        solutions._load.cache_clear()
        self.addCleanup(solutions._load.cache_clear)

    def test_every_pack_loads_and_prompts_each_new_outcome(self):
        base, packs = solutions.catalog()
        self.assertEqual(sorted(packs), ["clinic", "collections", "d2c", "real-estate", "support-desk"])
        for pack in packs.values():
            self.assertTrue(pack.templates and pack.sample_leads, pack.id)
            for outcome in pack.outcomes:
                for language in base.languages:
                    self.assertTrue(pack.prompts.get(language, {}).get(outcome), (pack.id, outcome, language))
            refs = [lead.reference for lead in pack.sample_leads]
            prefix = {"clinic": "clinic-sample-", "real-estate": "realty-sample-", "support-desk": "support-sample-",
                      "collections": "collect-sample-", "d2c": "shop-sample-"}[pack.id]
            self.assertTrue(all(r.startswith(prefix) for r in refs), refs)

    def test_each_pack_seeds_a_workspace(self):
        for pack in solutions.catalog()[1].values():
            r = self.client.post("/api/spaces", json={"name": "Demo " + pack.id, "plan": "Reception", "pack": pack.id})
            self.assertEqual(r.status_code, 200, r.text)
            s = self.client.get("/api/spaces/" + r.json()["id"]).json()
            self.assertEqual(s["agents"][0]["name"], pack.templates[0].name)
            self.assertNotIn("{business}", s["agents"][0]["greeting"])
            self.assertEqual(sorted(l["reference"] for l in s["leads"]), sorted(l.reference for l in pack.sample_leads))
            self.assertFalse(any(l["voice"] or l["whatsapp"] for l in s["leads"]))
            self.assertEqual(s["solution"]["pack_name"], pack.name)
            for outcome in pack.outcomes:
                self.assertIn(outcome, s["solution"]["outcomes"])

    def test_d2c_pack_puts_cancellations_and_returns_first_and_keeps_telemarketing_hours(self):
        base, packs = solutions.catalog()
        d2c = packs["d2c"]
        self.assertIsNone(d2c.calling_hours)  # cart and order calls use the default TRAI window, 9 am to 9 pm
        self.assertEqual({o for o, v in d2c.outcomes.items() if v.priority}, {"Cancel order", "Return request"})
        self.assertEqual(d2c.outcomes["Cancel order"].due, 0)  # stop it before it ships
        self.assertEqual([t.id for t in d2c.templates], ["order-confirmation", "cart-reminder"])

    def test_pack_greetings_disclose_the_ai(self):
        for pack in solutions.catalog()[1].values():
            for template in pack.templates:
                self.assertIn("I am the AI assistant", template.greeting, (pack.id, template.id))


class CampaignLanguage(Base):
    def test_saved_campaign_keeps_its_language(self):
        s = self.client.get(self.url).json()
        lead = self.client.post(self.url + "/leads", json=dict(name="L", reference="l-1", voice=True, whatsapp=False,
                                                                evidence="Practice form")).json()["id"]
        body = dict(name="Hindi batch", agent=s["agents"][0]["id"], language="Hindi", leads=[lead])
        campaign = self.client.post(self.url + "/campaigns", json=body, headers={"Idempotency-Key": "c"}).json()["id"]
        sol = s["solution"]
        edit = {"languages": ["English", "Marathi"], "outcomes": sol["outcomes"], "version": sol["version"]}
        self.assertEqual(self.client.put(self.url + "/solution", json=edit).status_code, 200)
        r = self.client.post(self.url + "/campaigns/" + campaign + "/run", headers={"Idempotency-Key": "r"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual([c["language"] for c in self.client.get(self.url).json()["calls"]], ["Hindi"])
        r = self.client.post(self.url + "/campaigns", json=dict(body, name="New"), headers={"Idempotency-Key": "n"})
        self.assertEqual(r.status_code, 422)  # new work uses the current list


class CallingHours(Base):
    def setUp(self):
        super().setUp()
        del os.environ["VOICE_CALLING_HOURS"]  # test the real window

    def campaign(self):
        s = self.client.get(self.url).json()
        lead = self.client.post(self.url + "/leads", json=dict(name="L", reference="h-1", voice=True, whatsapp=False,
                                                                evidence="Practice form")).json()["id"]
        body = dict(name="Batch", agent=s["agents"][0]["id"], language="English", leads=[lead])
        return self.client.post(self.url + "/campaigns", json=body, headers={"Idempotency-Key": "c"}).json()["id"]

    def run_at(self, campaign, ist_hour, key):
        # 2026-12-14 00:00 IST is 2026-12-13 18:30 UTC.
        at = 1765650600 + ist_hour * 3600
        with patch("business.now", return_value=at):
            return self.client.post(self.url + "/campaigns/" + campaign + "/run", headers={"Idempotency-Key": key})

    def test_campaign_runs_only_inside_calling_hours(self):
        campaign = self.campaign()
        self.assertEqual(self.client.get(self.url).json()["solution"]["calling_hours"], {"start": 9, "end": 21})
        r = self.run_at(campaign, 22, "late")
        self.assertEqual(r.status_code, 409)
        self.assertIn("9:00–21:00 IST", r.json()["detail"])
        self.assertEqual(self.run_at(campaign, 8, "early").status_code, 409)
        self.assertEqual(self.run_at(campaign, 10, "ok").status_code, 200, )

    def test_operator_override(self):
        campaign = self.campaign()
        with patch.dict(os.environ, {"VOICE_CALLING_HOURS": "0-24"}):
            self.assertEqual(self.run_at(campaign, 23, "night").status_code, 200)
        for bad in ("late", "21-9", "0-25"):
            with patch.dict(os.environ, {"VOICE_CALLING_HOURS": bad}), self.assertRaises(RuntimeError):
                solutions.check_calling_hours({"calling_hours": {"start": 9, "end": 21}}, 1765690200)

    def test_pack_sets_its_own_hours(self):
        url = "/api/spaces/" + self.client.post("/api/spaces", json={"name": "R", "plan": "Reception",
                                                                     "pack": "collections"}).json()["id"]
        self.assertEqual(self.client.get(url).json()["solution"]["calling_hours"], {"start": 8, "end": 19})
