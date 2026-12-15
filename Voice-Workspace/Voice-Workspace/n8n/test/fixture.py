"""Signed post-call requests from the app's real connectors.run_job, for the n8n proofs. Fictional data only.

  python fixture.py capture   print the signed requests (HTTP call mocked) as JSON, for harness.mjs
  python fixture.py e2e       import the workflows into a local n8n container (port 5679) with a postgres:16
                              container for the claim table, vendor nodes swapped for recording stubs, and
                              deliver the same jobs through it, plus overlapping and slow deliveries

Run with the app's venv: ../saas/.venv/bin/python fixture.py capture
"""
import base64
import hashlib
import hmac
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
SAAS = HERE.parent.parent / "saas"
WORK = Path(tempfile.mkdtemp(prefix="voice-n8n-"))
os.environ.update(VOICE_DB=str(WORK / "fixture.db"), VOICE_SETUP_CODE=secrets.token_hex(20),
                  VOICE_CALLING_HOURS="0-24")
sys.path.insert(0, str(SAAS))

import httpx  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import connectors  # noqa: E402
import core  # noqa: E402
from app import app  # noqa: E402

SECRET = secrets.token_hex(24)
PHONE = "+910000012345"  # fictional: the 00000 prefix is not issued in India
IMAGE = "n8nio/n8n:1.123.108"
CONTAINER, DATABASE, NETWORK = "voice-n8n-proof", "voice-pg-proof", "voice-n8n-proof-net"
PG_IMAGE = "postgres:16-alpine"
PORT = 5679


def workspace():
    """A workspace with every action on, two leads, one live Booked call, one practice call, one live Callback."""
    core.init()
    client = TestClient(app, headers={"X-Voice-Client": "web"})
    n = iter(range(1000))
    post = lambda path, body: client.post(path, json=body, headers={"Idempotency-Key": f"k{next(n)}"}).json()
    post("/api/signup", dict(code=os.environ["VOICE_SETUP_CODE"], name="Owner", email="owner@example.test",
                             password=secrets.token_hex(16)))
    space = post("/api/spaces", {"name": "Demo Academy", "plan": "Reception"})["id"]
    url = "/api/spaces/" + space
    asha = post(url + "/leads", dict(name="Asha Sample", reference="DA-001", voice=True, whatsapp=True,
                                     evidence="Practice form", phone=PHONE))["id"]
    ravi = post(url + "/leads", dict(name="Ravi Example", reference="DA-002", voice=False, whatsapp=False,
                                     evidence="Practice form"))["id"]
    agent = client.get(url).json()["agents"][0]["id"]
    with core.tx() as db:  # calendar and email are not catalog actions yet (owner decision), so set them here
        db.execute("UPDATE spaces SET actions=? WHERE id=?",
                   (json.dumps(["calendar", "crm", "email", "sheets", "whatsapp"]), space))
    calls = {}

    def add_call(key, lead, outcome, language, live):
        calls[key] = post(url + "/calls", dict(agent=agent, lead=lead, outcome=outcome, language=language))["id"]
        if live:  # what a real Control Plane call leaves behind; only its practice flag matters here
            with core.tx() as db:
                db.execute("INSERT INTO live_calls VALUES(?,?,?,?,?,?)",
                           (space, calls[key], "sandbox", "c_fixture_" + key, "outbound", core.now()))
        return calls[key]

    add_call("booked_live", asha, "Booked", "English", True)
    add_call("practice", ravi, "Callback", "Hindi", False)
    add_call("callback_live", asha, "Callback", "Marathi", True)
    add_call.asha = asha
    os.environ.update(VOICE_N8N_SPACE=space, VOICE_N8N_URL="https://n8n.example.test/webhook/voice-post-call",
                      VOICE_N8N_SECRET=SECRET)
    return space, calls, add_call


def deliver(space, target=None):
    """Run every due job through run_job. Capture each signed request; forward it to target if given."""
    sent, real = [], httpx.post

    def fake(url, content, headers, **kw):
        sent.append({"headers": headers, "body": base64.b64encode(content).decode()})
        if target:
            res = real(target, content=content, headers=headers, timeout=kw["timeout"])  # the app's 6 s
            sent[-1]["response"] = [res.status_code, res.text]
            return res
        return httpx.Response(200, json={"accepted": headers["Idempotency-Key"]})

    with patch("connectors.httpx.post", fake):
        while (status := connectors.run_job(space)) != "idle":
            sent[-1]["status"] = status
    return sent


def capture():
    space, calls, _ = workspace()
    print(json.dumps({"secret": SECRET, "space": space, "calls": calls, "requests": deliver(space)}))


STUB = """const fs = require('fs');
const p = $('From voice entry').first().json;  // the payload this sub-workflow was called with
// A slow vendor: an outcome like Slow3000, or the number in /stub/slow, is how long the write takes (ms).
const ms = Number((/^Slow([0-9]+)$/.exec(String(p.outcome)) || [])[1]
  || (fs.existsSync('/stub/slow') ? fs.readFileSync('/stub/slow', 'utf8') : 0));
if (ms) await new Promise(r => setTimeout(r, ms));
fs.appendFileSync('/stub/out.jsonl', JSON.stringify({ node: %s, action_id: p.action_id, call_id: p.call_id,
  action: p.action, practice: p.practice, outcome: p.outcome, phone: p.phone ?? null,
  contact: $input.first().json.contact ?? null }) + '\\n');
if (fs.existsSync('/stub/fail')) throw new Error('stub failure');
return $input.all();"""
VENDOR = {"n8n-nodes-base.googleSheets", "n8n-nodes-base.httpRequest", "n8n-nodes-base.googleCalendar",
          "n8n-nodes-base.emailSend"}


def docker(*args, check=True):
    return subprocess.run(["docker", *args], check=check, capture_output=True, text=True)


def e2e():
    space, calls, add_call = workspace()
    flows, stub, data = WORK / "workflows", WORK / "stub", WORK / "n8n"
    for d in (flows, stub, data):
        d.mkdir()
    for src in sorted((HERE.parent / "workflows").glob("*.json")):
        wf = json.loads(src.read_text())
        for n in wf["nodes"]:
            if "postgres" in n.get("credentials", {}):
                n["credentials"]["postgres"]["id"] = "voicePgProof0001"
            if n["type"] in VENDOR:  # keep the name and wiring, drop the vendor call and its credential
                n.update(type="n8n-nodes-base.code", typeVersion=2, parameters={"jsCode": STUB % json.dumps(n["name"])})
                n.pop("credentials", None)
        (flows / "wf").mkdir(exist_ok=True)
        (flows / "wf" / src.name).write_text(json.dumps(wf))
    env = ["-e", f"VOICE_N8N_SECRET={SECRET}", "-e", f"VOICE_N8N_SPACE={space}",
           "-e", "NODE_FUNCTION_ALLOW_BUILTIN=crypto,fs", "-e", "N8N_DIAGNOSTICS_ENABLED=false",
           "-e", "N8N_BLOCK_ENV_ACCESS_IN_NODE=false", "-e", "VOICE_STAFF_EMAIL=staff@example.test"]
    if os.getenv("N8N_RUNNERS_ENABLED"):  # try the task-runner mode that later n8n versions turn on by default
        env += ["-e", "N8N_RUNNERS_ENABLED=" + os.environ["N8N_RUNNERS_ENABLED"]]
    password = secrets.token_hex(16)
    (flows / "credentials.json").write_text(json.dumps([{
        "id": "voicePgProof0001", "name": "Postgres (voice receiver)", "type": "postgres",
        "data": {"host": DATABASE, "port": 5432, "database": "voice", "user": "postgres", "password": password,
                 "ssl": "disable", "allowUnauthorizedCerts": False, "sshTunnel": False, "maxConnections": 10}}]))
    vols = ["-v", f"{data}:/home/node/.n8n", "-v", f"{flows}:/flows:ro", "-v", f"{stub}:/stub"]
    for name in (CONTAINER, DATABASE):
        docker("rm", "-f", name, check=False)
    docker("network", "rm", NETWORK, check=False)
    docker("network", "create", NETWORK)
    try:
        docker("run", "-d", "--name", DATABASE, "--network", NETWORK, "-e", f"POSTGRES_PASSWORD={password}",
               "-e", "POSTGRES_DB=voice", PG_IMAGE)
        psql = ["exec", "-i", DATABASE, "psql", "-h", "127.0.0.1", "-U", "postgres", "-d", "voice", "-v", "ON_ERROR_STOP=1"]
        for _ in range(60):  # TCP only answers once initialisation has finished
            if docker(*psql, "-c", "SELECT 1", check=False).returncode == 0:
                break
            time.sleep(1)
        subprocess.run(["docker", *psql], input=(HERE.parent / "schema.sql").read_text(), text=True, check=True,
                       capture_output=True)
        docker("run", "--rm", *vols, *env, IMAGE, "import:workflow", "--separate", "--input=/flows/wf")
        docker("run", "--rm", *vols, *env, IMAGE, "import:credentials", "--input=/flows/credentials.json")
        docker("run", "--rm", *vols, *env, IMAGE, "update:workflow", "--id=voicePostCallIn1", "--active=true")
        docker("run", "-d", "--name", CONTAINER, "--network", NETWORK, "-p", f"127.0.0.1:{PORT}:5678",
               *vols, *env, IMAGE)
        hook = f"http://127.0.0.1:{PORT}/webhook/voice-post-call"
        for _ in range(90):
            try:
                if httpx.post(hook, content=b"{}", timeout=3).status_code != 404:
                    break
            except httpx.HTTPError:
                pass
            time.sleep(1)
        results = {"space": space, "calls": calls, "delivered": deliver(space, hook)}
        # Replay the first accepted request byte for byte, then a tampered and a stale copy.
        first = next(r for r in results["delivered"] if r["status"] == "delivered")
        raw, headers = base64.b64decode(first["body"]), first["headers"]
        replay = httpx.post(hook, content=raw, headers=headers)
        tampered = httpx.post(hook, content=raw.replace(b'"outcome":"', b'"outcome":"X'), headers=headers)
        old = str(int(time.time()) - 301)
        stale_sig = "sha256=" + hmac.new(SECRET.encode(), old.encode() + b"." + raw, hashlib.sha256).hexdigest()
        stale = httpx.post(hook, content=raw, headers=dict(headers, **{"X-Voice-Time": old,
                                                                       "X-Voice-Signature": stale_sig}))
        results["attacks"] = {k: [r.status_code, r.text] for k, r in
                              (("replay", replay), ("tampered", tampered), ("stale", stale))}
        # Overlapping deliveries (the reviewer's race): A's write takes 3 s, B starts 1 s later and takes 6 s.
        template = next(json.loads(base64.b64decode(q["body"])) for q in results["delivered"]
                        if json.loads(base64.b64decode(q["body"]))["action"] == "email")
        def send(ident, outcome, out):
            body = json.dumps(dict(template, action_id=ident, outcome=outcome), separators=(",", ":")).encode()
            ts = str(int(time.time()))
            sig = "sha256=" + hmac.new(SECRET.encode(), ts.encode() + b"." + body, hashlib.sha256).hexdigest()
            res = httpx.post(hook, content=body, timeout=30, headers={
                "Content-Type": "application/json", "Idempotency-Key": ident, "X-Voice-Time": ts,
                "X-Voice-Signature": sig})
            out.append([ident, res.status_code, res.text])
        def together(*jobs, gap=0.0):
            out, threads = [], []
            for job in jobs:
                threads.append(threading.Thread(target=send, args=(*job, out)))
                threads[-1].start()
                time.sleep(gap)
            for t in threads:
                t.join()
            return sorted(out)
        race = {"first": together(("raceA", "Slow3000"), ("raceB", "Slow6000"), gap=1.0)}
        race["retry"] = together(("raceA", "Slow3000")) + together(("raceB", "Slow6000"))
        race["same_id"] = together(("raceC", "Slow2000"), ("raceC", "Slow2000"), gap=0.2)
        race["same_id_retry"] = together(("raceC", "Slow2000"))
        results["race"] = race
        # A write slower than the app's 6 s timeout: the app gives up and retries; the retry must not write again.
        slow_call = add_call("slow_live", add_call.asha, "Booked", "English", True)
        (stub / "slow").write_text("7000")
        slow_first = deliver(space, hook)
        (stub / "slow").rename(WORK / "slow.used")  # no rm: the flag file is moved aside
        time.sleep(9)  # let the in-flight writes finish and mark themselves done
        with core.tx() as db:
            db.execute("UPDATE jobs SET due=0 WHERE space=? AND status='failed' AND call=?", (space, slow_call))
        results["slow"] = {"call": slow_call, "first": slow_first, "retry": deliver(space, hook)}
        # A destination failure: the app gets an error status, retries, and the retry is accepted.
        client_call = add_call("failure_live", add_call.asha, "Booked", "English", True)
        (stub / "fail").write_text("1")
        failing = deliver(space, hook)
        (stub / "fail").rename(WORK / "fail.used")  # no rm: the flag file is moved aside
        with core.tx() as db:
            db.execute("UPDATE jobs SET due=0 WHERE space=? AND status='failed' AND call=?", (space, client_call))
        retried = deliver(space, hook)
        results["failure"] = {"call": client_call, "first": failing, "retry": retried}
        results["stub"] = [json.loads(line) for line in (stub / "out.jsonl").read_text().splitlines()]
        results["n8n_version"] = docker("exec", CONTAINER, "n8n", "--version", check=False).stdout.strip()
        results["claims"] = docker(*psql, "-tA", "-c", "SELECT count(*), count(done_at), sum(attempts) FROM voice_deliveries").stdout.strip()
    finally:
        for name in (CONTAINER, DATABASE):
            docker("rm", "-f", name, check=False)
        docker("network", "rm", NETWORK, check=False)
        shutil.move(str(WORK), str(Path.home() / ".trash-claude" / WORK.name))
    check(results)


def check(r):
    """What the container run must show. Prints one line per check; raises on the first failure."""
    body = lambda req: json.loads(base64.b64decode(req["body"]))
    def ok(name, cond):
        if not cond:
            print(json.dumps(r), file=sys.stderr)
            raise SystemExit("FAILED - " + name)
        print("ok -", name)
    print("n8n", r["n8n_version"], "| runners:", os.getenv("N8N_RUNNERS_ENABLED") or "default")
    sent = r["delivered"]
    ok("14 jobs sent; 12 accepted with their own action id", len(sent) == 14 and all(
        q["status"] == "delivered" and q["response"] == [200, json.dumps({"accepted": body(q)["action_id"]},
                                                                          separators=(",", ":"))]
        for q in sent if body(q)["action"] != "whatsapp"))
    ok("whatsapp (no workflow) answered 422, so the app keeps it failed", all(
        q["status"] == "failed" and q["response"][0] == 422 for q in sent if body(q)["action"] == "whatsapp"))
    stub, first = r["stub"], body(next(q for q in sent if q["status"] == "delivered"))
    ok("replay of an accepted request: same acknowledgement, no second write",
       r["attacks"]["replay"][0] == 200 and first["action_id"] in r["attacks"]["replay"][1]
       and sum(s["action_id"] == first["action_id"] for s in stub) == 1)
    ok("tampered body and stale timestamp answered 401",
       [r["attacks"]["tampered"][0], r["attacks"]["stale"][0]] == [401, 401])
    ok("practice payloads reached only the Sheets node (its tab expression sends them to Practice)",
       {s["node"] for s in stub if s["practice"]} == {"Append row"}
       and sum(s["practice"] for s in stub) == 4)
    ok("calendar events only for Booked", {s["outcome"] for s in stub if s["node"] == "Create event"} == {"Booked"}
       and not any(s["node"] == "Create event" and s["call_id"] == r["calls"]["callback_live"] for s in stub))
    ok("the phone number reached only the HubSpot nodes",
       {s["node"] for s in stub if s["phone"]} == {"Upsert contact", "Add note"})
    upserts = [s["contact"]["inputs"][0] for s in stub if s["node"] == "Upsert contact"]
    ok("HubSpot upsert by voice_reference, phone only for the opted-in lead", upserts and all(
        u["idProperty"] == "voice_reference" and u["id"] == "DA-001" and u["properties"]["phone"] == PHONE
        for u in upserts))
    count = lambda ident: sum(s["action_id"] == ident for s in stub)
    race = r["race"]
    ok("overlapping A (3 s) and B (6 s, finishing last): both 200, retries 200, exactly one write each",
       [q[1] for q in race["first"] + race["retry"]] == [200] * 4 and [count("raceA"), count("raceB")] == [1, 1])
    ok("the same id twice at once: one 200 and one 409, then 200 on retry, exactly one write",
       sorted(q[1] for q in race["same_id"]) == [200, 409] and race["same_id_retry"][0][1] == 200
       and count("raceC") == 1)
    slow = r["slow"]
    writes_per_node = Counter((s["action_id"], s["node"]) for s in stub)  # the CRM write is two nodes
    slow_ids = [body(q)["action_id"] for q in slow["first"] if body(q)["action"] != "whatsapp"]
    ok("writes slower than the app's 6 s timeout: app retries are delivered with no second write",
       len(slow_ids) == 4 and all(q["status"] == "failed" for q in slow["first"])
       and sorted(body(q)["action_id"] for q in slow["retry"] if q["status"] == "delivered") == sorted(slow_ids)
       and {i for i, _ in writes_per_node} >= set(slow_ids)
       and all(n == 1 for (i, _), n in writes_per_node.items() if i in slow_ids))
    f = r["failure"]
    ok("a failed destination write answered 502 and the app retried it to delivered",
       all(q["status"] == "failed" for q in f["first"])
       and {q["response"][0] for q in f["first"] if body(q)["action"] != "whatsapp"} == {502}
       and sorted(body(q)["action"] for q in f["retry"] if q["status"] == "delivered")
       == ["calendar", "crm", "email", "sheets"])


if __name__ == "__main__":
    {"capture": capture, "e2e": e2e}[sys.argv[1] if len(sys.argv) > 1 else "capture"]()
