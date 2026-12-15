import base64
import importlib
import io
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import closing, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

import backup
import core
import limits
import security
from tests.test_pilot import Base

FIREFOX = "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:120.0) Gecko/20100101 Firefox/120.0"


class Totp(unittest.TestCase):
    def test_rfc6238_sha1_vectors(self):
        secret = b"12345678901234567890"  # RFC 6238 Appendix B, SHA-1 rows
        for moment, code in ((59, "94287082"), (1111111109, "07081804"), (1111111111, "14050471"),
                             (1234567890, "89005924"), (2000000000, "69279037"), (20000000000, "65353130")):
            self.assertEqual(security.totp(secret, moment // 30, 8), code)
        self.assertEqual(security.totp(secret, 59 // 30), "287082")  # 6 digits is the low end of the same value


class Hardening(Base):
    def setUp(self):
        super().setUp()
        self.clock = int(time.time())
        for cm in (patch.object(security, "now", lambda: self.clock),):
            cm.start()
            self.addCleanup(cm.stop)
        self.credentials = {"email": "owner@example.test", "password": self.password}

    def login(self, client=None, **headers):
        client = client or self.client_for()
        res = client.post("/api/login", json=self.credentials, headers=headers)
        self.assertEqual(res.status_code, 200, res.text)
        return client

    def code(self, offset=0):
        return security.totp(self.secret, self.clock // 30 + offset)

    def enroll(self):
        setup = self.client.post("/api/mfa/setup", json={"password": self.password}).json()
        self.assertTrue(setup["uri"].startswith("otpauth://totp/Your%20Brand%3Aowner%40example.test?secret="))
        self.secret = base64.b32decode(setup["secret"])
        res = self.client.post("/api/mfa/confirm", json={"code": self.code()})
        self.assertEqual(res.status_code, 200, res.text)
        return res.json()["codes"]


class TwoFactor(Hardening):
    def test_enrollment_needs_confirmation(self):
        setup = self.client.post("/api/mfa/setup", json={"password": self.password}).json()
        self.secret = base64.b32decode(setup["secret"])
        self.assertFalse(self.client.get("/api/me").json()["mfa"])
        self.assertEqual(self.login().get("/api/me").status_code, 200)  # not active until confirmed
        wrong = str((int(self.code()) + 1) % 1000000).zfill(6)
        self.assertEqual(self.client.post("/api/mfa/confirm", json={"code": wrong}).status_code, 422)
        codes = self.client.post("/api/mfa/confirm", json={"code": self.code()}).json()["codes"]
        self.assertEqual(len(set(codes)), 10)
        self.assertTrue(self.client.get("/api/me").json()["mfa"])
        self.assertEqual(self.client.post("/api/mfa/setup", json={"password": self.password}).status_code, 409)
        with core.tx(False) as db:  # recovery codes are stored hashed only
            stored = [r["digest"] for r in db.execute("SELECT digest FROM recovery_codes")]
        self.assertEqual(len(stored), 10)
        self.assertFalse(set(codes) & set(stored))

    def test_login_needs_code_and_rejects_step_reuse(self):
        self.enroll()  # uses the current step
        client = self.client_for()
        res = client.post("/api/login", json=self.credentials)
        self.assertEqual(res.json(), {"mfa": True})
        self.assertNotIn(core.COOKIE, client.cookies)
        self.assertEqual(client.get("/api/me").status_code, 401)
        self.assertEqual(client.post("/api/login/mfa", json={"code": self.code()}).status_code, 401)  # same step
        self.assertEqual(client.post("/api/login/mfa", json={"code": self.code(1)}).status_code, 200)
        self.assertEqual(client.get("/api/me").status_code, 200)
        again = self.client_for()
        again.post("/api/login", json=self.credentials)
        for stale in (1, 0, -1):  # the used step and anything older are replays
            self.assertEqual(again.post("/api/login/mfa", json={"code": self.code(stale)}).status_code, 401)
        self.clock += 30
        self.assertEqual(again.post("/api/login/mfa", json={"code": self.code(1)}).status_code, 200)

    def test_recovery_code_works_once(self):
        codes = self.enroll()
        first = self.client_for()
        first.post("/api/login", json=self.credentials)
        self.assertEqual(first.post("/api/login/mfa", json={"code": codes[0].upper()}).status_code, 200)
        second = self.client_for()
        second.post("/api/login", json=self.credentials)
        self.assertEqual(second.post("/api/login/mfa", json={"code": codes[0]}).status_code, 401)
        self.assertEqual(second.post("/api/login/mfa", json={"code": codes[1]}).status_code, 200)

    def test_code_attempts_are_throttled(self):
        self.enroll()
        client = self.client_for()
        client.post("/api/login", json=self.credentials)
        statuses = [client.post("/api/login/mfa", json={"code": "000000"}).status_code for _ in range(26)]
        self.assertIn(429, statuses)
        self.assertEqual(set(statuses[:statuses.index(429)]), {401})
        self.assertEqual(client.post("/api/login/mfa", json={"code": self.code(1)}).status_code, 429)

    def test_pending_token_expires(self):
        self.enroll()
        client = self.client_for()
        client.post("/api/login", json=self.credentials)
        self.clock += 301
        res = client.post("/api/login/mfa", json={"code": self.code(1)})
        self.assertEqual(res.status_code, 401)
        self.assertIn("expired", res.json()["detail"])

    def test_enable_and_disable_revoke_other_sessions(self):
        other = self.login()
        self.enroll()
        self.assertEqual(other.get("/api/me").status_code, 401)
        self.assertEqual(self.client.get("/api/me").status_code, 200)
        other = self.client_for()
        other.post("/api/login", json=self.credentials)
        other.post("/api/login/mfa", json={"code": self.code(1)})
        self.assertEqual(self.client.post("/api/mfa/disable", json={"code": "123456"}).status_code, 422)
        self.clock += 30  # the other sign-in used the next step
        self.assertEqual(self.client.post("/api/mfa/disable", json={"code": self.code(1)}).status_code, 200)
        self.assertEqual(other.get("/api/me").status_code, 401)
        self.assertFalse(self.client.get("/api/me").json()["mfa"])
        self.assertEqual(self.login().get("/api/me").status_code, 200)  # plain password sign-in again


class Sessions(Hardening):
    def test_list_and_revoke(self):
        laptop = self.login(**{"user-agent": FIREFOX})
        listed = self.client.get("/api/sessions").json()
        self.assertEqual(len(listed), 2)
        self.assertEqual(sorted(s["current"] for s in listed), [0, 1])
        self.assertFalse(any("digest" in s for s in listed))
        theirs = next(s for s in listed if not s["current"])
        self.assertEqual(theirs["device"], "Firefox on Windows")
        staff, _ = self.staff()
        self.assertEqual(staff.post("/api/sessions/" + theirs["id"] + "/revoke").status_code, 404)  # not theirs
        self.assertEqual(self.client.post("/api/sessions/" + theirs["id"] + "/revoke").status_code, 200)
        self.assertEqual(laptop.get("/api/me").status_code, 401)
        self.assertEqual(self.client.post("/api/sessions/" + theirs["id"] + "/revoke").status_code, 404)
        self.assertEqual(staff.get("/api/me").status_code, 200)

    def test_revoke_others_includes_sessions_from_before_details(self):
        phone = self.login()
        user = self.client.get("/api/me").json()["id"]
        with core.tx() as db:  # a session created before this release has no details row
            db.execute("INSERT INTO sessions VALUES(?,?,?)", (core.digest("legacy"), user, core.now()+600))
        listed = self.client.get("/api/sessions").json()
        self.assertIn("Earlier sign-in", [s["device"] for s in listed])
        self.assertEqual(self.client.post("/api/sessions/revoke-others").json(), {"revoked": 2})
        self.assertEqual(phone.get("/api/me").status_code, 401)
        self.assertEqual(len(self.client.get("/api/sessions").json()), 1)

    def test_password_change_revokes_other_sessions(self):
        other = self.login()
        new = "a-new-password-for-tests"
        wrong = self.client.post("/api/password/change", json={"current": "not-the-password", "password": new})
        self.assertEqual(wrong.status_code, 403)
        self.assertEqual(other.get("/api/me").status_code, 200)
        res = self.client.post("/api/password/change", json={"current": self.password, "password": new})
        self.assertEqual(res.json(), {"revoked": 1})
        self.assertEqual(other.get("/api/me").status_code, 401)
        self.assertEqual(self.client.get("/api/me").status_code, 200)
        self.assertEqual(self.client_for().post("/api/login", json=self.credentials).status_code, 401)
        self.credentials["password"] = new
        self.login()


class PasswordReset(Hardening):
    def setUp(self):
        super().setUp()
        self.sent = []
        patcher = patch.object(security, "sender", lambda email, link: self.sent.append((email, link)))
        patcher.start()
        self.addCleanup(patcher.stop)

    def forgot(self, email):
        return self.client_for().post("/api/password/forgot", json={"email": email})

    def test_known_and_unknown_emails_answer_alike(self):
        known, unknown = self.forgot("Owner@example.test"), self.forgot("nobody@example.test")
        self.assertEqual((known.status_code, known.json()), (unknown.status_code, unknown.json()))
        self.assertEqual(known.json()["delivery"], "log")
        self.assertEqual(len(self.sent), 1)
        email, link = self.sent[0]
        self.assertEqual(email, "owner@example.test")
        self.assertTrue(link.startswith("/?reset="))  # no VOICE_ORIGIN: a path only, never from the Host header
        self.client_for().post("/api/password/forgot", json={"email": "owner@example.test"}, headers={"host": "evil.test"})
        self.assertNotIn("evil.test", self.sent[-1][1])
        self.sent.pop()
        with patch.dict(os.environ, {"VOICE_ORIGIN": "https://pilot.example.test"}):
            self.client_for().post("/api/password/forgot", json={"email": "owner@example.test"},
                                   headers={"origin": "https://pilot.example.test"})
        self.assertTrue(self.sent[1][1].startswith("https://pilot.example.test/?reset="))

    def test_reset_is_single_use_and_signs_out_everywhere(self):
        other = self.login()
        self.forgot("owner@example.test")
        token = self.sent[0][1].split("reset=")[1]
        self.assertEqual(self.client.post("/api/password/reset", json={"token": token, "password": "short"}).status_code, 422)
        new = "reset-password-for-tests"
        self.assertEqual(self.client.post("/api/password/reset", json={"token": token, "password": new}).status_code, 200)
        self.assertEqual(self.client.get("/api/me").status_code, 401)
        self.assertEqual(other.get("/api/me").status_code, 401)
        self.assertEqual(self.client.post("/api/password/reset", json={"token": token, "password": new}).status_code, 400)
        self.credentials["password"] = new
        self.login()

    def test_reset_token_expires_and_keeps_two_factor(self):
        self.enroll()
        self.forgot("owner@example.test")
        self.forgot("owner@example.test")  # a new request replaces the earlier link
        first, second = (link.split("reset=")[1] for _, link in self.sent)
        new = "reset-password-for-tests"
        self.assertEqual(self.client.post("/api/password/reset", json={"token": first, "password": new}).status_code, 400)
        self.clock += 1801
        self.assertEqual(self.client.post("/api/password/reset", json={"token": second, "password": new}).status_code, 400)
        self.clock -= 1801
        self.assertEqual(self.client.post("/api/password/reset", json={"token": second, "password": new}).status_code, 200)
        self.credentials["password"] = new
        self.assertEqual(self.client_for().post("/api/login", json=self.credentials).json(), {"mfa": True})

    def test_forgot_is_throttled(self):
        statuses = [self.forgot("owner@example.test").status_code for _ in range(26)]
        self.assertEqual(statuses[-1], 429)


class Sender(unittest.TestCase):
    SMTP = {"VOICE_SMTP_HOST": "smtp.example.test", "VOICE_SMTP_PORT": "587", "VOICE_SMTP_USER": "mailer",
            "VOICE_SMTP_PASSWORD": "not-a-real-password", "VOICE_SMTP_FROM": "pilot@example.test"}

    def test_log_only_without_smtp(self):
        with patch.dict(os.environ, {}, clear=True), patch("smtplib.SMTP") as smtp, \
                self.assertLogs("voice.security", "WARNING") as logs:
            security.send_reset("owner@example.test", "http://127.0.0.1:8100/?reset=abc")
        smtp.assert_not_called()
        self.assertIn("/?reset=abc", logs.output[0])

    def test_smtp_uses_starttls_before_login(self):
        server = MagicMock()
        with patch.dict(os.environ, {**self.SMTP, "VOICE_ORIGIN": "https://pilot.example.test"}, clear=True), \
                patch("smtplib.SMTP") as smtp:
            smtp.return_value.__enter__.return_value = server
            security.send_reset("owner@example.test", "https://pilot.example.test/?reset=abc")
        smtp.assert_called_once_with("smtp.example.test", 587, timeout=15)
        self.assertEqual([c[0] for c in server.method_calls], ["starttls", "login", "send_message"])
        self.assertIn("/?reset=abc", server.send_message.call_args[0][0].get_content())

    def test_smtp_needs_a_fixed_origin(self):
        with patch.dict(os.environ, self.SMTP, clear=True), patch("smtplib.SMTP") as smtp, \
                self.assertLogs("voice.security", "ERROR"):
            security.send_reset("owner@example.test", "http://attacker.example.test/?reset=abc")
        smtp.assert_not_called()


class Limits(Base):
    def test_body_limit(self):
        big = b'{"email":"' + b"a" * 70000 + b'"}'
        self.assertEqual(self.client.post("/api/login", content=big).status_code, 413)
        chunked = self.client.post("/api/login", content=iter([big[:40000], big[40000:]]),
                                   headers={"content-type": "application/json"})
        self.assertEqual(chunked.status_code, 413)
        self.assertEqual(self.client.post("/api/razorpay/webhook", content=big).status_code, 404)  # own check, own route
        self.assertEqual(self.client.post(self.url + "/leads", json={"name": "x" * 1000}).status_code, 422)  # under limit

    def test_rate_limit_per_client(self):
        staff, _ = self.staff()
        limits.hits.clear()
        with patch.object(limits, "RATE", 3):
            statuses = [self.client.post("/api/sessions/revoke-others").status_code for _ in range(4)]
            self.assertEqual(statuses, [200, 200, 200, 429])
            res = self.client.post("/api/sessions/revoke-others")
            self.assertTrue(1 <= int(res.headers["retry-after"]) <= 60)
            self.assertEqual(res.headers["cache-control"], "no-store")  # protect() headers still apply
            self.assertEqual(self.client.get("/api/me").status_code, 200)  # reads are not limited
            self.assertEqual(staff.post("/api/sessions/revoke-others").status_code, 200)  # its own budget
            # Made-up cookies do not buy fresh budgets: they share the client address bucket.
            fake = self.client_for()
            statuses = []
            for n in range(4):
                fake.cookies.set(core.COOKIE, "made-up-%d" % n)
                statuses.append(fake.post("/api/logout").status_code)
            self.assertEqual(statuses, [200, 200, 200, 429])

    def test_trusted_hosts(self):
        import app as module
        try:
            with patch.dict(os.environ, {"VOICE_HOSTS": "pilot.example.test, localhost"}):
                strict = importlib.reload(module).app
            self.assertEqual(TestClient(strict, base_url="http://attacker.example.test").get("/api/health").status_code, 400)
            self.assertEqual(TestClient(strict, base_url="http://pilot.example.test").get("/api/health").status_code, 200)
        finally:
            importlib.reload(module)


class Backups(Base):
    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.target = Path(tmp.name) / "backups"

    def run_backup(self, target):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            status = backup.main([str(target)])
        return status, out.getvalue() + err.getvalue()

    def test_backup_verifies_and_keeps_old_copies(self):
        status, output = self.run_backup(self.target)
        self.assertEqual(status, 0, output)
        copy, = self.target.glob("pilot-*.sqlite3")
        with closing(sqlite3.connect(core.PATH)) as db:
            expected = backup.counts(db)
        self.assertEqual(copy.stat().st_mode & 0o777, 0o600)
        self.assertEqual(backup.verify(copy, expected), [])
        self.assertGreater(expected["users"], 0)
        older = self.target / "pilot-20000101-000000.sqlite3"
        older.write_bytes(copy.read_bytes())
        status, output = self.run_backup(self.target)
        self.assertIn("kept", output)
        self.assertTrue(older.exists())
        bad = dict(expected, users=expected["users"] + 1)
        self.assertEqual(len(backup.verify(copy, bad)), 1)

    def test_corrupted_copy_fails(self):
        self.assertEqual(self.run_backup(self.target)[0], 0)
        copy, = self.target.glob("pilot-*.sqlite3")
        data = bytearray(copy.read_bytes())
        data[4096:len(data)] = b"\xff" * (len(data) - 4096)  # every page after the schema page
        broken = self.target / "broken.sqlite3"
        broken.write_bytes(data)
        with closing(sqlite3.connect(core.PATH)) as db:
            self.assertTrue(backup.verify(broken, backup.counts(db)))

    def test_damaged_index_fails_integrity_check(self):
        self.assertEqual(self.run_backup(self.target)[0], 0)
        copy, = self.target.glob("pilot-*.sqlite3")
        with closing(sqlite3.connect(copy)) as db:
            root = db.execute("SELECT rootpage FROM sqlite_master WHERE type='index' AND tbl_name='users'").fetchone()[0]
            size = db.execute("PRAGMA page_size").fetchone()[0]
        data = bytearray(copy.read_bytes())
        data[(root-1)*size:root*size] = bytes([10]) + bytes(size-1)  # the email index becomes an empty leaf
        copy.write_bytes(data)
        with closing(sqlite3.connect(f"file:{copy}?mode=ro", uri=True)) as db:
            readable = backup.counts(db)  # counts still read, so only integrity_check can notice
        problems = backup.verify(copy, readable)
        self.assertEqual(len(problems), 1)
        self.assertIn("integrity_check", problems[0])

    def test_target_inside_repository_refused(self):
        for target in (core.ROOT / "data" / "backups", backup.repository()):
            status, output = self.run_backup(target)
            self.assertEqual(status, 1)
            self.assertIn("Refusing", output)
        self.assertFalse((core.ROOT / "data" / "backups").exists())

    def test_command_line(self):
        env = {"PATH": os.environ.get("PATH", ""), "VOICE_DB": str(core.PATH)}
        ok = subprocess.run([sys.executable, "backup.py", str(self.target)], cwd=core.ROOT, env=env,
                            capture_output=True, text=True)
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertIn("Backup verified", ok.stdout)
        env["VOICE_DB"] = str(self.target / "missing.sqlite3")
        missing = subprocess.run([sys.executable, "backup.py", str(self.target)], cwd=core.ROOT, env=env,
                                 capture_output=True, text=True)
        self.assertEqual(missing.returncode, 1)


class SignedPathsBypassBrowserLimits(Base):
    """Signed server-to-server callbacks keep their own 256 KB checks and are not rate limited per browser."""

    def test_control_plane_events_not_cut_by_browser_limits(self):
        big = b"{" + b" " * 100_000 + b"}"  # over the 64 KB browser limit, under the 256 KB event limit
        r = self.client.post("/api/control-plane/events", content=big)
        self.assertNotEqual(r.status_code, 413)
        statuses = {self.client.post("/api/control-plane/events", content=b"{}").status_code for _ in range(130)}
        self.assertNotIn(429, statuses)


class CodeBudget(Hardening):
    def wrong(self):
        return str((int(self.code()) + 1) % 1000000).zfill(6)

    def pending_login(self):
        client = self.client_for()
        self.assertEqual(client.post("/api/login", json=self.credentials).json(), {"mfa": True})
        return client

    def test_five_wrong_codes_end_the_sign_in(self):
        self.enroll()
        client = self.pending_login()
        for _ in range(4):
            self.assertEqual(client.post("/api/login/mfa", json={"code": self.wrong()}).json()["detail"], "Invalid code")
        last = client.post("/api/login/mfa", json={"code": self.wrong()})
        self.assertEqual((last.status_code, last.json()["detail"]), (401, "Too many wrong codes. Enter your password again."))
        # The right code no longer works on this sign-in; a fresh password sign-in does.
        self.assertEqual(client.post("/api/login/mfa", json={"code": self.code()}).status_code, 401)
        self.assertEqual(self.pending_login().post("/api/login/mfa", json={"code": self.code(1)}).status_code, 200)

    def test_daily_cap_across_sign_ins(self):
        self.enroll()
        for _ in range(6):  # 6 sign-ins x 5 wrong codes = 30
            client = self.pending_login()
            for _ in range(5):
                client.post("/api/login/mfa", json={"code": self.wrong()})
                limits.hits.clear()
            with core.tx() as db:
                db.execute("DELETE FROM attempts WHERE bucket!=?", (core.digest("mfa-fail:" + self.owner_id()),))
        r = self.pending_login().post("/api/login/mfa", json={"code": self.code(1)})
        self.assertEqual(r.status_code, 429)  # even the right code waits until tomorrow

    def test_setup_needs_the_current_password(self):
        r = self.client.post("/api/mfa/setup", json={"password": "wrong-password-123"})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.client.post("/api/mfa/setup").status_code, 422)

    def owner_id(self):
        return self.client.get("/api/me").json()["id"]


class WebhookLookalikes(Base):
    def test_paths_ending_in_webhook_still_get_browser_limits(self):
        big = b"{" + b" " * 300_000 + b"}"
        r = self.client.put(self.url + "/leads/webhook", content=big, headers={"Content-Type": "application/json"})
        self.assertEqual(r.status_code, 413)  # only the app's exact signed paths are exempt
        anon = self.client_for()
        statuses = {anon.put("/api/operator/webhook", json={}).status_code for _ in range(130)}
        self.assertIn(429, statuses)


class OlderDatabase(unittest.TestCase):
    def test_init_adds_the_failures_column_to_an_older_pending_table(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(core, "PATH", Path(tmp) / "old.db"):
            with closing(sqlite3.connect(core.PATH)) as db:  # the table as the first hardening build made it
                db.execute("CREATE TABLE mfa_pending(digest TEXT PRIMARY KEY, user TEXT, expires INTEGER NOT NULL)")
                db.execute("INSERT INTO mfa_pending VALUES('d','u',1)")
                db.commit()
            core.init()
            core.init()  # safe to run again
            with closing(sqlite3.connect(core.PATH)) as db:
                cols = [r[1] for r in db.execute("PRAGMA table_info(mfa_pending)")]
                self.assertIn("failures", cols)
                self.assertEqual(db.execute("SELECT failures FROM mfa_pending").fetchone()[0], 0)
