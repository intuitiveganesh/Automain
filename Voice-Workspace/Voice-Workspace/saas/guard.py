"""Calling rules and compliance outcomes (W4), enforced in code. See ARCHITECTURE-R4.md.

Protected numbers: owner-set staff numbers campaigns never dial; live campaigns refuse to run until one is set.
Attempts: a cap per lead per week and a gap between attempts. Outcomes: "Opted out" applies do-not-contact and
"Data deletion" opens a request the owner completes by hand. The app never deletes personal data on its own.
Never log or audit a phone number.
"""
from typing import Annotated

from fastapi import APIRouter, Request
from pydantic import Field, StringConstraints

from core import PREFIX, Input, audit, masked, member, now, once, record, require, rows, tx, uid
from core import phone as lead_phone

router = APIRouter()
# Calling limits. Owner decisions: the owner may change these numbers; tests pin the current values.
MAX_ATTEMPTS = 3            # campaign attempts per lead within WINDOW; more are excluded ('attempts')
WINDOW = 7 * 86400          # seconds: the rolling attempt window (7 days)
SPACING = 4 * 3600          # seconds: least time between two attempts on a lead; sooner stays queued ('spacing')
MAX_PROTECTED = 10          # protected staff numbers per workspace
NO_PROTECTED = "Add at least one protected staff number in Settings before live calls"
OPT_OUT_EVIDENCE = "Asked on a call not to be called again"
# An attempt is a live dial (any state but excluded) or a practice campaign call. A live call that completed has
# both a live_audience row and a calls row, so calls with a live_calls row are not counted twice.
# The limits belong to the person: attempts on every lead sharing the number count (as in core.DNC_SQL). Rows are
# written as the batch goes, so a second lead with a number already dialled in this batch waits ('spacing').
ATTEMPTS_SQL = """WITH people(lead) AS (SELECT :lead UNION SELECT o.lead FROM lead_phones p JOIN lead_phones o
                    ON o.space=p.space AND o.phone=p.phone WHERE p.space=:space AND p.lead=:lead)
                  SELECT updated at FROM live_audience WHERE space=:space AND lead IN people
                    AND state IN ('dialing','done','unreached','review')
                  UNION ALL SELECT c.created FROM calls c WHERE c.space=:space AND c.lead IN people
                    AND c.campaign IS NOT NULL
                    AND NOT EXISTS(SELECT 1 FROM live_calls l WHERE l.space=c.space AND l.call_id=c.id)"""
Phone = Annotated[str, StringConstraints(pattern=r"^\+[1-9][0-9]{7,14}$")]


class Protected(Input):
    """A new number (`phone`) or a saved one kept by its `id`; the client only ever sees saved numbers masked."""
    id: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{24}$")] | None = None
    phone: Phone | None = None
    label: Annotated[str, StringConstraints(strip_whitespace=True, max_length=40)] = ""


class ProtectedList(Input):
    numbers: list[Protected] = Field(max_length=MAX_PROTECTED)


def protected(db, space, phone):
    return phone is not None and db.execute("SELECT 1 FROM protected_numbers WHERE space=? AND phone=?",
                                            (space, phone)).fetchone() is not None


def block_reason(db, space, lead, phone):
    """'protected', 'attempts' or 'spacing' when the campaign must not dial this lead now, else None."""
    if protected(db, space, phone):
        return "protected"
    at = now()
    times = [r[0] for r in db.execute(ATTEMPTS_SQL, {"space": space, "lead": lead})]
    if sum(t > at - WINDOW for t in times) >= MAX_ATTEMPTS:
        return "attempts"
    if any(t > at - SPACING for t in times):
        return "spacing"
    return None


def waiting(db, space, campaign):
    """Queued leads of the campaign held back by the gap between attempts."""
    return sum(block_reason(db, space, r["lead"], lead_phone(db, space, r["lead"])) == "spacing" for r in rows(
        db, "SELECT lead FROM audience WHERE space=? AND campaign=? AND state='queued'", space, campaign))


def require_protected(db, space):
    """Fail-safe for live campaigns: no real calls until the owner has listed at least one staff number."""
    require(db.execute("SELECT 1 FROM protected_numbers WHERE space=?", (space,)).fetchone(), NO_PROTECTED, 409)


def stop_all(db, space, lead):
    """Do-not-contact as the contact's own request (no actor), so only an owner with evidence can clear it."""
    db.execute("""INSERT INTO do_not_contact VALUES(?,?,NULL,?) ON CONFLICT(space,lead) DO UPDATE SET actor=NULL""",
               (space, lead, now()))


def opt_out(db, space, lead, scope, actor):
    """'all': do-not-contact. 'voice': voice consent off, recorded like any consent change."""
    require(scope in ("voice", "all"), "Unknown opt-out scope", 422)
    contact = record(db, "leads", space, lead)
    if scope == "all":
        stop_all(db, space, lead)
    else:
        db.execute("UPDATE leads SET voice=0,version=version+1,updated=? WHERE space=? AND id=?", (now(), space, lead))
        db.execute("INSERT INTO consent VALUES(?,?,0,?,?,NULL,?)",
                   (space, lead, contact["whatsapp"], OPT_OUT_EVIDENCE, now()))
    audit(db, space, actor, "lead.opted_out", lead + "/" + scope)


def deletion_request(db, space, lead, source):
    """Do-not-contact plus one open request for the owner. Nothing is deleted."""
    record(db, "leads", space, lead)
    stop_all(db, space, lead)
    if not db.execute("SELECT 1 FROM deletion_requests WHERE space=? AND lead=? AND status='open'",
                      (space, lead)).fetchone():
        ident = uid()
        db.execute("INSERT INTO deletion_requests VALUES(?,?,?,?,'open',?,NULL,NULL)",
                   (space, ident, lead, source[:100], now()))
        audit(db, space, "system", "lead.deletion_requested", lead + "/" + ident)


def after_call(db, space, actor, lead, outcome, call):
    """What a compliance outcome does once its call is recorded (practice and live)."""
    if outcome == "Opted out":
        opt_out(db, space, lead, "all", actor)
    elif outcome == "Data deletion":
        deletion_request(db, space, lead, "call " + call)


def listing(db, space):
    return [dict(r, phone=masked(r["phone"])) for r in rows(
        db, "SELECT id,phone,label,updated FROM protected_numbers WHERE space=? ORDER BY rowid", space)]


@router.get(PREFIX+"/protected-numbers")
def protected_numbers(request: Request, space: str):
    with tx(False) as db:
        member(db, request, space, True)
        return {"numbers": listing(db, space), "limit": MAX_PROTECTED}


@router.put(PREFIX+"/protected-numbers")
def save_protected(request: Request, space: str, data: ProtectedList):
    """Replace the whole list. Audited with the count only, never a number."""
    with tx() as db:
        actor = member(db, request, space, True)["id"]

        def save():
            saved = {r["id"]: dict(r) for r in db.execute("SELECT * FROM protected_numbers WHERE space=?", (space,))}
            entries = []
            for item in data.numbers:
                require((item.id is None) != (item.phone is None), "Give a new number or keep a saved one", 422)
                old = saved.get(item.id) if item.id else None
                require(item.phone or old, "Saved number not found. Refresh and try again.", 422)
                stamp = old["updated"] if old and old["label"] == item.label else now()
                entries.append((space, item.id or uid(), item.phone or old["phone"], item.label, stamp))
            require(len({e[2] for e in entries}) == len(entries), "List each number once", 422)
            db.execute("DELETE FROM protected_numbers WHERE space=?", (space,))
            db.executemany("INSERT INTO protected_numbers VALUES(?,?,?,?,?)", entries)
            audit(db, space, actor, "protected_numbers.saved", str(len(entries)))
            return {"numbers": listing(db, space), "limit": MAX_PROTECTED}

        return once(db, request, space, actor, "protected-numbers", data.model_dump(), save)


@router.get(PREFIX+"/deletion-requests")
def deletion_requests(request: Request, space: str):
    """Open requests first, then the latest done ones."""
    with tx(False) as db:
        member(db, request, space, True)
        return {"requests": rows(db, """SELECT d.id,d.lead,l.name,l.reference,d.source,d.status,d.created,d.closed
                                     FROM deletion_requests d JOIN leads l ON l.space=d.space AND l.id=d.lead
                                     WHERE d.space=? ORDER BY d.status='done',d.created DESC LIMIT 100""", space)}


@router.post(PREFIX+"/deletion-requests/{ident}/done")
def deletion_done(request: Request, space: str, ident: str):
    """The owner has deleted the data by hand. This only records that; marking it again changes nothing."""
    with tx() as db:
        actor = member(db, request, space, True)["id"]

        def close():
            if record(db, "deletion_requests", space, ident)["status"] == "open":
                db.execute("UPDATE deletion_requests SET status='done',closed=?,actor=? WHERE space=? AND id=?",
                           (now(), actor, space, ident))
                audit(db, space, actor, "deletion_request.done", ident)
            return {"id": ident, "status": "done"}

        return once(db, request, space, actor, "deletion/" + ident, {}, close)
