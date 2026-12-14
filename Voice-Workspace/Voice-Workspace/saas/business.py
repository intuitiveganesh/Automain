"""Workspace business operations. Practice calls use the same accounting transaction as campaigns."""
import json
from typing import Literal

from fastapi import APIRouter, Request
from pydantic import Field

import billing
from core import (CATALOG, PREFIX, Input, Language, Note, Text, audit, member, now, once,
                  one, record, require, rows, tx, uid)

router = APIRouter()
DURATION = 91
Outcome = Literal["Callback", "Booked", "Answered", "Escalated"]


class Agent(Input):
    name: Text
    provider: Literal["LiveKit", "Bolna", "OmniDimension"]
    model: Literal["Gemini", "OpenAI"]
    active: bool
    greeting: str = Field(min_length=1, max_length=300)
    answer: str = Field(min_length=1, max_length=800)
    version: int = 0


class Lead(Input):
    name: Text
    reference: Text
    note: Note = ""
    voice: bool = False
    whatsapp: bool = False
    evidence: Note = ""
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


class Campaign(Input):
    name: Text
    agent: Text
    language: Language
    leads: list[Text] = Field(min_length=1, max_length=100)


@router.get(PREFIX)
def snapshot(request: Request, space: str):
    with tx(False) as db:
        user = member(db, request, space)
        owner = user["role"] == "owner"
        ws = one(db, "SELECT * FROM spaces WHERE id=?", space)
        ws["actions"] = json.loads(ws["actions"])
        ws["held"] = bool(db.execute("SELECT 1 FROM holds WHERE space=?", (space,)).fetchone())
        agents = rows(db, "SELECT * FROM agents WHERE space=? ORDER BY rowid DESC", space)
        for agent in agents:
            agent.update(json.loads(agent.pop("config")))
        data = {
            "workspace": ws, "agents": agents, "role": user["role"],
            "members": rows(db, "SELECT id,name,role FROM team JOIN users ON team.user=users.id WHERE space=?", space),
            "balance": billing.funds(db, space),
            "leads": rows(db, "SELECT * FROM leads WHERE space=? ORDER BY updated DESC,rowid DESC", space),
            "tasks": rows(db, "SELECT * FROM tasks WHERE space=? ORDER BY closed,due", space),
            "calls": rows(db, """SELECT id,lead,agent,revision,campaign,language,outcome,seconds,created,
                              json_extract(snapshot,'$.name') agent_name FROM calls WHERE space=? ORDER BY rowid DESC""", space),
        }
        if owner:
            data.update(
                catalog=CATALOG,
                campaigns=rows(db, """SELECT c.*,count(*) total,sum(a.state='queued') pending,
                               sum(a.state='done') done,sum(a.state='excluded') excluded FROM campaigns c
                               JOIN audience a ON c.id=a.campaign AND c.space=a.space WHERE c.space=?
                               GROUP BY c.id ORDER BY c.created DESC""", space),
                jobs=rows(db, "SELECT id,call,action,status,attempts,due FROM jobs WHERE space=? ORDER BY rowid DESC", space),
                orders=rows(db, "SELECT * FROM orders WHERE space=? ORDER BY rowid DESC", space),
                ledger=rows(db, "SELECT * FROM ledger WHERE space=? ORDER BY rowid DESC LIMIT 100", space),
                audit=rows(db, "SELECT * FROM audit WHERE space=? ORDER BY rowid DESC LIMIT 50", space),
            )
        return data


@router.post(PREFIX+"/agents")
@router.put(PREFIX+"/agents/{ident}")
def agent(request: Request, space: str, data: Agent, ident: str = ""):
    require((request.method == "POST") == (not ident), "Invalid agent path", 400)
    with tx() as db:
        user = member(db, request, space, True)
        config = data.model_dump_json(exclude={"version"})
        if ident:
            changed = db.execute("""UPDATE agents SET config=?,version=version+1
                                 WHERE space=? AND id=? AND version=?""", (config, space, ident, data.version))
            require(changed.rowcount, "Agent changed. Refresh before editing.", 409)
        else:
            ident = uid()
            db.execute("INSERT INTO agents VALUES(?,?,1,?)", (space, ident, config))
        audit(db, space, user["id"], "agent.saved", ident)
        return {"id": ident}


@router.post(PREFIX+"/leads")
@router.put(PREFIX+"/leads/{ident}")
def lead(request: Request, space: str, data: Lead, ident: str = ""):
    require((request.method == "POST") == (not ident), "Invalid lead path", 400)
    with tx() as db:
        user = member(db, request, space)
        previous = record(db, "leads", space, ident) if ident else {}
        changed = any(previous.get(k) != getattr(data, k) for k in ("voice", "whatsapp", "reference"))
        if changed and (data.voice or data.whatsapp):
            require(data.evidence.strip(), "Record the opt-in source and date", 422)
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
        if changed:
            db.execute("INSERT INTO consent VALUES(?,?,?,?,?,?,?)",
                       (space, ident, data.voice, data.whatsapp, data.evidence, user["id"], now()))
        audit(db, space, user["id"], "lead.saved", ident)
        return {"id": ident}


@router.put(PREFIX+"/tasks/{ident}")
def task(request: Request, space: str, ident: str, data: Task):
    with tx() as db:
        user = member(db, request, space)
        one(db, "SELECT user FROM team WHERE space=? AND user=?", space, data.owner)
        updated = db.execute("""UPDATE tasks SET note=?,owner=?,closed=?,due=?,version=version+1
                             WHERE space=? AND id=? AND version=?""",
                             (data.note, data.owner, data.closed, data.due, space, ident, data.version))
        require(updated.rowcount, "Task changed. Refresh before editing.", 409)
        audit(db, space, user["id"], "task.saved", ident)
        return {"id": ident}


PROMPTS = {
    "English": ["Please call me later.", "I would like a visit.", "What are your hours?", "Can I speak to someone?"],
    "Hindi": ["बाद में फोन करेंगे?", "मुझे मिलने का समय चाहिए।", "समय क्या है?", "किसी से बात करनी है।"],
    "Marathi": ["मला नंतर फोन कराल का?", "मला भेट ठरवायची आहे.", "वेळ काय आहे?", "प्रतिनिधीशी बोलायचे आहे."],
}
NEXT = {"Callback":"Return the call", "Booked":"Confirm visit", "Answered":"", "Escalated":"Human handoff"}


def simulate(db, space, actor, data, campaign=None):
    ws = one(db, "SELECT * FROM spaces WHERE id=?", space)
    require(not ws["paused"] and not db.execute("SELECT 1 FROM holds WHERE space=?", (space,)).fetchone(),
            "Workspace paused", 409)
    a = record(db, "agents", space, data.agent)
    config = json.loads(a["config"])
    contact = record(db, "leads", space, data.lead)
    if campaign:
        require(config["active"] and contact["voice"], "Campaign needs an active agent and opt-in", 403)
    ident = uid()
    billing.debit(db, space, ident, DURATION)
    next_task = NEXT[data.outcome]
    transcript = [config["greeting"], PROMPTS[data.language][list(NEXT).index(data.outcome)],
                  "Our team will follow up." if next_task else config["answer"]]
    db.execute("INSERT INTO calls VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
               (space, ident, data.lead, data.agent, a["version"], a["config"], campaign,
                data.language, data.outcome, json.dumps(transcript), DURATION, now()))
    if next_task:
        db.execute("INSERT INTO tasks(space,id,call,owner,note,due) VALUES(?,?,?,?,?,?)",
                   (space, uid(), ident, actor, next_task, now() + (0 if data.outcome == "Escalated" else 3600)))
    for action in json.loads(ws["actions"]):
        if action != "whatsapp" or contact["whatsapp"]:
            db.execute("INSERT INTO jobs(space,id,call,action,due) VALUES(?,?,?,?,?)",
                       (space, uid(), ident, action, now()))
    audit(db, space, actor, "practice.completed", ident)
    return {"id": ident}


@router.post(PREFIX+"/calls")
def test_call(request: Request, space: str, data: Call):
    with tx() as db:
        actor = member(db, request, space)["id"]
        return once(db, request, space, actor, "practice", data.model_dump(),
                    lambda: simulate(db, space, actor, data))


@router.get(PREFIX+"/calls/{ident}")
def call_detail(request: Request, space: str, ident: str):
    with tx(False) as db:
        member(db, request, space)
        result = record(db, "calls", space, ident)
        links = rows(db, "SELECT state,checked FROM simulation_links WHERE space=? AND call_id=?", space, ident)
        result["simulation"] = links[0] if links else None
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
            db.execute("INSERT INTO campaigns VALUES(?,?,?,?,?,'draft',?)",
                       (space, ident, data.name, data.agent, data.language, now()))
            for lead_id in set(data.leads):
                contact = record(db, "leads", space, lead_id)
                require(contact["voice"], "Contact without consent", 403)
                db.execute("INSERT INTO audience(space,campaign,lead) VALUES(?,?,?)", (space, ident, lead_id))
            audit(db, space, actor, "campaign.created", ident)
            return {"id": ident}

        return once(db, request, space, actor, "draft", data.model_dump(), create)


@router.post(PREFIX+"/campaigns/{ident}/{action}")
def advance(request: Request, space: str, ident: str, action: Literal["run", "pause", "cancel"]):
    with tx() as db:
        actor = member(db, request, space, True)["id"]

        def run():
            c = record(db, "campaigns", space, ident)
            require(c["status"] not in ("done", "cancelled"), "Campaign closed", 409)
            status = {"pause":"paused", "cancel":"cancelled", "run":"running"}[action]
            if action == "run":
                audience = rows(db, """SELECT a.lead,l.voice FROM audience a JOIN leads l
                                  ON l.space=a.space AND l.id=a.lead WHERE a.space=? AND campaign=?
                                  AND state='queued' ORDER BY a.rowid LIMIT 11""", space, ident)
                for person in audience[:10]:
                    if person["voice"]:
                        simulate(db, space, actor, Call(lead=person["lead"], agent=c["agent"],
                                 language=c["language"], outcome="Callback"), ident)
                    db.execute("UPDATE audience SET state=? WHERE space=? AND campaign=? AND lead=?",
                               ("done" if person["voice"] else "excluded", space, ident, person["lead"]))
                if len(audience) <= 10:
                    status = "done"
            db.execute("UPDATE campaigns SET status=? WHERE space=? AND id=?", (status, space, ident))
            audit(db, space, actor, "campaign."+status, ident)
            return {"id": ident, "status": status}

        return once(db, request, space, actor, "campaign/"+ident, {"action":action}, run)

