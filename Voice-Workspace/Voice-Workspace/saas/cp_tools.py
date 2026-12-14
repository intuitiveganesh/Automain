"""Control Plane bridge (W3): the agent profile the Control Plane fetches at call start, and the tool gateway it
calls during a call. Contract: ARCHITECTURE-R4.md and CONTROL_PLANE.md.

Both endpoints are signed like the events (live.verify), answer 404 while live calling is off, and only ever reach
the bound workspace VOICE_CP_SPACE: the payload cannot name a workspace. Calling rules stay in code here; nothing
an AI says decides them. Never log the secret, phone numbers, caller details or caller questions.
"""
import json
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import Field, StringConstraints, ValidationError

import guard
import live
import profiles
import solutions
import sources
from core import Input, do_not_contact, now, record, require, rows, tx, uid

router = APIRouter()
COUNSELLOR = "A counsellor will confirm that."
Short = Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]
Tool = Literal["next_batches", "search_knowledge", "save_lead_details", "reserve_seat", "send_whatsapp_details",
               "schedule_callback", "transfer_to_human", "note_unanswered", "opt_out", "data_deletion_request",
               "machine_answered", "end_call"]


class ToolCall(Input):
    id: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,100}$")]
    version: Literal[1]
    tenant: Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9_-]{1,64}$")]
    call_id: Annotated[str, StringConstraints(pattern="^" + live.REMOTE + "$")]
    agent: Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9_-]{1,64}$")]
    intent_id: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{24}$")] | None = None
    number: Annotated[str, StringConstraints(pattern=r"^\+[1-9][0-9]{7,14}$")]
    tool: Tool
    args: dict

    @property
    def direction(self):
        """For live.caller's note on a new lead: a call the app placed always carries its intent."""
        return "inbound"


class NoArgs(Input):
    pass


class Search(Input):
    query: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]


class Details(Input):
    profession: Short | None = None
    experience: Short | None = None
    goal: Short | None = None
    interest: Short | None = None
    notes: Short | None = None


class Callback(Input):
    at: int = Field(ge=1, le=4102444800)
    who: Literal["ai", "human"]


class Question(Input):
    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]


class OptOut(Input):
    scope: Literal["voice", "all"] = "voice"


class End(Input):
    outcome: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)] | None = None


ARGS = {"search_knowledge": Search, "save_lead_details": Details, "schedule_callback": Callback,
        "note_unanswered": Question, "opt_out": OptOut, "end_call": End}


def ok(**result):
    return {"ok": True, "result": result}


def refuse(say):
    return {"ok": False, "say": say}


@router.get("/api/control-plane/agents/{agent}/profile")
def profile(request: Request, agent: str):
    """The agent's profile for the Control Plane. Signed over "GET " + path + "?" + query, with an empty body."""
    space, (_, secret, _, _) = live.bound()
    live.verify(request, secret, ("GET " + request.url.path + "?" + request.url.query).encode())
    params = request.query_params.multi_items()
    require(len(params) == 1 and params[0][0] == "stage" and params[0][1] in ("live", "draft"), "Invalid input", 422)
    stage = params[0][1]
    with tx(False) as db:
        require(db.execute("SELECT 1 FROM agents WHERE space=? AND id=?", (space, agent)).fetchone(), "Unknown agent")
        found = profiles.export(db, space, agent, stage)
    require(found is not None, "No profile at that stage")
    return found


@router.post("/api/control-plane/tools")
async def tools(request: Request):
    space, (_, secret, tenant, _) = live.bound()
    raw = await live.signed_body(request, secret, 32768)
    try:
        call = ToolCall.model_validate_json(raw)
        args = ARGS.get(call.tool, NoArgs).model_validate(call.args) if call.tool != "reserve_seat" else None
    except ValidationError:
        raise HTTPException(422, "Malformed tool call") from None
    require(call.tenant == tenant, "Tenant does not match this workspace", 403)
    with tx() as db:
        # Stored in the same transaction as the tool's effect, so a failed tool call can be sent again.
        done = db.execute("SELECT result FROM cp_tool_calls WHERE space=? AND id=?", (space, call.id)).fetchone()
        if done:
            return json.loads(done["result"])
        require(db.execute("SELECT 1 FROM agents WHERE space=? AND id=?", (space, call.agent)).fetchone(),
                "Unknown agent", 422)
        require(call.tool == "end_call" or call.tool in profiles.enabled_tools(db, space, call.agent),
                "Tool not enabled for this agent", 403)
        contact = lead(db, space, call)
        result = HANDLERS[call.tool](db, space, call, contact, args)
        db.execute("INSERT INTO cp_tool_calls VALUES(?,?,?,?,?,?)",
                   (space, call.id, call.call_id, call.tool, json.dumps(result), now()))
        return result


def lead(db, space, call):
    """The intent's lead when the call has one, else the lead with this number (created with no opt-in)."""
    if not call.intent_id:
        return live.caller(db, space, call)
    found = rows(db, """SELECT a.lead,a.remote,c.agent FROM live_audience a JOIN campaigns c ON c.space=a.space
                        AND c.id=a.campaign WHERE a.space=? AND a.intent=?""", space, call.intent_id)
    require(found and found[0]["agent"] == call.agent, "Unknown campaign intent", 422)
    require(found[0]["remote"] in (None, call.call_id), "Intent belongs to another call", 409)
    return record(db, "leads", space, found[0]["lead"])


def workspace_hours(db, space):
    return solutions.hours_override() or solutions.resolve(db, space)["calling_hours"]


def within(at, hours):
    """The first moment at or after `at` inside the IST hours {start, end}."""
    local = at + 19800
    midnight, hour = local - local % 86400, (local // 3600) % 24
    if hour < hours["start"]:
        local = midnight + hours["start"] * 3600
    elif hour >= hours["end"]:
        local = midnight + 86400 + hours["start"] * 3600
    return local - 19800


def add_callback(db, space, call, contact, at, who):
    db.execute("INSERT INTO callbacks VALUES(?,?,?,?,?,?,?,?)",
               (space, uid(), contact["id"], call.agent, call.call_id, at, who, now()))


def next_batches(db, space, call, contact, args):
    found = profiles.export(db, space, call.agent, "live")
    return ok(facts=found["facts"] if found else [])


def search_knowledge(db, space, call, contact, args):
    found = sources.search(db, space, call.agent, args.query)
    return ok(found=True, results=found) if found else ok(found=False, say=COUNSELLOR)


def save_lead_details(db, space, call, contact, args):
    given = args.model_dump(exclude_none=True)
    fields = ("profession", "experience", "goal", "interest", "notes")
    # Only the fields given change; the rest keep what an earlier call saved.
    db.execute("""INSERT INTO lead_details VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(space,lead) DO UPDATE SET
                  profession=coalesce(excluded.profession,profession),experience=coalesce(excluded.experience,experience),
                  goal=coalesce(excluded.goal,goal),interest=coalesce(excluded.interest,interest),
                  notes=coalesce(excluded.notes,notes),updated=excluded.updated""",
               (space, contact["id"], *(given.get(f) for f in fields), now()))
    return ok(saved=sorted(given))


def reserve_seat(db, space, call, contact, args):
    # Off until the owner approves payments for seats.
    return refuse("A counsellor will help you reserve a seat.")


def send_whatsapp_details(db, space, call, contact, args):
    if not contact["whatsapp"] or do_not_contact(db, space, contact["id"]):
        return refuse("A counsellor will share the details with you.")
    if db.execute("SELECT 1 FROM whatsapp_details WHERE space=? AND call_id=?", (space, call.call_id)).fetchone():
        return ok(marked=True, duplicate=True)
    db.execute("INSERT INTO whatsapp_details VALUES(?,?,?,?)", (space, call.call_id, contact["id"], now()))
    return ok(marked=True)


def schedule_callback(db, space, call, contact, args):
    at = within(max(args.at, now()), workspace_hours(db, space))
    add_callback(db, space, call, contact, at, args.who)
    return ok(at=at, who=args.who)


def transfer_to_human(db, space, call, contact, args):
    handover, moment = live.transfer(db, space, call.agent), now()
    if handover and within(moment, handover["hours"]) == moment:
        return ok(available=True)
    at = within(moment, handover["hours"] if handover else workspace_hours(db, space))
    add_callback(db, space, call, contact, at, "human")
    return ok(available=False, callback_at=at)


def note_unanswered(db, space, call, contact, args):
    db.execute("INSERT INTO knowledge_gaps VALUES(?,?,?,?,?,?)",
               (space, uid(), call.agent, call.call_id, args.question, now()))
    return ok(noted=True)


def opt_out(db, space, call, contact, args):
    guard.opt_out(db, space, contact["id"], args.scope, live.ACTOR)
    return ok(opted_out=args.scope)


def data_deletion_request(db, space, call, contact, args):
    guard.deletion_request(db, space, contact["id"], "call")
    return ok(recorded=True)


def acknowledge(db, space, call, contact, args):
    return ok(acknowledged=True)


HANDLERS = {"next_batches": next_batches, "search_knowledge": search_knowledge, "save_lead_details": save_lead_details,
            "reserve_seat": reserve_seat, "send_whatsapp_details": send_whatsapp_details,
            "schedule_callback": schedule_callback, "transfer_to_human": transfer_to_human,
            "note_unanswered": note_unanswered, "opt_out": opt_out, "data_deletion_request": data_deletion_request,
            "machine_answered": acknowledge, "end_call": acknowledge}


def callbacks(db, space):
    """Callbacks from the last day on, soonest first, for the inbox."""
    return rows(db, """SELECT b.id,b.lead,l.name lead_name,l.reference,b.at,b.who FROM callbacks b
                       JOIN leads l ON l.space=b.space AND l.id=b.lead WHERE b.space=? AND b.at>=?
                       ORDER BY b.at,b.rowid LIMIT 50""", space, now() - 86400)


def gaps(db, space):
    """Questions the agents could not answer, newest first, for the owner."""
    return rows(db, "SELECT id,agent,question,created FROM knowledge_gaps WHERE space=? ORDER BY created DESC,rowid DESC "
                    "LIMIT 100", space)
