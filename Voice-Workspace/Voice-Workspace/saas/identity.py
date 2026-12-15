"""First owner claims the instance with a one-time setup code. Others join by invitation."""
import hashlib
import hmac
import os
import json
import secrets
from typing import Annotated

from fastapi import APIRouter, Request, Response
from pydantic import Field, StringConstraints

import solutions
from core import (COOKIE, PREFIX, Action, Input, Label, Plan, Text, audit, digest,
                  member, now, one, require, rows, signed_in, tx, uid)

router = APIRouter()
PENDING = "voice_mfa"
Email = Annotated[str, StringConstraints(strip_whitespace=True, max_length=180, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")]


class Login(Input):
    email: Email
    password: str = Field(min_length=12, max_length=128)


class Signup(Login):
    name: Text
    code: Text


class Workspace(Input):
    name: Text
    plan: Plan
    pack: Label = "default"


class Invite(Input):
    email: Email


class Code(Input):
    code: Text


class Settings(Input):
    actions: list[Action]
    paused: bool


def password_hash(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt.encode(), n=2**15, r=8, p=1,
                          maxmem=64*1024*1024).hex()


def throttle(request, *scopes):
    """25 attempts per five minutes from this client address, and for each extra scope such as one account."""
    with tx() as db:
        db.execute("DELETE FROM attempts WHERE expires<=?", (now(),))
        for scope in (request.client.host if request.client else "local", *scopes):
            bucket = digest(scope)
            db.execute("""INSERT INTO attempts VALUES(?,1,?) ON CONFLICT(bucket)
                          DO UPDATE SET tries=tries+1""", (bucket, now()+300))
            require(one(db, "SELECT tries FROM attempts WHERE bucket=?", bucket)["tries"] <= 25,
                    "Too many attempts. Try again in five minutes.", 429)


def device(request):
    """A short label such as 'Firefox on Windows'. The raw user agent is not kept."""
    agent = request.headers.get("user-agent", "")
    browser = next((n for k, n in (("Edg/", "Edge"), ("Firefox/", "Firefox"), ("Chrome/", "Chrome"),
                                   ("Safari/", "Safari")) if k in agent), "")
    system = next((n for k, n in (("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"),
                                  ("Windows", "Windows"), ("Mac OS X", "macOS"), ("Linux", "Linux")) if k in agent), "")
    return " on ".join(filter(None, (browser, system))) or "Other device"


def cookie(response, name, token, age):
    response.set_cookie(name, token, max_age=age, httponly=True, samesite="strict",
                        secure=os.getenv("VOICE_HTTPS") == "1")


def session(db, response, user, request):
    token = secrets.token_urlsafe(32)
    db.execute("DELETE FROM sessions WHERE expires<=?", (now(),))
    db.execute("INSERT INTO sessions VALUES(?,?,?)", (digest(token), user, now()+43200))
    db.execute("INSERT INTO session_details VALUES(?,?,?,?)", (digest(token), uid(), now(), device(request)))
    cookie(response, COOKIE, token, 43200)
    return {"id": user}


def pending(db, response, user):
    """The password was right and two-factor is on: a five-minute token for /api/login/mfa, not a session."""
    token = secrets.token_urlsafe(32)
    db.execute("DELETE FROM mfa_pending WHERE expires<=?", (now(),))
    db.execute("INSERT INTO mfa_pending(digest,user,expires) VALUES(?,?,?)", (digest(token), user, now()+300))
    cookie(response, PENDING, token, 300)
    return {"mfa": True}


def join(db, email, user, code):
    invite = db.execute("SELECT * FROM invitations WHERE digest=? AND email=? AND expires>?",
                        (digest(code), email, now())).fetchone()
    require(invite, "Invalid or expired invitation", 403)
    db.execute("INSERT INTO team VALUES(?,?,'staff')", (invite["space"], user))
    db.execute("DELETE FROM invitations WHERE digest=?", (digest(code),))
    audit(db, invite["space"], user, "member.joined", user)
    return {"id": invite["space"]}


@router.post("/api/signup")
def signup(request: Request, response: Response, data: Signup):
    throttle(request)
    user, salt, email = uid(), uid(), data.email.lower()
    stored = salt + ":" + password_hash(data.password, salt)
    with tx() as db:
        first = not db.execute("SELECT 1 FROM users LIMIT 1").fetchone()
        if first:
            setup = os.getenv("VOICE_SETUP_CODE", "")
            require(len(setup) >= 16 and hmac.compare_digest(digest(data.code), digest(setup)),
                    "Invalid setup code. Check server configuration.", 403)
        db.execute("INSERT INTO users VALUES(?,?,?,?)", (user, email, data.name, stored))
        if first:
            db.execute("INSERT INTO operators VALUES(?)", (user,))
        else:
            join(db, email, user, data.code)
        return session(db, response, user, request)


@router.post("/api/login")
def login(request: Request, response: Response, data: Login):
    throttle(request)
    with tx(False) as db:
        row = db.execute("SELECT id,password FROM users WHERE email=?", (data.email.lower(),)).fetchone()
    salt, stored = row["password"].split(":") if row else (uid(), "")
    require(hmac.compare_digest(password_hash(data.password, salt), stored), "Invalid email or password", 401)
    with tx() as db:
        if db.execute("SELECT 1 FROM mfa WHERE user=? AND active=1", (row["id"],)).fetchone():
            return pending(db, response, row["id"])
        return session(db, response, row["id"], request)


@router.post("/api/logout")
def logout(request: Request, response: Response):
    with tx() as db:
        db.execute("DELETE FROM sessions WHERE digest=?", (digest(request.cookies.get(COOKIE, "")),))
    response.delete_cookie(COOKIE)
    return {"signedOut": True}


@router.get("/api/me")
def me(request: Request):
    with tx(False) as db:
        u = signed_in(db, request)
        operator = db.execute("SELECT 1 FROM operators WHERE user=?", (u["id"],)).fetchone()
        mfa = db.execute("SELECT 1 FROM mfa WHERE user=? AND active=1", (u["id"],)).fetchone()
        return {**u, "operator": bool(operator), "mfa": bool(mfa), "spaces": rows(db, """SELECT s.id,s.name,t.role FROM team t
                JOIN spaces s ON s.id=t.space WHERE t.user=? ORDER BY s.rowid""", u["id"])}


@router.post("/api/join")
def accept(request: Request, data: Code):
    with tx() as db:
        u = signed_in(db, request)
        return join(db, u["email"], u["id"], data.code)


@router.post("/api/spaces")
def onboard(request: Request, data: Workspace):
    with tx() as db:
        user = signed_in(db, request)["id"]
        plan = solutions.plans().get(data.plan)
        require(plan and plan["kind"] == "base", "Unknown plan", 422)
        solutions.pack(data.pack)
        sid = uid()
        db.execute("INSERT INTO spaces(id,name,created) VALUES(?,?,?)", (sid, data.name, now()))
        db.execute("INSERT INTO team VALUES(?,?,'owner')", (sid, user))
        seconds, days = plan["seconds"], plan["days"]
        db.execute("INSERT INTO grants VALUES(?,?,?,?,?)", (sid, "trial", data.plan, seconds, now()+days*86400))
        db.execute("INSERT INTO ledger VALUES(?,?,?,?)", (sid, "trial", seconds, now()))
        config = solutions.template_agent(data.pack, data.name, data.plan)
        db.execute("INSERT INTO agents VALUES(?,?,1,?)", (sid, uid(), json.dumps(config)))
        db.execute("INSERT INTO solutions VALUES(?,?,'{}',1)", (sid, data.pack))
        for lead in solutions.sample_leads(data.pack):
            db.execute("""INSERT INTO leads(space,id,name,reference,voice,whatsapp,note,version,updated)
                          VALUES(?,?,?,?,0,0,?,1,?)""", (sid, uid(), lead.name, lead.reference, lead.note, now()))
        for rule in solutions.pack_rules(data.pack):  # paused until the owner turns it on
            db.execute("INSERT INTO rules VALUES(?,?,?,?,?,?,?,0,1)",
                       (sid, uid(), rule.name, rule.outcome, rule.action, rule.template, rule.delay))
        audit(db, sid, user, "workspace.created", sid)
        return {"id": sid}


@router.post(PREFIX+"/invitations")
def invite(request: Request, space: str, data: Invite):
    with tx() as db:
        user = member(db, request, space, True)
        code = secrets.token_urlsafe(24)
        db.execute("""INSERT INTO invitations VALUES(?,?,?,?) ON CONFLICT(space,email)
                      DO UPDATE SET digest=excluded.digest,expires=excluded.expires""",
                   (digest(code), space, data.email.lower(), now()+86400))
        audit(db, space, user["id"], "member.invited", "staff")
        return {"code": code}


@router.post(PREFIX+"/members/{ident}/revoke")
def revoke(request: Request, space: str, ident: str):
    with tx() as db:
        user = member(db, request, space, True)
        one(db, "SELECT user FROM team WHERE space=? AND user=? AND role='staff'", space, ident)
        db.execute("UPDATE tasks SET owner=?,version=version+1 WHERE space=? AND owner=?",
                   (user["id"], space, ident))
        db.execute("DELETE FROM team WHERE space=? AND user=?", (space, ident))
        audit(db, space, user["id"], "member.revoked", ident)
        return {"revoked": ident}


@router.put(PREFIX+"/settings")
def settings(request: Request, space: str, data: Settings):
    with tx() as db:
        user = member(db, request, space, True)
        for action in data.actions:
            solutions.check(db, space, "action", action)
        db.execute("UPDATE spaces SET actions=?,paused=? WHERE id=?",
                   (json.dumps(sorted(set(data.actions))), data.paused, space))
        audit(db, space, user["id"], "workspace.settings", str(data.paused))
        return data



class Hold(Input):
    reason: Text
    paused: bool


def operator(db, request):
    user = signed_in(db, request)["id"]
    require(db.execute("SELECT 1 FROM operators WHERE user=?", (user,)).fetchone(), "Operator only", 403)
    return user


@router.get("/api/operator")
def tenants(request: Request):
    with tx(False) as db:
        operator(db, request)
        return rows(db, """SELECT s.id,s.name,s.paused,h.space IS NOT NULL AS held,
                        (SELECT COUNT(*) FROM team WHERE space=s.id) AS members,
                        (SELECT COUNT(*) FROM calls WHERE space=s.id) AS calls,
                        (SELECT COUNT(*) FROM jobs WHERE space=s.id AND status IN ('failed','dead')) AS errors
                        FROM spaces s LEFT JOIN holds h ON s.id=h.space ORDER BY s.rowid DESC""")


@router.put("/api/operator/{space}")
def hold(request: Request, space: str, data: Hold):
    with tx() as db:
        actor = operator(db, request)
        one(db, "SELECT id FROM spaces WHERE id=?", space)
        if data.paused:
            db.execute("INSERT INTO holds VALUES(?,?,?,?)", (space, actor, data.reason, now()))
        else:
            require(db.execute("DELETE FROM holds WHERE space=?", (space,)).rowcount, "Already active", 409)
        audit(db, space, actor, "operator.hold" if data.paused else "operator.release", data.reason)
        return {"held": data.paused}

