import os
import secrets
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from app import app
import core
import limits


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.setup_code = secrets.token_hex(20)
        self.password = secrets.token_hex(16)
        for cm in (patch.object(core, "PATH", Path(tmp.name)/"test.db"),
                   patch.dict(os.environ, {"VOICE_SETUP_CODE": self.setup_code,
                                         # Campaign tests must pass at any hour; CallingHours tests clear this.
                                         "VOICE_CALLING_HOURS": "0-24"}, clear=True)):
            cm.start()
            self.addCleanup(cm.stop)
        core.init()
        limits.hits.clear()  # the rate limit is per process; each test is a fresh set of clients
        self.client = self.client_for()
        self.signup(self.client, self.setup_code, "owner@example.test")
        self.space = self.create("Pilot")
        self.url = "/api/spaces/" + self.space

    def client_for(self):
        client = TestClient(app, headers={"X-Voice-Client": "web", "Idempotency-Key": "first"})
        self.addCleanup(client.close)
        return client

    def signup(self, client, code, email):
        res = client.post("/api/signup", json=dict(code=code, name="Owner", email=email, password=self.password))
        self.assertEqual(res.status_code, 200, res.text)
        return res.json()["id"]

    def create(self, name):
        return self.client.post("/api/spaces", json={"name": name, "plan": "Reception"}).json()["id"]

    def staff(self):
        code = self.client.post(self.url+"/invitations", json={"email":"staff@example.test"}).json()["code"]
        client = self.client_for()
        return client, self.signup(client, code, "staff@example.test")


class Identity(Base):
    def test_staff_isolation_and_revocation(self):
        other = self.create("Second")
        staff, ident = self.staff()
        self.assertEqual(len(staff.get("/api/me").json()["spaces"]), 1)
        data = {"actions": [], "paused": True}
        self.assertEqual(staff.put(self.url+"/settings", json=data).status_code, 403)
        self.assertEqual(staff.put("/api/spaces/"+other+"/settings", json=data).status_code, 404)
        self.assertEqual(self.client.post(self.url+"/members/"+ident+"/revoke").status_code, 200)
        self.assertEqual(staff.get("/api/me").json()["spaces"], [])

    def test_session(self):
        self.assertEqual(self.client.post("/api/logout", headers={"origin":"https://untrusted.test"}).status_code, 403)
        self.assertEqual(self.client.post("/api/logout").status_code, 200)
        self.assertEqual(self.client.get("/api/me").status_code, 401)
        credentials = {"email": "owner@example.test", "password": self.password}
        self.assertEqual(self.client.post("/api/login", json=credentials).status_code, 200)
        self.assertEqual(self.client.get("/api/me").json()["spaces"][0]["id"], self.space)



class Headers(Base):
    def test_csp_allows_only_inline_data_images(self):
        policy = self.client.get("/").headers["content-security-policy"]
        self.assertIn("img-src 'self' data:", policy)  # the stylesheet's select arrow is a data: SVG
        self.assertIn("script-src 'self';", policy)
        self.assertIn("object-src 'none'", policy)
