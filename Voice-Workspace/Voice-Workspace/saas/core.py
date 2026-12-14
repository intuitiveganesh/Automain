"""Shared storage, access checks and replay protection for a single-host pilot."""
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import time
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Annotated, Literal

from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, StringConstraints

ROOT = Path(__file__).resolve().parent
PATH = Path(os.getenv("VOICE_DB", ROOT / "data" / "pilot.sqlite3"))
PREFIX = "/api/spaces/{space}"
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Note = Annotated[str, StringConstraints(strip_whitespace=True, max_length=800)]
Language = Literal["English", "Hindi", "Marathi"]
Plan = Literal["Reception", "Admissions"]
Action = Literal["whatsapp", "sheets", "crm"]
# INR subunits, included seconds, days
CATALOG = {"Reception": (149900, 6000, 30), "Admissions": (249900, 15000, 30), "Pack": (39900, 3000, 90)}
COOKIE = "voice_session"


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


def uid():
    return secrets.token_hex(12)


def now():
    return int(time.time())


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def require(condition, message="Record unavailable", status=404):
    if not condition:
        raise HTTPException(status, message)


def init():
    PATH.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with closing(sqlite3.connect(PATH)) as db:
        if db.execute("PRAGMA user_version").fetchone()[0] not in (0, 1):
            raise RuntimeError("Unsupported database version")
        db.executescript((ROOT / "schema.sql").read_text(encoding="utf-8"))


@contextmanager
def tx(write=True):
    with closing(sqlite3.connect(PATH, timeout=8)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        try:
            yield db
            db.commit()
        except sqlite3.IntegrityError as exc:
            db.rollback()
            raise HTTPException(409, "Duplicate reference or invalid relationship") from exc
        except BaseException:
            db.rollback()
            raise


def one(db, sql, *args):
    row = db.execute(sql, args).fetchone()
    require(row is not None)
    return dict(row)


def rows(db, sql, *args):
    return [dict(r) for r in db.execute(sql, args)]


def record(db, table, space, ident):
    # Table names are internal constants only.
    return one(db, f"SELECT * FROM {table} WHERE space=? AND id=?", space, ident)


def audit(db, space, actor, event, target):
    db.execute("INSERT INTO audit VALUES(?,?,?,?,?)", (space, actor, event, target, now()))


def signed_in(db, request):
    token = request.cookies.get(COOKIE, "")
    user = db.execute("""SELECT u.id,u.name,u.email FROM users u JOIN sessions s ON u.id=s.user
                         WHERE s.digest=? AND s.expires>?""", (digest(token), now())).fetchone()
    require(user, "Sign in to continue", 401)
    return dict(user)


def member(db, request, space, owner=False):
    user = signed_in(db, request)
    user["role"] = one(db, "SELECT role FROM team WHERE space=? AND user=?", space, user["id"])["role"]
    require(not owner or user["role"] == "owner", "Owner access required", 403)
    return user


def once(db, request: Request, space, actor, operation, payload, mutate):
    key = request.headers.get("Idempotency-Key", "")
    require(0 < len(key.strip()) <= 100, "Supply Idempotency-Key", 400)
    signature = digest(json.dumps(payload, sort_keys=True))
    scope = (space, actor, operation, key)
    previous = db.execute("SELECT * FROM requests WHERE space=? AND user=? AND operation=? AND key=?", scope).fetchone()
    if previous:
        require(hmac.compare_digest(previous["fingerprint"], signature), "Key reused with different input", 409)
        return json.loads(previous["result"])
    result = mutate()
    db.execute("INSERT INTO requests VALUES(?,?,?,?,?,?)", (*scope, signature, json.dumps(result)))
    return result

