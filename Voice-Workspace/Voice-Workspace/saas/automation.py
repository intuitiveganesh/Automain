"""Message rules: after a call ends with an outcome, queue an action with a message written from a template.

Once an action has a rule, active or paused, only active matching rules queue it, so pausing a rule sends fewer
messages. An action without any rules keeps the original behaviour of one plain job per call. Nothing is sent from here: practice delivery is simulated and
staging delivery goes to a separate signed receiver.
"""
import json
import re
from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Request
from pydantic import Field, StringConstraints

import solutions
from core import PREFIX, Input, Label, Text, audit, do_not_contact, member, now, one, require, rows, tx, uid

router = APIRouter()
IST = timezone(timedelta(hours=5, minutes=30))
ANY = "*"
FIELDS = ("name", "business", "agent", "next_step", "due")
TOKEN = re.compile(r"\{([^{}\s]*)\}")  # placeholder-like: braces around text with no spaces
KNOWN = re.compile(r"\{(" + "|".join(FIELDS) + r")\}")
SAMPLE = {"name": "Asha Sample", "business": "Demo Academy", "agent": "AI receptionist",
          "next_step": "Return the call", "due": "15 Dec, 11:00 am"}
Template = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
# Meta template names are lowercase letters, digits and underscores; languages are codes like en, en_US, hi, mr.
WaName = Annotated[str, StringConstraints(pattern=r"^[a-z0-9_]{1,512}$")]
WaLanguage = Annotated[str, StringConstraints(pattern=r"^[a-z]{2,3}(_[A-Z]{2})?$")]


class Rule(Input):
    name: Text
    outcome: Label
    action: Label
    template: Template
    delay: int = Field(ge=0, le=604800)
    active: bool
    version: int = 0
    # Live WhatsApp only: an approved Meta template and the placeholders that fill its body, in order.
    wa_template: WaName | None = None
    wa_language: WaLanguage | None = None
    wa_params: list[Literal[FIELDS]] = Field(default=[], max_length=10)


class Preview(Input):
    template: Template


def check_template(template):
    unknown = sorted({m for m in TOKEN.findall(template) if m not in FIELDS})
    require(not unknown, "Unknown placeholders: " + ", ".join("{" + u + "}" for u in unknown), 422)


def render(template, values):
    # Only the known tokens are replaced. User text is never used as a format string.
    return KNOWN.sub(lambda m: values[m.group(1)], template)


def when(stamp):
    """IST time like the web app shows it, e.g. 15 Dec, 11:00 am. Portable: no %-d."""
    d = datetime.fromtimestamp(stamp, IST)
    return f"{d.day} {d:%b}, {d.hour % 12 or 12}:{d:%M} {'am' if d.hour < 12 else 'pm'}"


def check_rule(db, space, data, ident=""):
    check_template(data.template)
    if data.wa_template or data.wa_language or data.wa_params:
        require(data.action == "whatsapp", "Templates apply to WhatsApp rules only", 422)
        require(data.wa_template and data.wa_language, "Give the template name and its language", 422)
    solution = solutions.check(db, space, "action", data.action)
    # A rule may keep an outcome that was removed later, so the owner can still pause or reword it.
    kept = ident and db.execute("SELECT 1 FROM rules WHERE space=? AND id=? AND outcome=?",
                                (space, ident, data.outcome)).fetchone()
    require(data.outcome == ANY or data.outcome in solution["outcomes"] or kept, "Unsupported outcome", 422)


def queue(db, space, actor, call, ws, contact, agent, outcome, next_step, due):
    """Queue this call's actions. Called inside the call's transaction."""
    rules = rows(db, "SELECT * FROM rules WHERE space=? ORDER BY rowid", space)
    values = {"name": contact["name"], "business": ws["name"], "agent": agent, "next_step": next_step,
              "due": when(due) if next_step else ""}
    for action in json.loads(ws["actions"]):
        if action == "whatsapp" and (not contact["whatsapp"] or do_not_contact(db, space, contact["id"])):
            continue
        ruled = [r for r in rules if r["action"] == action]
        chosen = next((r for r in ruled if r["active"] and r["outcome"] in (outcome, ANY)), None)
        if ruled and not chosen:
            continue
        job = uid()
        db.execute("INSERT INTO jobs(space,id,call,action,due) VALUES(?,?,?,?,?)",
                   (space, job, call, action, now() + (chosen["delay"] if chosen else 0)))
        if chosen:
            db.execute("INSERT INTO job_messages VALUES(?,?,?,?)",
                       (space, job, chosen["id"], render(chosen["template"], values)))
            audit(db, space, actor, "rule.applied", chosen["id"] + "/" + job)
            if action == "whatsapp":  # the live sender fills the rule's Meta template from these
                db.execute("INSERT INTO wa_values VALUES(?,?,?)", (space, job, json.dumps(values)))


def rule_active(db, space, job):
    """A job queued by a rule may only go out while that rule exists and is active."""
    link = db.execute("SELECT rule FROM job_messages WHERE space=? AND job=?", (space, job)).fetchone()
    if not link:
        return True
    rule = db.execute("SELECT active FROM rules WHERE space=? AND id=?", (space, link["rule"])).fetchone()
    return bool(rule and rule["active"])


def message(db, space, job):
    found = db.execute("SELECT body FROM job_messages WHERE space=? AND job=?", (space, job)).fetchone()
    return found["body"] if found else None


@router.post(PREFIX+"/rules")
@router.put(PREFIX+"/rules/{ident}")
def save(request: Request, space: str, data: Rule, ident: str = ""):
    require((request.method == "POST") == (not ident), "Invalid rule path", 400)
    with tx() as db:
        user = member(db, request, space, True)
        check_rule(db, space, data, ident)
        values = (data.name, data.outcome, data.action, data.template, data.delay, data.active)
        if ident:
            changed = db.execute("""UPDATE rules SET name=?,outcome=?,action=?,template=?,delay=?,active=?,
                                 version=version+1 WHERE space=? AND id=? AND version=?""",
                                 (*values, space, ident, data.version))
            require(changed.rowcount, "Rule changed. Refresh before editing.", 409)
        else:
            count = one(db, "SELECT COUNT(*) n FROM rules WHERE space=?", space)["n"]
            require(count < 50, "A workspace can have up to 50 rules", 409)
            ident = uid()
            db.execute("INSERT INTO rules VALUES(?,?,?,?,?,?,?,?,1)", (space, ident, *values))
        db.execute("DELETE FROM wa_templates WHERE space=? AND rule=?", (space, ident))
        if data.wa_template:
            db.execute("INSERT INTO wa_templates VALUES(?,?,?,?,?)",
                       (space, ident, data.wa_template, data.wa_language, json.dumps(data.wa_params)))
        audit(db, space, user["id"], "rule.saved", ident)
        return {"id": ident}


@router.delete(PREFIX+"/rules/{ident}")
def delete(request: Request, space: str, ident: str, version: int):
    """Owner removes a rule. Jobs it already queued are suppressed at delivery because the rule is gone."""
    with tx() as db:
        user = member(db, request, space, True)
        one(db, "SELECT id FROM rules WHERE space=? AND id=?", space, ident)
        removed = db.execute("DELETE FROM rules WHERE space=? AND id=? AND version=?", (space, ident, version))
        require(removed.rowcount, "Rule changed. Refresh before deleting.", 409)
        audit(db, space, user["id"], "rule.deleted", ident)
        return {"deleted": ident}


@router.post(PREFIX+"/rules/preview")
def preview(request: Request, space: str, data: Preview):
    with tx(False) as db:
        member(db, request, space, True)
    check_template(data.template)
    return {"text": render(data.template, SAMPLE)}
