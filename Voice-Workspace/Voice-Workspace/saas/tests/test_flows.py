from concurrent.futures import ThreadPoolExecutor
import hashlib
import hmac
import json
import os
import secrets
from unittest.mock import patch

import httpx

from tests.test_pilot import Base
import connectors
import core


class Flows(Base):
    def setUp(self):
        super().setUp()
        self.lead = dict(name="Sample", reference="contact-1", voice=True, whatsapp=True, evidence="Practice form")
        self.lead_id = self.post("/leads", self.lead)["id"]
        self.call = dict(agent=self.state()["agents"][0]["id"], lead=self.lead_id, outcome="Callback", language="Marathi")

    def state(self):
        r = self.client.get(self.url)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def post(self, path, body, status=200, key="1"):
        r = self.client.post(self.url+path, json=body, headers={"Idempotency-Key": key})
        self.assertEqual(r.status_code, status, r.text)
        return r.json()

    def test_parallel_replay(self):
        with ThreadPoolExecutor(4) as pool:
            results = list(pool.map(lambda _: self.post("/calls", self.call)["id"], range(4)))
        self.assertEqual(len(set(results)), 1)
        self.post("/calls", dict(self.call, outcome="Booked"), 409)
        s = self.state()
        self.assertEqual((len(s["calls"]),len(s["tasks"]),len(s["jobs"])), (1,1,2))
        self.assertEqual(s["balance"]["remaining"], 5909)

    def test_foreign_lead_and_permissions(self):
        another = self.create("Other")
        foreign = self.client.post("/api/spaces/"+another+"/leads", json=self.lead).json()["id"]
        self.post("/calls", dict(self.call,lead=foreign), 404)
        staff, _ = self.staff()
        self.assertNotIn("orders", staff.get(self.url).json())
        self.assertEqual(staff.post(self.url+"/orders", json={"item":"Pack"}).status_code,403)

    def test_version_and_reassignment(self):
        self.post("/calls", self.call)
        _, staff_id = self.staff()
        task = self.state()["tasks"][0]
        body = dict(version=1,owner=staff_id,note="Confirmed",closed=True,due=task["due"])
        path = self.url+"/tasks/"+task["id"]
        self.assertEqual(self.client.put(path,json=body).status_code,200)
        self.assertEqual(self.client.put(path,json=body).status_code,409)
        self.post("/members/"+staff_id+"/revoke",None)
        self.assertNotEqual(self.state()["tasks"][0]["owner"],staff_id)

    def test_campaign_and_job_recheck(self):
        self.post("/calls", self.call)
        job = next(j for j in self.state()["jobs"] if j["action"]=="whatsapp")
        data = dict(name="Trial", leads=[self.lead_id], agent=self.call["agent"], language="Hindi")
        cid = self.post("/campaigns", data)["id"]
        self.client.put(self.url+"/leads/"+self.lead_id,json=dict(self.lead,version=1,voice=False,whatsapp=False))
        self.post("/campaigns/"+cid+"/run",None)
        self.assertEqual(self.state()["campaigns"][0]["excluded"],1)
        self.assertEqual(self.post("/jobs/"+job["id"]+"/practice", {"success": True})["status"], "suppressed")
        self.assertEqual(len(self.state()["calls"]),1)

    def test_insufficient_batch_rolls_back(self):
        second = self.post("/leads",dict(self.lead,reference="contact-2"))["id"]
        cid = self.post("/campaigns",dict(name="Trial",leads=[second,self.lead_id],
                                         agent=self.call["agent"],language="Marathi"))["id"]
        with core.tx() as db:
            db.execute("UPDATE grants SET remaining=120")
        self.post("/campaigns/"+cid+"/run",None,402)
        self.assertEqual(self.state()["calls"],[])
        self.assertEqual(self.state()["balance"]["remaining"],120)

    def test_expiry(self):
        with patch("core.time.time", return_value=core.now()+91*86400):
            with core.tx(False) as db:
                import billing
                self.assertEqual(billing.funds(db,self.space)["remaining"],0)

    def test_practice_credit_once_and_renewal(self):
        order = self.post("/orders", {"item":"Pack"})["id"]
        path = "/orders/"+order+"/practice"
        self.post(path,{"success":False})
        self.assertEqual(self.state()["balance"]["remaining"],6000)
        self.post(path,{"success":True})
        self.post(path,{"success":True})
        self.assertEqual(self.state()["balance"]["remaining"],9000)
        order = self.post("/orders", {"item":"Admissions"},key="two")["id"]
        self.post("/orders/"+order+"/practice",{"success":True})
        self.assertEqual(self.state()["balance"]["remaining"],18000)

    @patch("billing.httpx.post")
    def test_gateway(self, post):
        secret = secrets.token_hex(24)
        os.environ.update(VOICE_RZP_KEY="rzp_test_"+secret,VOICE_RZP_WEBHOOK=secret,VOICE_RZP_SECRET=secret,
                          VOICE_GATEWAY="razorpay-test")
        ident = self.post("/orders",{"item":"Pack"})["id"]
        self.post("/orders/"+ident+"/practice",{"success":True},403)
        post.return_value = httpx.Response(200,json={"id":"order_123","amount":39900,"currency":"INR"},
                                           request=httpx.Request("POST","https://gateway.test"))
        self.post("/orders/"+ident+"/checkout",None)
        event = {"event":"payment.captured","payload":{"payment":{"entity":{
            "order_id":"order_123","amount":39900,"currency":"INR","status":"captured","id":"test123"}}}}

        def notify(valid=True):
            raw = json.dumps(event).encode()
            signature = hmac.new(secret.encode(),raw,hashlib.sha256).hexdigest()
            return self.client.post("/api/razorpay/webhook",content=raw,
                                    headers={"X-Razorpay-Signature":signature if valid else "invalid"}).status_code
        self.assertEqual(notify(False),401)
        entity = event["payload"]["payment"]["entity"]
        entity["amount"]=1
        self.assertEqual(notify(),409)
        entity["amount"]=39900
        self.assertEqual(notify(),200)
        self.assertEqual(notify(),200)
        entity["id"]="different"
        self.assertEqual(notify(),409)
        self.assertEqual(self.state()["balance"]["remaining"],9000)

    @patch("connectors.httpx.post")
    def test_bridges(self, post):
        call = self.post("/calls",self.call)["id"]
        for prefix in ("VOICE_N8N","VOICE_CP"):
            os.environ[prefix+"_SPACE"]=self.space
            os.environ[prefix+"_SECRET"]=secrets.token_hex()
            os.environ[prefix+"_URL"]="https://sandbox.test"
        os.environ["VOICE_CP_TENANT"]="sandbox"
        post.return_value = httpx.Response(200,json={"tenant_id":"sandbox","test":True,"channel":"sim",
                                           "call_id":"c_example","state":"queued"},
                                           request=httpx.Request("POST","https://sandbox.test"))
        self.assertEqual(connectors.control_plane(self.space,call)["state"],"queued")
        body = post.call_args.kwargs["json"]
        self.assertEqual((body["to"],body["channel"],body["owner_approved"]),("","sim",False))
        with patch("connectors.httpx.get") as get:
            get.return_value = httpx.Response(200,json={"tenant_id":"sandbox","test":True,"channel":"sim",
                                              "call_id":"c_example","state":"ended"},
                                              request=httpx.Request("GET","https://sandbox.test"))
            self.assertEqual(connectors.control_plane(self.space,call)["state"],"ended")
            self.assertEqual(post.call_count,1)
            detail = self.client.get(self.url+"/calls/"+call).json()
            self.assertEqual(detail["simulation"]["state"],"ended")
            self.assertEqual(self.state()["balance"]["remaining"],5909)
        post.side_effect = httpx.ReadTimeout("timeout")
        self.assertEqual(connectors.run_job(self.space),"failed")
        action = post.call_args.kwargs["headers"]["Idempotency-Key"]
        with core.tx() as db:
            db.execute("UPDATE jobs SET due=0 WHERE id=?", (action,))
        post.side_effect = None
        post.return_value = httpx.Response(200,json={"accepted":action})
        self.assertEqual(connectors.run_job(self.space),"delivered")
        self.assertEqual(post.call_args.kwargs["headers"]["Idempotency-Key"],action)


    def test_operator_without_customer_access(self):
        other, ident = self.staff()
        self.assertEqual(other.get("/api/operator").status_code, 403)
        tenant = other.post("/api/spaces", json={"name":"Independent","plan":"Reception"}).json()["id"]
        endpoint = "/api/spaces/"+tenant
        self.assertEqual(self.client.get(endpoint).status_code, 404)
        summary = self.client.get("/api/operator").json()
        self.assertNotIn("leads",summary[0])
        hold = self.client.put("/api/operator/"+tenant,json={"paused":True,"reason":"Trial"})
        self.assertEqual(hold.status_code,200)
        other.put(endpoint+"/settings",json={"paused":False,"actions":[]})
        self.assertTrue(other.get(endpoint).json()["workspace"]["held"])
        self.assertEqual(other.post(endpoint+"/calls",json=self.call).status_code,409)
        self.assertEqual(self.client.get(endpoint).status_code,404)

