"""Message rules: after a call ends with an outcome, queue an action with a message written from a template.

Once an action has a rule, active or paused, only active matching rules queue it, so pausing a rule sends fewer
messages. An action without any rules keeps the original behaviour of one plain job per call. Nothing is sent from here: practice delivery is simulated and
staging delivery goes to a separate signed receiver.
"""
import json
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Request
from pydantic import Field, StringConstraints

import solutions
from core import PREFIX, Input, Label, Text, audit, do_not_contact, member, now, one, require, rows, tx, uid

router = APIRouter()
IST = timezone(timedelta(hours=5, minutes=30))
ANY = "*"
FIELDS = ("name", "business", "agent", "next_step", "due", "checkout_link")
TOKEN = re.compile(r"\{([^{}\s]*)\}")  # placeholder-like: braces around text with no spaces
KNOWN = re.compile(r"\{(" + "|".join(FIELDS) + r")\}")
SAMPLE = {"name": "Asha Sample", "business": "Demo Academy", "agent": "AI receptionist",
          "next_step": "Return the call", "due": "15 Dec, 11:00 am", "checkout_link": "[checkout link]"}
Template = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
# Meta template names are lowercase letters, digits and underscores; languages are codes like en, en_US, hi, mr.
WaName = Annotated[str, StringConstraints(pattern=r"^[a-z0-9_]{1,512}$")]
WaLanguage = Annotated[str, StringConstraints(pattern=r"^[a-z]{2,3}(_[A-Z]{2})?$")]
# A DNS name with at least two labels, lowercase ASCII (IDNs in their xn-- form): no IP address, port or trailing dot.
HOST = re.compile(r"([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+([a-z]{2,63}|xn--[a-z0-9-]{1,59})")
Host = Annotated[str, StringConstraints(strip_whitespace=True, max_length=253)]  # lowered only after the ASCII check
LINK = "{checkout_link}"
# Stored messages, the queue and staging payloads show this instead of the link. Only the Meta send carries the
# lead's link, read when it is sent (current_link), so a link changed or cleared after queuing is honoured.
SHOWN = "[checkout link]"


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


class StoreHosts(Input):
    hosts: list[Host] = Field(max_length=5)


def template_problem(template, action=None):
    """Why a rule template is refused, or None. Also checks the rules an industry pack ships (solutions)."""
    unknown = sorted({m for m in TOKEN.findall(template) if m not in FIELDS})
    if unknown:
        return "Unknown placeholders: " + ", ".join("{" + u + "}" for u in unknown)
    if action not in (None, "whatsapp") and LINK in template:
        return "Only WhatsApp rules can use {checkout_link}"  # the send-time link check needs its wa_values
    return None


def check_template(template, action=None):
    problem = template_problem(template, action)
    require(not problem, problem, 422)


def store_hosts(db, space):
    row = db.execute("SELECT hosts FROM store_hosts WHERE space=?", (space,)).fetchone()
    return json.loads(row["hosts"]) if row else []


def link_problem(link, hosts):
    """Why a checkout link may not be saved or sent, or None. Against phishing: https only, on one of the store's
    allowed hosts or a subdomain of one, no user or password part, no spaces or hidden characters. Never echoes
    the link, which is personal data."""
    if not hosts:
        return "Set the store's web address in Settings before adding checkout links"
    if len(link) > 500:
        return "The checkout link must be at most 500 characters"
    if any(c.isspace() or unicodedata.category(c).startswith("C") for c in link):
        return "The checkout link must not contain spaces or hidden characters"
    try:
        parts = urlsplit(link)
    except ValueError:
        parts = None
    if not parts or parts.scheme != "https" or not parts.netloc:
        return "The checkout link must start with https://"
    if "@" in parts.netloc:
        return "The checkout link must not contain a user name or password"
    host = parts.hostname or ""
    # Non-ASCII is refused before lowercasing: the Kelvin sign K would otherwise turn into an ASCII k.
    allowed = any(host == h or host.endswith("." + h) for h in hosts)
    if not parts.netloc.isascii() or not HOST.fullmatch(host) or not allowed:
        return "The checkout link must be on " + " or ".join(hosts)
    if parts.netloc.lower() != host:
        return "The checkout link must not name a port"
    return None


def uses_link(rule):
    return LINK in rule["template"] or "checkout_link" in json.loads(rule["wa_params"] or "[]")


def current_link(db, space, job):
    """The checkout link the job's lead has now, or None. Read at send time, never stored with the job."""
    found = db.execute("""SELECT k.link FROM jobs j JOIN calls c ON c.space=j.space AND c.id=j.call
                          JOIN lead_links k ON k.space=c.space AND k.lead=c.lead WHERE j.space=? AND j.id=?""",
                       (space, job)).fetchone()
    return found["link"] if found else None


def link_reason(db, space, job):
    """Why a job whose rule uses the checkout link may not go out now, or None. The link was checked when it was
    saved; staff may have changed or cleared it, and the owner may have changed the store's addresses, since."""
    found = db.execute("SELECT vals FROM wa_values WHERE space=? AND job=?", (space, job)).fetchone()
    if not (found and "checkout_link" in json.loads(found["vals"])):
        return None  # this job's rule does not use the link
    link = current_link(db, space, job)
    if not link:
        return "No checkout link on the lead"
    problem = link_problem(link, store_hosts(db, space))
    return problem and "Checkout link not sent: " + problem


def render(template, values):
    # Only the known tokens are replaced. User text is never used as a format string.
    return KNOWN.sub(lambda m: values[m.group(1)], template)


def when(stamp):
    """IST time like the web app shows it, e.g. 15 Dec, 11:00 am. Portable: no %-d."""
    d = datetime.fromtimestamp(stamp, IST)
    return f"{d.day} {d:%b}, {d.hour % 12 or 12}:{d:%M} {'am' if d.hour < 12 else 'pm'}"


def check_rule(db, space, data, ident=""):
    check_template(data.template, data.action)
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
    rules = rows(db, """SELECT r.*,t.params wa_params FROM rules r LEFT JOIN wa_templates t
                        ON t.space=r.space AND t.rule=r.id WHERE r.space=? ORDER BY r.rowid""", space)
    values = {"name": contact["name"], "business": ws["name"], "agent": agent, "next_step": next_step,
              "due": when(due) if next_step else "", "checkout_link": SHOWN}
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
                # The checkout_link key marks a rule that uses the link; the sender fills in the lead's current one.
                kept = values if uses_link(chosen) else {k: v for k, v in values.items() if k != "checkout_link"}
                db.execute("INSERT INTO wa_values VALUES(?,?,?)", (space, job, json.dumps(kept)))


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


@router.put(PREFIX+"/store-hosts")
def save_hosts(request: Request, space: str, data: StoreHosts):
    """Owner sets the web addresses checkout links may point to. An empty list means no link can be saved, and
    links already saved are not sent (link_reason)."""
    with tx() as db:
        user = member(db, request, space, True)
        hosts = list(dict.fromkeys(h.lower() for h in data.hosts))
        require(all(h.isascii() for h in data.hosts) and all(HOST.fullmatch(h) for h in hosts),
                "Use web addresses like shop.example.test, without https:// or a path", 422)
        db.execute("INSERT OR REPLACE INTO store_hosts VALUES(?,?,?)", (space, json.dumps(hosts), now()))
        audit(db, space, user["id"], "workspace.store_hosts", ", ".join(hosts))
        return {"hosts": hosts}


@router.post(PREFIX+"/rules/preview")
def preview(request: Request, space: str, data: Preview):
    with tx(False) as db:
        member(db, request, space, True)
    check_template(data.template)
    return {"text": render(data.template, SAMPLE)}
