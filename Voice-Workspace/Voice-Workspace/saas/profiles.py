"""Agent profiles for the Control Plane (W1, ARCHITECTURE-R4.md): the prompt, voices, models, tools, hand-off and
limits it fetches at every call start. Owners edit a draft and publish it to live; every publish is kept as a
numbered revision that can be rolled back to. The staff number never goes in a profile: it stays in
agent_transfers and goes only in the intent's transfer."""
import json
import re
from typing import Annotated, Literal

from fastapi import APIRouter, Request
from pydantic import Field, StringConstraints

import solutions
from core import PREFIX, Input, Label, Language, audit, member, now, once, one, record, require, rows, tx

router = APIRouter()
SCHEMA = "voice.profile/1"
SLOTS = ("business", "language", "lead_name", "lead_reference", "programme", "call_script", "last_calls_summary")
SLOT = re.compile(r"\{\{(.*?)\}\}")
VOICE = "sarvam:bulbul-v2:anushka"
LIMITS = {"max_seconds": 480, "wrap_up_seconds": 40, "silence_seconds": 7, "no_voice_seconds": 12, "reply_tokens": 160}
Ident = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9:._-]{0,63}$")]
Line = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
Slot = Literal[SLOTS]


class Prompt(Input):
    static: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=8000)]
    dynamic: Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)] = ""


class Models(Input):
    stt: Ident
    llm: list[Ident] = Field(min_length=1, max_length=3)  # primary first, then hot backups
    tts: Ident
    cache: bool = True


class Tools(Input):
    next_batches: bool = True
    search_knowledge: bool = True
    save_lead_details: bool = True
    reserve_seat: Literal[False] = False  # off until the owner approves payments for seats
    send_whatsapp_details: bool = True
    schedule_callback: bool = True
    transfer_to_human: bool = True
    note_unanswered: bool = True
    opt_out: bool = True
    data_deletion_request: bool = True
    machine_answered: bool = True
    end_call: Literal[True] = True  # a call must always be able to end


class Handoff(Input):
    enabled: bool
    hours: solutions.Hours  # IST
    announce: bool = True


class Limits(Input):
    max_seconds: int = Field(ge=60, le=900)
    wrap_up_seconds: int = Field(ge=10, le=120)
    silence_seconds: int = Field(ge=3, le=30)
    no_voice_seconds: int = Field(ge=5, le=30)
    reply_tokens: int = Field(ge=40, le=400)


class Profile(Input):
    languages: list[Language] = Field(min_length=1, max_length=20)
    greeting: dict[Language, Line] = Field(min_length=1, max_length=20)
    prompt: Prompt
    voices: dict[Language, list[Ident]] = Field(min_length=1, max_length=20)
    models: Models
    tools: Tools = Tools()
    handoff: Handoff
    limits: Limits
    facts: list[Line] = Field(default=[], max_length=20)
    outcomes: list[Label] = Field(min_length=1, max_length=20)


class Draft(Input):
    profile: Profile
    revision: int = Field(ge=1)  # the draft revision this edit starts from


class Publish(Input):
    revision: int = Field(ge=1)  # the draft revision being published


class Preview(Input):
    slots: dict[Slot, Annotated[str, StringConstraints(max_length=300)]] = {}
    prompt: Prompt | None = None  # unsaved edits; none previews the saved draft


def check(db, space, profile):
    """Rules that span fields or need the workspace: slots, languages and outcomes from its catalog."""
    p = profile
    solution = solutions.resolve(db, space)
    for kind, names, known in (("language", p.languages, solution["languages"]),
                               ("outcome", p.outcomes, solution["outcomes"])):
        require(len(set(names)) == len(names), f"Each {kind} once", 422)
        require(not (bad := [n for n in names if n not in known]), f"Unsupported {kind}: {', '.join(bad[:3])}", 422)
    require(p.languages[0] in p.greeting, "Add the greeting in " + p.languages[0], 422)
    require(set(p.greeting) <= set(p.languages), "Greetings only for the profile's languages", 422)
    require(set(p.voices) == set(p.languages) and all(p.voices.values()), "Choose a voice for every language", 422)
    require(all(len(v) <= 5 for v in p.voices.values()), "At most 5 voices per language", 422)
    used = SLOT.findall(p.prompt.static + p.prompt.dynamic)
    require(not (bad := [s for s in used if s not in SLOTS]),
            "Unknown slot {{%s}}. Use only: %s" % (bad and bad[0], ", ".join(SLOTS)), 422)
    require(p.limits.wrap_up_seconds < p.limits.max_seconds, "The wrap-up warning must come before the call limit", 422)


def seed(db, space, agent, actor):
    """The agent's draft, made from its existing config the first time it is needed."""
    found = db.execute("SELECT * FROM agent_profiles WHERE space=? AND agent=? AND stage='draft'", (space, agent)).fetchone()
    if found:
        return dict(found)
    config = json.loads(record(db, "agents", space, agent)["config"])
    solution, ws = solutions.resolve(db, space), one(db, "SELECT name FROM spaces WHERE id=?", space)
    languages = solution["languages"][:20]
    transfer = db.execute("SELECT * FROM agent_transfers WHERE space=? AND agent=?", (space, agent)).fetchone()
    hours = ({"start": transfer["hours_start"], "end": transfer["hours_end"]}
             if transfer and transfer["hours_start"] is not None else solution["calling_hours"])
    llm = ["gemini:flash-lite", "openai:gpt-mini"]
    facts = [f"{e['question']} {e['answer']}" for e in config.get("knowledge", [])]
    profile = Profile.model_validate({
        "languages": languages, "greeting": {languages[0]: config["greeting"]},
        "prompt": {"static": f"You are {config['name']}, the AI voice assistant for {ws['name']}. Keep replies short, "
                             "ask one question at a time and use only the facts you are given. When you do not know, "
                             f"say: {config['answer']}",
                   "dynamic": "The caller is {{lead_name}} (reference {{lead_reference}}). {{last_calls_summary}}"},
        "voices": {lang: [VOICE] for lang in languages},
        "models": {"stt": "sarvam:saarika-v2", "llm": llm[::-1] if config.get("model") == "OpenAI" else llm,
                   "tts": "sarvam", "cache": True},
        "handoff": {"enabled": transfer is not None, "hours": hours, "announce": bool(transfer["announce"]) if transfer else True},
        "limits": LIMITS, "facts": [f for f in facts if len(f) <= 300][:20],
        "outcomes": list(solution["outcomes"])[:20]})
    row = {"space": space, "agent": agent, "stage": "draft", "revision": 1, "profile": profile.model_dump_json(),
           "actor": actor, "updated": now()}
    db.execute("INSERT INTO agent_profiles VALUES(:space,:agent,:stage,:revision,:profile,:actor,:updated)", row)
    return row


def export(db, space, agent, stage):
    """The profile JSON the Control Plane fetches, or None if that stage does not exist."""
    row = db.execute("SELECT * FROM agent_profiles WHERE space=? AND agent=? AND stage=?", (space, agent, stage)).fetchone()
    return row and {"schema": SCHEMA, "agent": agent, "stage": stage, "revision": row["revision"],
                    "updated": row["updated"], **json.loads(row["profile"])}


def enabled_tools(db, space, agent):
    """Tools switched on in the LIVE profile; empty if the agent has none."""
    live = export(db, space, agent, "live")
    return {name for name, on in live["tools"].items() if on} if live else set()


def go_live(db, space, agent, actor, profile, source=None):
    """Make `profile` (JSON) the next live revision and keep it in the history."""
    revision = one(db, "SELECT COALESCE(MAX(revision),0)+1 n FROM profile_revisions WHERE space=? AND agent=?",
                   space, agent)["n"]
    db.execute("INSERT INTO profile_revisions VALUES(?,?,?,?,?,?,?)", (space, agent, revision, profile, actor, source, now()))
    db.execute("INSERT OR REPLACE INTO agent_profiles VALUES(?,?,'live',?,?,?,?)",
               (space, agent, revision, profile, actor, now()))
    return {"revision": revision}


def stage_view(row):
    return row and {"revision": row["revision"], "profile": json.loads(row["profile"]), "actor": row["actor"],
                    "updated": row["updated"]}


@router.get(PREFIX+"/agents/{agent}/profile")
def show(request: Request, space: str, agent: str):
    with tx() as db:  # the first open seeds the draft
        user = member(db, request, space)
        draft = seed(db, space, agent, user["id"])
        live = db.execute("SELECT * FROM agent_profiles WHERE space=? AND agent=? AND stage='live'", (space, agent)).fetchone()
        return {"draft": stage_view(draft), "live": stage_view(live), "slots": SLOTS}


@router.put(PREFIX+"/agents/{agent}/profile/draft")
def save(request: Request, space: str, agent: str, data: Draft):
    with tx() as db:
        user = member(db, request, space, True)
        seed(db, space, agent, user["id"])
        check(db, space, data.profile)
        changed = db.execute("""UPDATE agent_profiles SET profile=?,revision=revision+1,actor=?,updated=?
                             WHERE space=? AND agent=? AND stage='draft' AND revision=?""",
                             (data.profile.model_dump_json(), user["id"], now(), space, agent, data.revision))
        require(changed.rowcount, "Draft changed. Refresh before editing.", 409)
        audit(db, space, user["id"], "profile.draft_saved", agent)
        return {"revision": data.revision + 1}


@router.post(PREFIX+"/agents/{agent}/profile/publish")
def publish(request: Request, space: str, agent: str, data: Publish):
    with tx() as db:
        user = member(db, request, space, True)

        def run():
            draft = seed(db, space, agent, user["id"])
            require(draft["revision"] == data.revision, "Draft changed. Refresh before publishing.", 409)
            check(db, space, Profile.model_validate_json(draft["profile"]))  # the catalog may have changed since
            result = go_live(db, space, agent, user["id"], draft["profile"])
            audit(db, space, user["id"], "profile.published", agent)
            return result

        return once(db, request, space, user["id"], "profile/publish/" + agent, data.model_dump(), run)


@router.get(PREFIX+"/agents/{agent}/profile/revisions")
def revisions(request: Request, space: str, agent: str):
    with tx(False) as db:
        member(db, request, space)
        record(db, "agents", space, agent)
        return rows(db, """SELECT r.revision,r.source,r.published,u.name actor FROM profile_revisions r
                        LEFT JOIN users u ON u.id=r.actor WHERE r.space=? AND r.agent=?
                        ORDER BY r.revision DESC LIMIT 50""", space, agent)


@router.post(PREFIX+"/agents/{agent}/profile/rollback/{revision}")
def rollback(request: Request, space: str, agent: str, revision: int):
    with tx() as db:
        user = member(db, request, space, True)

        def run():
            old = one(db, "SELECT profile FROM profile_revisions WHERE space=? AND agent=? AND revision=?",
                      space, agent, revision)
            result = go_live(db, space, agent, user["id"], old["profile"], revision)
            audit(db, space, user["id"], "profile.rolled_back", agent)
            return result

        return once(db, request, space, user["id"], "profile/rollback/" + agent, {"revision": revision}, run)


@router.post(PREFIX+"/agents/{agent}/profile/preview")
def preview(request: Request, space: str, agent: str, data: Preview):
    """The prompt with sample slot values filled in: plain text replacement, no AI. Unfilled slots stay visible."""
    with tx(False) as db:
        member(db, request, space)
        record(db, "agents", space, agent)
        found = db.execute("SELECT profile FROM agent_profiles WHERE space=? AND agent=? AND stage='draft'",
                           (space, agent)).fetchone()
        require(data.prompt or found, "Open the profile first")
        prompt = data.prompt or Profile.model_validate_json(found["profile"]).prompt
        used = SLOT.findall(prompt.static + prompt.dynamic)
        require(all(s in SLOTS for s in used), "Unknown slot in the prompt", 422)
        fill = lambda text: SLOT.sub(lambda m: data.slots.get(m[1], m[0]), text)
        return {"static": fill(prompt.static), "dynamic": fill(prompt.dynamic)}
