"""Follow-up inbox: open, priority and resolved tasks with filters, CSV export and copy-only message drafts.

Writes stay on PUT /tasks/{id}, which already checks membership and the task version.
"""
import csv
import io
from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request
from fastapi.responses import Response

import cp_tools
import solutions
from core import PREFIX, do_not_contact, member, now, one, rows, tx

router = APIRouter()
IST = timezone(timedelta(hours=5, minutes=30))
Short = Annotated[str, Query(max_length=40)]


def is_priority(task, outcome, at):
    """Open and either flagged by its outcome (Escalated by default) or overdue."""
    return not task["closed"] and (bool(outcome.get("priority")) or task["due"] <= at)


def workspace_rows(db, space):
    found = rows(db, """SELECT t.id,t.version,t.call,t.owner,u.name owner_name,t.note,t.due,t.closed,
                        c.language,c.outcome,c.created,json_extract(c.snapshot,'$.name') agent_name,
                        l.id lead,l.name lead_name,l.reference,l.whatsapp
                        FROM tasks t JOIN calls c ON c.space=t.space AND c.id=t.call
                        JOIN leads l ON l.space=c.space AND l.id=c.lead
                        LEFT JOIN users u ON u.id=t.owner
                        WHERE t.space=? ORDER BY t.closed,t.due,t.rowid""", space)
    outcomes, at = solutions.resolve(db, space)["outcomes"], now()
    for r in found:
        r["priority"] = is_priority(r, outcomes.get(r["outcome"], {}), at)
    return found


def select(found, state, priority, owner, language, q):
    q = q.strip().casefold()
    return [r for r in found
            if (state == "all" or bool(r["closed"]) == (state == "resolved"))
            and (not priority or r["priority"])
            and (not owner or r["owner"] == owner)
            and (not language or r["language"] == language)
            and (not q or q in " ".join((r["lead_name"], r["reference"], r["note"])).casefold())]


def filtered(request, space, state, priority, owner, language, q):
    with tx(False) as db:
        member(db, request, space)
        found = workspace_rows(db, space)
        name = one(db, "SELECT name FROM spaces WHERE id=?", space)["name"]
    counts = {"open": sum(not r["closed"] for r in found), "priority": sum(r["priority"] for r in found),
              "resolved": sum(bool(r["closed"]) for r in found)}
    return select(found, state, priority, owner, language, q), counts, name


State = Annotated[Literal["open", "resolved", "all"], Query()]


@router.get(PREFIX+"/inbox")
def inbox(request: Request, space: str, state: State = "open", priority: bool = False,
          owner: Short = "", language: Short = "", q: Annotated[str, Query(max_length=100)] = "",
          limit: Annotated[int, Query(ge=1, le=200)] = 50, offset: Annotated[int, Query(ge=0)] = 0):
    found, counts, _ = filtered(request, space, state, priority, owner, language, q)
    with tx(False) as db:  # W3: callbacks the live agent scheduled
        callbacks = cp_tools.callbacks(db, space)
    return {"rows": found[offset:offset + limit], "total": len(found), "counts": counts, "callbacks": callbacks}


def cell(value):
    # Spreadsheets run cells that start with these characters as formulas.
    text = str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") or text.lstrip()[:1] in ("=", "+", "-", "@") else text


@router.get(PREFIX+"/inbox.csv")
def export(request: Request, space: str, state: State = "open", priority: bool = False,
           owner: Short = "", language: Short = "", q: Annotated[str, Query(max_length=100)] = ""):
    found, _, _ = filtered(request, space, state, priority, owner, language, q)
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(["Caller", "Reference", "Language", "Agent", "Outcome", "Priority", "Status",
                     "Owner", "Due (IST)", "Next step"])
    for r in found:
        due = datetime.fromtimestamp(r["due"], IST).strftime("%Y-%m-%d %H:%M")
        writer.writerow([cell(v) for v in (r["lead_name"], r["reference"], r["language"], r["agent_name"], r["outcome"],
                         "Yes" if r["priority"] else "No", "Resolved" if r["closed"] else "Open",
                         r["owner_name"] or "", due, r["note"])])
    name = "inbox-" + datetime.now(IST).strftime("%Y-%m-%d") + ".csv"
    # The byte order mark lets spreadsheet apps read Hindi and Marathi text as UTF-8.
    return Response("﻿" + out.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


DRAFTS = {
    "English": ("Hi {first}, thanks for speaking with {business}.", "Next step: {note}. We will be in touch soon.",
                "Let us know if you need anything else."),
    "Hindi": ("नमस्ते {first}, {business} से बात करने के लिए धन्यवाद।", "अगला कदम: {note}। हम जल्द ही संपर्क करेंगे।",
              "अगर कोई और सवाल हो तो हमें बताएं।"),
    "Marathi": ("नमस्कार {first}, {business} शी संपर्क साधल्याबद्दल धन्यवाद.", "पुढील पाऊल: {note}. आम्ही लवकरच संपर्क करू.",
                "आणखी काही मदत हवी असल्यास आम्हाला कळवा."),
}


@router.get(PREFIX+"/tasks/{ident}/draft")
def draft(request: Request, space: str, ident: str):
    """A follow-up message for staff to copy. Nothing is sent from here."""
    with tx(False) as db:
        member(db, request, space)
        r = one(db, """SELECT t.note,t.closed,c.language,l.id lead,l.name,l.whatsapp,s.name business FROM tasks t
                       JOIN calls c ON c.space=t.space AND c.id=t.call JOIN leads l ON l.space=c.space AND l.id=c.lead
                       JOIN spaces s ON s.id=t.space WHERE t.space=? AND t.id=?""", space, ident)
        dnc = do_not_contact(db, space, r["lead"])
    language = r["language"] if r["language"] in DRAFTS else "English"
    hello, pending, done = DRAFTS[language]
    # Only these constant templates are format strings; user values are passed as arguments.
    values = {"first": r["name"].split()[0], "business": r["business"], "note": r["note"].rstrip(".।")}
    text = hello.format(**values) + " " + (done if r["closed"] else pending.format(**values))
    return {"text": text, "language": language, "whatsapp_opt_in": bool(r["whatsapp"]) and not dnc, "dnc": dnc}
