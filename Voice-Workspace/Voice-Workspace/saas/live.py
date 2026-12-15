"""Live voice through the existing Control Plane (pilot). Off unless VOICE_LIVE_CALLS=1 and the Control Plane
bridge (VOICE_CP_*) is bound to the workspace. Contract: CONTROL_PLANE.md (proposed; confirm before live use).

Inbound: POST /api/control-plane/events, signed like the n8n delivery. The workspace comes only from the
binding, never from the payload. Outbound: a campaign run posts one intent per eligible lead. No database
transaction spans an HTTP call, and an unclear dispatch result goes to review and is never retried automatically.
Never log the secret, the full phone number or the transcript.
"""
import hashlib
import hmac
import json
import os
import re
from datetime import datetime
from typing import Annotated, Literal

import httpx
from fastapi import APIRouter, HTTPException, Request
from pydantic import Field, StringConstraints, ValidationError, model_validator

import billing
import business
import connectors
import ops
import profiles
import guard
import solutions
from automation import IST
from core import PREFIX, Input, audit, do_not_contact, member, now, once, one, phone, record, require, rows, tx, uid

router = APIRouter()
ACTOR = "control-plane"
# The follow-up when a live call was handed to staff in person: lighter than the outcome's Human handoff.
TRANSFERRED = "Note the outcome of the transferred call"
MINUTE = 60  # each call in flight needs at least this much balance before another intent is sent
WINDOW = 300  # seconds of clock difference accepted on a signed event
REMOTE = r"c_[a-zA-Z0-9_-]{1,96}"
PROFILE = r"[a-zA-Z0-9_-]{1,64}@(draft|live)"  # an intent's profile: the sandbox draft or an agent's live profile
# Audience rows a completion may still close: in flight, unclear after dispatch, or unreached.
OPEN_TO_COMPLETION = ("dialing", "review", "unreached")
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]


class Line(Input):
    speaker: Literal["agent", "caller"]
    text: Annotated[str, StringConstraints(max_length=2000)]


class Transferred(Input):
    """What a warm transfer did. `seconds` is the staff leg; the caller leg's `seconds` stays the billed time."""
    attempted: bool
    connected: bool
    seconds: int = Field(ge=0, le=86400)

    @model_validator(mode="after")
    def consistent(self):
        if self.connected and not self.attempted:
            raise ValueError("a transfer that connected was attempted")
        return self


Count = Annotated[int, Field(ge=0, le=10**12)]


class Usage(Input):
    """What the call used, for the cost ledger (ops.record). Counts the engine did not measure are 0."""
    stt_seconds: Count = 0
    llm_input_tokens: Count = 0
    llm_output_tokens: Count = 0
    tts_characters: Count = 0
    telephony_seconds: Count = 0
    whatsapp_utility: Count = 0
    whatsapp_marketing: Count = 0


class Recording(Input):
    key: Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9/_.-]{1,200}$")]


class Latency(Input):
    p50_ms: Count
    p95_ms: Count
    turns: Count


class Completed(Input):
    call_id: Annotated[str, StringConstraints(pattern="^"+REMOTE+"$")]
    tenant: Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9_-]{1,64}$")]
    direction: Literal["inbound", "outbound"]
    number: Annotated[str, StringConstraints(pattern=r"^\+[1-9][0-9]{7,14}$")]  # caller (inbound) or callee
    language: Name
    outcome: Name
    transcript: list[Line] = Field(max_length=500)
    seconds: int = Field(ge=1, le=86400)
    started_at: int = Field(ge=1, le=4102444800)
    intent_id: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{24}$")] | None = None
    transfer: Transferred | None = None
    usage: Usage | None = None
    recording: Recording | None = None
    latency: Latency | None = None


class Failed(Input):
    """An outbound campaign call that never connected. Nothing is recorded or billed."""
    call_id: Annotated[str, StringConstraints(pattern="^"+REMOTE+"$")]
    tenant: Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9_-]{1,64}$")]
    intent_id: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{24}$")]
    reason: Literal["no_answer", "busy", "failed", "cancelled"]


class Resolution(Input):
    resolution: Literal["called", "not_called"]


class Event(Input):
    id: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,100}$")]
    version: Literal[1]
    type: Name
    data: dict


def dial_timeout():
    """Seconds a row may stay dialing with no event before it counts as unreached. Default 1800, at least 300 so
    a full batch of intents (ten 8-second requests) is always posted before any of its rows can time out."""
    value = os.getenv("VOICE_CP_DIAL_TIMEOUT", "1800")
    if not re.fullmatch(r"[0-9]{1,6}", value) or int(value) < 300:
        raise ValueError("VOICE_CP_DIAL_TIMEOUT must be whole seconds, at least 300")
    return int(value)


def hold_max():
    """Seconds an accepted call keeps holding its minute after its local timeout, while no result has come back.
    Default 7200, so a result lost for good cannot block calling forever; at least 300."""
    value = os.getenv("VOICE_CP_HOLD_MAX", "7200")
    if not re.fullmatch(r"[0-9]{1,6}", value) or int(value) < 300:
        raise ValueError("VOICE_CP_HOLD_MAX must be whole seconds, at least 300")
    return int(value)


def held(db, space):
    """Calls holding a minute of balance: those still dialing, and those the Control Plane accepted (they have a
    remote call id) that timed out locally with no result yet, since the real call may still be running."""
    return one(db, """SELECT count(*) n FROM live_audience WHERE space=? AND (state='dialing' OR (state='unreached'
               AND reason='timeout' AND remote IS NOT NULL AND updated>?))""", space, now() - hold_max())["n"]


def enabled(space):
    if os.getenv("VOICE_LIVE_CALLS") != "1":
        return False
    try:
        connectors.cp_settings(space)
        dial_timeout()
        hold_max()
    except (KeyError, ValueError):
        return False
    return True


def bound():
    """The bound workspace and its Control Plane settings; 404 when live calling is off."""
    space = os.getenv("VOICE_CP_SPACE", "")
    require(space and enabled(space), "Disabled", 404)
    return space, connectors.cp_settings(space)


def verify(request, secret, message):
    """X-Voice-Time within the window and X-Voice-Signature = HMAC-SHA256(time + "." + message), constant time."""
    stamp = request.headers.get("X-Voice-Time", "")
    require(re.fullmatch(r"[0-9]{1,12}", stamp) and abs(now()-int(stamp)) <= WINDOW, "Stale or missing time", 401)
    expected = "sha256=" + hmac.new(secret.encode(), stamp.encode()+b"."+message, hashlib.sha256).hexdigest()
    signature = request.headers.get("X-Voice-Signature", "")
    require(hmac.compare_digest(expected.encode(), signature.encode()), "Invalid signature", 401)


async def signed_body(request, secret, limit):
    """The raw body, at most `limit` bytes (413), once its signature checks out (401)."""
    raw = bytearray()
    async for chunk in request.stream():
        require(len(raw)+len(chunk) <= limit, "Payload too large", 413)
        raw.extend(chunk)
    verify(request, secret, bytes(raw))
    return bytes(raw)


@router.post("/api/control-plane/events")
async def events(request: Request):
    space, (_, secret, tenant, _) = bound()
    raw = await signed_body(request, secret, 262144)
    try:
        event = Event.model_validate_json(raw)
        kind = {"call.completed": Completed, "call.failed": Failed}.get(event.type)
        data = kind.model_validate(event.data) if kind else None
    except ValidationError:
        raise HTTPException(422, "Malformed event") from None
    require(data is None or data.tenant == tenant, "Tenant does not match this workspace", 403)
    with tx() as db:
        # The event id is stored in the same transaction as its effect, so a failed event can be sent again.
        if db.execute("SELECT 1 FROM cp_events WHERE id=?", (event.id,)).fetchone():
            return {"received": event.id, "duplicate": True}
        db.execute("INSERT INTO cp_events VALUES(?,?,?,?)", (event.id, space, event.type, now()))
        if data is None:
            return {"received": event.id, "ignored": True}
        handler = completed if kind is Completed else unreached
        return {"received": event.id, **handler(db, space, tenant, data)}


def completed(db, space, tenant, data):
    """Record a real completed call once per remote call id, through the same path as practice calls."""
    known = db.execute("SELECT call_id FROM live_calls WHERE tenant=? AND remote=?", (tenant, data.call_id)).fetchone()
    if known:
        return {"call": known["call_id"], "duplicate": True}
    solution, reasons, intent = solutions.resolve(db, space), [], None
    if data.intent_id:
        found = rows(db, "SELECT * FROM live_audience WHERE space=? AND intent=?", space, data.intent_id)
        require(found and data.direction == "outbound", "Unknown campaign intent", 422)
        intent = found[0]
        # A late completion still counts: the call happened. Rows the owner resolved by hand have no call recorded.
        require((intent["state"] in OPEN_TO_COMPLETION or intent["reason"] == "owner_resolved")
                and intent["remote"] in (None, data.call_id), "Intent already has a call", 409)
        contact = record(db, "leads", space, intent["lead"])
        agent = record(db, "agents", space, record(db, "campaigns", space, intent["campaign"])["agent"])
    else:
        contact, agent = caller(db, space, data), default_agent(db, space)
        if data.direction == "outbound":
            reasons.append("Outbound call without a campaign intent")
    if data.language not in solution["languages"]:
        reasons.append("Language not set up for this workspace: " + data.language)
    if data.outcome not in solution["outcomes"]:
        reasons.append("Outcome not set up for this workspace: " + data.outcome)
    name = "Escalated" if reasons else data.outcome
    ident = uid()
    owner = one(db, "SELECT user FROM team WHERE space=? AND role='owner' ORDER BY rowid LIMIT 1", space)["user"]
    outcome = solution["outcomes"][name]
    if data.transfer and data.transfer.connected:  # staff already spoke to the caller: no Human handoff
        outcome = dict(outcome, next=TRANSFERRED, due=3600)
    business.record_call(db, space, ACTOR, owner, ident, agent, contact, intent and intent["campaign"],
                         data.language, name, outcome, [line.model_dump() for line in data.transcript],
                         data.seconds, (None, "; ".join(reasons)) if reasons else None, "live.completed")
    db.execute("INSERT INTO live_calls VALUES(?,?,?,?,?,?)",
               (space, ident, tenant, data.call_id, data.direction, data.started_at))
    if data.transfer:  # recorded, not billed: only the caller leg's seconds are debited below
        db.execute("INSERT INTO live_transfers VALUES(?,?,?,?,?)", (space, ident, data.transfer.attempted,
                   data.transfer.connected, data.transfer.seconds))
    # Pilot accounting rule: the call happened, so record it and debit what is there; audit the rest.
    missing = billing.debit(db, space, ident, data.seconds, partial=True)
    if missing:
        audit(db, space, ACTOR, "billing.shortfall", f"{ident}/{missing}")
    ops.record(db, space, ident, *(part and part.model_dump() for part in (data.usage, data.recording, data.latency)))
    if intent:
        db.execute("UPDATE live_audience SET state='done',remote=?,updated=? WHERE space=? AND intent=?",
                   (data.call_id, now(), space, intent["intent"]))
        db.execute("UPDATE audience SET state='done' WHERE space=? AND campaign=? AND lead=?",
                   (space, intent["campaign"], intent["lead"]))
        close(db, space, intent["campaign"])
    return {"call": ident}


def unreached(db, space, tenant, data):
    """A campaign call that did not connect: mark its row unreached with the reason. No call, no debit."""
    found = rows(db, "SELECT * FROM live_audience WHERE space=? AND intent=?", space, data.intent_id)
    require(found, "Unknown campaign intent", 422)
    intent = found[0]
    require(intent["remote"] in (None, data.call_id), "Intent already has a call", 409)
    if intent["state"] == "unreached" and intent["reason"] != "timeout":
        return {"intent": data.intent_id, "reason": intent["reason"], "duplicate": True}
    # A row that timed out locally takes the Control Plane's real reason when it arrives.
    require(intent["state"] in OPEN_TO_COMPLETION, "Intent already settled", 409)
    mark_unreached(db, space, intent, data.reason, data.call_id)
    return {"intent": data.intent_id, "reason": data.reason}


def mark_unreached(db, space, intent, reason, remote=None, at=None):
    """at: when it became unreached (the moment of the timeout); defaults to now."""
    db.execute("UPDATE live_audience SET state='unreached',reason=?,remote=coalesce(?,remote),updated=? "
               "WHERE space=? AND intent=?", (reason, remote, now() if at is None else at, space, intent["intent"]))
    db.execute("UPDATE audience SET state='unreached' WHERE space=? AND campaign=? AND lead=?",
               (space, intent["campaign"], intent["lead"]))
    audit(db, space, ACTOR, "cp.intent_unreached", intent["intent"] + "/" + reason)
    close(db, space, intent["campaign"])


def expire(db, space):
    """Rows dialing longer than the dial timeout with no event become unreached (timeout). A row the Control Plane
    accepted keeps holding its minute until a result arrives or VOICE_CP_HOLD_MAX passes (held()). Run when a
    campaign runs and when the snapshot loads."""
    for intent in rows(db, "SELECT * FROM live_audience WHERE space=? AND state='dialing' AND updated<=?",
                       space, now() - dial_timeout()):
        # Stamp the moment it timed out, not when the app noticed, so the hold limit counts from the timeout.
        mark_unreached(db, space, intent, "timeout", at=intent["updated"] + dial_timeout())


def close(db, space, campaign):
    """A running campaign with nothing queued or dialing is done."""
    if not still_open(db, space, campaign) and db.execute(
            "UPDATE campaigns SET status='done' WHERE space=? AND id=? AND status='running'", (space, campaign)).rowcount:
        audit(db, space, ACTOR, "campaign.done", campaign)


def caller(db, space, data):
    """The lead with this number in the workspace, else a new lead with that number and no opt-in."""
    found = db.execute("SELECT lead FROM lead_phones WHERE space=? AND phone=? ORDER BY updated DESC,rowid DESC",
                       (space, data.number)).fetchone()
    if found:
        return record(db, "leads", space, found["lead"])
    ident = uid()
    db.execute("""INSERT INTO leads(space,id,name,reference,voice,whatsapp,note,version,updated)
                  VALUES(?,?,?,?,0,0,?,1,?)""",
               (space, ident, "Caller ending " + data.number[-4:], "call " + data.call_id,
                "Created from a live " + data.direction + " call. No opt-in recorded.", now()))
    db.execute("INSERT INTO lead_phones VALUES(?,?,?,?)", (space, ident, data.number, now()))
    audit(db, space, ACTOR, "lead.created_from_call", ident)
    return record(db, "leads", space, ident)


def default_agent(db, space):
    """Calls outside a campaign are filed under the oldest active agent, else the oldest agent."""
    agent = db.execute("""SELECT * FROM agents WHERE space=?
                          ORDER BY json_extract(config,'$.active') DESC,rowid LIMIT 1""", (space,)).fetchone()
    require(agent, "No agent in this workspace", 409)
    return dict(agent)


def still_open(db, space, campaign):
    return db.execute("SELECT 1 FROM audience WHERE space=? AND campaign=? AND state IN ('queued','dialing')",
                      (space, campaign)).fetchone() is not None


def prepare(db, space, campaign):
    """Inside the campaign run's transaction: pick up to ten queued leads, exclude the ineligible with a reason and
    mark the rest dialing. Returns the intents to send once the transaction has committed."""
    expire(db, space)  # timed-out rows stop holding balance before this batch is funded
    ws = one(db, "SELECT * FROM spaces WHERE id=?", space)
    require(not ws["paused"] and not db.execute("SELECT 1 FROM holds WHERE space=?", (space,)).fetchone(),
            "Workspace paused", 409)
    guard.require_protected(db, space)
    agent = record(db, "agents", space, campaign["agent"])
    require(json.loads(agent["config"])["active"], "Campaign needs an active agent and opt-in", 403)
    # Every queued lead (at most 100): leads waiting for the gap between attempts do not use up the batch of ten.
    audience = rows(db, """SELECT a.lead,l.voice FROM audience a JOIN leads l ON l.space=a.space AND l.id=a.lead
                        WHERE a.space=? AND a.campaign=? AND a.state='queued' ORDER BY a.rowid""",
                    space, campaign["id"])
    balance = billing.funds(db, space)["remaining"]
    in_flight = held(db, space)
    intents, taken = [], 0
    for person in audience:
        if taken == 10:
            break
        lead, number = person["lead"], phone(db, space, person["lead"])
        reason = ("no_opt_in" if not person["voice"] else "do_not_contact" if do_not_contact(db, space, lead)
                  else "no_phone" if not number else guard.block_reason(db, space, lead, number))
        if reason == "spacing":  # stays queued for a later run
            continue
        taken += 1
        if not reason and balance < MINUTE * (in_flight + 1):
            # Nothing dialled yet: refuse the batch like a practice run. Otherwise leave the rest queued.
            require(intents, "Insufficient time or expired plan", 402)
            break
        intent = None if reason else uid()
        db.execute("INSERT INTO live_audience VALUES(?,?,?,?,?,?,NULL,?)",
                   (space, campaign["id"], lead, intent, "excluded" if reason else "dialing", reason, now()))
        db.execute("UPDATE audience SET state=? WHERE space=? AND campaign=? AND lead=?",
                   ("excluded" if reason else "dialing", space, campaign["id"], lead))
        if intent:
            in_flight += 1
            intents.append({"intent": intent, "lead": lead, "to": number})
    return intents


def transfer(db, space, agent):
    """The agent's warm transfer for an intent, only the fields the engine needs, or None. Without hours of its
    own it uses the workspace's calling hours, as campaign calls do."""
    row = db.execute("SELECT * FROM agent_transfers WHERE space=? AND agent=?", (space, agent)).fetchone()
    if not row:
        return None
    hours = ({"start": row["hours_start"], "end": row["hours_end"]} if row["hours_start"] is not None
             else solutions.hours_override() or solutions.resolve(db, space)["calling_hours"])
    return {"number": row["number"], "hours": hours, "announce": bool(row["announce"])}


def stop_reason(db, space, campaign, item):
    """Why this intent must not be dialled now, or None. Run just before each call: the batch can take a while."""
    if db.execute("SELECT 1 FROM holds WHERE space=?", (space,)).fetchone() or one(db, "SELECT paused FROM spaces WHERE id=?", space)["paused"]:
        return "paused"
    if record(db, "campaigns", space, campaign)["status"] != "running":
        return "campaign_stopped"
    if not record(db, "leads", space, item["lead"])["voice"]:
        return "no_opt_in"
    if do_not_contact(db, space, item["lead"]):
        return "do_not_contact"
    if guard.protected(db, space, item["to"]):  # listed after this batch was prepared
        return "protected"
    if phone(db, space, item["lead"]) != item["to"]:
        return "phone_changed"
    try:
        solutions.check_calling_hours(solutions.resolve(db, space), now())
    except HTTPException:
        return "outside_hours"
    return None


def recheck(space, campaign, item):
    """Short transaction before each call; it commits before the HTTP request. Excludes the lead if it must stop."""
    with tx() as db:
        reason = stop_reason(db, space, campaign, item)
        if reason and db.execute("""UPDATE live_audience SET state='excluded',reason=?,updated=? WHERE space=?
                                    AND intent=? AND state='dialing' AND remote IS NULL""",
                                 (reason, now(), space, item["intent"])).rowcount:
            db.execute("UPDATE audience SET state='excluded' WHERE space=? AND campaign=? AND lead=?",
                       (space, campaign, item["lead"]))
            audit(db, space, ACTOR, "cp.intent_stopped", item["intent"] + "/" + reason)
    return reason


def slot_values(db, space, lead):
    """The intent's per-call slots: the lead's name and reference, and the dates (IST) and outcomes of their last
    two calls. Never transcripts or anything else said on a call."""
    contact = record(db, "leads", space, lead)
    last = rows(db, "SELECT created,outcome FROM calls WHERE space=? AND lead=? ORDER BY created DESC,rowid DESC LIMIT 2",
                space, lead)
    summary = "; ".join(datetime.fromtimestamp(c["created"], IST).strftime("%d %b %Y") + " " + c["outcome"]
                        for c in last)
    return {"lead_name": contact["name"], "lead_reference": contact["reference"],
            "last_calls_summary": "Last calls: " + summary + "." if last else ""}


def send(space, campaign, intents):
    """Post each intent with no transaction open. Anything but a clear acceptance goes to review: the call may
    have been placed, so it is never sent again automatically."""
    if not intents:
        return
    url, secret, tenant, profile = connectors.cp_settings(space)
    with tx(False) as db:
        row = record(db, "campaigns", space, campaign)
        language, handover = row["language"], transfer(db, space, row["agent"])
        # The agent's published profile when it has one, else the configured sandbox draft.
        published = row["agent"] + "@live"
        if re.fullmatch(PROFILE, published) and profiles.export(db, space, row["agent"], "live") is not None:
            profile = published
        # Per-call prompt slots and the staff member's summary name the lead; nothing else about them is sent.
        slots = {item["lead"]: slot_values(db, space, item["lead"]) for item in intents}
    for item in intents:
        if reason := recheck(space, campaign, item):
            continue
        body = {"tenant": tenant, "direction": "outbound", "channel": "pstn", "to": item["to"], "test": False,
                "owner_approved": True, "reason": "campaign", "profile": profile, "language": language,
                "intent_id": item["intent"], "idempotency_key": f"voice:{space}:{campaign}:{item['lead']}",
                "slots": slots[item["lead"]]}
        if handover:
            lead = slots[item["lead"]]
            body["transfer"] = handover | {"caller": {"name": lead["lead_name"], "reference": lead["lead_reference"]}}
        try:
            res = httpx.post(url+"/v1/calls", json=body, headers={"Authorization": "Bearer "+secret},
                             timeout=8, follow_redirects=False, trust_env=False)
            result = res.raise_for_status().json()
            remote = result.get("call_id")
            if (result.get("tenant_id") != tenant or result.get("test") is not False or result.get("channel") != "pstn"
                    or not re.fullmatch(REMOTE, remote) or not re.fullmatch(r"[a-zA-Z0-9_.-]{1,48}", result.get("state"))):
                raise ValueError()
        except (httpx.HTTPError, AttributeError, ValueError, KeyError, TypeError):
            remote = None
        with tx() as db:
            where = (space, item["intent"])
            if remote:
                db.execute("""UPDATE live_audience SET remote=?,updated=? WHERE space=? AND intent=?
                              AND state='dialing' AND remote IS NULL""", (remote, now(), *where))
                audit(db, space, ACTOR, "cp.intent_accepted", item["intent"]+"/"+remote)
                continue
            if db.execute("UPDATE live_audience SET state='review',updated=? WHERE space=? AND intent=? AND state='dialing'",
                          (now(), *where)).rowcount:
                db.execute("UPDATE audience SET state='review' WHERE space=? AND campaign=? AND lead=?",
                           (space, campaign, item["lead"]))
            audit(db, space, ACTOR, "cp.intent_review", item["intent"])


@router.post(PREFIX+"/campaigns/{campaign}/review/{lead}")
def resolve(request: Request, space: str, campaign: str, lead: str, data: Resolution):
    """Owner settles a dial result under review after checking the Control Plane: called (done, no call recorded)
    or not called (excluded). Nothing is dialled again. Repeating the same resolution changes nothing."""
    with tx() as db:
        actor = member(db, request, space, True)["id"]

        def apply():
            row = one(db, "SELECT * FROM live_audience WHERE space=? AND campaign=? AND lead=?", space, campaign, lead)
            state = "done" if data.resolution == "called" else "excluded"
            if row["state"] == state and row["reason"] == "owner_resolved":
                return {"state": state}
            require(row["state"] == "review", "Only a dial result under review can be resolved", 409)
            db.execute("UPDATE live_audience SET state=?,reason='owner_resolved',updated=? WHERE space=? AND intent=?",
                       (state, now(), space, row["intent"]))
            db.execute("UPDATE audience SET state=? WHERE space=? AND campaign=? AND lead=?", (state, space, campaign, lead))
            audit(db, space, actor, "cp.review_" + data.resolution, row["intent"])
            close(db, space, campaign)
            return {"state": state}

        return once(db, request, space, actor, "review/" + campaign + "/" + lead, data.model_dump(), apply)
