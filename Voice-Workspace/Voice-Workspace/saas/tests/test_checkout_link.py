"""Checkout link on WhatsApp: the store's allowed hosts, the per-lead link, {checkout_link} and the D2C pack's rule.
Fictional data only: example.test hosts and +91 00000 numbers. Every outbound request is mocked."""
import contextlib
import io
import json
import logging
import os
import secrets
import shutil
import tempfile
from pathlib import Path
from unittest.mock import patch

import httpx

from tests.test_automation import AutomationBase
from tests.test_live_whatsapp import NUMBER, LiveBase, ok
import automation
import connectors
import core
import solutions
import whatsapp

HOSTS = ["shop.example.test"]
LINK = "https://shop.example.test/cart/c-1001?ref=wa"
LINK_RULE = dict(name="Cart link", outcome="Callback", action="whatsapp", delay=0, active=True,
                 template="Hi {name}, finish your order at {business}: {checkout_link}")


class Validation(AutomationBase):
    def test_link_rules(self):
        accepted = [LINK, "https://pay.shop.example.test/c", "https://SHOP.example.test/c", "https://shop.example.test",
                    "https://shop.example.test/" + "a" * (500 - 26)]
        self.assertEqual(len(accepted[-1]), 500)
        for link in accepted:
            self.assertIsNone(automation.link_problem(link, HOSTS), link)
        refused = {
            "http://shop.example.test/cart": "https://",
            "shop.example.test/cart": "https://",
            "https:/shop.example.test/cart": "https://",
            "javascript:alert(1)": "https://",
            "https://evil.test/cart": "must be on shop.example.test",
            "https://shop.example.test.evil.test/cart": "must be on shop.example.test",  # lookalike
            "https://evilshop.example.test/cart": "must be on shop.example.test",
            "https://example.test/cart": "must be on shop.example.test",  # the parent is not the store
            "https://evil.test%2f.shop.example.test/": "must be on shop.example.test",
            "https://shop.example.test./cart": "must be on shop.example.test",
            "https://[::1]/cart": "must be on shop.example.test",
            "https://[::1/cart": "https://",
            "https://user:pass@shop.example.test/cart": "user name or password",
            "https://shop.example.test@evil.test/cart": "user name or password",
            "https://@shop.example.test/cart": "user name or password",
            "https://shop.example.test:8443/cart": "port",
            "https://shop.example.test/" + "a" * (501 - 26): "at most 500",
            "https://shop.example.test/a b": "spaces",
            " https://shop.example.test/cart": "spaces",
            "https://shop.example.test/cart\n": "spaces",
            "https://shop.example.test/\tcart": "spaces",
            "https://shop.example.test/​cart": "hidden",  # zero-width space
            "https://shop.example.test/‮cart": "hidden",  # right-to-left override
            "https://shop.example.test/\x00": "hidden",
            "https://shop.example.\u212atest/c": "must be on shop.example.test",  # Kelvin sign lowercases to k
            "https://shöp.example.test/c": "must be on shop.example.test",
        }
        for link, reason in refused.items():
            self.assertIn(reason, automation.link_problem(link, HOSTS) or "", repr(link))
        self.assertIn("Settings", automation.link_problem(LINK, []))
        self.assertIn("must be on kart.test", automation.link_problem("https://\u212aart.test/c", ["kart.test"]))
        self.assertIsNone(automation.link_problem("https://shop.example.test/größe", HOSTS))  # only the host is ASCII-only


class Base(AutomationBase):
    def setUp(self):
        super().setUp()
        self.hosts(HOSTS)

    def hosts(self, hosts, client=None, status=200):
        r = (client or self.client).put(self.url + "/store-hosts", json={"hosts": hosts})
        self.assertEqual(r.status_code, status, r.text)
        return r

    def lead_row(self, ident=None):
        return next(l for l in self.state()["leads"] if l["id"] == (ident or self.lead_id))

    def put_lead(self, client=None, ident=None, **kw):
        current = self.lead_row(ident)
        body = dict(self.lead, version=current["version"]) | kw
        return (client or self.client).put(self.url + "/leads/" + (ident or self.lead_id), json=body)

    def links(self):
        with core.tx(False) as db:
            return [dict(r) for r in db.execute("SELECT * FROM lead_links")]


class StoreHosts(Base):
    def test_owner_only_validated_and_normalised(self):
        staff, _ = self.staff()
        self.hosts(["evil.test"], client=staff, status=403)
        self.hosts(["https://evil.test"], client=staff, status=403)  # staff learn nothing from validation either
        self.assertEqual(self.state(staff)["store_hosts"], HOSTS)  # staff see them for the lead form hint
        for bad in (["https://shop.example.test"], ["shop.example.test/cart"], ["shop.example.test:443"],
                    ["localhost"], ["10.0.0.1"], ["*.example.test"], ["shop..example.test"], ["user@shop.example.test"],
                    ["a.test", "b.test", "c.test", "d.test", "e.test", "f.test"], [""], "shop.example.test",
                    ["\u212aart.test"], ["shöp.example.test"]):
            self.hosts(bad, status=422)
        self.assertEqual(self.state()["store_hosts"], HOSTS)
        saved = self.hosts([" Shop.Example.TEST ", "shop.example.test", "pay.example.test"]).json()
        self.assertEqual(saved["hosts"], ["shop.example.test", "pay.example.test"])
        self.assertEqual(self.state()["store_hosts"], ["shop.example.test", "pay.example.test"])
        self.assertIn("workspace.store_hosts", [a["event"] for a in self.state()["audit"]])

    def test_no_hosts_no_link(self):
        self.hosts([])
        r = self.put_lead(checkout_link=LINK)
        self.assertEqual(r.status_code, 422)
        self.assertIn("store's web address", r.json()["detail"])
        self.assertEqual(self.links(), [])


class LeadLink(Base):
    def test_staff_can_set_change_and_clear(self):
        staff, _ = self.staff()
        self.assertEqual(self.put_lead(staff, checkout_link=LINK).status_code, 200)
        self.assertEqual(self.lead_row()["checkout_link"], LINK)
        self.assertEqual(self.put_lead(staff, note="Called back").status_code, 200)  # omitted keeps it
        self.assertEqual(self.lead_row()["checkout_link"], LINK)
        other = "https://pay.shop.example.test/c/2"
        self.assertEqual(self.put_lead(staff, checkout_link=other).status_code, 200)
        self.assertEqual(self.lead_row()["checkout_link"], other)
        self.assertEqual(self.put_lead(staff, checkout_link="").status_code, 200)
        self.assertIsNone(self.lead_row()["checkout_link"])
        self.assertEqual(self.put_lead(staff, checkout_link=LINK).status_code, 200)
        self.assertEqual(self.put_lead(staff, checkout_link=None).status_code, 200)  # null clears too
        self.assertEqual(self.links(), [])
        events = [a["event"] for a in self.state()["audit"]]
        self.assertEqual((events.count("lead.link_set"), events.count("lead.link_cleared")), (3, 2))

    def test_new_lead_with_link_and_bad_links_refused(self):
        lead = self.post("/leads", dict(self.lead, reference="a-2", checkout_link=LINK))["id"]
        self.assertEqual(self.lead_row(lead)["checkout_link"], LINK)
        for bad in ("http://shop.example.test/c", "https://shop.example.test.evil.test/c",
                    "https://u:p@shop.example.test/c", "https://shop.example.test/" + "a" * 500,
                    "https://shop.example.test/a b"):
            r = self.put_lead(checkout_link=bad)
            self.assertEqual(r.status_code, 422, bad)
            self.assertNotIn(bad, r.text)  # the link is personal data: never echoed
        self.post("/leads", dict(self.lead, reference="a-3", checkout_link="http://shop.example.test/c"), 422)
        self.assertNotIn("a-3", [l["reference"] for l in self.state()["leads"]])  # nothing half saved
        self.assertEqual([l["lead"] for l in self.links()], [lead])
        self.assertEqual(self.put_lead(checkout_link="x" * 2001).status_code, 422)

    def test_stale_version_keeps_the_link(self):
        self.assertEqual(self.put_lead(checkout_link=LINK).status_code, 200)
        r = self.client.put(self.url + "/leads/" + self.lead_id, json=dict(self.lead, checkout_link="", version=1))
        self.assertEqual(r.status_code, 409)
        self.assertEqual(self.lead_row()["checkout_link"], LINK)

    def test_unchanged_link_does_not_block_other_edits(self):
        self.assertEqual(self.put_lead(checkout_link=LINK).status_code, 200)
        self.hosts(["other.example.test"])
        self.assertEqual(self.put_lead(checkout_link=LINK, dnc=True).status_code, 200)  # same link, other edit
        self.assertTrue(self.lead_row()["dnc"])
        self.assertEqual(self.put_lead(checkout_link=LINK + "&x=1").status_code, 422)  # a new link is checked


class Rendering(Base):
    def test_rule_with_and_without_link(self):
        rule = self.post("/rules", LINK_RULE)["id"]
        self.put_lead(checkout_link=LINK)
        job = self.jobs(self.call("a"))["whatsapp"]
        self.assertEqual(job["message"], "Hi Asha Sample, finish your order at Pilot: [checkout link]")
        self.assertEqual(self.deliver(job), "delivered")
        self.put_lead(checkout_link="")
        job = self.jobs(self.call("b"))["whatsapp"]
        self.assertEqual((job["rule"], job["message"]), (rule, "Hi Asha Sample, finish your order at Pilot: [checkout link]"))
        self.assertEqual(self.deliver(job), "failed")
        job = self.jobs(self.call("b"))["whatsapp"]
        self.assertEqual(job["reason"], "No checkout link on the lead")
        self.assertTrue(any(t["note"] == "Return the call" and not t["closed"] for t in self.state()["tasks"]))

    def test_marked_only_for_rules_that_use_it_and_never_stored_with_the_job(self):
        self.put_lead(checkout_link=LINK)
        rule = self.post("/rules", dict(LINK_RULE, template="Hi {name}"))["id"]
        self.call("a")
        self.client.put(self.url + "/rules/" + rule, json=dict(LINK_RULE, version=1))
        self.call("b")
        with core.tx(False) as db:
            vals = [json.loads(r["vals"]) for r in db.execute("SELECT vals FROM wa_values ORDER BY rowid")]
            bodies = " ".join(r["body"] for r in db.execute("SELECT body FROM job_messages"))
        self.assertNotIn("checkout_link", vals[0])
        self.assertEqual(vals[1]["checkout_link"], "[checkout link]")
        self.assertNotIn("shop.example.test", json.dumps(vals) + bodies)

    def test_only_whatsapp_rules_and_preview(self):
        r = self.client.post(self.url + "/rules", json=dict(LINK_RULE, action="sheets"))
        self.assertEqual((r.status_code, r.json()["detail"]), (422, "Only WhatsApp rules can use {checkout_link}"))
        preview = self.client.post(self.url + "/rules/preview", json={"template": "Pay here: {checkout_link}"})
        self.assertEqual(preview.json()["text"], "Pay here: [checkout link]")

    def test_cleared_after_queuing_is_not_sent(self):
        self.post("/rules", LINK_RULE)
        self.put_lead(checkout_link=LINK)
        job = self.jobs(self.call())["whatsapp"]
        self.put_lead(checkout_link="")
        self.assertEqual(self.deliver(job), "failed")
        self.assertEqual(self.jobs(self.call())["whatsapp"]["reason"], "No checkout link on the lead")

    def test_practice_delivery_checks_the_link_again(self):
        self.post("/rules", LINK_RULE)
        self.put_lead(checkout_link=LINK)
        job = self.jobs(self.call())["whatsapp"]
        self.hosts(["other.example.test"])
        self.assertEqual(self.deliver(job), "failed")
        self.assertEqual(self.jobs(self.call())["whatsapp"]["reason"],
                         "Checkout link not sent: The checkout link must be on other.example.test")


class Send(LiveBase, Base):
    def setUp(self):
        super().setUp()
        self.rule = self.post("/rules", dict(LINK_RULE, wa_template="cart_link", wa_language="en",
                                             wa_params=["name", "checkout_link"]))["id"]
        self.assertEqual(self.put_lead(checkout_link=LINK).status_code, 200)

    def test_link_goes_in_the_template_body(self):
        job = self.queued()
        self.assertEqual(whatsapp.run_whatsapp(self.space), "sent")
        params = self.http.call_args.kwargs["json"]["template"]["components"][0]["parameters"]
        self.assertEqual(params, [{"type": "text", "text": "Asha Sample"}, {"type": "text", "text": LINK}])
        self.assertEqual(self.job(job)["status"], "sent")

    def test_the_leads_current_link_is_sent(self):
        job = self.queued("a")
        newer = "https://pay.shop.example.test/cart/c-1002"
        self.assertEqual(self.put_lead(checkout_link=newer).status_code, 200)  # changed after the call
        self.assertEqual(whatsapp.run_whatsapp(self.space), "sent")
        self.assertEqual(self.http.call_args.kwargs["json"]["template"]["components"][0]["parameters"][1]["text"], newer)
        self.assertNotIn(LINK, json.dumps(self.http.call_args.kwargs["json"]))
        self.http.reset_mock()
        job = self.queued("b")
        self.assertEqual(self.put_lead(checkout_link="").status_code, 200)  # cleared after the call
        self.assertEqual(whatsapp.run_whatsapp(self.space), "failed")
        self.assertEqual(self.job(job)["reason"], "No checkout link on the lead")
        self.http.assert_not_called()

    def test_checked_again_at_send_time_after_the_host_is_removed(self):
        job = self.queued()
        self.hosts(["other.example.test"])
        self.assertEqual(whatsapp.run_whatsapp(self.space), "failed")
        self.assertEqual((self.job(job)["status"], self.job(job)["reason"]),
                         ("failed", "Checkout link not sent: The checkout link must be on other.example.test"))
        self.hosts([])
        with core.tx() as db:
            db.execute("UPDATE jobs SET due=0 WHERE id=?", (job,))
        self.assertEqual(whatsapp.run_whatsapp(self.space), "failed")
        self.assertIn("Settings", self.job(job)["reason"])
        self.http.assert_not_called()
        self.assertTrue(any(t["note"] == "Return the call" and not t["closed"] for t in self.state()["tasks"]))

    def test_no_link_is_not_sent(self):
        self.put_lead(checkout_link="")
        job = self.queued()
        self.assertEqual(whatsapp.run_whatsapp(self.space), "failed")
        self.assertEqual(self.job(job)["reason"], "No checkout link on the lead")
        self.http.assert_not_called()

    def test_no_whatsapp_consent_or_stop_gets_no_link(self):
        self.assertEqual(self.put_lead(whatsapp=False).status_code, 200)
        self.assertNotIn("whatsapp", self.jobs(self.call("a")))
        self.assertEqual(self.put_lead(whatsapp=True).status_code, 200)
        queued_before_stop = self.queued("b")
        r = self.hook(self.inbound("STOP", "wamid.IN1"))
        self.assertEqual(r.status_code, 200)
        self.assertTrue(self.lead_row()["dnc"])
        self.assertNotIn("whatsapp", self.jobs(self.call("c")))  # nothing new is queued after STOP
        self.assertEqual(whatsapp.run_whatsapp(self.space), "suppressed")
        self.assertEqual(self.job(queued_before_stop)["status"], "suppressed")
        self.http.assert_not_called()

    def test_staging_payload_never_carries_the_link(self):
        del os.environ["VOICE_WHATSAPP"]  # live WhatsApp off: the WhatsApp job may go to the staging receiver
        os.environ.update({"VOICE_N8N_SPACE": self.space, "VOICE_N8N_SECRET": secrets.token_hex(),
                           "VOICE_N8N_URL": "https://sandbox.example.test"})
        self.queued()
        sent = []
        with patch("connectors.httpx.post") as post:
            post.side_effect = lambda url, content, headers, **kw: (
                sent.append(json.loads(content)), httpx.Response(200, json={"accepted": headers["Idempotency-Key"]}))[1]
            while connectors.run_job(self.space) != "idle":
                pass
            whatsapp_payload = next(p for p in sent if p["action"] == "whatsapp")
            self.assertTrue(whatsapp_payload["practice"])  # n8n would append this message to the Practice sheet
            self.assertEqual(whatsapp_payload["message"], "Hi Asha Sample, finish your order at Pilot: [checkout link]")
            self.assertEqual({p["action"] for p in sent}, {"sheets", "whatsapp"})
            self.assertNotIn("shop.example.test", json.dumps(sent))
            self.queued("b")
            self.hosts(["other.example.test"])
            count = len(sent)
            while connectors.run_job(self.space) != "idle":
                pass
            self.assertFalse(any(p["action"] == "whatsapp" for p in sent[count:]))  # a stale link is not sent
        job = self.jobs(self.call("b"))["whatsapp"]
        self.assertEqual(job["status"], "failed")
        self.assertIn("Checkout link not sent", job["reason"])

    def test_nothing_logged_or_audited(self):
        records = []
        handler = logging.Handler(logging.DEBUG)
        handler.emit = records.append
        root = logging.getLogger()
        old_level = root.level
        root.addHandler(handler)
        root.setLevel(logging.DEBUG)
        self.addCleanup(root.removeHandler, handler)
        self.addCleanup(root.setLevel, old_level)
        out = io.StringIO()
        other = "https://shop.example.test/cart/c-2002"
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            self.put_lead(checkout_link=other)
            self.put_lead(checkout_link="http://shop.example.test/c/secret-3003")
            self.queued()
            whatsapp.run_whatsapp(self.space)
            with patch("whatsapp.run_whatsapp", return_value="sent"), patch("threading.Event.wait",
                                                                             side_effect=KeyboardInterrupt):
                with contextlib.suppress(KeyboardInterrupt):
                    whatsapp.loop(self.space, 5)
        self.assertEqual(self.http.call_args.kwargs["json"]["template"]["components"][0]["parameters"][1]["text"], other)
        text = out.getvalue() + "\n".join(r.getMessage() for r in records)
        for secret in (LINK, other, "c-2002", "secret-3003"):
            self.assertNotIn(secret, text)
        with core.tx(False) as db:
            audit = " ".join(f"{r['event']} {r['target']}" for r in db.execute("SELECT * FROM audit"))
            requests = " ".join(r["result"] for r in db.execute("SELECT result FROM requests"))
        for secret in ("cart/c-", "secret-3003"):
            self.assertNotIn(secret, audit)
            self.assertNotIn(secret, requests)


class D2CPack(AutomationBase):
    def setUp(self):
        super().setUp()
        solutions._load.cache_clear()
        self.addCleanup(solutions._load.cache_clear)
        self.d2c = "/api/spaces/" + self.client.post("/api/spaces", json={"name": "Demo Store", "plan": "Reception",
                                                                           "pack": "d2c"}).json()["id"]

    def test_seeded_rule_is_paused_until_the_owner_turns_it_on(self):
        rules = self.client.get(self.d2c).json()["rules"]
        self.assertEqual(len(rules), 1)
        rule = rules[0]
        self.assertEqual((rule["outcome"], rule["action"], rule["active"], rule["wa_template"]),
                         ("Wants cart link", "whatsapp", 0, None))
        for placeholder in ("{name}", "{business}", "{checkout_link}"):
            self.assertIn(placeholder, rule["template"])
        self.assertEqual(self.client.get(self.url).json()["rules"], [])  # other packs get none
        self.client.put(self.d2c + "/store-hosts", json={"hosts": HOSTS})
        lead = self.client.post(self.d2c + "/leads", json=dict(self.lead, checkout_link=LINK)).json()["id"]
        agent = self.client.get(self.d2c).json()["agents"][0]["id"]
        body = dict(agent=agent, lead=lead, outcome="Wants cart link", language="English")
        call = self.client.post(self.d2c + "/calls", json=body, headers={"Idempotency-Key": "p"}).json()["id"]
        state = self.client.get(self.d2c).json()
        self.assertNotIn("whatsapp", [j["action"] for j in state["jobs"] if j["call"] == call])
        self.assertIn("Send the checkout link", [t["note"] for t in state["tasks"] if t["call"] == call])
        r = self.client.put(self.d2c + "/rules/" + rule["id"], json={k: rule[k] for k in (
            "name", "outcome", "action", "template", "delay", "version")} | {"active": True})
        self.assertEqual(r.status_code, 200, r.text)
        call = self.client.post(self.d2c + "/calls", json=body, headers={"Idempotency-Key": "q"}).json()["id"]
        job = next(j for j in self.client.get(self.d2c).json()["jobs"] if j["call"] == call)
        self.assertEqual(job["message"], "Hi Asha Sample, thank you for speaking with Demo Store. Here is your "
                                         "checkout link to complete your order: [checkout link] Reply STOP to stop "
                                         "these messages.")


class PackRules(AutomationBase):
    def test_pack_rules_are_validated(self):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        shutil.copy(core.ROOT / "solutions" / "default.json", root / "default.json")
        (root / "packs").mkdir()
        base = json.loads((core.ROOT / "solutions" / "packs" / "d2c.json").read_text(encoding="utf-8"))
        good = base["rules"][0]
        self.addCleanup(solutions._load.cache_clear)
        for bad in (dict(good, active=True), dict(good, action="sms"), dict(good, outcome="Unknown"),
                    dict(good, template="Hi {phone}"), dict(good, action="sheets"), dict(good, delay=-1)):
            (root / "packs" / "d2c.json").write_text(json.dumps(dict(base, rules=[bad])), encoding="utf-8")
            solutions._load.cache_clear()
            with patch.dict(os.environ, {"VOICE_SOLUTIONS": str(root)}), self.assertRaises(RuntimeError, msg=bad):
                solutions.catalog()
        (root / "packs" / "d2c.json").write_text(json.dumps(base), encoding="utf-8")
        solutions._load.cache_clear()
        with patch.dict(os.environ, {"VOICE_SOLUTIONS": str(root)}):
            self.assertEqual(solutions.catalog()[1]["d2c"].rules[0].name, good["name"])
