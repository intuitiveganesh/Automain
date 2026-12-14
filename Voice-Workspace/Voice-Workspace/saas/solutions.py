"""Industry solutions as data: languages, call outcomes, actions, plans, agent templates and sample leads.

solutions/default.json is the general catalog. solutions/packs/<id>.json adds an industry on top of it.
A workspace stores its pack and its own language and outcome edits; resolve() merges all three.
Actions and plans come from the default catalog only: actions need delivery code and plans carry prices.
A pack may ship message rules for those actions; a new workspace gets them paused, so nothing sends until the owner
turns them on.
"""
import json
import os
from functools import cache
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError, model_validator

from core import PREFIX, ROOT, Input, Label, Text, audit, member, require, signed_in, tx

router = APIRouter()
# Compliance outcomes (W4): calls end in them and they trigger do-not-contact or a deletion request, so they can
# never be removed. Workspaces saved before they existed gain them from the catalog in resolve().
COMPLIANCE = ("Voicemail", "Opted out", "Data deletion")
BUILT_IN = ("Callback", "Booked", "Answered", "Escalated") + COMPLIANCE
GENERIC_PROMPT = "I have a question for your team."
Ident = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9-]{0,39}$")]
Line = Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Outcome(Strict):
    next: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)]
    due: int = Field(ge=0, le=2592000)
    priority: bool = False


class Plan(Strict):
    paise: int = Field(ge=0)
    seconds: int = Field(gt=0)
    days: int = Field(gt=0)
    kind: Literal["base", "pack"]


class Template(Strict):
    id: Ident
    name: Text
    description: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] = ""
    greeting: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
    answer: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=800)]


class SampleLead(Strict):
    name: Text
    reference: Text
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=800)] = ""


class PackRule(Strict):
    """A message rule a workspace made from the pack starts with. Always paused: the model has no `active`."""
    name: Text
    outcome: Label
    action: Label
    template: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
    delay: int = Field(default=0, ge=0, le=604800)


Prompts = dict[Label, dict[Label, Line]]


class Hours(Strict):
    """Outbound calling window in IST, start inclusive, end exclusive."""
    start: int = Field(ge=0, le=23)
    end: int = Field(ge=1, le=24)

    @model_validator(mode="after")
    def ordered(self):
        if self.start >= self.end:
            raise ValueError("calling hours must start before they end")
        return self


class Catalog(Strict):
    languages: list[Label] = Field(min_length=1, max_length=20)
    outcomes: dict[Label, Outcome] = Field(min_length=1, max_length=20)
    actions: dict[Label, Text] = Field(min_length=1)
    plans: dict[Label, Plan] = Field(min_length=1)
    templates: list[Template] = Field(min_length=1, max_length=50)
    prompts: Prompts
    calling_hours: Hours

    @model_validator(mode="after")
    def complete(self):
        if missing := [o for o in BUILT_IN if o not in self.outcomes]:
            raise ValueError("default catalog lacks outcomes " + ", ".join(missing))
        if not any(p.kind == "base" for p in self.plans.values()):
            raise ValueError("default catalog needs a base plan")
        return self


class Pack(Strict):
    id: Ident
    name: Text
    description: Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)] = ""
    languages: list[Label] = Field(default=[], max_length=20)
    outcomes: dict[Label, Outcome] = Field(default={}, max_length=20)
    templates: list[Template] = Field(default=[], max_length=50)
    prompts: Prompts = {}
    calling_hours: Hours | None = None
    sample_leads: list[SampleLead] = Field(default=[], max_length=50)
    rules: list[PackRule] = Field(default=[], max_length=10)

    @model_validator(mode="after")
    def unique(self):
        refs = [lead.reference for lead in self.sample_leads]
        if len(refs) != len(set(refs)):
            raise ValueError("sample lead references must be unique")
        return self


def directory():
    return Path(os.getenv("VOICE_SOLUTIONS") or ROOT / "solutions")


@cache
def _load(path):
    """Read and validate every catalog file once per directory. A bad file stops startup."""
    root = Path(path)
    try:
        base = Catalog.model_validate_json((root / "default.json").read_text(encoding="utf-8"))
        packs = {}
        for file in sorted((root / "packs").glob("*.json")):
            pack = Pack.model_validate_json(file.read_text(encoding="utf-8"))
            if pack.id != file.stem or pack.id == "default":
                raise ValueError(f"pack id must match its file name and not be 'default': {file.name}")
            # Owners edit the merged lists, so they must fit the editor's limits.
            if len(set(base.languages) | set(pack.languages)) > 20 or len(base.outcomes | pack.outcomes) > 20:
                raise ValueError(f"pack makes more than 20 languages or outcomes: {file.name}")
            from automation import template_problem  # here, not at the top: automation imports this module
            for rule in pack.rules:
                if rule.action not in base.actions or rule.outcome not in base.outcomes | pack.outcomes:
                    raise ValueError(f"pack rule {rule.name!r} needs a catalog action and outcome: {file.name}")
                if problem := template_problem(rule.template, rule.action):
                    raise ValueError(f"pack rule {rule.name!r}: {problem}: {file.name}")
            packs[pack.id] = pack
    except (OSError, ValidationError, ValueError) as exc:
        raise RuntimeError(f"Invalid solution catalog in {root}: {exc}") from exc
    return base, packs


def catalog():
    return _load(str(directory()))


def packs():
    return [{"id": p.id, "name": p.name, "description": p.description} for p in catalog()[1].values()]


def pack(ident):
    """Pack model for a known id, None for the default catalog, 422 for anything else."""
    if ident == "default":
        return None
    found = catalog()[1].get(ident)
    require(found, "Unknown industry pack", 422)
    return found


def merged(ident="default"):
    base, _ = catalog()
    data = base.model_dump()
    extra = pack(ident)
    if extra:
        data["languages"] += [lang for lang in extra.languages if lang not in data["languages"]]
        data["outcomes"].update(extra.model_dump()["outcomes"])
        data["templates"] += extra.model_dump()["templates"]
        for lang, lines in extra.prompts.items():
            data["prompts"].setdefault(lang, {}).update(lines)
        if extra.calling_hours:
            data["calling_hours"] = extra.calling_hours.model_dump()
    data["pack"], data["pack_name"] = ident, extra.name if extra else "General"
    return data


def plans():
    return catalog()[0].model_dump()["plans"]


def prices():
    """Plan name -> (paise, seconds, days), the shape billing and the web client already use."""
    return {name: (p["paise"], p["seconds"], p["days"]) for name, p in plans().items()}


def resolve(db, space):
    row = db.execute("SELECT pack,config,version FROM solutions WHERE space=?", (space,)).fetchone()
    stored = row["pack"] if row else "default"
    # A pack file removed after workspaces chose it must not lock them out: use the general catalog.
    known = stored == "default" or stored in catalog()[1]
    data = merged(stored if known else "default")
    if not known:
        data["pack"], data["pack_name"] = stored, "General (pack unavailable)"
    config = json.loads(row["config"]) if row else {}
    catalog_outcomes = data["outcomes"]
    data.update({k: config[k] for k in ("languages", "outcomes") if k in config})
    for name in COMPLIANCE:
        data["outcomes"].setdefault(name, catalog_outcomes[name])
    data["version"] = row["version"] if row else 0
    del data["plans"]  # prices are owner-only; owners get them as the snapshot's catalog
    return data


KINDS = {"language": "languages", "outcome": "outcomes", "action": "actions"}


def check(db, space, kind, value):
    """Validate a language, outcome or action name against the workspace's solution. Returns the solution."""
    data = resolve(db, space)
    require(value in data[KINDS[kind]], "Unsupported " + kind, 422)
    return data


def hours_override():
    """VOICE_CALLING_HOURS=start-end overrides every workspace's window, for operator testing. A malformed
    value is refused rather than ignored; the app checks it at startup."""
    if not (override := os.getenv("VOICE_CALLING_HOURS")):
        return None
    try:
        start, end = override.split("-")
        return Hours(start=int(start), end=int(end)).model_dump()
    except ValueError as exc:
        raise RuntimeError("VOICE_CALLING_HOURS must look like 9-21") from exc


def check_calling_hours(data, at):
    """Campaign calls only inside the workspace's IST window."""
    hours = hours_override() or data["calling_hours"]
    hour = ((at + 19800) // 3600) % 24
    require(hours["start"] <= hour < hours["end"],
            f"Outside calling hours ({hours['start']}:00–{hours['end']}:00 IST). Try again within them.", 409)


def prompt(data, language, outcome):
    return data["prompts"].get(language, {}).get(outcome, GENERIC_PROMPT)


def template_agent(ident, business, plan):
    """Starting agent config for a new workspace: the pack's first template, else the plan's default."""
    extra = pack(ident)
    if extra and extra.templates:
        tpl = extra.templates[0]
        name, greeting, answer = tpl.name, tpl.greeting.replace("{business}", business), tpl.answer
    else:
        name = "Admissions counsellor" if plan == "Admissions" else "AI receptionist"
        greeting = "Hello, I am the AI assistant at " + business + ". How may I help?"
        answer = "Let me ask the team to confirm that for you."
    return {"name": name, "greeting": greeting, "answer": answer, "active": True,
            "provider": "LiveKit", "model": "Gemini"}


def sample_leads(ident):
    extra = pack(ident)
    return extra.sample_leads if extra else []


def pack_rules(ident):
    extra = pack(ident)
    return extra.rules if extra else []


class OutcomeEdit(Input):
    next: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)]
    due: int = Field(ge=0, le=2592000)
    priority: bool


class SolutionEdit(Input):
    languages: list[Label] = Field(min_length=1, max_length=20)
    # 20 of the workspace's own plus the compliance outcomes, which catalogs saved before them gain on load.
    outcomes: dict[Label, OutcomeEdit] = Field(min_length=1, max_length=20 + len(COMPLIANCE))
    version: int = Field(ge=0)


@router.get("/api/solutions")
def list_packs(request: Request):
    """Industry packs and base plans for the new-workspace form."""
    with tx(False) as db:
        signed_in(db, request)
    base = {k: {"seconds": v["seconds"], "days": v["days"]} for k, v in plans().items() if v["kind"] == "base"}
    return {"packs": packs(), "plans": base}


@router.put(PREFIX+"/solution")
def edit(request: Request, space: str, data: SolutionEdit):
    require(len(set(data.languages)) == len(data.languages), "Languages must be unique", 422)
    require(all(o in data.outcomes for o in BUILT_IN), "Built-in outcomes cannot be removed", 422)
    with tx() as db:
        user = member(db, request, space, True)
        config = json.dumps({"languages": data.languages,
                             "outcomes": {k: v.model_dump() for k, v in data.outcomes.items()}})
        current = db.execute("SELECT version FROM solutions WHERE space=?", (space,)).fetchone()
        require((current["version"] if current else 0) == data.version, "Settings changed. Refresh before editing.", 409)
        if current:
            db.execute("UPDATE solutions SET config=?,version=version+1 WHERE space=? AND version=?",
                       (config, space, data.version))
        else:
            db.execute("INSERT INTO solutions VALUES(?,?,?,1)", (space, "default", config))
        audit(db, space, user["id"], "solution.saved", space)
        return {"version": data.version + 1}
