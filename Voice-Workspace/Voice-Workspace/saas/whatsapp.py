"""Live WhatsApp through Meta's WhatsApp Cloud API, for jobs that message rules queue.

Off unless VOICE_WHATSAPP=meta and every VOICE_WA_ setting is present (connectors.whatsapp_config). Meta has no
idempotency key, so a send that times out or gets an unclear reply goes to review and is never retried
automatically. Only the status webhook marks a message delivered or read. Nothing here logs tokens, full phone
numbers or message text.
"""
import argparse
import hashlib
import hmac
import json
import re
import signal
import threading
import time
import unicodedata
from typing import Literal

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import PlainTextResponse

import connectors
from core import PREFIX, Input, audit, member, now, once, phone, record, require, rows, tx, uid

router = APIRouter()
WEBHOOK = "/api/whatsapp/webhook"
STOP = {"stop", "unsubscribe", "बंद", "थांबवा"}  # trimmed and case-folded inbound text that opts the contact out
RANK = {"review": 0, "sent": 1, "delivered": 2, "read": 3}  # status events only move a job forward
MESSAGE_ID = re.compile(r"[A-Za-z0-9.+/=_-]{1,200}")
REVIEW = "No clear reply from Meta. Check WhatsApp Manager before sending again."
RESENT = "The owner checked WhatsApp Manager and allowed one more send."
MARKED = "The owner checked WhatsApp Manager and marked it sent."


class Resolution(Input):
    resolution: Literal["sent", "resend"]


def bound(space):
    cfg = connectors.whatsapp_config()
    if not cfg or cfg["space"] != space:
        raise ValueError("Live WhatsApp is not configured for this workspace")
    return cfg


def note(db, space, job, reason, message=None):
    """Keep the last send's Meta message ID (to match status events) or why it did not go out."""
    db.execute("""INSERT INTO wa_sends VALUES(?,?,?,?,?) ON CONFLICT(space,job) DO UPDATE
                  SET message=excluded.message,reason=excluded.reason,at=excluded.at""",
               (space, job, message, reason, now()))


def review(db, space, job, reason=REVIEW):
    db.execute("UPDATE jobs SET status='review',attempts=attempts+1,lease=NULL WHERE space=? AND id=?", (space, job))
    note(db, space, job, reason)
    audit(db, space, "worker", "whatsapp.review", job)
    return "review"


def failed(db, space, job, reason):
    note(db, space, job["id"], reason)
    return connectors.finish(db, space, job, False)


def prepare(db, space, job):
    """The template payload for this job, or the reason it cannot be sent."""
    number = phone(db, space, record(db, "calls", space, job["call"])["lead"])
    if not number:
        return None, "No phone number on the lead"
    found = db.execute("""SELECT t.name,t.language,t.params,v.vals FROM job_messages m
                          JOIN wa_templates t ON t.space=m.space AND t.rule=m.rule
                          JOIN wa_values v ON v.space=m.space AND v.job=m.job WHERE m.space=? AND m.job=?""",
                       (space, job["id"])).fetchone()
    if not found:
        return None, "The message rule has no WhatsApp template"
    values = json.loads(found["vals"])
    # Meta rejects empty parameters and line breaks inside them.
    params = [" ".join(values[p].split()) for p in json.loads(found["params"])]
    empty = [p for p, v in zip(json.loads(found["params"]), params) if not v]
    if empty:
        return None, "Placeholder {" + empty[0] + "} is empty for this call"
    template = {"name": found["name"], "language": {"code": found["language"]}}
    if params:
        template["components"] = [{"type": "body", "parameters": [{"type": "text", "text": v} for v in params]}]
    return {"messaging_product": "whatsapp", "recipient_type": "individual", "to": number.lstrip("+"),
            "type": "template", "template": template}, None


def run_whatsapp(space):
    """Send at most one due WhatsApp job. No transaction spans the HTTP call."""
    cfg = bound(space)
    lease = uid()
    with tx() as db:
        # A send whose lease ran out may have reached Meta. Only a person can tell, so it is never resent.
        for stuck in rows(db, """SELECT id FROM jobs WHERE space=? AND action='whatsapp' AND status='sending'
                                 AND due<=?""", space, now()):
            review(db, space, stuck["id"])
        pending = rows(db, """SELECT * FROM jobs WHERE space=? AND action='whatsapp' AND status IN ('queued','failed')
                              AND due<=? ORDER BY due,rowid LIMIT 1""", space, now())
        if not pending:
            return "idle"
        job = pending[0]
        if not connectors.permitted(db, space, job):
            return connectors.suppress(db, space, job["id"])
        payload, reason = prepare(db, space, job)
        if reason:
            return failed(db, space, job, reason)
        db.execute("UPDATE jobs SET status='sending',lease=?,due=? WHERE space=? AND id=?",
                   (lease, now()+90, space, job["id"]))
    message, reason = None, REVIEW
    try:
        res = httpx.post(f"{cfg['api']}/{cfg['phone_id']}/messages", json=payload, timeout=10, trust_env=False,
                         follow_redirects=False, headers={"Authorization": "Bearer " + cfg["token"]})
    except httpx.ConnectError:  # no connection was made, so nothing reached Meta
        outcome, reason = "failed", "Could not connect to Meta"
    except httpx.HTTPError:  # timeouts included: Meta may have accepted it
        outcome = "review"
    else:
        outcome = "review"
        if res.is_success:
            try:
                message = res.json()["messages"][0]["id"]
                if isinstance(message, str) and MESSAGE_ID.fullmatch(message):
                    outcome, reason = "sent", None
                else:
                    message = None
            except (ValueError, KeyError, IndexError, TypeError):
                pass
        elif 400 <= res.status_code < 500:
            try:
                code = res.json()["error"]["code"]
            except (ValueError, KeyError, TypeError):
                code = None
            outcome = "failed"
            reason = f"Meta rejected the message (HTTP {res.status_code}" + (
                f", error {code})" if isinstance(code, int) else ")")
    with tx() as db:
        current = record(db, "jobs", space, job["id"])
        if current["lease"] != lease or current["status"] != "sending":
            if message:  # keep the link so status events can still settle it
                note(db, space, job["id"], REVIEW, message)
            return "lost lease"
        if outcome == "failed":
            return failed(db, space, current, reason)
        if outcome == "review":
            return review(db, space, job["id"])
        db.execute("UPDATE jobs SET status='sent',lease=NULL WHERE space=? AND id=?", (space, job["id"]))
        note(db, space, job["id"], None, message)
        audit(db, space, "worker", "whatsapp.sent", job["id"])
        return "sent"


def status(db, space, event):
    """Apply a sent, delivered, read or failed event to the bound workspace's job that sent this message."""
    found = db.execute("""SELECT j.* FROM wa_sends w JOIN jobs j ON j.space=w.space AND j.id=w.job
                          WHERE w.space=? AND w.message=?""", (space, str(event["id"]))).fetchone()
    new = event["status"]
    if not found or found["status"] not in RANK:
        return
    job = dict(found)
    if new in RANK and RANK[new] > RANK[job["status"]]:
        db.execute("UPDATE jobs SET status=?,lease=NULL WHERE space=? AND id=?", (new, space, job["id"]))
        audit(db, space, "whatsapp", "whatsapp." + new, job["id"])
    elif new == "failed" and job["status"] in ("review", "sent"):
        codes = [e.get("code") for e in event.get("errors") or [] if isinstance(e, dict)]
        code = codes[0] if codes and isinstance(codes[0], int) else None
        failed(db, space, job, "WhatsApp could not deliver it" + (f" (error {code})" if code else ""))


def inbound(db, space, message):
    """Count an inbound message once. A stop word from a known lead's number sets do not contact."""
    ident, sender = message["id"], message["from"]
    require(isinstance(ident, str) and MESSAGE_ID.fullmatch(ident), "Malformed notification", 400)
    if not db.execute("INSERT OR IGNORE INTO wa_inbound VALUES(?,?,?)", (space, ident, now())).rowcount:
        return  # Meta redelivers events
    kind = message.get("type")
    text = (message.get("text") or {}).get("body") if kind == "text" else (
        (message.get("button") or {}).get("text") if kind == "button" else None)
    if not (isinstance(text, str) and isinstance(sender, str) and re.fullmatch(r"[0-9]{8,15}", sender)
            and unicodedata.normalize("NFC", text).strip().casefold() in STOP):
        return
    for lead in rows(db, "SELECT lead FROM lead_phones WHERE space=? AND phone=?", space, "+" + sender):
        # The contact's own STOP replaces a flag staff set, so only an owner can clear it (business.lead).
        if db.execute("""INSERT INTO do_not_contact VALUES(?,?,NULL,?) ON CONFLICT(space,lead) DO UPDATE
                         SET actor=NULL,at=excluded.at WHERE actor IS NOT NULL""", (space, lead["lead"], now())).rowcount:
            # Bump the version so an editor opened before the STOP cannot save over it.
            db.execute("UPDATE leads SET version=version+1,updated=? WHERE space=? AND id=?", (now(), space, lead["lead"]))
            audit(db, space, "whatsapp", "lead.do_not_contact", lead["lead"])


@router.post(PREFIX+"/jobs/{ident}/review")
def resolve(request: Request, space: str, ident: str, data: Resolution):
    """Owner settles a WhatsApp job in review after checking WhatsApp Manager: sent, or back to the queue for one
    more send by the sender. Nothing is sent from here. Repeating the same resolution changes nothing."""
    with tx() as db:
        actor = member(db, request, space, True)["id"]

        def apply():
            job = record(db, "jobs", space, ident)
            require(job["action"] == "whatsapp", "Not a WhatsApp job", 409)
            done = ("sent", "delivered", "read") if data.resolution == "sent" else ("queued",)
            if job["status"] in done:
                return {"status": job["status"]}
            require(job["status"] == "review", "Only a WhatsApp job in review can be resolved", 409)
            if data.resolution == "sent":
                db.execute("UPDATE jobs SET status='sent',lease=NULL WHERE space=? AND id=?", (space, ident))
                # Keep any Meta message ID so later status events still move the job forward.
                db.execute("UPDATE wa_sends SET reason=? WHERE space=? AND job=?", (MARKED, space, ident))
                audit(db, space, actor, "whatsapp.marked_sent", ident)
                return {"status": "sent"}
            db.execute("UPDATE jobs SET status='queued',lease=NULL,due=? WHERE space=? AND id=?", (now(), space, ident))
            note(db, space, ident, RESENT)
            audit(db, space, actor, "whatsapp.resend_allowed", ident)
            return {"status": "queued"}

        return once(db, request, space, actor, "wareview/" + ident, data.model_dump(), apply)


@router.get(WEBHOOK)
def verify(request: Request):
    """Meta's subscription check: echo the challenge only for the configured verify token."""
    cfg = connectors.whatsapp_config()
    require(cfg, "Disabled", 404)
    query = request.query_params
    token = query.get("hub.verify_token", "").encode()
    require(query.get("hub.mode") == "subscribe" and hmac.compare_digest(token, cfg["verify"].encode()),
            "Verification failed", 403)
    challenge = query.get("hub.challenge", "")
    require(re.fullmatch(r"[A-Za-z0-9_-]{1,128}", challenge), "Invalid challenge", 400)
    return PlainTextResponse(challenge)


@router.post(WEBHOOK)
async def events(request: Request):
    cfg = connectors.whatsapp_config()
    require(cfg, "Disabled", 404)
    raw = bytearray()
    async for chunk in request.stream():
        require(len(raw)+len(chunk) <= 262144, "Payload too large", 413)
        raw.extend(chunk)
    expected = "sha256=" + hmac.new(cfg["app_secret"].encode(), raw, hashlib.sha256).hexdigest()
    signature = request.headers.get("X-Hub-Signature-256", "")
    require(hmac.compare_digest(expected.encode(), signature.encode()), "Invalid signature", 401)
    try:
        values = [c["value"] for e in json.loads(raw)["entry"] for c in e["changes"] if c["field"] == "messages"]
        with tx() as db:
            for value in values:
                if value.get("metadata", {}).get("phone_number_id") != cfg["phone_id"]:
                    continue  # another number on the same Meta app
                for event in value.get("statuses") or []:
                    status(db, cfg["space"], event)
                for message in value.get("messages") or []:
                    inbound(db, cfg["space"], message)
    except (KeyError, TypeError, ValueError, AttributeError):
        raise HTTPException(400, "Malformed notification") from None
    return {"received": True}


def loop(space, every):
    """Run run_whatsapp every `every` seconds, at most one job per tick, until SIGINT or SIGTERM. Logs only the
    result of each tick that did something: no message text, numbers or tokens. Returns at once if the adapter is
    off for this workspace."""
    try:
        bound(space)
    except ValueError as exc:
        log(str(exc) + ". Nothing to send; stopping.")
        return
    stop = threading.Event()
    previous = {sig: signal.signal(sig, lambda *_: stop.set()) for sig in (signal.SIGINT, signal.SIGTERM)}
    log(f"Sending due WhatsApp jobs every {every} s. Stop with Ctrl-C or SIGTERM.")
    try:
        while not stop.is_set():
            try:
                result = run_whatsapp(space)
            except ValueError as exc:
                try:  # stop only if the binding really changed; any other ValueError is an error like the rest
                    bound(space)
                except ValueError:
                    log(str(exc) + "; stopping.")
                    return
                result = "error " + type(exc).__name__
            except Exception as exc:  # e.g. the database is busy: try again next tick, log only the kind
                result = "error " + type(exc).__name__
            if result != "idle":
                log(result)
            stop.wait(every)
        log("Stopped.")
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def log(line):
    print(time.strftime("%Y-%m-%dT%H:%M:%S%z"), line, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Send due WhatsApp jobs through Meta's Cloud API")
    parser.add_argument("space")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--send-once", action="store_true", help="send at most one due job and exit")
    mode.add_argument("--loop", action="store_true", help="keep sending, at most one job per tick")
    def seconds(value):
        if not value.isdigit() or not 5 <= int(value) <= 3600:
            raise argparse.ArgumentTypeError("use whole seconds from 5 to 3600")
        return int(value)
    parser.add_argument("--every", type=seconds, default=20, metavar="SECONDS",
                        help="seconds between ticks with --loop, 5 to 3600 (default 20)")
    args = parser.parse_args()
    if args.loop:
        loop(args.space, args.every)
    else:
        print(run_whatsapp(args.space))
