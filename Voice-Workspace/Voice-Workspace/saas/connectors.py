"""Opt-in sandbox bridges. No phone number, live dispatch or credentials in client data."""
import argparse
import hashlib
import hmac
import json
import os
import re
from datetime import datetime
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, Request

import automation
from core import (PREFIX, Input, audit, do_not_contact, member, now, one, phone, record, require, rows, tx, uid)

router = APIRouter()


class Delivery(Input):
    success: bool


def permitted(db, space, job):
    ws = one(db, "SELECT * FROM spaces WHERE id=?", space)
    call = record(db, "calls", space, job["call"])
    contact = record(db, "leads", space, call["lead"])
    if db.execute("SELECT 1 FROM holds WHERE space=?", (space,)).fetchone():
        return False
    enabled = not ws["paused"] and job["action"] in json.loads(ws["actions"])
    whatsapp_ok = contact["whatsapp"] and not do_not_contact(db, space, contact["id"])
    return (enabled and (job["action"] != "whatsapp" or whatsapp_ok)
            and automation.rule_active(db, space, job["id"]))


def finish(db, space, job, success):
    attempts = job["attempts"]+1
    status = "delivered" if success else ("dead" if attempts >= 5 else "failed")
    delay = [60, 300, 1200, 3600, 0][min(attempts, 5)-1]  # review sends also count attempts, so they can pass 5
    db.execute("""UPDATE jobs SET status=?,attempts=?,lease=NULL,due=? WHERE space=? AND id=?""",
               (status, attempts, now()+delay, space, job["id"]))
    audit(db, space, "worker", "action."+status, job["id"])
    return status


def note(db, space, job, reason, message=None):
    """Keep the last send's Meta message ID (to match status events) or why it did not go out."""
    db.execute("""INSERT INTO wa_sends VALUES(?,?,?,?,?) ON CONFLICT(space,job) DO UPDATE
                  SET message=excluded.message,reason=excluded.reason,at=excluded.at""",
               (space, job, message, reason, now()))


def failed(db, space, job, reason):
    note(db, space, job["id"], reason)
    return finish(db, space, job, False)


def suppress(db, space, ident):
    db.execute("UPDATE jobs SET status='suppressed',lease=NULL WHERE space=? AND id=?", (space, ident))
    audit(db, space, "worker", "action.suppressed", ident)
    return "suppressed"


@router.post(PREFIX+"/jobs/{ident}/practice")
def practice(request: Request, space: str, ident: str, data: Delivery):
    with tx() as db:
        member(db, request, space, True)
        job = record(db, "jobs", space, ident)
        require(job["action"] != "whatsapp" or not whatsapp_live(space), "Live WhatsApp sends this job", 409)
        if job["status"] not in ("queued", "failed"):
            return {"status":job["status"]}
        if not permitted(db, space, job):
            return {"status": suppress(db, space, ident)}
        if reason := automation.link_reason(db, space, ident):
            return {"status": failed(db, space, job, reason)}
        return {"status": finish(db, space, job, data.success)}


def config(prefix, space):
    if os.getenv(prefix+"_SPACE") != space:
        raise ValueError("Bridge is not bound to this workspace")
    endpoint = os.environ[prefix+"_URL"].rstrip("/")
    secret = os.environ[prefix+"_SECRET"]
    target = urlsplit(endpoint)
    if target.scheme != "https" or not target.hostname or target.username or target.query or target.fragment or len(secret)<16:
        raise ValueError("Provide a fixed HTTPS endpoint and a service secret")
    return endpoint, secret


def whatsapp_config():
    """Live WhatsApp settings (Meta Cloud API), or None. Anything missing or unsafe keeps practice delivery."""
    env = {k: os.getenv("VOICE_WA_"+k.upper(), "") for k in ("space", "token", "phone_id", "app_secret", "verify")}
    api = os.getenv("VOICE_WA_API", "https://graph.facebook.com/v21.0").rstrip("/")
    target = urlsplit(api)
    if (os.getenv("VOICE_WHATSAPP") != "meta" or not all(env.values()) or not re.fullmatch(r"[0-9]{1,32}", env["phone_id"])
            or len(env["app_secret"]) < 16 or len(env["verify"]) < 16 or target.scheme != "https"
            or not target.hostname or target.username or target.query or target.fragment):
        return None
    return dict(env, api=api)


def whatsapp_live(space):
    cfg = whatsapp_config()
    return bool(cfg and cfg["space"] == space)


def run_job(space):
    """One due action per invocation. Receiver must deduplicate action_id across retries."""
    url, secret = config("VOICE_N8N", space)
    lease = uid()
    with tx() as db:
        # With live WhatsApp on, its jobs go only to Meta (whatsapp.py), never to the staging receiver.
        pending = rows(db, """SELECT * FROM jobs WHERE space=? AND status IN ('queued','failed','sending')
                              AND due<=? AND NOT (action='whatsapp' AND ?) ORDER BY due,rowid LIMIT 1""",
                       space, now(), whatsapp_live(space))
        if not pending:
            return "idle"
        job = pending[0]
        if not permitted(db, space, job):
            return suppress(db, space, job["id"])
        if reason := automation.link_reason(db, space, job["id"]):
            return failed(db, space, job, reason)
        call = record(db, "calls", space, job["call"])
        live = db.execute("SELECT 1 FROM live_calls WHERE space=? AND call_id=?", (space, call["id"])).fetchone()
        contact = record(db, "leads", space, call["lead"])
        task = db.execute("SELECT note,due FROM tasks WHERE space=? AND call=?", (space, call["id"])).fetchone()
        ist = lambda stamp: datetime.fromtimestamp(stamp, automation.IST).isoformat()
        # Version 2 adds what Sheets, CRM, Calendar and email need. This is personal data (README).
        payload = {"event":"call.completed", "version":2, "practice":not live, "workspace_id":space,
                   "call_id":call["id"], "lead_id":call["lead"], "outcome":call["outcome"],
                   "action_id":job["id"], "action":job["action"],
                   "workspace_name":one(db, "SELECT name FROM spaces WHERE id=?", space)["name"],
                   "lead_name":contact["name"], "lead_reference":contact["reference"],
                   "language":call["language"], "agent_name":json.loads(call["snapshot"])["name"],
                   "call_at":ist(call["created"]), "call_seconds":call["seconds"],
                   "next_step":task["note"] if task else "", "next_due":ist(task["due"]) if task else None}
        # The phone number goes only to the CRM, and only for a lead who opted in to calls and did not opt out.
        number = phone(db, space, contact["id"])
        if job["action"] == "crm" and number and contact["voice"] and not do_not_contact(db, space, contact["id"]):
            payload["phone"] = number
        body = automation.message(db, space, job["id"])
        if body is not None:
            payload["message"] = body
        db.execute("UPDATE jobs SET status='sending',lease=?,due=? WHERE space=? AND id=?",
                   (lease, now()+90, space, job["id"]))
    raw = json.dumps(payload, separators=(",", ":")).encode()
    ts = str(now())
    signature = hmac.new(secret.encode(), ts.encode()+b"."+raw, hashlib.sha256).hexdigest()
    try:
        res = httpx.post(url, content=raw, timeout=6, trust_env=False, follow_redirects=False,
                         headers={"Content-Type":"application/json", "Idempotency-Key":job["id"],
                                  "X-Voice-Time":ts, "X-Voice-Signature":"sha256="+signature})
        success = res.is_success and res.json() == {"accepted": job["id"]}
    except (ValueError, httpx.HTTPError):
        success = False
    with tx() as db:
        current = record(db, "jobs", space, job["id"])
        if current["lease"] != lease:
            return "lost lease"
        return finish(db, space, current, success)


def cp_settings(space):
    """Control Plane root, key, tenant and profile bound to this workspace. ValueError or KeyError otherwise."""
    url, secret = config("VOICE_CP", space)
    tenant = os.environ["VOICE_CP_TENANT"]
    profile = os.getenv("VOICE_CP_PROFILE", "assistant@draft")
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}@draft", profile):
        raise ValueError("Use a sandbox draft profile")
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", tenant):
        raise ValueError("Invalid sandbox tenant")
    return url, secret, tenant, profile


def control_plane(space, call_id):
    """Exercise the separate Control Plane's outbound sim contract for a recorded practice call."""
    url, secret, tenant, profile = cp_settings(space)
    with tx(False) as db:
        require(not db.execute("SELECT 1 FROM holds WHERE space=?", (space,)).fetchone(), "Paused", 409)
        call = record(db, "calls", space, call_id)
        require(not one(db, "SELECT paused FROM spaces WHERE id=?", space)["paused"], "Paused", 409)
        require(json.loads(call["snapshot"])["provider"] == "LiveKit", "Unsupported practice profile", 409)
        links = rows(db, "SELECT tenant,remote FROM simulation_links WHERE space=? AND call_id=?", space, call_id)
    # First run creates a simulator intent. Subsequent invocations only poll its specific call.
    options = {"headers": {"Authorization": "Bearer "+secret}, "timeout": 8,
               "follow_redirects": False, "trust_env": False}
    if links:
        if links[0]["tenant"] != tenant:
            raise ValueError("Workspace mapping changed")
        res = httpx.get(url+"/v1/calls/"+links[0]["remote"], **options)
    else:
        intent = {"tenant":tenant, "direction":"outbound", "channel":"sim", "to":"", "test":True,
                  "owner_approved":False, "reason":"test", "profile":profile,
                  "idempotency_key":f"voice:{space}:{call_id}"}
        res = httpx.post(url+"/v1/calls", json=intent, **options)
    result = res.raise_for_status().json()
    remote = result.get("call_id", "")
    state = result.get("state", "")
    if (result.get("tenant_id") != tenant or result.get("test") is not True
            or result.get("channel") != "sim" or not re.fullmatch(r"c_[a-zA-Z0-9_-]{1,96}", remote)
            or not re.fullmatch(r"[a-zA-Z0-9_.-]{1,48}", state)
            or (links and links[0]["remote"] != remote)):
        raise ValueError("Control Plane response did not match the sandbox")
    with tx() as db:
        changed = db.execute("""INSERT INTO simulation_links VALUES(?,?,?,?,?,?)
                       ON CONFLICT(space,call_id) DO UPDATE SET state=excluded.state,checked=excluded.checked
                       WHERE remote=excluded.remote AND tenant=excluded.tenant""",
                       (space, call_id, tenant, remote, state, now()))
        require(changed.rowcount == 1, "Simulator mapping conflict", 409)
        audit(db, space, "operator", "cp.sim", call_id+"/"+remote)
    return {"call_id":remote, "state":state}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Manually exercise a staging connector")
    parser.add_argument("space")
    commands = parser.add_mutually_exclusive_group(required=True)
    commands.add_argument("--n8n-once", action="store_true")
    commands.add_argument("--cp-sim", metavar="PRACTICE_CALL_ID")
    args = parser.parse_args()
    print(run_job(args.space) if args.n8n_once else control_plane(args.space, args.cp_sim))

