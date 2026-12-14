"""Two-factor sign-in (TOTP, RFC 6238), session management and password reset."""
import base64
import hashlib
import hmac
import logging
import os
import secrets
import smtplib
import ssl
import struct
from email.message import EmailMessage
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import Field, StringConstraints

from core import COOKIE, Input, digest, now, require, rows, signed_in, tx, uid
from identity import PENDING, Email, password_hash, session, throttle

router = APIRouter()
log = logging.getLogger("voice.security")
ISSUER = "Your Brand"
Password = Annotated[str, Field(min_length=12, max_length=128)]
OneTime = Annotated[str, StringConstraints(strip_whitespace=True, min_length=6, max_length=20)]


class Code(Input):
    code: OneTime


class Forgot(Input):
    email: Email


class Reset(Input):
    token: Annotated[str, StringConstraints(min_length=20, max_length=100)]
    password: Password


class Change(Input):
    current: Password
    password: Password


class Confirm(Input):
    password: Password


# A wrong code ends the sign-in after 5 tries, and an account gets at most 30 wrong codes a day. At those rates a
# 6-digit code is not guessable: the shared 25-per-5-minutes throttle alone allowed about 2% a day.
PENDING_TRIES, DAILY_TRIES = 5, 30


def failures(db, user):
    row = db.execute("SELECT tries FROM attempts WHERE bucket=? AND expires>?", (digest("mfa-fail:" + user), now())).fetchone()
    return row["tries"] if row else 0


def code_allowed(db, user):
    require(failures(db, user) < DAILY_TRIES, "Too many wrong codes today. Try again tomorrow.", 429)


def count_failure(db, user):
    """Record a wrong code in the caller's transaction. Callers commit before refusing, so it is never rolled back."""
    db.execute("""INSERT INTO attempts VALUES(?,1,?) ON CONFLICT(bucket) DO UPDATE SET tries=tries+1""",
               (digest("mfa-fail:" + user), now() + 86400))


def password_ok(db, user, password):
    stored = db.execute("SELECT password FROM users WHERE id=?", (user,)).fetchone()["password"]
    salt, expected = stored.split(":")
    return hmac.compare_digest(password_hash(password, salt), expected)


def totp(secret, step, digits=6):
    """RFC 6238 with HMAC-SHA1: the code for one 30-second step."""
    mac = hmac.new(secret, struct.pack(">Q", step), hashlib.sha1).digest()
    offset = mac[-1] & 15
    return str((struct.unpack(">I", mac[offset:offset+4])[0] & 0x7FFFFFFF) % 10**digits).zfill(digits)


def recovery(user, code):
    return digest(user + ":" + code.lower().replace("-", "").replace(" ", ""))


def verify(db, user, code, recovery_ok=True):
    """A TOTP code from the previous, current or next step, used at most once, or a single-use recovery code."""
    row = db.execute("SELECT secret,last_step FROM mfa WHERE user=?", (user,)).fetchone()
    if not row:
        return False
    if code.isdigit() and len(code) == 6:
        secret, middle = base64.b32decode(row["secret"]), now() // 30
        for step in (middle - 1, middle, middle + 1):
            # A step at or before the last accepted one is a replay.
            if step > row["last_step"] and hmac.compare_digest(totp(secret, step), code):
                db.execute("UPDATE mfa SET last_step=? WHERE user=?", (step, user))
                return True
        return False
    return recovery_ok and db.execute("DELETE FROM recovery_codes WHERE user=? AND digest=?",
                                      (user, recovery(user, code))).rowcount == 1


def revoke(db, user, keep=""):
    """Sign the user out everywhere except the session whose digest is kept."""
    return db.execute("DELETE FROM sessions WHERE user=? AND digest!=?", (user, keep)).rowcount


def current(request):
    return digest(request.cookies.get(COOKIE, ""))


# Two-factor sign-in
@router.post("/api/login/mfa")
def login_mfa(request: Request, response: Response, data: Code):
    token = digest(request.cookies.get(PENDING, ""))
    with tx(False) as db:
        row = db.execute("SELECT user FROM mfa_pending WHERE digest=? AND expires>?", (token, now())).fetchone()
    throttle(request, *(["mfa:" + row["user"]] if row else []))
    require(row, "Sign-in expired. Enter your password again.", 401)
    user = row["user"]
    with tx() as db:
        code_allowed(db, user)
        if verify(db, user, data.code):
            require(db.execute("DELETE FROM mfa_pending WHERE digest=?", (token,)).rowcount,
                    "Sign-in expired. Enter your password again.", 401)
            response.delete_cookie(PENDING)
            return session(db, response, user, request)
        count_failure(db, user)
        db.execute("UPDATE mfa_pending SET failures=failures+1 WHERE digest=?", (token,))
        ended = db.execute("DELETE FROM mfa_pending WHERE digest=? AND failures>=?", (token, PENDING_TRIES)).rowcount
    # Committed above, so the failure counts stand.
    if ended:
        reply = JSONResponse({"detail": "Too many wrong codes. Enter your password again."}, 401)
        reply.delete_cookie(PENDING)
        return reply
    raise HTTPException(401, "Invalid code")


@router.post("/api/mfa/setup")
def mfa_setup(request: Request, data: Confirm):
    """Needs the current password, so a stolen session cannot enrol its own authenticator and lock the owner out."""
    with tx(False) as db:
        uid_ = signed_in(db, request)["id"]
    throttle(request, "password:" + uid_)
    with tx() as db:
        user = signed_in(db, request)
        require(password_ok(db, user["id"], data.password), "Current password is incorrect", 403)
        require(not db.execute("SELECT 1 FROM mfa WHERE user=? AND active=1", (user["id"],)).fetchone(),
                "Two-factor sign-in is already on", 409)
        secret = base64.b32encode(secrets.token_bytes(20)).decode()
        db.execute("""INSERT INTO mfa VALUES(?,?,0,0,?) ON CONFLICT(user)
                      DO UPDATE SET secret=excluded.secret,created=excluded.created""", (user["id"], secret, now()))
        label = quote(ISSUER + ":" + user["email"])
        return {"secret": secret, "uri": f"otpauth://totp/{label}?secret={secret}&issuer={quote(ISSUER)}"
                                         "&algorithm=SHA1&digits=6&period=30"}


@router.post("/api/mfa/confirm")
def mfa_confirm(request: Request, data: Code):
    with tx(False) as db:
        user = signed_in(db, request)["id"]
    throttle(request, "mfa:" + user)
    with tx() as db:
        signed_in(db, request)
        require(db.execute("SELECT 1 FROM mfa WHERE user=? AND active=0", (user,)).fetchone(),
                "Start two-factor setup first", 409)
        code_allowed(db, user)
        ok = verify(db, user, data.code, recovery_ok=False)
        if not ok:
            count_failure(db, user)
    if not ok:
        raise HTTPException(422, "Invalid code. Check the time on your phone.")
    with tx() as db:
        signed_in(db, request)
        db.execute("UPDATE mfa SET active=1 WHERE user=?", (user,))
        db.execute("DELETE FROM recovery_codes WHERE user=?", (user,))
        codes = []
        for _ in range(10):
            raw = base64.b32encode(secrets.token_bytes(5)).decode().lower()
            codes.append(raw[:4] + "-" + raw[4:])
            db.execute("INSERT INTO recovery_codes VALUES(?,?)", (user, recovery(user, raw)))
        revoke(db, user, current(request))
        return {"codes": codes}


@router.post("/api/mfa/disable")
def mfa_disable(request: Request, data: Code):
    with tx(False) as db:
        user = signed_in(db, request)["id"]
    throttle(request, "mfa:" + user)
    with tx() as db:
        signed_in(db, request)
        require(db.execute("SELECT 1 FROM mfa WHERE user=? AND active=1", (user,)).fetchone(),
                "Two-factor sign-in is off", 409)
        code_allowed(db, user)
        ok = verify(db, user, data.code)
        if not ok:
            count_failure(db, user)
    if not ok:
        raise HTTPException(422, "Invalid code")
    with tx() as db:
        signed_in(db, request)
        db.execute("DELETE FROM mfa WHERE user=?", (user,))
        db.execute("DELETE FROM recovery_codes WHERE user=?", (user,))
        revoke(db, user, current(request))
        return {"mfa": False}


# Sessions
@router.get("/api/sessions")
def sessions(request: Request):
    with tx() as db:
        user = signed_in(db, request)["id"]
        # Sessions from before details were recorded get a row so they can be listed and revoked.
        db.execute("""INSERT OR IGNORE INTO session_details
                      SELECT digest,lower(hex(randomblob(12))),expires-43200,'Earlier sign-in' FROM sessions WHERE user=?""",
                   (user,))
        return rows(db, """SELECT d.id,d.created,d.device,s.expires,s.digest=? AS current
                           FROM sessions s JOIN session_details d ON d.digest=s.digest
                           WHERE s.user=? AND s.expires>? ORDER BY d.created DESC""", current(request), user, now())


@router.post("/api/sessions/revoke-others")
def revoke_others(request: Request):
    with tx() as db:
        user = signed_in(db, request)["id"]
        return {"revoked": revoke(db, user, current(request))}


@router.post("/api/sessions/{ident}/revoke")
def revoke_one(request: Request, ident: str):
    with tx() as db:
        user = signed_in(db, request)["id"]
        require(db.execute("""DELETE FROM sessions WHERE user=? AND digest=
                              (SELECT digest FROM session_details WHERE id=?)""", (user, ident)).rowcount)
        return {"revoked": ident}


# Passwords
def smtp():
    keys = ("VOICE_SMTP_HOST", "VOICE_SMTP_PORT", "VOICE_SMTP_USER", "VOICE_SMTP_PASSWORD", "VOICE_SMTP_FROM")
    values = [os.getenv(k, "") for k in keys]
    return values if all(values) else None


def send_reset(email, link):
    """Default sender: email over SMTP with STARTTLS when configured, otherwise the server log only."""
    config = smtp()
    if not config:
        log.warning("Password reset requested for %s. Email is not configured, so share this link privately: %s",
                    email, link)
        return
    if not os.getenv("VOICE_ORIGIN"):
        log.error("Password reset email not sent: set VOICE_ORIGIN so the link cannot point at another host.")
        return
    host, port, user, password, sender = config
    message = EmailMessage()
    message["From"], message["To"], message["Subject"] = sender, email, f"Reset your {ISSUER} password"
    message.set_content(f"Use this link within 30 minutes to choose a new password:\n\n{link}\n\n"
                        "If you did not ask for this, ignore this email. Your password stays the same.")
    try:
        with smtplib.SMTP(host, int(port), timeout=15) as server:
            server.starttls(context=ssl.create_default_context())
            server.login(user, password)
            server.send_message(message)
    except (OSError, ValueError, smtplib.SMTPException) as exc:
        log.error("Password reset email failed: %s", type(exc).__name__)


sender = send_reset  # Replace to deliver reset links another way.


@router.post("/api/password/forgot")
def forgot(request: Request, background: BackgroundTasks, data: Forgot):
    email = data.email.lower()
    throttle(request, "forgot:" + email)
    with tx() as db:
        row = db.execute("SELECT id FROM users WHERE email=?", (email,)).fetchone()
        if row:
            token = secrets.token_urlsafe(32)
            db.execute("DELETE FROM password_resets WHERE user=? OR expires<=?", (row["id"], now()))
            db.execute("INSERT INTO password_resets VALUES(?,?,?)", (digest(token), row["id"], now()+1800))
            origin = os.getenv("VOICE_ORIGIN", "")  # never the Host header, which a client controls
            # Sent after the response so known and unknown addresses answer alike.
            background.add_task(sender, email, origin + "/?reset=" + token)
    return {"detail": "If that email has an account, a reset link is on its way. It works once, for 30 minutes.",
            "delivery": "email" if smtp() else "log"}


def set_password(db, user, password):
    salt = uid()
    db.execute("UPDATE users SET password=? WHERE id=?", (salt + ":" + password_hash(password, salt), user))
    db.execute("DELETE FROM password_resets WHERE user=?", (user,))
    db.execute("DELETE FROM mfa_pending WHERE user=?", (user,))


@router.post("/api/password/reset")
def reset(request: Request, data: Reset):
    throttle(request)
    with tx() as db:
        row = db.execute("SELECT user FROM password_resets WHERE digest=? AND expires>?",
                         (digest(data.token), now())).fetchone()
        require(row, "This reset link is invalid or has expired. Ask for a new one.", 400)
        set_password(db, row["user"], data.password)
        revoke(db, row["user"])
        return {"reset": True}


@router.post("/api/password/change")
def change(request: Request, data: Change):
    with tx(False) as db:
        user = signed_in(db, request)["id"]
        stored = db.execute("SELECT password FROM users WHERE id=?", (user,)).fetchone()["password"]
    throttle(request, "password:" + user)
    salt, expected = stored.split(":")
    require(hmac.compare_digest(password_hash(data.current, salt), expected), "Current password is incorrect", 403)
    with tx() as db:
        signed_in(db, request)
        set_password(db, user, data.password)
        return {"revoked": revoke(db, user, current(request))}
