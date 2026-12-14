import calendar
import os
import sqlite3
from contextlib import closing
from unittest.mock import patch

from fastapi.testclient import TestClient

from tests.test_pilot import Base
import core
import ops
import solutions
from app import app

S3_ENV = {"VOICE_S3_BUCKET": "sample-recordings", "VOICE_S3_REGION": "ap-south-1",
          "VOICE_S3_KEY_ID": "AKIAIOSFODNN7EXAMPLE", "VOICE_S3_SECRET": "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"}
USAGE = {"stt_seconds": 120, "llm_input_tokens": 3000, "llm_output_tokens": 400, "tts_characters": 900,
         "telephony_seconds": 125, "whatsapp_utility": 1, "whatsapp_marketing": 0}
CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
       "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")


class SigV4(Base):
    def test_aws_published_presigned_url_vector(self):
        # AWS S3 docs, "Authenticating Requests: Using Query Parameters (AWS Signature Version 4)", example:
        # GET test.txt from examplebucket, us-east-1, 20130524T000000Z, expires 86400, the docs' example keys.
        at = calendar.timegm((2013, 5, 24, 0, 0, 0))
        url = ops.presign("examplebucket.s3.amazonaws.com", "test.txt", "us-east-1", "AKIAIOSFODNN7EXAMPLE",
                          "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY", at, 86400)
        self.assertEqual(url, "https://examplebucket.s3.amazonaws.com/test.txt?X-Amz-Algorithm=AWS4-HMAC-SHA256"
                              "&X-Amz-Credential=AKIAIOSFODNN7EXAMPLE%2F20130524%2Fus-east-1%2Fs3%2Faws4_request"
                              "&X-Amz-Date=20130524T000000Z&X-Amz-Expires=86400&X-Amz-SignedHeaders=host"
                              "&X-Amz-Signature=aeeed9bbccd4d02ee5c0109b86d86835f995330da4c265957d157751f604d404")


class Ops(Base):
    def setUp(self):
        super().setUp()
        self.agent = self.client.get(self.url).json()["agents"][0]["id"]
        self.lead = self.client.post(self.url + "/leads", json=dict(name="Sample", reference="r-1", voice=True,
                                     whatsapp=True, evidence="Practice form")).json()["id"]

    def sql(self, statement, *args):
        with closing(sqlite3.connect(core.PATH)) as db:
            found = db.execute(statement, args).fetchall()
            db.commit()
        return found

    def call(self, key, live=None, outcome="Callback"):
        """A practice call; live='outbound'|'inbound' makes it a live call as the Control Plane would."""
        r = self.client.post(self.url + "/calls", json=dict(agent=self.agent, lead=self.lead, outcome=outcome,
                             language="English"), headers={"Idempotency-Key": key})
        self.assertEqual(r.status_code, 200, r.text)
        ident = r.json()["id"]
        if live:
            self.sql("INSERT INTO live_calls VALUES(?,?,'sandbox',?,?,?)", self.space, ident, "c_" + key, live,
                     core.now())
        return ident

    def record(self, *args, space=None):
        with core.tx() as db:
            ops.record(db, space or self.space, *args)

    def operator(self, method, path, body=None, client=None, status=200):
        r = (client or self.client).request(method, "/api/operator" + path, json=body)
        self.assertEqual(r.status_code, status, r.text)
        return r.json()

    def owner_client(self):
        """A second user who owns their own workspace but is not the platform operator."""
        code = self.client.post(self.url + "/invitations", json={"email": "owner2@example.test"}).json()["code"]
        client = self.client_for()
        user = self.signup(client, code, "owner2@example.test")
        self.assertEqual(self.client.post(self.url + "/members/" + user + "/revoke").status_code, 200)
        space = client.post("/api/spaces", json={"name": "Other", "plan": "Reception"}).json()["id"]
        return client, space

    def test_recording_off_on_expired_and_cross_workspace(self):
        call = self.call("a", "outbound")
        self.record(call, None, {"key": "sandbox/2026/c_a.wav"}, None)
        path = self.url + "/calls/" + call + "/recording"
        r = self.client.get(path)
        self.assertEqual((r.status_code, r.json()["detail"]), (409, "Recording playback is not set up on this server"))
        with patch.dict(os.environ, S3_ENV):
            r = self.client.get(path)
            self.assertEqual(r.status_code, 200, r.text)
            body = r.json()
            self.assertTrue(body["url"].startswith(
                "https://sample-recordings.s3.ap-south-1.amazonaws.com/sandbox/2026/c_a.wav?X-Amz-Algorithm="))
            self.assertIn("X-Amz-Expires=1800&", body["url"])
            self.assertNotIn(S3_ENV["VOICE_S3_SECRET"], body["url"])
            self.assertAlmostEqual(body["expires"], core.now() + 1800, delta=2)
            # No recording for a practice call; a call in another workspace is not found for this member.
            self.assertEqual(self.client.get(self.url + "/calls/" + self.call("b") + "/recording").status_code, 404)
            client, other = self.owner_client()
            self.assertEqual(client.get("/api/spaces/" + other + "/calls/" + call + "/recording").status_code, 404)
            self.assertEqual(client.get(path).status_code, 404)  # not a member of the first workspace
            staff, _ = self.staff()
            self.assertEqual(staff.get(path).status_code, 200)  # members can listen
            # Hidden after 90 days.
            self.sql("UPDATE call_recordings SET at=? WHERE call_id=?", core.now() - 90 * 86400 - 1, call)
            self.assertEqual(self.client.get(path).json()["detail"], "No recording for this call")

    def test_csp_media_src_only_when_configured(self):
        self.assertEqual(self.client.get("/api/health").headers["content-security-policy"], CSP)
        with patch.dict(os.environ, S3_ENV):
            policy = self.client.get("/api/health").headers["content-security-policy"]
        self.assertEqual(policy, CSP.replace("object-src", "media-src 'self' "
                         "https://sample-recordings.s3.ap-south-1.amazonaws.com; object-src"))
        with patch.dict(os.environ, {**S3_ENV, "VOICE_S3_BUCKET": "bad.bucket"}):
            self.assertEqual(self.client.get("/api/health").headers["content-security-policy"], CSP)
            with self.assertRaises(ValueError):
                ops.check()
        with patch.dict(os.environ, {"VOICE_S3_BUCKET": "sample-recordings"}), self.assertRaises(ValueError):
            ops.check()  # half configured
        ops.check()

    def test_record_with_none_parts_and_unpriced(self):
        call = self.call("a", "outbound")
        self.record(call, None, None, None)
        self.assertEqual(self.sql("SELECT count(*) FROM call_costs")[0][0], 0)
        self.record(call, USAGE, None, {"p50_ms": 800, "p95_ms": 1500, "turns": 6})
        # No rates are set by default: no cost lines, every used item kept as unpriced.
        self.assertEqual(self.sql("SELECT count(*) FROM cost_rates")[0][0], 0)
        self.assertEqual(self.sql("SELECT count(*) FROM call_costs")[0][0], 0)
        self.assertEqual(sorted(r[0] for r in self.sql("SELECT item FROM call_unpriced")),
                         ["llm_input_1k_tokens", "llm_output_1k_tokens", "stt_second", "telephony_second", "tts_character",
                          "whatsapp_utility"])
        money = self.operator("GET", "/scorecard?days=7")["money"]
        self.assertEqual((money["unpriced_calls"], money["cost_millipaise"]), (1, 0))

    def test_cost_math_in_exact_millipaise_and_margin(self):
        self.operator("PUT", "/costs/rates", {"rates": {"stt_second": 500, "llm_input_1k_tokens": 1000,
                      "llm_output_1k_tokens": 3000, "tts_character": 2, "telephony_second": 700}})
        call = self.call("a", "outbound")
        self.record(call, USAGE, None, None)
        lines = dict(self.sql("SELECT item,millipaise FROM call_costs WHERE call_id=?", call))
        self.assertEqual(lines, {"stt_second": 60000, "llm_input_1k_tokens": 3000, "llm_output_1k_tokens": 1200,
                                 "tts_character": 1800, "telephony_second": 87500})
        self.assertEqual(self.sql("SELECT item FROM call_unpriced"), [("whatsapp_utility",)])  # no rate for it
        # Billed: the practice call debited its seconds; a paid Pack order sets the price per minute.
        seconds = self.sql("SELECT -delta FROM ledger WHERE event=?", "call/" + call)[0][0]
        order = self.client.post(self.url + "/orders", json={"item": "Pack"}, headers={"Idempotency-Key": "o"}).json()
        self.client.post(self.url + "/orders/" + order["id"] + "/practice", json={"success": True})
        money = self.operator("GET", "/scorecard?days=30")["money"]
        total = 60000 + 3000 + 1200 + 1800 + 87500
        self.assertEqual(money["cost_millipaise"], total)
        self.assertEqual(money["cost_millipaise_per_minute"], total * 60 // seconds)
        self.assertEqual(money["unpriced_calls"], 1)
        pack = money["plans"][0]
        self.assertEqual((pack["plan"], pack["paise"], pack["seconds"]), ("Pack", 39900, 3000))
        self.assertEqual(pack["price_millipaise_per_minute"], 39900 * 1000 * 60 // 3000)  # ₹7.98 a minute
        self.assertEqual(pack["margin_millipaise_per_minute"], 798000 - total * 60 // seconds)
        # Removing a rate makes later calls unpriced for that item; prices and plans are untouched.
        self.operator("PUT", "/costs/rates", {"rates": {"stt_second": None}})
        rates = {r["item"]: r["millipaise"] for r in self.operator("GET", "/costs")["rates"]}
        self.assertIsNone(rates["stt_second"])
        self.assertEqual(solutions.plans()["Pack"]["paise"], 39900)

    def test_llm_tokens_priced_per_thousand(self):
        # 0.6 millipaise a token is 600 per 1,000 tokens: 12,345 tokens cost 7,407 millipaise (7,407.0 exactly);
        # 12,346 output tokens at 1,999 per 1,000 cost 24,679.654 and are floored to 24,679.
        self.operator("PUT", "/costs/rates", {"rates": {"llm_input_1k_tokens": 600, "llm_output_1k_tokens": 1999}})
        call = self.call("a", "outbound")
        self.record(call, {"llm_input_tokens": 12345, "llm_output_tokens": 12346}, None, None)
        self.assertEqual(dict(self.sql("SELECT item,millipaise FROM call_costs WHERE call_id=?", call)),
                         {"llm_input_1k_tokens": 7407, "llm_output_1k_tokens": 24679})
        self.assertEqual(self.sql("SELECT units FROM call_costs WHERE item='llm_input_1k_tokens'"), [(12345,)])
        self.operator("PUT", "/costs/rates", {"rates": {"llm_input_token": 1}}, status=422)  # old per-token name

    def test_operator_only_and_owner_sees_no_money(self):
        client, other = self.owner_client()
        for method, path, body in (("GET", "/costs", None), ("GET", "/scorecard?days=7", None),
                                   ("PUT", "/costs/rates", {"rates": {"stt_second": 1}}),
                                   ("PUT", "/costs/balances/llm", {"balance_paise": 1})):
            self.operator(method, path, body, client=client, status=403)
        staff, _ = self.staff()
        self.operator("GET", "/costs", client=staff, status=403)
        mine = client.get("/api/spaces/" + other + "/scorecard?days=7")
        self.assertEqual(mine.status_code, 200)
        self.assertNotIn("money", mine.json())
        text = mine.text
        for word in ("millipaise", "cost", "margin", "price", "paise"):
            self.assertNotIn(word, text)
        self.assertEqual(staff.get(self.url + "/scorecard?days=30").status_code, 200)
        self.assertEqual(client.get(self.url + "/scorecard").status_code, 404)  # other workspace
        self.assertEqual(self.client.get(self.url + "/scorecard?days=14").status_code, 422)
        self.operator("PUT", "/costs/rates", {"rates": {"stt_second": -1}}, status=422)
        self.operator("PUT", "/costs/rates", {"rates": {"stt_second": 1.5}}, status=422)
        self.operator("PUT", "/costs/rates", {"rates": {"hosting": 1}}, status=422)
        self.operator("PUT", "/costs/balances/hosting", {"balance_paise": 1}, status=404)
        self.operator("PUT", "/costs/rates", {"rates": {"stt_second": 2}})
        self.operator("PUT", "/costs/rates", {"rates": {"stt_second": 2, "llm_input_1k_tokens": None}})  # no change
        events = self.sql("SELECT event,target FROM audit WHERE space IS NULL")
        self.assertEqual(events, [("ops.rate", "stt_second=2")])

    def test_answer_rate_outcomes_and_latency_gate(self):
        a = self.call("a", "outbound", "Booked")
        self.call("b", "inbound")
        self.call("c")  # practice
        self.record(a, None, None, {"p50_ms": 900, "p95_ms": 1600, "turns": 5})
        self.sql("INSERT INTO campaigns VALUES(?,?,?,?,?,?,?)", self.space, "k1", "Batch", self.agent, "English",
                 "done", core.now())
        self.sql("INSERT INTO audience VALUES(?,?,?,'unreached')", self.space, "k1", self.lead)
        self.sql("INSERT INTO live_audience VALUES(?,?,?,?,'unreached','no_answer',NULL,?)", self.space, "k1",
                 self.lead, "f" * 24, core.now())
        q = self.client.get(self.url + "/scorecard?days=7").json()
        self.assertEqual(q["live"], {"calls": 2, "inbound": 1, "outbound": 1, "unreached": 1, "answer_rate": 0.5,
                                     "outcomes": {"Booked": 1, "Callback": 1}})
        self.assertEqual(q["practice"], {"calls": 1, "outcomes": {"Callback": 1}})
        self.assertEqual((q["delay"]["p50_ms"], q["delay"]["p95_ms"], q["delay"]["pass"]), (900, 1600, True))
        b = self.call("d", "outbound")
        self.record(b, None, None, {"p50_ms": 2100, "p95_ms": 3900, "turns": 8})
        d = self.client.get(self.url + "/scorecard?days=7").json()["delay"]
        # Nearest rank over two calls: p50 is the lower median, p95 the higher value.
        self.assertEqual((d["calls"], d["p50_ms"], d["p95_ms"]), (2, 900, 3900))
        self.assertEqual((d["p50_pass"], d["p95_pass"], d["pass"]), (True, False, False))
        self.assertEqual(d["gate"], {"p50_ms": 900, "p95_ms": 1600})
        empty = self.client.get(self.url + "/scorecard?days=7")
        self.assertEqual(empty.status_code, 200)

    def test_balance_estimate_and_once_a_day_alert(self):
        self.operator("PUT", "/costs/rates", {"rates": {"telephony_second": 100000}})  # ₹1 a second
        b = self.operator("PUT", "/costs/balances/telephony", {"balance_paise": 60000})
        self.assertEqual((b["estimate_paise"], b["low"]), (60000, False))
        self.record(self.call("a", "outbound"), {"telephony_seconds": 125}, None, None)  # ₹125: 47500 left
        self.record(self.call("b", "outbound"), {"telephony_seconds": 1}, None, None)
        costs = self.operator("GET", "/costs")
        tel = costs["balances"][0]
        self.assertEqual((tel["provider"], tel["estimate_paise"], tel["low"], costs["alert_paise"]),
                         ("telephony", 60000 - 12600, True, 50000))
        alerts = self.sql("SELECT actor,target FROM audit WHERE event='ops.balance_low'")
        self.assertEqual(alerts, [("control-plane", "telephony")])  # second low call: no second row today
        self.sql("UPDATE audit SET at=at-86400 WHERE event='ops.balance_low'")
        self.record(self.call("c", "outbound"), {"telephony_seconds": 1}, None, None)
        self.assertEqual(len(self.sql("SELECT 1 FROM audit WHERE event='ops.balance_low'")), 2)  # a new day
        # Costs before a top-up do not count against it; a fractional paise rounds up.
        self.operator("PUT", "/costs/rates", {"rates": {"telephony_second": 1}})
        self.sql("UPDATE call_costs SET at=at-10")
        self.operator("PUT", "/costs/balances/telephony", {"balance_paise": 90000})
        self.record(self.call("d", "outbound"), {"telephony_seconds": 3}, None, None)
        self.assertEqual(self.operator("GET", "/costs")["balances"][0]["estimate_paise"], 89999)
        with patch.dict(os.environ, {"VOICE_BALANCE_ALERT_PAISE": "₹500"}), self.assertRaises(ValueError):
            ops.alert_paise()
        with patch.dict(os.environ, {"VOICE_BALANCE_ALERT_PAISE": "100000"}):
            self.assertTrue(self.operator("GET", "/costs")["balances"][0]["low"])

    def test_startup_rejects_bad_threshold(self):
        with patch.dict(os.environ, {"VOICE_BALANCE_ALERT_PAISE": "-5"}), self.assertRaises(ValueError):
            with TestClient(app):
                pass
