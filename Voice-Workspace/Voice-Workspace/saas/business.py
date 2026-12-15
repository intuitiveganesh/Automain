"""Workspace business operations. Practice calls use the same accounting transaction as campaigns."""
import json
from typing import Annotated, Literal

from fastapi import APIRouter, Request
from pydantic import Field, StringConstraints

import automation
import billing
import connectors
import cp_tools
import guard
import knowledge
import live
import profiles
import reports
import solutions
from core import (PREFIX, Input, Label, Language, Note, Text, audit, do_not_contact, masked, member, now, once,
                  one, phone, record, require, rows, tx, uid)

router = APIRouter()
DURATION = 91
Outcome = Label


Keyword = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]


class Entry(Input):
    id: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{0,24}$")] = ""
    question: Text
    answer: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=800)]
    keywords: list[Keyword] = Field(default=[], max_length=10)


class Escalation(Input):
    keywords: list[Keyword] = Field(default=[], max_length=20)
    on_unanswered: bool = False


class Transfer(Input):
    """Warm transfer for live calls on escalation. Kept apart from the agent's config, so call snapshots never
    hold the staff number, and shown masked like lead phones."""
    # E.164 staff number. Omitted keeps the saved one; only the live adapter reads it in full.
    number: Annotated[str, StringConstraints(pattern=r"^\+[1-9][0-9]{7,14}$")] | None = None
    hours: solutions.Hours | None = None  # IST; none means the workspace's calling hours
    announce: bool = True  # the staff member hears a short summary before the caller joins


class Agent(Input):
    name: Text
    provider: Literal["LiveKit", "Bolna", "OmniDimension"]
    model: Literal["Gemini", "OpenAI"]
    active: bool
    greeting: str = Field(min_length=1, max_length=300)
    answer: str = Field(min_length=1, max_length=800)
    knowledge: list[Entry] = Field(default=[], max_length=50)
    escalation: Escalation = Escalation()
    transfer: Transfer | None = None  # omitted leaves it unchanged, null removes it
    version: int = 0


class Lead(Input):
    name: Text
    reference: Text
    note: Note = ""
    voice: bool = False
    whatsapp: bool = False
    evidence: Note = ""
    dnc: bool | None = None  # do not contact; omitted leaves it unchanged
    # E.164, e.g. +919876543210. Omitted leaves it unchanged, "" clears it. Only live adapters read the full number.
    phone: Annotated[str, StringConstraints(pattern=r"^(\+[1-9][0-9]{7,14})?$")] | None = None
    # The customer's checkout link, checked against the store's allowed hosts (automation.link_problem).
    # Omitted leaves it unchanged; "" or null clears it. Personal data: never logged or audited.
    checkout_link: Annotated[str, StringConstraints(max_length=2000)] | None = None
    version: int = 0


class Task(Input):
    owner: Text
    note: Text
    closed: bool
    due: int = Field(ge=1, le=4102444800)
    version: int


class Call(Input):
    agent: Text
    lead: Text
    language: Language
    outcome: Outcome
    # The caller's words for a practice call. Without it the call follows the scripted outcome.
    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)] | None = None


class Campaign(Input):
    name: Text
    agent: Text
    language: Language
    leads: list[Text] = Field(min_length=1, max_length=100)


@router.get(PREFIX)
def snapshot(request: Request, space: str):
    if live.enabled(space):
        with tx() as db:  # rows dialing past the timeout stop holding balance before it is shown
            member(db, request, space)
            live.expire(db, space)
    with tx(False) as db:
        user = member(db, request, space)
        owner = user["role"] == "owner"
        ws = one(db, "SELECT * FROM spaces WHERE id=?", space)
        ws["actions"] = json.loads(ws["actions"])
        ws["held"] = bool(db.execute("SELECT 1 FROM holds WHERE space=?", (space,)).fetchone())
        agents = rows(db, "SELECT * FROM agents WHERE space=? ORDER BY rowid DESC", space)
        transfers = {r["agent"]: r for r in rows(db, "SELECT * FROM agent_transfers WHERE space=?", space)}
        for agent in agents:
            agent.update(json.loads(agent.pop("config")))
            agent["transfer"] = (r := transfers.get(agent["id"])) and {
                "number": masked(r["number"]), "announce": bool(r["announce"]),
                "hours": None if r["hours_start"] is None else {"start": r["hours_start"], "end": r["hours_end"]}}
        data = {
            "workspace": ws, "agents": agents, "role": user["role"], "solution": solutions.resolve(db, space),
            "members": rows(db, "SELECT id,name,role FROM team JOIN users ON team.user=users.id WHERE space=?", space),
            "balance": billing.funds(db, space),
            "live_calls": live.enabled(space),
            "store_hosts": automation.store_hosts(db, space),  # staff see them as the checkout link hint
            "leads": [dict(l, phone=masked(l["phone"])) for l in rows(db, """WITH stopped AS (
                            SELECT DISTINCT o.phone FROM do_not_contact d JOIN lead_phones o ON o.space=d.space AND o.lead=d.lead
                            WHERE d.space=?)
                          SELECT l.*,p.phone,k.link checkout_link,(own.lead IS NOT NULL OR COALESCE(p.phone IN (SELECT phone FROM stopped), 0)) dnc,
                            CASE WHEN own.lead IS NOT NULL THEN CASE WHEN own.actor IS NULL THEN 'contact' ELSE 'staff' END
                                 WHEN p.phone IN (SELECT phone FROM stopped) THEN 'number' END dnc_by
                          FROM leads l LEFT JOIN lead_phones p ON p.space=l.space AND p.lead=l.id
                          LEFT JOIN do_not_contact own ON own.space=l.space AND own.lead=l.id
                          LEFT JOIN lead_links k ON k.space=l.space AND k.lead=l.id
                          WHERE l.space=? ORDER BY l.updated DESC,l.rowid DESC""", space, space)],
            "tasks": rows(db, "SELECT * FROM tasks WHERE space=? ORDER BY closed,due", space),
            "calls": rows(db, """SELECT id,lead,agent,revision,campaign,language,outcome,seconds,created,
                              json_extract(snapshot,'$.name') agent_name FROM calls WHERE space=? ORDER BY rowid DESC""", space),
        }
        if owner:
            data.update(
                catalog=solutions.prices(),
                campaigns=rows(db, """SELECT c.*,count(*) total,sum(a.state='queued') pending,
                               sum(a.state='done') done,sum(a.state='excluded') excluded,
                               sum(a.state='dialing') dialing,sum(a.state='review') review,
                               sum(a.state='unreached') unreached,
                               (SELECT count(*) FROM live_audience x WHERE x.space=c.space AND x.campaign=c.id
                                AND x.reason='no_phone') no_phone FROM campaigns c
                               JOIN audience a ON c.id=a.campaign AND c.space=a.space WHERE c.space=?
                               GROUP BY c.id ORDER BY c.created DESC""", space),
                # Live dial results with no clear answer, for the owner to settle after checking the Control Plane.
                live_review=rows(db, """SELECT campaign,lead,updated FROM live_audience WHERE space=? AND state='review'
                                 ORDER BY updated""", space),
                jobs=rows(db, """SELECT j.id,j.call,j.action,j.status,j.attempts,j.due,m.body message,m.rule,w.reason FROM jobs j
                          LEFT JOIN job_messages m ON m.space=j.space AND m.job=j.id
                          LEFT JOIN wa_sends w ON w.space=j.space AND w.job=j.id WHERE j.space=? ORDER BY j.rowid DESC""", space),
                rules=[dict(r, wa_params=json.loads(r["wa_params"] or "[]")) for r in rows(db, """SELECT r.*,
                       t.name wa_template,t.language wa_language,t.params wa_params FROM rules r LEFT JOIN wa_templates t
                       ON t.space=r.space AND t.rule=r.id WHERE r.space=? ORDER BY r.rowid""", space)],
                whatsapp={"live": connectors.whatsapp_live(space),
                          "inbound": one(db, "SELECT COUNT(*) n FROM wa_inbound WHERE space=?", space)["n"]},
                orders=rows(db, "SELECT * FROM orders WHERE space=? ORDER BY rowid DESC", space),
                ledger=rows(db, "SELECT * FROM ledger WHERE space=? ORDER BY rowid DESC LIMIT 100", space),
                audit=rows(db, "SELECT * FROM audit WHERE space=? ORDER BY rowid DESC LIMIT 50", space),
                knowledge_gaps=cp_tools.gaps(db, space),  # W3: questions the live agents could not answer
            )
        return data


@router.post(PREFIX+"/agents")
@router.put(PREFIX+"/agents/{ident}")
def agent(request: Request, space: str, data: Agent, ident: str = ""):
    require((request.method == "POST") == (not ident), "Invalid agent path", 400)
    with tx() as db:
        user = member(db, request, space, True)
        for entry in data.knowledge:
            entry.id = entry.id or uid()
        config = data.model_dump_json(exclude={"version", "transfer"})
        if ident:
            changed = db.execute("""UPDATE agents SET config=?,version=version+1
                                 WHERE space=? AND id=? AND version=?""", (config, space, ident, data.version))
            require(changed.rowcount, "Agent changed. Refresh before editing.", 409)
        else:
            ident = uid()
            db.execute("INSERT INTO agents VALUES(?,?,1,?)", (space, ident, config))
        if "transfer" in data.model_fields_set:
            save_transfer(db, space, user["id"], ident, data.transfer)
        profiles.seed(db, space, ident, user["id"])  # W1: a new agent starts with a draft profile; no-op once made
        audit(db, space, user["id"], "agent.saved", ident)
        return {"id": ident}


def save_transfer(db, space, actor, agent, data):
    """Set or change the agent's warm transfer, or remove it when `data` is None."""
    if data is None:
        if db.execute("DELETE FROM agent_transfers WHERE space=? AND agent=?", (space, agent)).rowcount:
            audit(db, space, actor, "agent.transfer_cleared", agent)
        return
    saved = db.execute("SELECT number FROM agent_transfers WHERE space=? AND agent=?", (space, agent)).fetchone()
    number = data.number or (saved and saved["number"])
    require(number, "Add the staff number for transfers", 422)
    db.execute("INSERT OR REPLACE INTO agent_transfers VALUES(?,?,?,?,?,?,?)",
               (space, agent, number, data.hours and data.hours.start, data.hours and data.hours.end,
                data.announce, now()))
    audit(db, space, actor, "agent.transfer_set", agent)


@router.post(PREFIX+"/leads")
@router.put(PREFIX+"/leads/{ident}")
def lead(request: Request, space: str, data: Lead, ident: str = ""):
    require((request.method == "POST") == (not ident), "Invalid lead path", 400)
    with tx() as db:
        user = member(db, request, space)
        previous = record(db, "leads", space, ident) if ident else {}
        # A new number under an opt-in is a new consent: the opt-in was given for the old number.
        renumbered = bool(data.phone) and data.phone != phone(db, space, ident) and (data.voice or data.whatsapp)
        changed = renumbered or any(previous.get(k) != getattr(data, k) for k in ("voice", "whatsapp", "reference"))
        if changed and (data.voice or data.whatsapp):
            require(data.evidence.strip(), "Record the opt-in source and date", 422)
        # A STOP the contact sent themselves (no actor) is cleared only by an owner, with evidence of renewed consent.
        stop = db.execute("SELECT actor FROM do_not_contact WHERE space=? AND lead=?", (space, ident)).fetchone()
        renewed = data.dnc is False and stop is not None and stop["actor"] is None
        # Moving or clearing the number of a contact who replied STOP would lift the block on that number.
        moved = (stop is not None and stop["actor"] is None and data.phone is not None
                 and data.phone != (phone(db, space, ident) or ""))
        if moved:
            require(user["role"] == "owner", "Only an owner can change the number of a contact who replied STOP", 403)
            require(data.evidence.strip(), "Record why the number changes for a contact who replied STOP", 422)
        if renewed:
            require(user["role"] == "owner", "Only an owner can clear the contact's own STOP reply", 403)
            require(data.evidence.strip(), "Record the contact's renewed consent: source and date", 422)
        values = (data.name, data.reference, data.voice, data.whatsapp, data.note, now())
        if ident:
            updated = db.execute("""UPDATE leads SET name=?,reference=?,voice=?,whatsapp=?,note=?,
                                 updated=?,version=version+1 WHERE space=? AND id=? AND version=?""",
                                 (*values, space, ident, data.version))
            require(updated.rowcount, "Lead changed. Refresh before editing.", 409)
        else:
            ident = uid()
            db.execute("""INSERT INTO leads(name,reference,voice,whatsapp,note,updated,space,id,version)
                          VALUES(?,?,?,?,?,?,?,?,1)""", (*values, space, ident))
        if changed or renewed or moved:  # keep the evidence for any consent-relevant change
            db.execute("INSERT INTO consent VALUES(?,?,?,?,?,?,?)",
                       (space, ident, data.voice, data.whatsapp, data.evidence, user["id"], now()))
        if data.phone is not None:
            db.execute("DELETE FROM lead_phones WHERE space=? AND lead=?", (space, ident))
            if data.phone:
                db.execute("INSERT INTO lead_phones VALUES(?,?,?,?)", (space, ident, data.phone, now()))
            audit(db, space, user["id"], "lead.phone_set" if data.phone else "lead.phone_cleared", ident)
        own = db.execute("SELECT 1 FROM do_not_contact WHERE space=? AND lead=?", (space, ident)).fetchone() is not None
        if data.dnc is not None and data.dnc != own:  # this lead's own flag; a number-level block stays put
            if data.dnc:
                db.execute("INSERT INTO do_not_contact VALUES(?,?,?,?)", (space, ident, user["id"], now()))
            else:
                db.execute("DELETE FROM do_not_contact WHERE space=? AND lead=?", (space, ident))
            audit(db, space, user["id"], "lead.do_not_contact" if data.dnc else "lead.contact_allowed", ident)
        if "checkout_link" in data.model_fields_set:
            save_link(db, space, user["id"], ident, data.checkout_link)
        audit(db, space, user["id"], "lead.saved", ident)
        return {"id": ident}


def save_link(db, space, actor, lead, link):
    """Set, change or clear the lead's checkout link. An unchanged link is not checked again here, so a change to
    the store's hosts does not block other edits; it is checked again before any message goes out."""
    saved = db.execute("SELECT link FROM lead_links WHERE space=? AND lead=?", (space, lead)).fetchone()
    if (saved and saved["link"]) == (link or None):
        return
    if not link:
        db.execute("DELETE FROM lead_links WHERE space=? AND lead=?", (space, lead))
        audit(db, space, actor, "lead.link_cleared", lead)
        return
    problem = automation.link_problem(link, automation.store_hosts(db, space))
    require(not problem, problem, 422)
    db.execute("INSERT OR REPLACE INTO lead_links VALUES(?,?,?,?)", (space, lead, link, now()))
    audit(db, space, actor, "lead.link_set", lead)


@router.put(PREFIX+"/tasks/{ident}")
def task(request: Request, space: str, ident: str, data: Task):
    with tx() as db:
        user = member(db, request, space)
        one(db, "SELECT user FROM team WHERE space=? AND user=?", space, data.owner)
        before = db.execute("SELECT closed FROM tasks WHERE space=? AND id=?", (space, ident)).fetchone()
        updated = db.execute("""UPDATE tasks SET note=?,owner=?,closed=?,due=?,version=version+1
                             WHERE space=? AND id=? AND version=?""",
                             (data.note, data.owner, data.closed, data.due, space, ident, data.version))
        require(updated.rowcount, "Task changed. Refresh before editing.", 409)
        reports.resolution(db, space, ident, bool(before["closed"]), data.closed)
        audit(db, space, user["id"], "task.saved", ident)
        return {"id": ident}


# What the agent says when it hands the caller to a person without a live transfer (practice calls never
# transfer; the voice engine says it when no transfer is tried or none connects). Keep in step with
# voice-engine/engine/agent.py. Other languages fall back to English.
HANDOFF = {"English": "A member of our team will call you back soon.",
           "Hindi": "हमारी टीम का एक सदस्य जल्द ही आपको वापस कॉल करेगा।",
           "Marathi": "आमच्या टीममधील एक सदस्य लवकरच तुम्हाला परत कॉल करेल."}


def simulate(db, space, actor, data, campaign=None):
    ws = one(db, "SELECT * FROM spaces WHERE id=?", space)
    require(not ws["paused"] and not db.execute("SELECT 1 FROM holds WHERE space=?", (space,)).fetchone(),
            "Workspace paused", 409)
    a = record(db, "agents", space, data.agent)
    config = json.loads(a["config"])
    contact = record(db, "leads", space, data.lead)
    if campaign:
        require(config["active"] and contact["voice"], "Campaign needs an active agent and opt-in", 403)
    # A saved campaign keeps its recorded language even if it was later removed from the list.
    solution = solutions.resolve(db, space) if campaign else solutions.check(db, space, "language", data.language)
    require(data.outcome in solution["outcomes"], "Unsupported outcome", 422)
    name, insight = data.outcome, None
    if data.question:
        entry = knowledge.match(config, data.question)
        reason = knowledge.escalate(config, data.question, entry)
        name = "Escalated" if reason else name
        reply = HANDOFF.get(data.language, HANDOFF["English"]) if reason else (entry or config)["answer"]
        insight = (entry["question"] if entry else None, reason)
    outcome = solution["outcomes"][name]
    ident = uid()
    billing.debit(db, space, ident, DURATION)
    if data.question:
        transcript = [config["greeting"], data.question, reply]
    else:
        transcript = [config["greeting"], solutions.prompt(solution, data.language, name),
                      "Our team will follow up." if outcome["next"] else config["answer"]]
    record_call(db, space, actor, actor, ident, a, contact, campaign, data.language, name, outcome,
                transcript, DURATION, insight, "practice.completed")
    return {"id": ident}


def record_call(db, space, actor, owner, ident, agent, contact, campaign, language, name, outcome,
                transcript, seconds, insight, event):
    """Store a finished call and what follows it: the follow-up task (assigned to owner), queued actions, the
    insight and the audit entry. Practice and live calls both use this; billing stays with the caller."""
    ws = one(db, "SELECT * FROM spaces WHERE id=?", space)
    db.execute("INSERT INTO calls VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
               (space, ident, contact["id"], agent["id"], agent["version"], agent["config"], campaign,
                language, name, json.dumps(transcript), seconds, now()))
    if insight:
        db.execute("INSERT INTO call_insights VALUES(?,?,?,?)", (space, ident, *insight))
    guard.after_call(db, space, actor, contact["id"], name, ident)  # Opted out / Data deletion: before any action queues
    next_task, due = outcome["next"], now() + outcome["due"]
    if next_task:
        db.execute("INSERT INTO tasks(space,id,call,owner,note,due) VALUES(?,?,?,?,?,?)",
                   (space, uid(), ident, owner, next_task, due))
    automation.queue(db, space, actor, ident, ws, contact, json.loads(agent["config"])["name"], name, next_task, due)
    audit(db, space, actor, event, ident)


@router.post(PREFIX+"/calls")
def test_call(request: Request, space: str, data: Call):
    with tx() as db:
        actor = member(db, request, space)["id"]
        # exclude_none keeps the replay fingerprint of calls without a question unchanged.
        return once(db, request, space, actor, "practice", data.model_dump(exclude_none=True),
                    lambda: simulate(db, space, actor, data))


@router.get(PREFIX+"/calls/{ident}")
def call_detail(request: Request, space: str, ident: str):
    with tx(False) as db:
        member(db, request, space)
        result = record(db, "calls", space, ident)
        links = rows(db, "SELECT state,checked FROM simulation_links WHERE space=? AND call_id=?", space, ident)
        result["simulation"] = links[0] if links else None
        insight = rows(db, "SELECT matched,reason FROM call_insights WHERE space=? AND call=?", space, ident)
        result["insight"] = insight[0] if insight else None
        real = rows(db, "SELECT direction,started FROM live_calls WHERE space=? AND call_id=?", space, ident)
        result["live"] = real[0] if real else None
        moved = rows(db, "SELECT attempted,connected,seconds FROM live_transfers WHERE space=? AND call_id=?", space, ident)
        result["transfer"] = moved[0] if moved else None
        for k in ("snapshot", "transcript"):
            result[k] = json.loads(result[k])
        return result


@router.post(PREFIX+"/campaigns")
def campaign(request: Request, space: str, data: Campaign):
    with tx() as db:
        actor = member(db, request, space, True)["id"]

        def create():
            ident = uid()
            record(db, "agents", space, data.agent)
            solutions.check(db, space, "language", data.language)
            db.execute("INSERT INTO campaigns VALUES(?,?,?,?,?,'draft',?)",
                       (space, ident, data.name, data.agent, data.language, now()))
            for lead_id in set(data.leads):
                contact = record(db, "leads", space, lead_id)
                require(contact["voice"], "Contact without consent", 403)
                require(not do_not_contact(db, space, lead_id), "Contact asked not to be contacted", 403)
                db.execute("INSERT INTO audience(space,campaign,lead) VALUES(?,?,?)", (space, ident, lead_id))
            audit(db, space, actor, "campaign.created", ident)
            return {"id": ident}

        return once(db, request, space, actor, "draft", data.model_dump(), create)


@router.post(PREFIX+"/campaigns/{ident}/{action}")
def advance(request: Request, space: str, ident: str, action: Literal["run", "pause", "cancel"]):
    intents = []  # live intents this request created; a replayed request sends nothing
    with tx() as db:
        actor = member(db, request, space, True)["id"]

        def run():
            c = record(db, "campaigns", space, ident)
            require(c["status"] not in ("done", "cancelled"), "Campaign closed", 409)
            status = {"pause":"paused", "cancel":"cancelled", "run":"running"}[action]
            if action == "run":
                solutions.check_calling_hours(solutions.resolve(db, space), now())
            if action == "run" and live.enabled(space):
                intents.extend(live.prepare(db, space, c))
                status = "running" if live.still_open(db, space, ident) else "done"
            elif action == "run":
                audience = rows(db, """SELECT a.lead,l.voice FROM audience a JOIN leads l
                                  ON l.space=a.space AND l.id=a.lead WHERE a.space=? AND campaign=?
                                  AND state='queued' ORDER BY a.rowid""", space, ident)
                taken = 0
                for person in audience:
                    if taken == 10:
                        break
                    person["voice"] = person["voice"] and not do_not_contact(db, space, person["lead"])
                    # Calling rules; the reason is kept like a live exclusion. 'spacing' stays queued for a later run.
                    rule = person["voice"] and guard.block_reason(db, space, person["lead"],
                                                                  phone(db, space, person["lead"]))
                    if rule == "spacing":
                        continue
                    taken += 1
                    if rule:
                        db.execute("INSERT INTO live_audience VALUES(?,?,?,NULL,'excluded',?,NULL,?)",
                                   (space, ident, person["lead"], rule, now()))
                    elif person["voice"]:
                        simulate(db, space, actor, Call(lead=person["lead"], agent=c["agent"],
                                 language=c["language"], outcome="Callback"), ident)
                    db.execute("UPDATE audience SET state=? WHERE space=? AND campaign=? AND lead=?",
                               ("done" if person["voice"] and not rule else "excluded", space, ident, person["lead"]))
                if not live.still_open(db, space, ident):
                    status = "done"
            db.execute("UPDATE campaigns SET status=? WHERE space=? AND id=?", (status, space, ident))
            audit(db, space, actor, "campaign."+status, ident)
            spacing = guard.waiting(db, space, ident) if action == "run" else 0
            return {"id": ident, "status": status} | ({"spacing": spacing} if spacing else {})

        result = once(db, request, space, actor, "campaign/"+ident, {"action":action}, run)
    live.send(space, ident, intents)  # after commit: no transaction spans the Control Plane call
    return result

