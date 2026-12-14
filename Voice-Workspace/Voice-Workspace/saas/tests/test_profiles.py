"""Agent profiles for the Control Plane: draft, publish, history, rollback and the export (W1). Fictional data only."""
import copy
import json

import core
import profiles
from tests.test_pilot import Base

STAFF = "+910000000777"


class Profiles(Base):
    def setUp(self):
        super().setUp()
        self.agent = self.client.get(self.url).json()["agents"][0]["id"]
        self.path = self.url + "/agents/" + self.agent + "/profile"

    def opened(self, client=None):
        r = (client or self.client).get(self.path)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def save(self, client=None, revision=None, **changes):
        draft = self.opened()["draft"]
        body = {"profile": draft["profile"] | changes, "revision": revision or draft["revision"]}
        return (client or self.client).put(self.path + "/draft", json=body)

    def publish(self, revision, key="p1", client=None):
        return (client or self.client).post(self.path + "/publish", json={"revision": revision},
                                            headers={"Idempotency-Key": key})

    def export(self, stage="live"):
        with core.tx(False) as db:
            return profiles.export(db, self.space, self.agent, stage)

    def events(self):
        return [a["event"] for a in self.client.get(self.url).json()["audit"]]


class Validation(Profiles):
    def test_bad_slots_are_refused_and_allowed_slots_saved(self):
        prompt = self.opened()["draft"]["profile"]["prompt"]
        for bad in ("Hello {{phone}}", "Hi {{ lead_name }}", "{{LEAD_NAME}}", "{{}}"):
            r = self.save(prompt=prompt | {"dynamic": bad})
            self.assertEqual(r.status_code, 422, bad)
            self.assertIn("Unknown slot", r.json()["detail"])
        self.assertEqual(self.save(prompt={"static": "Rules {{secret}}", "dynamic": ""}).status_code, 422)
        every = " ".join("{{%s}}" % s for s in profiles.SLOTS)
        self.assertEqual(self.save(prompt={"static": "Role.", "dynamic": every}).status_code, 200)

    def test_ranges_and_ids(self):
        limits = self.opened()["draft"]["profile"]["limits"]
        for change in ({"max_seconds": 59}, {"max_seconds": 901}, {"wrap_up_seconds": 9}, {"wrap_up_seconds": 121},
                       {"silence_seconds": 2}, {"silence_seconds": 31}, {"no_voice_seconds": 4},
                       {"no_voice_seconds": 31}, {"reply_tokens": 39}, {"reply_tokens": 401},
                       {"max_seconds": "480"}, {"max_seconds": 100, "wrap_up_seconds": 100}):
            self.assertEqual(self.save(limits=limits | change).status_code, 422, change)
        voices = {"English": ["Sarvam:Upper"], "Marathi": ["x"], "Hindi": ["x"]}
        self.assertEqual(self.save(voices=voices).status_code, 422)
        self.assertEqual(self.save(voices={"English": ["x"]}).status_code, 422)  # every language needs a voice
        self.assertEqual(self.save(facts=["x" * 301]).status_code, 422)
        self.assertEqual(self.save(facts=["fact"] * 21).status_code, 422)
        self.assertEqual(self.save(facts=["Next batch starts 5 January."] * 20).status_code, 200)
        self.assertEqual(self.save(extra=1).status_code, 422)
        models = self.opened()["draft"]["profile"]["models"]
        self.assertEqual(self.save(models=models | {"llm": []}).status_code, 422)
        self.assertEqual(self.save(models=models | {"stt": "has space"}).status_code, 422)

    def test_end_call_forced_on_and_reserve_seat_forced_off(self):
        tools = self.opened()["draft"]["profile"]["tools"]
        self.assertEqual(set(tools), {"next_batches", "search_knowledge", "save_lead_details", "reserve_seat",
                                      "send_whatsapp_details", "schedule_callback", "transfer_to_human",
                                      "note_unanswered", "opt_out", "data_deletion_request", "machine_answered",
                                      "end_call"})
        self.assertEqual(self.save(tools=tools | {"end_call": False}).status_code, 422)
        self.assertEqual(self.save(tools=tools | {"reserve_seat": True}).status_code, 422)
        self.assertEqual(self.save(tools=tools | {"pay_now": True}).status_code, 422)
        self.assertEqual(self.save(tools=tools | {"opt_out": False}).status_code, 200)

    def test_languages_and_outcomes_come_from_the_catalog(self):
        p = self.opened()["draft"]["profile"]
        r = self.save(languages=["English", "Tamil"], voices=p["voices"] | {"Tamil": ["x"]})
        self.assertEqual((r.status_code, r.json()["detail"]), (422, "Unsupported language: Tamil"))
        self.assertEqual(self.save(outcomes=["Callback", "Sold"]).status_code, 422)
        self.assertEqual(self.save(outcomes=["Callback", "Callback"]).status_code, 422)
        self.assertEqual(self.save(greeting={"Hindi": "नमस्ते"}).status_code, 422)  # the first language needs one
        self.assertEqual(self.save(greeting={"English": "Hi", "Tamil": "x"}).status_code, 422)
        ok = self.save(languages=["Hindi"], greeting={"Hindi": "नमस्ते"}, voices={"Hindi": ["sarvam:bulbul-v2:anushka"]},
                       outcomes=["Callback"])
        self.assertEqual(ok.status_code, 200, ok.text)
        self.assertEqual(self.opened()["draft"]["profile"]["languages"], ["Hindi"])

    def test_staff_number_never_in_the_profile(self):
        self.assertEqual(self.save(handoff={"enabled": True, "hours": {"start": 9, "end": 18}, "announce": True,
                                            "number": STAFF}).status_code, 422)
        self.assertEqual(self.save(handoff={"enabled": True, "hours": {"start": 18, "end": 9}}).status_code, 422)


class Access(Profiles):
    def test_owner_only_writes_and_staff_read(self):
        staff, _ = self.staff()
        revision = self.opened(staff)["draft"]["revision"]
        self.assertEqual(self.save(client=staff).status_code, 403)
        self.assertEqual(self.publish(revision, client=staff).status_code, 403)
        self.assertEqual(self.publish(revision).status_code, 200)
        self.assertEqual(self.opened(staff)["live"]["revision"], 1)
        self.assertEqual(staff.get(self.path + "/revisions").status_code, 200)
        self.assertEqual(staff.post(self.path + "/rollback/1", headers={"Idempotency-Key": "r"}).status_code, 403)
        self.assertEqual(staff.post(self.path + "/preview", json={"slots": {"lead_name": "Asha"}}).status_code, 200)

    def test_another_workspace_cannot_read_or_publish(self):
        self.publish(self.opened()["draft"]["revision"])
        mine = self.create("Elsewhere")
        code = self.client.post("/api/spaces/" + mine + "/invitations", json={"email": "other@example.test"}).json()["code"]
        other = self.client_for()
        self.signup(other, code, "other@example.test")  # a member of the other workspace only
        for path in ("", "/revisions"):
            self.assertEqual(other.get(self.path + path).status_code, 404)
        self.assertEqual(other.post(self.path + "/publish", json={"revision": 1}, headers={"Idempotency-Key": "x"}).status_code, 404)
        self.assertEqual(other.post(self.path + "/rollback/1", headers={"Idempotency-Key": "x"}).status_code, 404)
        self.assertEqual(other.post(self.path + "/preview", json={}).status_code, 404)
        # The other workspace's path with this workspace's agent id: no such agent there, even for its owner.
        foreign = "/api/spaces/" + mine + "/agents/" + self.agent + "/profile"
        self.assertEqual(other.get(foreign).status_code, 404)
        self.assertEqual(self.client.get(foreign).status_code, 404)
        self.assertEqual(self.client.put(foreign + "/draft", json={"profile": self.opened()["draft"]["profile"], "revision": 1}).status_code, 404)
        self.assertEqual(self.client.post(foreign + "/publish", json={"revision": 1}, headers={"Idempotency-Key": "y"}).status_code, 404)
        self.assertEqual(self.client.post(foreign + "/rollback/1", headers={"Idempotency-Key": "y"}).status_code, 404)
        with core.tx(False) as db:
            self.assertIsNone(profiles.export(db, mine, self.agent, "live"))


class Lifecycle(Profiles):
    def test_version_conflict(self):
        self.assertEqual(self.save(facts=["One"]).status_code, 200)
        r = self.save(facts=["Two"], revision=1)
        self.assertEqual((r.status_code, r.json()["detail"]), (409, "Draft changed. Refresh before editing."))
        self.assertEqual(self.opened()["draft"]["profile"]["facts"], ["One"])
        self.assertEqual(self.publish(1).status_code, 409)  # must name the current draft revision

    def test_publish_is_idempotent_and_audited(self):
        self.save(facts=["Fee ₹40,000."])
        first = self.publish(2)
        self.assertEqual(first.json(), {"revision": 1})
        self.assertEqual(self.publish(2).json(), {"revision": 1})  # same key: replayed
        self.assertEqual(self.publish(3).status_code, 409)  # same key, different input
        self.assertEqual(len(self.client.get(self.path + "/revisions").json()), 1)
        self.assertEqual(self.client.post(self.path + "/publish", json={"revision": 2}).status_code, 200)  # default test key
        self.assertEqual(self.client.post(self.path + "/publish", json={"revision": 2},
                                          headers={"Idempotency-Key": ""}).status_code, 400)
        self.assertEqual(self.events().count("profile.published"), 2)
        self.assertEqual(self.opened()["live"]["profile"]["facts"], ["Fee ₹40,000."])

    def test_history_and_rollback(self):
        self.save(facts=["First"])
        self.publish(2, "a")
        self.save(facts=["Second"])
        self.publish(3, "b")
        self.assertEqual(self.export()["facts"], ["Second"])
        back = self.client.post(self.path + "/rollback/1", headers={"Idempotency-Key": "r1"})
        self.assertEqual(back.json(), {"revision": 3})
        live = self.export()
        self.assertEqual((live["revision"], live["facts"]), (3, ["First"]))
        self.assertEqual(self.opened()["draft"]["profile"]["facts"], ["Second"])  # the draft is left alone
        history = self.client.get(self.path + "/revisions").json()
        self.assertEqual([(h["revision"], h["source"], h["actor"]) for h in history],
                         [(3, 1, "Owner"), (2, None, "Owner"), (1, None, "Owner")])
        self.assertEqual(self.client.post(self.path + "/rollback/1", headers={"Idempotency-Key": "r1"}).json(),
                         {"revision": 3})  # replay
        self.assertEqual(self.client.post(self.path + "/rollback/9", headers={"Idempotency-Key": "r2"}).status_code, 404)
        self.assertIn("profile.rolled_back", self.events())

    def test_preview_fills_slots_without_saving(self):
        self.save(prompt={"static": "You work for {{business}}.", "dynamic": "Caller {{lead_name}} asked about {{programme}}."})
        r = self.client.post(self.path + "/preview", json={"slots": {"business": "Pilot", "lead_name": "Asha"}})
        self.assertEqual(r.json(), {"static": "You work for Pilot.", "dynamic": "Caller Asha asked about {{programme}}."})
        unsaved = {"static": "Hi {{lead_name}}", "dynamic": ""}
        r = self.client.post(self.path + "/preview", json={"slots": {"lead_name": "Ravi"}, "prompt": unsaved})
        self.assertEqual(r.json()["static"], "Hi Ravi")
        self.assertEqual(self.client.post(self.path + "/preview", json={"slots": {"phone": "x"}}).status_code, 422)
        bad = {"static": "Hi {{phone}}", "dynamic": ""}
        self.assertEqual(self.client.post(self.path + "/preview", json={"prompt": bad}).status_code, 422)


class Export(Profiles):
    def test_shape_and_stages(self):
        self.assertIsNone(self.export("draft"))  # not opened yet: no draft
        self.opened()
        self.assertIsNone(self.export())
        draft = self.export("draft")
        self.assertEqual(list(draft), ["schema", "agent", "stage", "revision", "updated", "languages", "greeting", "prompt",
                                       "voices", "models", "tools", "handoff", "limits", "facts", "outcomes"])
        self.assertEqual((draft["schema"], draft["agent"], draft["stage"], draft["revision"]),
                         ("voice.profile/1", self.agent, "draft", 1))
        self.publish(1)
        live = self.export()
        self.assertEqual((live["stage"], live["revision"]), ("live", 1))
        self.assertEqual(set(live["models"]), {"stt", "llm", "tts", "cache"})
        self.assertEqual(set(live["limits"]), set(profiles.LIMITS))
        self.assertEqual(set(live["handoff"]), {"enabled", "hours", "announce"})

    def test_enabled_tools_reads_live_only(self):
        with core.tx(False) as db:
            self.assertEqual(profiles.enabled_tools(db, self.space, self.agent), set())
        tools = self.opened()["draft"]["profile"]["tools"]
        self.save(tools=tools | {"opt_out": False})
        with core.tx(False) as db:
            self.assertEqual(profiles.enabled_tools(db, self.space, self.agent), set())  # draft only
        self.publish(2)
        self.save(tools=tools | {"next_batches": False})  # a later draft does not change live
        with core.tx(False) as db:
            on = profiles.enabled_tools(db, self.space, self.agent)
        self.assertNotIn("opt_out", on)
        self.assertNotIn("reserve_seat", on)
        self.assertIn("next_batches", on)
        self.assertIn("end_call", on)
        self.assertEqual(len(on), 10)


class Seeding(Profiles):
    def test_new_agent_gets_a_draft_from_its_config(self):
        body = dict(name="Admissions", provider="LiveKit", model="OpenAI", active=True, greeting="Namaste from Pilot.",
                    answer="A counsellor will confirm.", transfer={"number": STAFF, "hours": {"start": 10, "end": 19},
                                                                   "announce": False},
                    knowledge=[{"question": "Fees?", "answer": "Fee is ₹40,000.", "keywords": ["fee"]},
                               {"question": "Long?", "answer": "x" * 800, "keywords": []}])
        r = self.client.post(self.url + "/agents", json=body)
        self.assertEqual(r.status_code, 200, r.text)
        agent = r.json()["id"]
        with core.tx(False) as db:
            draft = profiles.export(db, self.space, agent, "draft")
        self.assertEqual(draft["greeting"], {"English": "Namaste from Pilot."})
        self.assertEqual(draft["facts"], ["Fees? Fee is ₹40,000."])  # long answers stay in knowledge only
        self.assertEqual(draft["handoff"], {"enabled": True, "hours": {"start": 10, "end": 19}, "announce": False})
        self.assertEqual(draft["models"]["llm"][0], "openai:gpt-mini")
        self.assertEqual(draft["languages"], ["English", "Marathi", "Hindi"])
        self.assertEqual(draft["outcomes"], ["Callback", "Booked", "Answered", "Escalated"])
        self.assertIn("A counsellor will confirm.", draft["prompt"]["static"])
        self.assertNotIn(STAFF, json.dumps(draft))
        self.assertEqual(profiles.LIMITS, draft["limits"])
        # Editing the agent later leaves the draft as the owner made it; config and call snapshots keep their shape.
        before = copy.deepcopy(draft)
        agent_row = self.client.get(self.url).json()["agents"][0]
        self.assertNotIn("profile", agent_row)
        edit = {k: body[k] for k in ("name", "provider", "model", "active", "answer")} | {"greeting": "Changed", "version": 1}
        self.assertEqual(self.client.put(self.url + "/agents/" + agent, json=edit).status_code, 200)
        with core.tx(False) as db:
            self.assertEqual(profiles.export(db, self.space, agent, "draft"), before)

    def test_existing_agent_seeded_when_first_opened(self):
        with core.tx(False) as db:
            self.assertEqual(core.rows(db, "SELECT * FROM agent_profiles"), [])
        draft = self.opened()["draft"]
        self.assertEqual((draft["revision"], draft["profile"]["handoff"]["enabled"]), (1, False))
        self.assertEqual(self.opened()["draft"]["revision"], 1)  # opening again does not reseed
